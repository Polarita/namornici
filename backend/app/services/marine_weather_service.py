"""Open-Meteo Forecast + Marine API service with Comfort Index and 3h pressure tendency."""
import asyncio
from datetime import datetime, timezone
import logging
import math
from typing import Any, Dict, List, Optional

import httpx

from app.services.wind_barb import calculate_wind_barb, get_cardinal_direction

logger = logging.getLogger(__name__)


def _num(value: Any, default: float) -> float:
    if value is None:
        return default
    try:
        f = float(value)
        return f if math.isfinite(f) else default
    except (TypeError, ValueError):
        return default


def _opt_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        f = float(value)
        return f if math.isfinite(f) else None
    except (TypeError, ValueError):
        return None


def get_sea_state_douglas(wind_speed_knots: float, wave_height_m: Optional[float] = None) -> str:
    """Estimate Douglas sea state from significant wave height (preferred) or wind speed."""
    if wave_height_m is not None and math.isfinite(wave_height_m):
        if wave_height_m < 0.1:
            return "0 — Calm (glassy)"
        if wave_height_m < 0.5:
            return "1 — Calm (rippled)"
        if wave_height_m < 1.25:
            return "2 — Smooth"
        if wave_height_m < 2.5:
            return "3 — Slight"
        if wave_height_m < 4.0:
            return "4 — Moderate"
        if wave_height_m < 6.0:
            return "5 — Rough"
        return "6 — Very rough"
    if wind_speed_knots < 3:
        return "0 — Calm (glassy)"
    if wind_speed_knots < 7:
        return "1 — Calm (rippled)"
    if wind_speed_knots < 11:
        return "2 — Smooth"
    if wind_speed_knots < 17:
        return "3 — Slight"
    if wind_speed_knots < 22:
        return "4 — Moderate"
    if wind_speed_knots < 28:
        return "5 — Rough"
    return "6 — Very rough"


def compute_pressure_trend(
    hourly_times: List[str],
    hourly_pressures: List[Any],
    current_time_key: str,
    current_pressure: float,
) -> Dict[str, Any]:
    """Calculate 3-hour barometric pressure tendency and storm warning."""
    cur_idx = None
    for i, t in enumerate(hourly_times or []):
        if str(t)[:13] == str(current_time_key)[:13]:
            cur_idx = i
            break
    if cur_idx is None:
        return {
            "delta_3h_hpa": 0.0,
            "trend": "steady",
            "label": "Stabilní tlak (nedostatek historie)",
            "is_storm_warning": False,
        }

    prev_idx = cur_idx - 3
    if prev_idx < 0 or prev_idx >= len(hourly_pressures):
        return {
            "delta_3h_hpa": 0.0,
            "trend": "steady",
            "label": "Stabilní tlak (nedostatek historie)",
            "is_storm_warning": False,
        }

    prev_pressure = _opt_float(hourly_pressures[prev_idx])
    if prev_pressure is None:
        return {
            "delta_3h_hpa": 0.0,
            "trend": "steady",
            "label": "Stabilní tlak",
            "is_storm_warning": False,
        }

    delta = round(float(current_pressure) - prev_pressure, 1)
    if delta <= -3.0:
        return {
            "delta_3h_hpa": delta,
            "trend": "rapid_drop",
            "label": "Prudký pokles tlaku — riziko bouřky / silného větru!",
            "is_storm_warning": True,
        }
    if delta <= -1.2:
        return {
            "delta_3h_hpa": delta,
            "trend": "falling",
            "label": "Klesající tlak — možné zhoršení počasí",
            "is_storm_warning": False,
        }
    if delta >= 3.0:
        return {
            "delta_3h_hpa": delta,
            "trend": "rapid_rise",
            "label": "Prudký vzestup tlaku — přechod fronty",
            "is_storm_warning": False,
        }
    if delta >= 1.2:
        return {
            "delta_3h_hpa": delta,
            "trend": "rising",
            "label": "Stoupající tlak — zlepšování počasí",
            "is_storm_warning": False,
        }
    return {
        "delta_3h_hpa": delta,
        "trend": "steady",
        "label": "Stabilní tlak",
        "is_storm_warning": False,
    }


