"""Read-only Model Context Protocol (MCP) JSON-RPC 2.0 endpoint."""
import json
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, status
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.access import accessible_vessel_ids
from app.config import settings
from app.database import get_db
from app.models import (
    GpsPoint,
    LogEntry,
    Logbook,
    User,
    Vessel,
    VesselAutomationState,
    VesselTelemetrySnapshot,
)
from app.services.marine_weather_service import fetch_marine_and_weather
from app.services.tracking_service import authenticate_tracker

router = APIRouter()

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "namornici-logbook-mcp", "version": settings.APP_VERSION}

MCP_TOOLS: List[Dict[str, Any]] = [
    {
        "name": "list_vessels",
        "description": "Vrátí seznam přístupných plavidel v rozsahu aktuálního oprávnění.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "get_vessel_status",
        "description": "Vrátí poslední polohu, stav automatizace a telemetrii (Signal K) pro zadanou loď.",
        "inputSchema": {
            "type": "object",
            "properties": {"vessel_id": {"type": "string", "description": "UUID plavidla"}},
            "required": ["vessel_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "get_recent_track",
        "description": "Vrátí poslední GPS body trasy zadaného plavidla (nejnovější napřed).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "vessel_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
            },
            "required": ["vessel_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "get_logbook_entries",
        "description": "Vrátí poslední zápisy lodního deníku (podle logbook_id nebo vessel_id).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "logbook_id": {"type": "string"},
                "vessel_id": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
    {
        "name": "get_marine_weather",
        "description": "Načte aktuální námořní počasí (Open-Meteo Forecast + Marine), Comfort Index a 3h tendenci tlaku.",
        "inputSchema": {
            "type": "object",
            "properties": {"vessel_id": {"type": "string"}},
            "required": ["vessel_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False},
    },
]


def _resolve_mcp_scope(request: Request, db: Session) -> Tuple[Set[str], Optional[User]]:
    """Authenticate via Tracking Token (1 vessel) or JWT access token (user's accessible vessels)."""
    x_tok = request.headers.get("x-tracking-token")
    auth_hdr = request.headers.get("authorization") or ""
    bearer_tok = None
    if auth_hdr.lower().startswith("bearer "):
        bearer_tok = auth_hdr[7:].strip()

    # 1. Try tracking token first
    for cand in (x_tok, bearer_tok):
        if cand and cand.strip().startswith("lbk_"):
            tracker = authenticate_tracker(db, cand.strip())
            if tracker is not None:
                return {str(tracker.vessel_id)}, None
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or disabled tracking token")

    # 2. Try JWT access token
    if bearer_tok:
        try:
            payload = jwt.decode(bearer_tok, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
            user_id = payload.get("sub")
            if user_id and payload.get("type") == "access":
                user = db.query(User).filter(User.id == str(user_id)).first()
                if user is not None and user.is_active:
                    return accessible_vessel_ids(db, user), user
        except JWTError:
            pass

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required (Bearer JWT or tracking token)",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _rpc_error(req_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _rpc_result(req_id: Any, result: Any) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


@router.get("")
def mcp_discovery():
    return {
        "name": SERVER_INFO["name"],
        "version": SERVER_INFO["version"],
        "protocolVersion": PROTOCOL_VERSION,
        "readOnly": True,
        "auth": "Authorization: Bearer <JWT|tracking-token> or X-Tracking-Token",
        "tools": [t["name"] for t in MCP_TOOLS],
    }


@router.post("")
async def mcp_endpoint(request: Request, db: Session = Depends(get_db)):
    allowed_vessels, _user = _resolve_mcp_scope(request, db)

    try:
        body = await request.json()
    except Exception:
        return _rpc_error(None, -32700, "Parse error")

    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or "method" not in body:
        return _rpc_error(body.get("id") if isinstance(body, dict) else None, -32600, "Invalid Request")

    req_id = body.get("id")
    method = str(body.get("method"))
    params = body.get("params") or {}
    if not isinstance(params, dict):
        return _rpc_error(req_id, -32602, "Invalid params")

    if method == "initialize":
        return _rpc_result(req_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": SERVER_INFO,
        })

    if method in ("ping", "notifications/initialized"):
        return _rpc_result(req_id, {})

    if method == "tools/list":
        return _rpc_result(req_id, {"tools": MCP_TOOLS})

    if method != "tools/call":
        return _rpc_error(req_id, -32601, f"Method not found: {method}")

    tool_name = params.get("name")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        return _rpc_error(req_id, -32602, "Tool arguments must be an object")

    def _require_allowed_vessel(vid: Any) -> str:
        vid_str = str(vid or "").strip()
        if not vid_str:
            raise ValueError("Missing vessel_id")
        if vid_str not in allowed_vessels:
            raise PermissionError("Forbidden: vessel outside authorized scope")
        return vid_str

    try:
        if tool_name == "list_vessels":
            if not allowed_vessels:
                data: Any = {"vessels": []}
            else:
                vessels = db.execute(select(Vessel).where(Vessel.id.in_(allowed_vessels))).scalars().all()
                data = {
                    "vessels": [
                        {
                            "id": v.id,
                            "name": v.name,
                            "vessel_type": v.vessel_type,
                            "port": v.port,
                            "mmsi": v.mmsi,
                        }
                        for v in vessels
                    ]
                }

        elif tool_name == "get_vessel_status":
            vid = _require_allowed_vessel(args.get("vessel_id"))
            vessel = db.get(Vessel, vid)
            if vessel is None:
                return _rpc_error(req_id, -32004, "Vessel not found")
            pt = db.execute(
                select(GpsPoint).where(GpsPoint.vessel_id == vid).order_by(GpsPoint.timestamp.desc()).limit(1)
            ).scalar_one_or_none()
            auto_row = db.execute(
                select(VesselAutomationState).where(VesselAutomationState.vessel_id == vid)
            ).scalar_one_or_none()
            snap = db.execute(
                select(VesselTelemetrySnapshot).where(VesselTelemetrySnapshot.vessel_id == vid)
            ).scalar_one_or_none()
            data = {
                "vessel_id": vessel.id,
                "vessel_name": vessel.name,
                "state": auto_row.state if auto_row else "UNKNOWN",
                "last_briefing_text": auto_row.last_briefing_text if auto_row else None,
                "latest_gps": {
                    "latitude": pt.latitude,
                    "longitude": pt.longitude,
                    "speed": pt.speed,
                    "course": pt.course,
                    "timestamp": pt.timestamp.isoformat() if pt.timestamp else None,
                    "source": pt.source,
                } if pt else None,
                "telemetry": {
                    "wind_speed_kn": snap.wind_speed_kn,
                    "wind_dir_deg": snap.wind_dir_deg,
                    "depth_m": snap.depth_m,
                    "pressure_hpa": snap.pressure_hpa,
                    "temperature_c": snap.temperature_c,
                    "engine_hours": snap.engine_hours,
                    "fuel_pct": snap.fuel_pct,
                    "battery_v": snap.battery_v,
                    "timestamp": snap.timestamp.isoformat() if snap.timestamp else None,
                } if snap else None,
            }

        elif tool_name == "get_recent_track":
            vid = _require_allowed_vessel(args.get("vessel_id"))
            limit = max(1, min(200, int(args.get("limit", 50))))
            pts = db.execute(
                select(GpsPoint).where(GpsPoint.vessel_id == vid).order_by(GpsPoint.timestamp.desc()).limit(limit)
            ).scalars().all()
            data = {
                "vessel_id": vid,
                "points": [
                    {
                        "id": p.id,
                        "timestamp": p.timestamp.isoformat() if p.timestamp else None,
                        "latitude": p.latitude,
                        "longitude": p.longitude,
                        "speed": p.speed,
                        "course": p.course,
                        "source": p.source,
                    }
                    for p in pts
                ],
            }

        elif tool_name == "get_logbook_entries":
            limit = max(1, min(50, int(args.get("limit", 20))))
            lb_id = args.get("logbook_id")
            if lb_id:
                lb = db.get(Logbook, str(lb_id))
                if lb is None:
                    return _rpc_error(req_id, -32004, "Logbook not found")
                if not lb.vessel_id or str(lb.vessel_id) not in allowed_vessels:
                    return _rpc_error(req_id, -32003, "Forbidden: logbook outside authorized scope")
                target_lb_ids = [lb.id]
            else:
                vid = _require_allowed_vessel(args.get("vessel_id"))
                lbs = db.execute(
                    select(Logbook.id).where(Logbook.vessel_id == vid).order_by(Logbook.created_at.desc())
                ).scalars().all()
                target_lb_ids = list(lbs)

            if not target_lb_ids:
                data = {"entries": []}
            else:
                entries = db.execute(
                    select(LogEntry)
                    .where(LogEntry.logbook_id.in_(target_lb_ids))
                    .order_by(LogEntry.timestamp.desc())
                    .limit(limit)
                ).scalars().all()
                data = {
                    "entries": [
                        {
                            "id": e.id,
                            "logbook_id": e.logbook_id,
                            "timestamp": e.timestamp.isoformat() if e.timestamp else None,
                            "category": e.category,
                            "latitude": e.latitude,
                            "longitude": e.longitude,
                            "speed": e.speed,
                            "course": e.course,
                            "wind_speed": e.wind_speed,
                            "pressure": e.pressure,
                            "notes": e.notes,
                        }
                        for e in entries
                    ]
                }

        elif tool_name == "get_marine_weather":
            vid = _require_allowed_vessel(args.get("vessel_id"))
            pt = db.execute(
                select(GpsPoint).where(GpsPoint.vessel_id == vid).order_by(GpsPoint.timestamp.desc()).limit(1)
            ).scalar_one_or_none()
            lat = float(pt.latitude) if pt else 38.8300
            lng = float(pt.longitude) if pt else 20.7150
            weather = await fetch_marine_and_weather(lat, lng)
            data = {"vessel_id": vid, "location": {"lat": lat, "lng": lng}, "weather": weather}

        else:
            return _rpc_error(req_id, -32601, f"Unknown tool: {tool_name}")

    except PermissionError as exc:
        return _rpc_error(req_id, -32003, str(exc))
    except ValueError as exc:
        return _rpc_error(req_id, -32602, str(exc))

    return _rpc_result(req_id, {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
        "structuredContent": data,
        "isError": False,
    })
