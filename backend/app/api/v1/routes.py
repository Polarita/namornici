"""Maritime route planning API: CRUD, swappable autorouting, GPX 1.1, and AI/weather analysis."""
from datetime import datetime, timezone
import json
import re
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import accessible_vessel_ids, require_logbook, require_vessel
from app.api.v1.auth import get_current_user
from app.database import get_db
from app.models import Logbook, PlannedRoute, RouteWaypoint, Vessel
from app.schemas import (
    AutorouteRequest,
    AutorouteResponse,
    BestDepartureRequest,
    PlannedRouteCreate,
    PlannedRouteResponse,
    PlannedRouteUpdate,
)
from app.services.ai_rate_limit import check_ai_rate_limit
from app.services.route_service import (
    analyze_route_with_weather_and_ai,
    build_route_gpx,
    compute_legs,
    parse_gpx_bytes,
    polyline_distance_nm,
)
from app.services.routing_providers import (
    RoutingProviderUnavailableError,
    WeatherRoutingProvider,
    get_routing_provider,
    list_routing_providers,
)

router = APIRouter()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_json(raw: Optional[str], fallback: Any) -> Any:
    if not raw:
        return fallback
    try:
        return json.loads(raw)
    except Exception:
        return fallback


def _wp_dicts(route: PlannedRoute) -> List[Dict[str, Any]]:
    return [
        {
            "id": wp.id,
            "seq_index": wp.seq_index,
            "name": wp.name,
            "latitude": wp.latitude,
            "longitude": wp.longitude,
            "notes": wp.notes,
        }
        for wp in sorted(route.waypoints, key=lambda w: w.seq_index)
    ]


def _serialize_route(route: PlannedRoute) -> Dict[str, Any]:
    wp_list = _wp_dicts(route)
    geom = _parse_json(route.geometry_json, [])
    meta = _parse_json(route.metadata_json, {})
    legs, _, _ = compute_legs(wp_list, route.avg_speed_kn, route.planned_departure_at)
    return {
        "id": route.id,
        "vessel_id": route.vessel_id,
        "logbook_id": route.logbook_id,
        "name": route.name,
        "description": route.description,
        "status": route.status,
        "is_public": bool(route.is_public),
        "routing_engine": route.routing_engine,
        "avg_speed_kn": route.avg_speed_kn,
        "min_depth_m": route.min_depth_m,
        "vessel_polar_id": route.vessel_polar_id,
        "planned_departure_at": route.planned_departure_at,
        "total_distance_nm": route.total_distance_nm,
        "estimated_duration_hours": route.estimated_duration_hours,
        "waypoints": wp_list,
        "legs": legs,
        "geometry_coordinates": geom if isinstance(geom, list) else [],
        "metadata": meta if isinstance(meta, dict) else {},
        "created_at": route.created_at,
        "updated_at": route.updated_at,
    }


def _compute_metrics(wp_dicts: List[Dict[str, Any]], geom: List[List[float]], avg_speed_kn: float) -> tuple[float, float]:
    if geom and len(geom) >= 2:
        dist = round(polyline_distance_nm(geom), 2)
    elif wp_dicts and len(wp_dicts) >= 2:
        coords = [[float(w["longitude"]), float(w["latitude"])] for w in wp_dicts]
        dist = round(polyline_distance_nm(coords), 2)
    else:
        dist = 0.0
    hours = round(dist / max(0.5, float(avg_speed_kn or 5.5)), 2) if dist > 0 else 0.0
    return dist, hours


def _require_route(db: Session, route_id: UUID, user, *, owner_only: bool = False) -> PlannedRoute:
    route = db.get(PlannedRoute, str(route_id))
    if route is None:
        raise HTTPException(404, "Route not found")
    require_vessel(db, route.vessel_id, user, owner_only=owner_only)
    return route


@router.get("/providers")
async def get_providers(current_user=Depends(get_current_user)):
    return {"providers": await list_routing_providers()}