def compute_comfort_index(
    wind_kn: float,
    wave_height_m: Optional[float] = None,
    wave_period_s: Optional[float] = None,
    pressure_delta_3h: Optional[float] = None,
) -> Dict[str, Any]:
    """Compute sailing Comfort Index (0..100) with Czech label and crew advice."""
    score = 100.0
    if wind_kn > 12.0:
        score -= (wind_kn - 12.0) * 2.2
    if wave_height_m is not None and wave_height_m > 0.5:
        score -= (wave_height_m - 0.5) * 18.0
    if wave_height_m is not None and wave_height_m > 0.4 and wave_period_s is not None and wave_period_s > 0:
        steepness = wave_height_m / max(wave_period_s, 1.0)
        if steepness > 0.18:
            score -= (steepness - 0.18) * 110.0
    if pressure_delta_3h is not None and pressure_delta_3h <= -2.5:
        score -= min(20.0, abs(pressure_delta_3h) * 4.0)

    final_score = int(round(max(0.0, min(100.0, score))))
    if final_score >= 80:
        return {
            "score": final_score,
            "level": "excellent",
            "label": "Výborné podmínky",
            "advice": "Klidná plavba i pro začátečníky, vhodné pro kotvení v zátokách.",
        }
    if final_score >= 60:
        return {
            "score": final_score,
            "level": "good",
            "label": "Dobré jachtařské podmínky",
            "advice": "Příjemný vítr a rozumné vlnění; běžný režim plavby.",
        }
    if final_score >= 40:
        return {
            "score": final_score,
            "level": "moderate",
            "label": "Zvýšená náročnost",
            "advice": "Zvažte zrefování plachet a zabezpečení volných předmětů v podpalubí.",
        }
    if final_score >= 20:
        return {
            "score": final_score,
            "level": "rough",
            "label": "Drsné moře",
            "advice": "Nutné refování, harnes, vesty a zvážení úkrytu v chráněném přístavu.",
        }
    return {
        "score": final_score,
        "level": "dangerous",
        "label": "Nebezpečné podmínky",
        "advice": "Doporučeno zůstat v přístavu / bezpečně uvázaní. Vysoké riziko bouře.",
    }


async def _fetch_json(client: httpx.AsyncClient, url: str) -> Optional[dict]:
    try:
        res = await client.get(url, timeout=10.0)
        if res.status_code == 200:
            return res.json()
        logger.warning("Open-Meteo returned HTTP %s for %s", res.status_code, url.split("?")[0])
    except Exception as exc:
        logger.warning("Open-Meteo request failed (%s): %s", url.split("?")[0], exc)
    return None


