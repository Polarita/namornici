"""Water vs. land terrain classification backed by the 40m weather-router depth mesh."""
from collections import OrderedDict
import logging
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

MARINA_PLACE_TYPES = frozenset({"marina", "harbour", "port"})
WATER_PLACE_TYPES = frozenset({"open_sea", "sea", "bay", "marina", "harbour", "port"})
_MAX_CACHE_SIZE = 2048
_TERRAIN_CACHE: "OrderedDict[Tuple[float, float], Dict[str, Any]]" = OrderedDict()


def clear_terrain_cache() -> None:
    _TERRAIN_CACHE.clear()


def _cache_get(lat: float, lon: float) -> Optional[Dict[str, Any]]:
    key = (round(float(lat), 4), round(float(lon), 4))
    val = _TERRAIN_CACHE.get(key)
    if val is not None:
        _TERRAIN_CACHE.move_to_end(key)
        return dict(val)
    return None


def _cache_set(lat: float, lon: float, val: Dict[str, Any]) -> None:
    key = (round(float(lat), 4), round(float(lon), 4))
    _TERRAIN_CACHE[key] = dict(val)
    _TERRAIN_CACHE.move_to_end(key)
    while len(_TERRAIN_CACHE) > _MAX_CACHE_SIZE:
        _TERRAIN_CACHE.popitem(last=False)


async def query_weather_router_depth(points: List[Tuple[float, float]]) -> Optional[List[Dict[str, Any]]]:
    """Batch-classify coordinates via logbook-weather-router POST /classify-points."""
    base_url = (settings.WEATHER_ROUTER_URL or "").strip().rstrip("/")
    if not base_url or not points:
        return None
    headers: Dict[str, str] = {}
    if settings.WEATHER_ROUTER_API_KEY:
        headers["X-Api-Key"] = settings.WEATHER_ROUTER_API_KEY
    payload = {
        "points": [{"latitude": float(lat), "longitude": float(lon)} for lat, lon in points[:200]]
    }
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=2.5) as client:
            res = await client.post("/classify-points", json=payload, headers=headers)
        if res.status_code != 200:
            logger.debug("weather-router /classify-points returned HTTP %s", res.status_code)
            return None
        data = res.json() or {}
        pts = data.get("points")
        if isinstance(pts, list) and len(pts) == len(payload["points"]):
            return pts
    except Exception as exc:
        logger.debug("weather-router /classify-points failed: %s", type(exc).__name__)
    return None


async def classify_point_terrain(
    lat: float,
    lon: float,
    *,
    altitude_m: Optional[float] = None,
    place_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Classify a single point as water/land/unknown using altitude, 40m mesh, and Nominatim fallback."""
    if altitude_m is not None and float(altitude_m) > 15.0:
        return {"terrain": "land", "water_depth_m": 0.0, "in_mesh": False, "source": "altitude"}

    cached = _cache_get(lat, lon)
    if cached is not None:
        return cached

    mesh_res = await query_weather_router_depth([(lat, lon)])
    if mesh_res and mesh_res[0].get("in_mesh"):
        item = mesh_res[0]
        if item.get("is_water") is True:
            out = {
                "terrain": "water",
                "water_depth_m": item.get("depth_m"),
                "in_mesh": True,
                "source": "mesh",
            }
            _cache_set(lat, lon, out)
            return out
        if item.get("is_water") is False:
            out = {
                "terrain": "land",
                "water_depth_m": 0.0,
                "in_mesh": True,
                "source": "mesh",
            }
            _cache_set(lat, lon, out)
            return out

    # Fallback outside mesh coverage or when router is unreachable
    if place_info:
        if place_info.get("is_inland_place"):
            return {"terrain": "land", "water_depth_m": None, "in_mesh": False, "source": "nominatim"}
        if altitude_m is not None and float(altitude_m) > 12.0:
            return {"terrain": "land", "water_depth_m": None, "in_mesh": False, "source": "altitude"}
        if str(place_info.get("place_type") or "").lower() in WATER_PLACE_TYPES:
            return {"terrain": "water", "water_depth_m": None, "in_mesh": False, "source": "nominatim"}
    elif altitude_m is not None and float(altitude_m) > 12.0:
        return {"terrain": "land", "water_depth_m": None, "in_mesh": False, "source": "altitude"}

    return {"terrain": "unknown", "water_depth_m": None, "in_mesh": False, "source": "none"}


async def classify_point_terrain_fast(
    lat: float,
    lon: float,
    *,
    altitude_m: Optional[float] = None,
) -> Dict[str, Any]:
    """Low-latency terrain lookup for GPS ingest endpoints (no external Nominatim call)."""
    return await classify_point_terrain(lat, lon, altitude_m=altitude_m, place_info=None)
