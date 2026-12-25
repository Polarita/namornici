"""SparrowDB Graph Database API Router (admin-only, parameterized)."""
import logging
from typing import List, Any, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

import neo4j.io._socket
original_handshake = neo4j.io._socket.BoltSocket._handshake


def patched_handshake(cls, s, address, deadline):
    socket_obj, agreed_version, handshake, response = original_handshake(s, address, deadline)
    if agreed_version == (0, 4):
        agreed_version = (4, 0)
    return socket_obj, agreed_version, handshake, response


neo4j.io._socket.BoltSocket._handshake = classmethod(patched_handshake)

from neo4j import GraphDatabase
from app.api.v1.auth import get_current_user

router = APIRouter()
logger = logging.getLogger(__name__)


def _require_admin(current_user=Depends(get_current_user)):
    if current_user.role != "admin":
        raise HTTPException(status_code=403, detail="SparrowDB requires admin role")
    return current_user


class QueryRequest(BaseModel):
    query: str
    params: Optional[dict[str, Any]] = None


class QueryResponse(BaseModel):
    columns: List[str]
    rows: List[List[Any]]


class RoutePort(BaseModel):
    name: str
    country: str = "Greece"
    lat: float
    lng: float


class RouteConnection(BaseModel):
    start_port: str
    end_port: str
    distance_nm: float
    heading: float


class RouteCreateRequest(BaseModel):
    ports: List[RoutePort]
    connections: List[RouteConnection]


def _execute_cypher(query: str, params: Optional[dict[str, Any]] = None) -> QueryResponse:
    uri = "bolt://localhost:7687"
    try:
        with GraphDatabase.driver(uri, auth=None) as driver:
            with driver.session() as session:
                result = session.run(query, parameters=params or {})
                columns = list(result.keys())
                rows = [[record.get(col) for col in columns] for record in result]
        return QueryResponse(columns=columns, rows=rows)
    except Exception:
        logger.exception("SparrowDB query failed")
        raise HTTPException(status_code=500, detail="SparrowDB query error")


@router.post("/query", response_model=QueryResponse)
def execute_query(data: QueryRequest, _admin=Depends(_require_admin)):
    """Execute Cypher query against SparrowDB (admin-only)."""
    return _execute_cypher(data.query, data.params)


@router.get("/stats")
def get_stats(_admin=Depends(_require_admin)):
    res_nodes = _execute_cypher("MATCH (n) RETURN count(n) as node_count")
    res_edges = _execute_cypher("MATCH ()-[r]->() RETURN count(r) as edge_count")
    node_count = res_nodes.rows[0][0] if res_nodes.rows else 0
    edge_count = res_edges.rows[0][0] if res_edges.rows else 0
    return {
        "status": "connected",
        "provider": "SparrowDB (Bolt)",
        "node_count": node_count,
        "edge_count": edge_count,
    }


@router.post("/route", status_code=201)
def create_route(data: RouteCreateRequest, _admin=Depends(_require_admin)):
    """Add a voyage route to SparrowDB using parameterized Cypher."""
    if not data.ports:
        raise HTTPException(status_code=400, detail="At least one port is required")

    uri = "bolt://localhost:7687"
    try:
        with GraphDatabase.driver(uri, auth=None) as driver:
            with driver.session() as session:
                for port in data.ports:
                    session.run(
                        "MERGE (:Port {name: $name, country: $country, lat: $lat, lng: $lng})",
                        name=port.name,
                        country=port.country,
                        lat=port.lat,
                        lng=port.lng,
                    )
                for conn in data.connections:
                    session.run(
                        "MATCH (a:Port {name: $start}), (b:Port {name: $end}) "
                        "CREATE (a)-[:ROUTE {distance_nm: $distance_nm, heading: $heading}]->(b)",
                        start=conn.start_port,
                        end=conn.end_port,
                        distance_nm=conn.distance_nm,
                        heading=conn.heading,
                    )
    except Exception:
        logger.exception("SparrowDB route creation failed")
        raise HTTPException(status_code=500, detail="SparrowDB route creation error")

    return {
        "status": "created",
        "ports_added": len(data.ports),
        "connections_added": len(data.connections),
    }