async def fetch_marine_and_weather(lat: float, lng: float, *, client_cls=None) -> Optional[Dict[str, Any]]:
    """Fetch Open-Meteo Forecast + Marine API in parallel. Returns None if forecast fails."""
    forecast_url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lng}"
        f"&current=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_gusts_10m,wind_direction_10m,cloud_cover"
        f"&hourly=temperature_2m,relative_humidity_2m,surface_pressure,wind_speed_10m,wind_direction_10m,precipitation"
        f"&past_hours=6&forecast_days=2&timezone=UTC"
    )
    marine_url = (
        f"https://marine-api.open-meteo.com/v1/marine?latitude={lat}&longitude={lng}"
        f"&current=wave_height,wave_direction,wave_period,swell_wave_height,swell_wave_direction,swell_wave_period,ocean_current_velocity,ocean_current_direction,sea_surface_temperature"
        f"&hourly=wave_height,wave_direction,wave_period,swell_wave_height,swell_wave_period"
        f"&forecast_days=2&timezone=UTC"
    )

    _client_cls = client_cls or httpx.AsyncClient
    async with _client_cls() as client:
        forecast_data, marine_data = await asyncio.gather(
            _fetch_json(client, forecast_url),
            _fetch_json(client, marine_url),
        )

    if not forecast_data:
        return None

    current = forecast_data.get("current") or {}
    temp = _num(current.get("temperature_2m"), 20.0)
    humidity = _num(current.get("relative_humidity_2m"), 60.0)
    pressure = _num(current.get("surface_pressure"), 1013.0)
    wind_speed_kmh = _num(current.get("wind_speed_10m"), 0.0)
    wind_speed_kn = wind_speed_kmh / 1.852
    wind_gusts_kmh = _opt_float(current.get("wind_gusts_10m"))
    wind_gusts_kn = round(wind_gusts_kmh / 1.852, 1) if wind_gusts_kmh is not None else None
    wind_dir_deg = _num(current.get("wind_direction_10m"), 0.0) % 360.0
    wind_dir_str = get_cardinal_direction(wind_dir_deg)
    clouds = _num(current.get("cloud_cover"), 0.0)

    visibility = 10.0
    if humidity > 95:
        visibility = 2.0
    elif humidity > 90:
        visibility = 5.0

    # Parse optional Marine API payload
    marine: Optional[Dict[str, Any]] = None
    marine_hourly_by_time: Dict[str, Dict[str, Any]] = {}
    wave_height_for_score: Optional[float] = None
    wave_period_for_score: Optional[float] = None
    if marine_data and isinstance(marine_data.get("current"), dict):
        mc = marine_data["current"]
        wh = _opt_float(mc.get("wave_height"))
        wp = _opt_float(mc.get("wave_period"))
        wd = _opt_float(mc.get("wave_direction"))
        swh = _opt_float(mc.get("swell_wave_height"))
        swp = _opt_float(mc.get("swell_wave_period"))
        swd = _opt_float(mc.get("swell_wave_direction"))
        cur_vel_kmh = _opt_float(mc.get("ocean_current_velocity"))
        cur_dir = _opt_float(mc.get("ocean_current_direction"))
        sst = _opt_float(mc.get("sea_surface_temperature"))
        if any(v is not None for v in (wh, swh, cur_vel_kmh, sst)):
            wave_height_for_score = wh
            wave_period_for_score = wp
            marine = {
                "wave_height": round(wh, 2) if wh is not None else None,
                "wave_direction_deg": round(wd % 360.0, 0) if wd is not None else None,
                "wave_direction": get_cardinal_direction(wd % 360.0) if wd is not None else None,
                "wave_period": round(wp, 1) if wp is not None else None,
                "swell_wave_height": round(swh, 2) if swh is not None else None,
                "swell_wave_direction_deg": round(swd % 360.0, 0) if swd is not None else None,
                "swell_wave_direction": get_cardinal_direction(swd % 360.0) if swd is not None else None,
                "swell_wave_period": round(swp, 1) if swp is not None else None,
                "current_speed_kn": round(cur_vel_kmh / 1.852, 2) if cur_vel_kmh is not None else None,
                "current_direction_deg": round(cur_dir % 360.0, 0) if cur_dir is not None else None,
                "current_direction": get_cardinal_direction(cur_dir % 360.0) if cur_dir is not None else None,
                "sea_surface_temp": round(sst, 1) if sst is not None else None,
            }
        mh = marine_data.get("hourly") or {}
        m_times = mh.get("time") or []
        m_wh = mh.get("wave_height") or []
        m_wp = mh.get("wave_period") or []
        m_swh = mh.get("swell_wave_height") or []
        for i, mt in enumerate(m_times):
            marine_hourly_by_time[str(mt)[:13]] = {
                "wave_height": _opt_float(m_wh[i]) if i < len(m_wh) else None,
                "wave_period": _opt_float(m_wp[i]) if i < len(m_wp) else None,
                "swell_wave_height": _opt_float(m_swh[i]) if i < len(m_swh) else None,
            }

    sea_state = get_sea_state_douglas(wind_speed_kn, wave_height_for_score)
    barb_info = calculate_wind_barb(wind_speed_kn, wind_dir_deg)

    hourly_data = forecast_data.get("hourly") or {}
    times = hourly_data.get("time") or []
    temps = hourly_data.get("temperature_2m") or []
    winds_kmh = hourly_data.get("wind_speed_10m") or []
    wind_dirs = hourly_data.get("wind_direction_10m") or []
    pressures = hourly_data.get("surface_pressure") or []
    precip = hourly_data.get("precipitation") or []

    now_hour_key = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:00")
    current_time_key = str(current.get("time") or "")[:13] + ":00" if current.get("time") else now_hour_key

    pressure_trend = compute_pressure_trend(times, pressures, current_time_key, pressure)
    comfort_index = compute_comfort_index(
        wind_kn=wind_speed_kn,
        wave_height_m=wave_height_for_score,
        wave_period_s=wave_period_for_score,
        pressure_delta_3h=pressure_trend.get("delta_3h_hpa"),
    )

    start_idx = 0
    for idx, t in enumerate(times):
        if t >= current_time_key:
            start_idx = idx
            break

    forecast = []
    for i in range(start_idx, min(start_idx + 24, len(times))):
        t_str = times[i]
        w_kmh = _num(winds_kmh[i] if i < len(winds_kmh) else None, 0.0)
        w_kn = w_kmh / 1.852
        w_deg = _num(wind_dirs[i] if i < len(wind_dirs) else None, 0.0) % 360.0
        mh_item = marine_hourly_by_time.get(str(t_str)[:13]) or {}
        f_wh = mh_item.get("wave_height")
        forecast.append({
            "time": t_str,
            "temperature": _num(temps[i] if i < len(temps) else None, 20.0),
            "wind_speed": round(w_kn, 1),
            "wind_direction": get_cardinal_direction(w_deg),
            "wind_direction_deg": w_deg,
            "precipitation": _num(precip[i] if i < len(precip) else None, 0.0),
            "sea_state": get_sea_state_douglas(w_kn, f_wh),
            "wind_barb": calculate_wind_barb(w_kn, w_deg),
            "wave_height": round(f_wh, 2) if f_wh is not None else None,
            "wave_period": round(mh_item["wave_period"], 1) if mh_item.get("wave_period") is not None else None,
            "swell_wave_height": round(mh_item["swell_wave_height"], 2) if mh_item.get("swell_wave_height") is not None else None,
        })

    return {
        "temperature": temp,
        "humidity": humidity,
        "pressure": pressure,
        "wind_speed": round(wind_speed_kn, 1),
        "wind_gusts": wind_gusts_kn,
        "wind_direction": wind_dir_str,
        "wind_direction_deg": wind_dir_deg,
        "visibility": visibility,
        "sea_state": sea_state,
        "clouds": clouds,
        "location": {"lat": lat, "lng": lng},
        "wind_barb": barb_info,
        "marine": marine,
        "pressure_trend": pressure_trend,
        "comfort_index": comfort_index,
        "forecast": forecast,
        "is_fallback": False,
    }