@router.get("", response_model=List[PlannedRouteResponse])
def list_routes(
    vessel_id: Optional[UUID] = None,
    logbook_id: Optional[UUID] = None,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = select(PlannedRoute)
    if vessel_id is not None:
        require_vessel(db, vessel_id, current_user)
        query = query.where(PlannedRoute.vessel_id == str(vessel_id))
    elif logbook_id is not None:
        lb = require_logbook(db, logbook_id, current_user)
        query = query.where(PlannedRoute.logbook_id == lb.id)
    else:
        vids = accessible_vessel_ids(db, current_user)
        if not vids:
            return []
        query = query.where(PlannedRoute.vessel_id.in_(vids))

    rows = db.execute(query.order_by(PlannedRoute.updated_at.desc())).scalars().all()
    return [_serialize_route(r) for r in rows]


@router.post("", response_model=PlannedRouteResponse, status_code=201)
def create_route(
    data: PlannedRouteCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user)
    if data.logbook_id is not None:
        lb = require_logbook(db, data.logbook_id, current_user)
        if lb.vessel_id != str(data.vessel_id):
            raise HTTPException(400, "Logbook does not belong to the selected vessel")

    wp_dicts = [w.model_dump() for w in data.waypoints]
    geom = data.geometry_coordinates if data.geometry_coordinates is not None else [
        [float(w["longitude"]), float(w["latitude"])] for w in wp_dicts
    ]
    dist, hours = _compute_metrics(wp_dicts, geom, data.avg_speed_kn)

    now = _utcnow()
    route = PlannedRoute(
        vessel_id=str(data.vessel_id),
        logbook_id=str(data.logbook_id) if data.logbook_id else None,
        name=data.name.strip(),
        description=data.description,
        status=data.status or "draft",
        is_public=bool(data.is_public),
        routing_engine=(data.routing_engine or "manual").strip().lower(),
        avg_speed_kn=float(data.avg_speed_kn),
        min_depth_m=data.min_depth_m,
        vessel_polar_id=data.vessel_polar_id,
        planned_departure_at=_to_naive_utc(data.planned_departure_at),
        total_distance_nm=dist,
        estimated_duration_hours=hours,
        geometry_json=json.dumps(geom),
        metadata_json=json.dumps(data.metadata or {}),
        created_at=now,
        updated_at=now,
    )
    db.add(route)
    db.flush()

    for idx, wp in enumerate(wp_dicts):
        db.add(RouteWaypoint(
            route_id=route.id,
            seq_index=idx,
            name=(wp.get("name") or f"WP {idx + 1}")[:120],
            latitude=float(wp["latitude"]),
            longitude=float(wp["longitude"]),
            notes=wp.get("notes"),
        ))
    db.flush()
    db.refresh(route)
    return _serialize_route(route)


@router.post("/autoroute", response_model=AutorouteResponse)
async def compute_autoroute(
    req: AutorouteRequest,
    current_user=Depends(get_current_user),
):
    try:
        provider = get_routing_provider(req.engine)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    wp_dicts = [w.model_dump() for w in req.waypoints]
    opts = dict(req.options or {})
    if req.planned_departure_at is not None and not opts.get("depart_utc"):
        opts["depart_utc"] = _to_naive_utc(req.planned_departure_at).isoformat() + "Z"
    try:
        result = await provider.compute_route(
            wp_dicts,
            shore_buffer_nm=req.shore_buffer_nm,
            canals=req.canals,
            options=opts,
        )
    except RoutingProviderUnavailableError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    legs, total_dist, total_hours = compute_legs(
        wp_dicts,
        req.avg_speed_kn,
        req.planned_departure_at,
        leg_distances_override=result.get("leg_distances_nm"),
    )
    polar_dur = result.get("estimated_duration_hours")
    est_dur = round(float(polar_dur), 2) if polar_dur else round(
        float(result.get("total_distance_nm", total_dist)) / max(0.5, float(req.avg_speed_kn or 5.5)), 2
    )
    return {
        "engine": result["engine"],
        "geometry_coordinates": result["geometry_coordinates"],
        "total_distance_nm": result.get("total_distance_nm", total_dist),
        "estimated_duration_hours": est_dur,
        "legs": legs,
        "land_legs": result.get("land_legs", []),
        "warnings": result.get("warnings", []),
        "metadata": result.get("metadata", {}),
    }


@router.post("/import-gpx")
async def import_gpx(
    file: UploadFile = File(...),
    avg_speed_kn: float = Form(5.5),
    current_user=Depends(get_current_user),
):
    raw = await file.read(5 * 1024 * 1024 + 1)
    fallback_name = (file.filename or "Importovaná trasa").rsplit(".", 1)[0][:160]
    try:
        name, waypoints, downsampled = parse_gpx_bytes(raw, fallback_name=fallback_name)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    legs, total_dist, total_hours = compute_legs(waypoints, avg_speed_kn, None)
    return {
        "name": name,
        "waypoints": waypoints,
        "legs": legs,
        "total_distance_nm": total_dist,
        "estimated_duration_hours": total_hours,
        "downsampled": downsampled,
    }




@router.get("/polars")
async def search_polars(
    q: str = "",
    limit: int = 25,
    current_user=Depends(get_current_user),
):
    provider = get_routing_provider("weather")
    if not isinstance(provider, WeatherRoutingProvider):
        raise HTTPException(503, "Weather router provider not registered")
    try:
        return await provider.search_boats(query=q, limit=limit)
    except RoutingProviderUnavailableError as exc:
        raise HTTPException(503, str(exc))


@router.post("/best-departure")
async def compute_best_departure(
    req: BestDepartureRequest,
    current_user=Depends(get_current_user),
):
    provider = get_routing_provider("weather")
    if not isinstance(provider, WeatherRoutingProvider):
        raise HTTPException(503, "Weather router provider not registered")
    opts = {
        "boat_id": req.boat_id,
        "pace": req.pace,
        "depart_utc": (_to_naive_utc(req.depart_utc).isoformat() + "Z") if req.depart_utc else None,
        "min_depth_m": req.min_depth_m,
        "tack_penalty_sec": req.tack_penalty_sec,
        "motor_speed_kn": req.motor_speed_kn,
        "motor_wind_kn": req.motor_wind_kn,
        "max_wind_kn": req.max_wind_kn,
        "max_waves_m": req.max_waves_m,
        "offsets_hours": req.offsets_hours,
    }
    try:
        return await provider.best_departure([w.model_dump() for w in req.waypoints], options=opts)
    except RoutingProviderUnavailableError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/public/logbook/{logbook_id}", response_model=List[PlannedRouteResponse])
def list_public_routes_for_logbook(
    logbook_id: UUID,
    db: Session = Depends(get_db),
):
    lb = require_logbook(db, logbook_id, public=True)
    rows = db.execute(
        select(PlannedRoute)
        .where(PlannedRoute.logbook_id == lb.id, PlannedRoute.is_public.is_(True))
        .order_by(PlannedRoute.updated_at.desc())
    ).scalars().all()
    return [_serialize_route(r) for r in rows]


@router.get("/{route_id}", response_model=PlannedRouteResponse)
def get_route(
    route_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _serialize_route(_require_route(db, route_id, current_user))


@router.put("/{route_id}", response_model=PlannedRouteResponse)
def update_route(
    route_id: UUID,
    data: PlannedRouteUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    route = _require_route(db, route_id, current_user)
    updates = data.model_dump(exclude_unset=True)

    if "logbook_id" in updates and updates["logbook_id"] is not None:
        lb = require_logbook(db, updates["logbook_id"], current_user)
        if lb.vessel_id != route.vessel_id:
            raise HTTPException(400, "Logbook does not belong to the route's vessel")
        route.logbook_id = lb.id
    elif "logbook_id" in updates:
        route.logbook_id = None

    for field in ("name", "description", "status", "is_public", "routing_engine", "avg_speed_kn", "min_depth_m", "vessel_polar_id"):
        if field in updates and updates[field] is not None:
            setattr(route, field, updates[field])

    if "planned_departure_at" in updates:
        route.planned_departure_at = _to_naive_utc(updates["planned_departure_at"])

    if "metadata" in updates and updates["metadata"] is not None:
        route.metadata_json = json.dumps(updates["metadata"])

    if "waypoints" in updates and updates["waypoints"] is not None:
        route.waypoints.clear()
        db.flush()
        for idx, wp in enumerate(updates["waypoints"]):
            db.add(RouteWaypoint(
                route_id=route.id,
                seq_index=idx,
                name=(wp.get("name") or f"WP {idx + 1}")[:120],
                latitude=float(wp["latitude"]),
                longitude=float(wp["longitude"]),
                notes=wp.get("notes"),
            ))
        db.flush()
        db.refresh(route)

    wp_list = _wp_dicts(route)
    if "geometry_coordinates" in updates and updates["geometry_coordinates"] is not None:
        geom = updates["geometry_coordinates"]
    elif "waypoints" in updates and updates["waypoints"] is not None:
        geom = [[float(w["longitude"]), float(w["latitude"])] for w in wp_list]
    else:
        geom = _parse_json(route.geometry_json, [])

    route.geometry_json = json.dumps(geom)
    dist, hours = _compute_metrics(wp_list, geom, route.avg_speed_kn)
    route.total_distance_nm = dist
    route.estimated_duration_hours = hours
    route.updated_at = _utcnow()
    db.flush()
    db.refresh(route)
    return _serialize_route(route)


@router.delete("/{route_id}")
def delete_route(
    route_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    route = _require_route(db, route_id, current_user, owner_only=True)
    db.delete(route)
    db.flush()
    return {"status": "deleted"}


@router.get("/{route_id}/export.gpx")
def export_route_gpx(
    route_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    route = _require_route(db, route_id, current_user)
    gpx = build_route_gpx(
        route.name,
        _wp_dicts(route),
        _parse_json(route.geometry_json, []),
        description=route.description,
    )
    safe_filename = re.sub(r"[^A-Za-z0-9._-]+", "_", route.name).strip("_") or "route"
    return Response(
        content=gpx,
        media_type="application/gpx+xml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{safe_filename}.gpx"'},
    )


@router.post("/{route_id}/analyze")
async def analyze_route(
    route_id: UUID,
    language: str = "cs",
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    route = _require_route(db, route_id, current_user)
    check_ai_rate_limit(str(current_user.id), bucket="general")

    vessel = db.get(Vessel, route.vessel_id)
    vessel_name = vessel.name if vessel else "Loď"
    analysis = await analyze_route_with_weather_and_ai(
        route_name=route.name,
        vessel_name=vessel_name,
        waypoints=_wp_dicts(route),
        geometry_coords=_parse_json(route.geometry_json, []),
        total_distance_nm=route.total_distance_nm,
        estimated_duration_hours=route.estimated_duration_hours,
        avg_speed_kn=route.avg_speed_kn,
        language=language,
    )

    meta = _parse_json(route.metadata_json, {})
    if not isinstance(meta, dict):
        meta = {}
    meta["last_analysis"] = analysis
    route.metadata_json = json.dumps(meta)
    route.updated_at = _utcnow()
    db.flush()
    return analysis
