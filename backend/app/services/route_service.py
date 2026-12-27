"""Maritime route geodesy, GPX 1.1 import/export, and Open-Meteo/AI route analysis."""
from datetime import datetime, timedelta, timezone
import logging
import math
from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import escape as xml_escape

from defusedxml import ElementTree as DefusedET

from app.services.ai_service import call_llm, is_ai_configured
from app.services.marine_weather_service import fetch_marine_and_weather

logger = logging.getLogger(__name__)

EARTH_RADIUS_NM = 3440.065
MAX_GPX_BYTES = 5 * 1024 * 1024
MAX_IMPORTED_WAYPOINTS = 50


def haversine_nm(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dl / 2.0) ** 2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_NM * c


def initial_bearing_deg(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    x = math.sin(dl) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - math.sin(phi1) * math.cos(phi2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360.0) % 360.0


def polyline_distance_nm(coords: List[List[float]]) -> float:
    """Sum great-circle length of GeoJSON [lon, lat] coordinates in nautical miles."""
    total = 0.0
    for i in range(len(coords) - 1):
        lon1, lat1 = coords[i][0], coords[i][1]
        lon2, lat2 = coords[i + 1][0], coords[i + 1][1]
        total += haversine_nm(lat1, lon1, lat2, lon2)
    return total


def _to_naive_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def compute_legs(
    waypoints: List[Dict[str, Any]],
    avg_speed_kn: float,
    planned_departure_at: Optional[datetime] = None,
    leg_distances_override: Optional[List[float]] = None,
) -> Tuple[List[Dict[str, Any]], float, float]:
    speed = max(0.5, float(avg_speed_kn or 5.5))
    cursor_dt = _to_naive_utc(planned_departure_at)
    legs: List[Dict[str, Any]] = []
    total_dist = 0.0
    total_hours = 0.0

    for i in range(len(waypoints) - 1):
        a = waypoints[i]
        b = waypoints[i + 1]
        lat1, lon1 = float(a["latitude"]), float(a["longitude"])
        lat2, lon2 = float(b["latitude"]), float(b["longitude"])
        if leg_distances_override and i < len(leg_distances_override):
            dist = float(leg_distances_override[i])
        else:
            dist = haversine_nm(lat1, lon1, lat2, lon2)
        bearing = initial_bearing_deg(lat1, lon1, lat2, lon2)
        dur_h = dist / speed
        total_dist += dist
        total_hours += dur_h

        eta_str = None
        if cursor_dt is not None:
            cursor_dt = cursor_dt + timedelta(hours=dur_h)
            eta_str = cursor_dt.isoformat() + "Z"

        legs.append({
            "from_index": i,
            "to_index": i + 1,
            "from_name": a.get("name") or f"WP {i + 1}",
            "to_name": b.get("name") or f"WP {i + 2}",
            "distance_nm": round(dist, 2),
            "bearing_deg": round(bearing, 1),
            "duration_hours": round(dur_h, 2),
            "eta_utc": eta_str,
        })

    return legs, round(total_dist, 2), round(total_hours, 2)


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[1] if "}" in tag else tag


def _child_text(el: Any, local_name: str) -> Optional[str]:
    for child in list(el):
        if _strip_ns(child.tag) == local_name and child.text:
            val = child.text.strip()
            if val:
                return val
    return None


def _extract_point(el: Any, default_name: str) -> Dict[str, Any]:
    try:
        lat = float(el.attrib["lat"])
        lon = float(el.attrib["lon"])
    except (KeyError, ValueError) as exc:
        raise ValueError("GPX bod nemá platné atributy lat/lon.") from exc
    if not (math.isfinite(lat) and math.isfinite(lon) and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
        raise ValueError("GPX souřadnice jsou mimo platný rozsah.")
    return {
        "name": (_child_text(el, "name") or default_name)[:120],
        "latitude": round(lat, 6),
        "longitude": round(lon, 6),
        "notes": _child_text(el, "desc") or _child_text(el, "cmt"),
    }


def _downsample(points: List[Dict[str, Any]], max_points: int = MAX_IMPORTED_WAYPOINTS) -> List[Dict[str, Any]]:
    if len(points) <= max_points:
        return points
    out = [points[0]]
    step = (len(points) - 1) / float(max_points - 1)
    for i in range(1, max_points - 1):
        out.append(points[int(round(i * step))])
    out.append(points[-1])
    return out


def parse_gpx_bytes(data: bytes, fallback_name: str = "Importovaná trasa") -> Tuple[str, List[Dict[str, Any]], bool]:
    """Parse GPX 1.1 safely via defusedxml. Prefers <rte>/<rtept>, falls back to <trk> then <wpt>."""
    if not data:
        raise ValueError("GPX soubor je prázdný.")
    if len(data) > MAX_GPX_BYTES:
        raise ValueError("GPX soubor překračuje limit 5 MB.")

    try:
        root = DefusedET.fromstring(data)
    except Exception as exc:
        raise ValueError("Neplatný nebo nebezpečný GPX XML soubor.") from exc

    if _strip_ns(root.tag).lower() != "gpx":
        raise ValueError("Soubor není platný GPX dokument (chybí kořenový element <gpx>).")

    route_name = fallback_name
    points: List[Dict[str, Any]] = []
    was_downsampled = False

    # 1. Prefer explicit route (<rte>/<rtept>)
    rte_el = next((el for el in root.iter() if _strip_ns(el.tag) == "rte"), None)
    if rte_el is not None:
        route_name = _child_text(rte_el, "name") or fallback_name
        raw_pts = [el for el in rte_el if _strip_ns(el.tag) == "rtept"]
        points = [_extract_point(el, f"WP {i + 1}") for i, el in enumerate(raw_pts)]

    # 2. Fallback to track (<trk>/<trkseg>/<trkpt>)
    if not points:
        trk_el = next((el for el in root.iter() if _strip_ns(el.tag) == "trk"), None)
        if trk_el is not None:
            route_name = _child_text(trk_el, "name") or fallback_name
            raw_pts = [el for el in trk_el.iter() if _strip_ns(el.tag) == "trkpt"]
            points = [_extract_point(el, f"TRK {i + 1}") for i, el in enumerate(raw_pts)]

    # 3. Fallback to standalone waypoints (<wpt>)
    if not points:
        raw_pts = [el for el in root if _strip_ns(el.tag) == "wpt"]
        points = [_extract_point(el, f"WPT {i + 1}") for i, el in enumerate(raw_pts)]

    if len(points) < 2:
        raise ValueError("GPX soubor musí obsahovat alespoň 2 body (<rtept>, <trkpt> nebo <wpt>).")

    if len(points) > MAX_IMPORTED_WAYPOINTS:
        points = _downsample(points, MAX_IMPORTED_WAYPOINTS)
        was_downsampled = True

    return route_name[:160], points, was_downsampled


def build_route_gpx(
    route_name: str,
    waypoints: List[Dict[str, Any]],
    geometry_coords: List[List[float]],
    description: Optional[str] = None,
) -> str:
    """Export route as standard GPX 1.1 containing <rte> for plotters and <trk> for detailed geometry."""
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    safe_name = xml_escape(route_name or "Logbook Route")
    safe_desc = xml_escape(description) if description else ""

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="denik.namornici.online" xmlns="http://www.topografix.com/GPX/1/1">',
        "  <metadata>",
        f"    <name>{safe_name}</name>",
    ]
    if safe_desc:
        lines.append(f"    <desc>{safe_desc}</desc>")
    lines.extend([
        f"    <time>{now_iso}</time>",
        "  </metadata>",
        "  <rte>",
        f"    <name>{safe_name}</name>",
    ])
    for i, wp in enumerate(waypoints):
        lat = float(wp["latitude"])
        lon = float(wp["longitude"])
        nm = xml_escape(wp.get("name") or f"WP {i + 1}")
        lines.append(f'    <rtept lat="{lat:.6f}" lon="{lon:.6f}">')
        lines.append(f"      <name>{nm}</name>")
        if wp.get("notes"):
            lines.append(f"      <desc>{xml_escape(str(wp['notes']))}</desc>")
        lines.append("    </rtept>")
    lines.append("  </rte>")

    if geometry_coords and len(geometry_coords) >= 2:
        lines.extend([
            "  <trk>",
            f"    <name>{safe_name} (mořská linie)</name>",
            "    <trkseg>",
        ])
        for pt in geometry_coords:
            lon, lat = float(pt[0]), float(pt[1])
            lines.append(f'      <trkpt lat="{lat:.6f}" lon="{lon:.6f}" />')
        lines.extend(["    </trkseg>", "  </trk>"])

    lines.append("</gpx>")
    return "\n".join(lines) + "\n"


def _wind_angle_label(course_deg: float, wind_from_deg: Optional[float]) -> Tuple[Optional[float], str]:
    if wind_from_deg is None:
        return None, "neznámý kurz k větru"
    diff = abs((wind_from_deg - course_deg + 180.0) % 360.0 - 180.0)
    if diff < 45.0:
        return round(diff, 0), "stoupačka / ostrý kurz (no-go zóna)"
    if diff < 75.0:
        return round(diff, 0), "ostré na vítr"
    if diff < 115.0:
        return round(diff, 0), "boční vítr"
    if diff < 150.0:
        return round(diff, 0), "zadobok"
    return round(diff, 0), "zadák"


def _sample_checkpoints(
    waypoints: List[Dict[str, Any]],
    geometry_coords: List[List[float]],
    max_samples: int = 5,
) -> List[Dict[str, Any]]:
    if geometry_coords and len(geometry_coords) >= 2:
        n = len(geometry_coords)
        if n <= max_samples:
            idxs = list(range(n))
        else:
            idxs = [int(round(i * (n - 1) / float(max_samples - 1))) for i in range(max_samples)]
        out = []
        for k, idx in enumerate(idxs):
            lon, lat = float(geometry_coords[idx][0]), float(geometry_coords[idx][1])
            nxt = geometry_coords[min(n - 1, idx + 1)]
            prv = geometry_coords[max(0, idx - 1)]
            if idx < n - 1:
                brg = initial_bearing_deg(lat, lon, float(nxt[1]), float(nxt[0]))
            else:
                brg = initial_bearing_deg(float(prv[1]), float(prv[0]), lat, lon)
            out.append({"label": f"Bod {k + 1}", "latitude": lat, "longitude": lon, "bearing_deg": round(brg, 1)})
        return out

    pts = waypoints if len(waypoints) <= max_samples else [
        waypoints[int(round(i * (len(waypoints) - 1) / float(max_samples - 1)))] for i in range(max_samples)
    ]
    out = []
    for k, wp in enumerate(pts):
        lat, lon = float(wp["latitude"]), float(wp["longitude"])
        if k < len(pts) - 1:
            brg = initial_bearing_deg(lat, lon, float(pts[k + 1]["latitude"]), float(pts[k + 1]["longitude"]))
        else:
            prv = pts[max(0, k - 1)]
            brg = initial_bearing_deg(float(prv["latitude"]), float(prv["longitude"]), lat, lon)
        out.append({"label": wp.get("name") or f"WP {k + 1}", "latitude": lat, "longitude": lon, "bearing_deg": round(brg, 1)})
    return out


async def analyze_route_with_weather_and_ai(
    *,
    route_name: str,
    vessel_name: str,
    waypoints: List[Dict[str, Any]],
    geometry_coords: List[List[float]],
    total_distance_nm: float,
    estimated_duration_hours: float,
    avg_speed_kn: float,
    language: str = "cs",
    weather_fetcher=None,
) -> Dict[str, Any]:
    fetcher = weather_fetcher or fetch_marine_and_weather
    samples = _sample_checkpoints(waypoints, geometry_coords, max_samples=5)
    checkpoints: List[Dict[str, Any]] = []

    for cp in samples:
        w = await fetcher(cp["latitude"], cp["longitude"]) or {}
        wind_dir_deg = w.get("wind_direction_deg")
        twa, point_of_sail = _wind_angle_label(cp["bearing_deg"], wind_dir_deg)
        marine = w.get("marine") or {}
        ci = w.get("comfort_index") or {}
        pt = w.get("pressure_trend") or {}
        checkpoints.append({
            "label": cp["label"],
            "latitude": round(cp["latitude"], 4),
            "longitude": round(cp["longitude"], 4),
            "bearing_deg": cp["bearing_deg"],
            "wind_speed_kn": w.get("wind_speed"),
            "wind_gusts_kn": w.get("wind_gusts"),
            "wind_direction": w.get("wind_direction"),
            "twa_deg": twa,
            "point_of_sail": point_of_sail,
            "wave_height_m": marine.get("wave_height"),
            "swell_height_m": marine.get("swell_wave_height"),
            "pressure_hpa": w.get("pressure"),
            "pressure_delta_3h": pt.get("delta_3h_hpa"),
            "storm_warning": bool(pt.get("is_storm_warning")),
            "comfort_score": ci.get("score"),
            "comfort_label": ci.get("label"),
        })

    cp_lines = []
    for cp in checkpoints:
        cp_lines.append(
            f"- {cp['label']} ({cp['latitude']}°N, {cp['longitude']}°E), kurz {cp['bearing_deg']}°: "
            f"vítr {cp['wind_speed_kn']} kn {cp['wind_direction'] or ''} (nárazy {cp['wind_gusts_kn']} kn), "
            f"úhel {cp['twa_deg']}° ({cp['point_of_sail']}), vlny {cp['wave_height_m']} m, "
            f"tlak {cp['pressure_hpa']} hPa (3h {cp['pressure_delta_3h']} hPa), Comfort {cp['comfort_score']}/100"
        )

    prompt = (
        f"Jsi Njoror, zkušený kapitán a námořní meteorolog na lodi {vessel_name}.\n"
        f"Vyhodnoť plánovanou trasu '{route_name}' ({total_distance_nm:.1f} NM, ~{estimated_duration_hours:.1f} h při {avg_speed_kn:.1f} kn) "
        f"v jazyce {language} (4 až 6 věcných vět, bez úvodu):\n"
        + "\n".join(cp_lines)
        + "\nZahrň konkrétní doporučení k plachtám/motoru, rizikové úseky, vývoj tlaku a připomínku ověřit mělčiny v oficiálních mapách."
    )

    ai_powered = False
    summary = ""
    if is_ai_configured():
        try:
            summary = await call_llm(prompt, tier="complex")
            ai_powered = bool(summary)
        except Exception as exc:
            logger.warning("Route AI analysis failed, using fallback: %s", exc)

    if not summary:
        scores = [c["comfort_score"] for c in checkpoints if c.get("comfort_score") is not None]
        min_score = min(scores) if scores else None
        max_wind = max((c["wind_speed_kn"] or 0.0) for c in checkpoints) if checkpoints else 0.0
        has_storm = any(c["storm_warning"] for c in checkpoints)
        storm_txt = " POZOR: na trase je hlášen prudký pokles tlaku!" if has_storm else ""
        comfort_txt = f" Nejnižší Comfort Index: {min_score}/100." if min_score is not None else ""
        summary = (
            f"Analýza trasy {route_name}: celková vzdálenost {total_distance_nm:.1f} NM "
            f"(odhad {estimated_duration_hours:.1f} h při {avg_speed_kn:.1f} kn). "
            f"Maximální vítr na kontrolních bodech: {max_wind:.1f} kn.{comfort_txt}{storm_txt} "
            f"Před vyplutím ověřte hloubky a úzké průjezdy v oficiálních mapách."
        )

    return {
        "summary": summary,
        "ai_powered": ai_powered,
        "checkpoints": checkpoints,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
    }
