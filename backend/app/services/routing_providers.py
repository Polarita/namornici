"""Swappable modular sea routing provider interface & registry.

Engines can be replaced or added cleanly without changing API routes or UI:
- manual: direct great-circle segments between user waypoints (always available)
- asw: self-hosted auto-sea-way (Rust, OSM coastlines + H3) container over HTTP
- weather: reserved slot for Milestone 2 polar/wind/current weather router
"""
from abc import ABC, abstractmethod
import logging
from typing import Any, Dict, List, Optional

import httpx

from app.config import settings
from app.services.route_service import haversine_nm, polyline_distance_nm

logger = logging.getLogger(__name__)


class RoutingProviderUnavailableError(RuntimeError):
    """Raised when a requested routing engine is not configured or unreachable."""


class SeaRoutingProvider(ABC):
    provider_id: str
    label: str
    description: str
    capabilities: Dict[str, bool]

    @abstractmethod
    def is_configured(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    async def health(self) -> Dict[str, Any]:
        raise NotImplementedError

    @abstractmethod
    async def compute_route(
        self,
        waypoints: List[Dict[str, Any]],
        *,
        shore_buffer_nm: float = 0.2,
        canals: bool = True,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        raise NotImplementedError

    def descriptor(self, health_info: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        info = health_info or {}
        return {
            "id": self.provider_id,
            "label": self.label,
            "description": self.description,
            "configured": self.is_configured(),
            "available": bool(info.get("available", self.is_configured())),
            "status": info.get("status", "ready" if self.is_configured() else "not_configured"),
            "capabilities": dict(self.capabilities),
        }


class ManualRoutingProvider(SeaRoutingProvider):
    provider_id = "manual"
    label = "Manuální (přímé úseky)"
    description = "Spojí zadané waypointy přímo po ortodromě bez automatického obplouvání pevniny."
    capabilities = {
        "land_avoidance": False,
        "canals": False,
        "shore_buffer": False,
        "bathymetry_depth": False,
        "weather_polars": False,
    }

    def is_configured(self) -> bool:
        return True

    async def health(self) -> Dict[str, Any]:
        return {"available": True, "status": "ready"}

    async def compute_route(
        self,
        waypoints: List[Dict[str, Any]],
        *,
        shore_buffer_nm: float = 0.2,
        canals: bool = True,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        coords = [[float(wp["longitude"]), float(wp["latitude"])] for wp in waypoints]
        leg_distances = [
            round(
                haversine_nm(
                    float(waypoints[i]["latitude"]),
                    float(waypoints[i]["longitude"]),
                    float(waypoints[i + 1]["latitude"]),
                    float(waypoints[i + 1]["longitude"]),
                ),
                2,
            )
            for i in range(len(waypoints) - 1)
        ]
        return {
            "engine": self.provider_id,
            "geometry_coordinates": coords,
            "total_distance_nm": round(polyline_distance_nm(coords), 2),
            "leg_distances_nm": leg_distances,
            "land_legs": [],
            "warnings": [],
            "metadata": {"mode": "direct"},
        }


class AswRoutingProvider(SeaRoutingProvider):
    provider_id = "asw"
    label = "Auto-sea-way (globální mořský autorouting)"
    description = "Self-hosted Rust router nad OSM pobřežím a H3 hexagony. Obplouvá pevninu a ostrovy po celém světě."
    capabilities = {
        "land_avoidance": True,
        "canals": True,
        "shore_buffer": True,
        "bathymetry_depth": False,
        "weather_polars": False,
    }

    def is_configured(self) -> bool:
        return bool(settings.SEAROUTER_URL and settings.SEAROUTER_URL.strip())

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=(settings.SEAROUTER_URL or "").rstrip("/"), timeout=timeout)

    def _headers(self) -> Dict[str, str]:
        if settings.SEAROUTER_API_KEY:
            return {"X-Api-Key": settings.SEAROUTER_API_KEY}
        return {}

    async def health(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {"available": False, "status": "not_configured"}
        try:
            async with self._client(timeout=5.0) as client:
                res = await client.get("/ready")
            if res.status_code == 200:
                return {"available": True, "status": "ready"}
            return {"available": False, "status": f"http_{res.status_code}"}
        except Exception as exc:
            logger.warning("ASW searouter health check failed: %s", type(exc).__name__)
            return {"available": False, "status": "unreachable"}

    async def compute_route(
        self,
        waypoints: List[Dict[str, Any]],
        *,
        shore_buffer_nm: float = 0.2,
        canals: bool = True,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.is_configured():
            raise RoutingProviderUnavailableError("Mořský autorouter (SEAROUTER_URL) není nakonfigurován.")
        if len(waypoints) < 2:
            raise ValueError("Jsou potřeba alespoň 2 waypointy.")

        merged_coords: List[List[float]] = []
        merged_land_legs: List[int] = []
        leg_distances: List[float] = []
        total_distance = 0.0
        headers = self._headers()
        timeout = max(5.0, min(float(settings.SEAROUTER_TIMEOUT_SECONDS), 120.0))

        try:
            async with self._client(timeout=timeout) as client:
                for idx in range(len(waypoints) - 1):
                    a = waypoints[idx]
                    b = waypoints[idx + 1]
                    params = {
                        "from": f"{float(a['latitude'])},{float(a['longitude'])}",
                        "to": f"{float(b['latitude'])},{float(b['longitude'])}",
                        "shore_buffer": f"{max(0.0, min(float(shore_buffer_nm), 5.0)):.2f}",
                        "canals": "true" if canals else "false",
                    }
                    res = await client.get("/route", params=params, headers=headers)
                    if res.status_code == 401:
                        raise RoutingProviderUnavailableError("Neplatný API klíč pro mořský autorouter.")
                    if res.status_code == 400:
                        detail = "Neplatné souřadnice trasy"
                        try:
                            err_body = res.json()
                            detail = err_body.get("error") or err_body.get("message") or detail
                        except Exception:
                            pass
                        raise ValueError(f"Úsek {idx + 1}: {detail}")
                    if res.status_code != 200:
                        raise RoutingProviderUnavailableError(f"Mořský autorouter vrátil HTTP {res.status_code}.")

                    data = res.json() or {}
                    geom = data.get("geometry") or {}
                    coords = geom.get("coordinates") or []
                    if not isinstance(coords, list) or len(coords) < 2:
                        raise RoutingProviderUnavailableError(f"Úsek {idx + 1}: prázdná geometrie z routeru.")

                    clean_coords = [[float(c[0]), float(c[1])] for c in coords]
                    if idx == 0:
                        offset = 0
                        merged_coords.extend(clean_coords)
                    else:
                        # Avoid duplicating junction point when consecutive segments meet
                        offset = len(merged_coords) - 1
                        if merged_coords and merged_coords[-1] == clean_coords[0]:
                            merged_coords.extend(clean_coords[1:])
                        else:
                            offset = len(merged_coords)
                            merged_coords.extend(clean_coords)

                    for ll in data.get("land_legs") or []:
                        try:
                            merged_land_legs.append(offset + int(ll))
                        except (TypeError, ValueError):
                            continue

                    leg_dist = float(data.get("distance_nm") or polyline_distance_nm(clean_coords))
                    leg_distances.append(round(leg_dist, 2))
                    total_distance += leg_dist
        except httpx.HTTPError as exc:
            logger.warning("ASW searouter request error: %s", type(exc).__name__)
            raise RoutingProviderUnavailableError("Mořský autorouter je dočasně nedostupný.")

        warnings: List[str] = []
        if merged_land_legs:
            warnings.append(
                f"{len(merged_land_legs)} spojovacích segmentů vede přes pobřeží/pevninu (pin blízko břehu nebo mola) — zkontrolujte v mapě."
            )
        warnings.append(
            "Autorouting pracuje nad OSM pobřežím bez hloubek (batymetrie) — vždy ověřte proti oficiálním námořním mapám."
        )

        return {
            "engine": self.provider_id,
            "geometry_coordinates": merged_coords,
            "total_distance_nm": round(total_distance, 2),
            "leg_distances_nm": leg_distances,
            "land_legs": merged_land_legs,
            "warnings": warnings,
            "metadata": {
                "shore_buffer_nm": round(float(shore_buffer_nm), 2),
                "canals": bool(canals),
                "land_legs": merged_land_legs,
                "points_count": len(merged_coords),
            },
        }


class WeatherRoutingProvider(SeaRoutingProvider):
    """Self-hosted sailing weather router (Tacktician MIT + 7,381 ORC polars + EMODnet/OSM depth mesh)."""
    provider_id = "weather"
    label = "Plachetnicový Weather Router (ORC poláry + vítr + hloubky)"
    description = (
        "Samostatný MIT router nad 7 381 ORC polárami, EMODnet/OSM hloubkovým meshem "
        "a živým Open-Meteo větrem/vlnami/proudy (Evropa a Středomoří)."
    )
    capabilities = {
        "land_avoidance": True,
        "canals": False,
        "shore_buffer": False,
        "bathymetry_depth": True,
        "weather_polars": True,
    }

    def is_configured(self) -> bool:
        return bool(settings.WEATHER_ROUTER_URL and settings.WEATHER_ROUTER_URL.strip())

    def _client(self, timeout: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=(settings.WEATHER_ROUTER_URL or "").rstrip("/"), timeout=timeout)

    def _headers(self) -> Dict[str, str]:
        if settings.WEATHER_ROUTER_API_KEY:
            return {"X-Api-Key": settings.WEATHER_ROUTER_API_KEY}
        return {}

    async def health(self) -> Dict[str, Any]:
        if not self.is_configured():
            return {"available": False, "status": "not_configured"}
        try:
            async with self._client(timeout=5.0) as client:
                res = await client.get("/health")
            if res.status_code == 200:
                data = res.json() if res.headers.get("content-type", "").startswith("application/json") else {}
                return {
                    "available": bool(data.get("ok")),
                    "status": "ready" if data.get("ok") else "degraded",
                    "boats_count": data.get("boats_count"),
                }
            return {"available": False, "status": f"http_{res.status_code}"}
        except Exception as exc:
            logger.warning("Weather router health check failed: %s", type(exc).__name__)
            return {"available": False, "status": "unreachable"}

    async def search_boats(self, query: str = "", limit: int = 25) -> Dict[str, Any]:
        if not self.is_configured():
            raise RoutingProviderUnavailableError("Weather router (WEATHER_ROUTER_URL) není nakonfigurován.")
        try:
            async with self._client(timeout=10.0) as client:
                res = await client.get(
                    "/boats",
                    params={"q": query, "limit": max(1, min(int(limit), 50))},
                    headers=self._headers(),
                )
            if res.status_code == 401:
                raise RoutingProviderUnavailableError("Neplatný API klíč pro weather router.")
            if res.status_code != 200:
                raise RoutingProviderUnavailableError(f"Weather router vrátil HTTP {res.status_code}.")
            return res.json()
        except httpx.HTTPError as exc:
            logger.warning("Weather router /boats failed: %s", type(exc).__name__)
            raise RoutingProviderUnavailableError("Weather router je dočasně nedostupný.")

    async def compute_route(
        self,
        waypoints: List[Dict[str, Any]],
        *,
        shore_buffer_nm: float = 0.2,
        canals: bool = True,
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.is_configured():
            raise RoutingProviderUnavailableError("Weather router (WEATHER_ROUTER_URL) není nakonfigurován.")
        opts = dict(options or {})
        payload = {
            "waypoints": [
                {"name": w.get("name"), "latitude": float(w["latitude"]), "longitude": float(w["longitude"])}
                for w in waypoints
            ],
            "boat_id": opts.get("boat_id"),
            "pace": opts.get("pace", 1.0),
            "depart_utc": opts.get("depart_utc"),
            "min_depth_m": opts.get("min_depth_m"),
            "tack_penalty_sec": opts.get("tack_penalty_sec", 60),
            "motor_speed_kn": opts.get("motor_speed_kn", 5.5),
            "motor_wind_kn": opts.get("motor_wind_kn", 4.0),
            "max_wind_kn": opts.get("max_wind_kn", 35),
            "max_waves_m": opts.get("max_waves_m", 3.5),
            "avoid": opts.get("avoid") or [],
        }
        try:
            async with self._client(timeout=60.0) as client:
                res = await client.post("/route", json=payload, headers=self._headers())
            if res.status_code == 401:
                raise RoutingProviderUnavailableError("Neplatný API klíč pro weather router.")
            if res.status_code in (400, 422):
                err = "Nelze naplánovat trasu přes weather router."
                try:
                    err = (res.json() or {}).get("error") or err
                except Exception:
                    pass
                raise ValueError(err)
            if res.status_code != 200:
                raise RoutingProviderUnavailableError(f"Weather router vrátil HTTP {res.status_code}.")
            data = res.json() or {}
        except httpx.HTTPError as exc:
            logger.warning("Weather router /route failed: %s", type(exc).__name__)
            raise RoutingProviderUnavailableError("Weather router je dočasně nedostupný.")

        return {
            "engine": self.provider_id,
            "geometry_coordinates": data.get("geometry_coordinates") or [],
            "total_distance_nm": float(data.get("total_distance_nm") or 0.0),
            "estimated_duration_hours": float(data.get("estimated_duration_hours") or 0.0),
            "leg_distances_nm": data.get("leg_distances_nm") or [],
            "land_legs": [],
            "warnings": data.get("warnings") or [],
            "metadata": {
                "depart_utc": data.get("depart_utc"),
                "arrival_utc": data.get("arrival_utc"),
                "tacks": data.get("tacks", 0),
                "gybes": data.get("gybes", 0),
                "motor_hours": data.get("motor_hours", 0.0),
                "wind_min_kn": data.get("wind_min_kn"),
                "wind_max_kn": data.get("wind_max_kn"),
                "comfort_min": data.get("comfort_min"),
                "comfort_avg": data.get("comfort_avg"),
                "comfort_max": data.get("comfort_max"),
                "boat": data.get("boat"),
                "min_depth_m": data.get("min_depth_m"),
                "pace": data.get("pace"),
            },
        }

    async def best_departure(
        self,
        waypoints: List[Dict[str, Any]],
        options: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not self.is_configured():
            raise RoutingProviderUnavailableError("Weather router (WEATHER_ROUTER_URL) není nakonfigurován.")
        opts = dict(options or {})
        payload = {
            "waypoints": [
                {"name": w.get("name"), "latitude": float(w["latitude"]), "longitude": float(w["longitude"])}
                for w in waypoints
            ],
            "boat_id": opts.get("boat_id"),
            "pace": opts.get("pace", 1.0),
            "depart_utc": opts.get("depart_utc"),
            "min_depth_m": opts.get("min_depth_m"),
            "tack_penalty_sec": opts.get("tack_penalty_sec", 60),
            "motor_speed_kn": opts.get("motor_speed_kn", 5.5),
            "motor_wind_kn": opts.get("motor_wind_kn", 4.0),
            "max_wind_kn": opts.get("max_wind_kn", 35),
            "max_waves_m": opts.get("max_waves_m", 3.5),
            "offsets_hours": opts.get("offsets_hours") or [0, 3, 6, 12, 24],
        }
        try:
            async with self._client(timeout=90.0) as client:
                res = await client.post("/best-departure", json=payload, headers=self._headers())
            if res.status_code == 401:
                raise RoutingProviderUnavailableError("Neplatný API klíč pro weather router.")
            if res.status_code in (400, 422):
                err = "Nelze spočítat okna vyplutí."
                try:
                    err = (res.json() or {}).get("error") or err
                except Exception:
                    pass
                raise ValueError(err)
            if res.status_code != 200:
                raise RoutingProviderUnavailableError(f"Weather router vrátil HTTP {res.status_code}.")
            return res.json()
        except httpx.HTTPError as exc:
            logger.warning("Weather router /best-departure failed: %s", type(exc).__name__)
            raise RoutingProviderUnavailableError("Weather router je dočasně nedostupný.")


_PROVIDERS: Dict[str, SeaRoutingProvider] = {
    "manual": ManualRoutingProvider(),
    "asw": AswRoutingProvider(),
    "weather": WeatherRoutingProvider(),
}


def get_routing_provider(provider_id: str) -> SeaRoutingProvider:
    pid = (provider_id or "manual").strip().lower()
    provider = _PROVIDERS.get(pid)
    if provider is None:
        raise ValueError(f"Neznámý routing motor: {pid}")
    return provider


async def list_routing_providers() -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for provider in _PROVIDERS.values():
        h = await provider.health()
        items.append(provider.descriptor(h))
    return items
