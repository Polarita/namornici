"""Auto-State Machine for vessel voyage states & automated Njoror AI logbook entries."""
from datetime import date, datetime, time, timedelta, timezone
import logging
import math
from typing import Any, Awaitable, Callable, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AnchorLog, GpsPoint, LogEntry, Logbook, Vessel, VesselAutomationState
from app.services.ai_service import (
    generate_evening_chronicle,
    generate_hourly_log_entry,
    generate_morning_weather_briefing,
    generate_shore_excursion_entry,
    generate_state_transition_entry,
)
from app.services.auto_logbook import get_location_details
from app.services.marine_weather_service import fetch_marine_and_weather
from app.services.terrain_service import MARINA_PLACE_TYPES, classify_point_terrain
from app.services.tracking_service import haversine_meters

logger = logging.getLogger(__name__)
PRAGUE_TZ = ZoneInfo("Europe/Prague")


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_utc_naive(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _angle_diff_deg(a: float, b: float) -> float:
    return min((a - b) % 360.0, (b - a) % 360.0)


def classify_vessel_state(
    *,
    recent_points: List[GpsPoint],
    active_anchor: bool,
    place_type: str,
    wind_speed_kn: Optional[float],
    wind_dir_deg: Optional[float],
    prev_state: str = "UNKNOWN",
    terrain: str = "unknown",
    is_inland_place: bool = False,
    altitude_m: Optional[float] = None,
) -> str:
    """Classify vessel state with hysteresis to avoid flapping."""
    if not recent_points:
        return prev_state or "UNKNOWN"

    pts = sorted(recent_points, key=lambda p: p.timestamp)
    speeds = [float(p.speed) for p in pts if p.speed is not None and math.isfinite(float(p.speed))]
    if speeds:
        avg_speed = sum(speeds) / len(speeds)
    elif len(pts) >= 2:
        total_m = 0.0
        total_s = 0.0
        for i in range(1, len(pts)):
            dt_s = (pts[i].timestamp - pts[i - 1].timestamp).total_seconds()
            if dt_s > 0:
                total_m += haversine_meters(pts[i - 1].latitude, pts[i - 1].longitude, pts[i].latitude, pts[i].longitude)
                total_s += dt_s
        avg_speed = ((total_m / total_s) * 1.943844) if total_s > 0 else 0.0
    else:
        avg_speed = 0.0

    # Compute spatial dispersion over the last 10 minutes
    latest_ts = pts[-1].timestamp
    window_pts = [p for p in pts if (latest_ts - p.timestamp).total_seconds() <= 600] or pts[-3:]
    max_spread_m = 0.0
    ref = window_pts[0]
    for p in window_pts[1:]:
        d = haversine_meters(ref.latitude, ref.longitude, p.latitude, p.longitude)
        if d > max_spread_m:
            max_spread_m = d

    # Marina exception: moored boat near pier stays MOORED even if 40m mesh touches dock
    if (
        (place_type or "").lower() in MARINA_PLACE_TYPES
        and avg_speed < 0.6
        and max_spread_m < 60.0
        and (altitude_m is None or altitude_m <= 10.0)
    ):
        return "MOORED"

    # Land detection (ASHORE): crew walking/driving ashore with tracker
    if terrain == "land" or is_inland_place or (altitude_m is not None and altitude_m > 15.0):
        return "ASHORE"

    # Active anchor dominates low-speed water classification
    if active_anchor and avg_speed < 0.8:
        return "ANCHORED"

    if avg_speed < 0.6 and max_spread_m < 60.0:
        if (place_type or "").lower() in MARINA_PLACE_TYPES:
            return "MOORED"
        if prev_state == "MOORED" and avg_speed < 0.15:
            return "MOORED"
        return "ANCHORED"

    if avg_speed >= 1.2:
        latest_course = pts[-1].course
        if wind_speed_kn is not None and wind_speed_kn >= 6.0:
            if latest_course is None or wind_dir_deg is None:
                return "UNDERWAY_SAIL"
            if _angle_diff_deg(float(latest_course), float(wind_dir_deg)) > 35.0:
                return "UNDERWAY_SAIL"
        return "UNDERWAY_MOTOR"

    # Hysteresis band (0.6..1.2 kn)
    if prev_state and prev_state != "UNKNOWN":
        return prev_state
    return "UNDERWAY_MOTOR"


def get_or_create_automation_state(db: Session, vessel_id: str) -> VesselAutomationState:
    vid = str(vessel_id)
    row = db.execute(
        select(VesselAutomationState).where(VesselAutomationState.vessel_id == vid)
    ).scalar_one_or_none()
    if row is None:
        row = VesselAutomationState(
            vessel_id=vid,
            state="UNKNOWN",
            auto_log_enabled=True,
            hourly_interval_min=60,
            evening_chronicle_enabled=True,
            morning_briefing_enabled=True,
        )
        db.add(row)
        db.flush()
    return row


def compute_day_stats(db: Session, logbook: Logbook, target_date_prague: date) -> Dict[str, Any]:
    """Compute distance (NM), average/max speed, GPS & entry counts for one Prague local day."""
    start_local = datetime.combine(target_date_prague, time.min, tzinfo=PRAGUE_TZ)
    end_local = datetime.combine(target_date_prague, time.max, tzinfo=PRAGUE_TZ)
    start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
    end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)

    gps_points: List[GpsPoint] = []
    if logbook.vessel_id:
        gps_points = db.execute(
            select(GpsPoint)
            .where(
                GpsPoint.vessel_id == logbook.vessel_id,
                GpsPoint.timestamp >= start_utc,
                GpsPoint.timestamp <= end_utc,
            )
            .order_by(GpsPoint.timestamp)
        ).scalars().all()

    entries = db.execute(
        select(LogEntry)
        .where(
            LogEntry.logbook_id == logbook.id,
            LogEntry.timestamp >= start_utc,
            LogEntry.timestamp <= end_utc,
        )
        .order_by(LogEntry.timestamp)
    ).scalars().all()

    sea_m = 0.0
    ashore_m = 0.0
    ashore_points_count = 0
    for p in gps_points:
        if p.terrain == "land" or p.activity_mode == "ASHORE":
            ashore_points_count += 1
    for i in range(1, len(gps_points)):
        p_prev, p_cur = gps_points[i - 1], gps_points[i]
        seg_m = haversine_meters(p_prev.latitude, p_prev.longitude, p_cur.latitude, p_cur.longitude)
        if (
            p_prev.terrain == "land"
            or p_cur.terrain == "land"
            or p_prev.activity_mode == "ASHORE"
            or p_cur.activity_mode == "ASHORE"
        ):
            ashore_m += seg_m
        else:
            sea_m += seg_m
    sea_speeds = [
        float(p.speed)
        for p in gps_points
        if p.speed is not None and math.isfinite(float(p.speed)) and p.terrain != "land" and p.activity_mode != "ASHORE"
    ]
    avg_speed = sum(sea_speeds) / len(sea_speeds) if sea_speeds else 0.0
    max_speed = max(sea_speeds) if sea_speeds else 0.0

    summary_lines = []
    for e in entries[:15]:
        local_hm = e.timestamp.replace(tzinfo=timezone.utc).astimezone(PRAGUE_TZ).strftime("%H:%M")
        note = (e.notes or "").strip().replace("\n", " ")[:180]
        if note:
            summary_lines.append(f"[{local_hm}] ({e.category or 'navigation'}) {note}")

    return {
        "date": target_date_prague.isoformat(),
        "distance_nm": round(sea_m / 1852.0, 2),
        "ashore_distance_km": round(ashore_m / 1000.0, 2),
        "ashore_points_count": ashore_points_count,
        "avg_speed_kn": round(avg_speed, 1),
        "max_speed_kn": round(max_speed, 1),
        "gps_points_count": len(gps_points),
        "entries_count": len(entries),
        "start_pos": (gps_points[0].latitude, gps_points[0].longitude) if gps_points else None,
        "end_pos": (gps_points[-1].latitude, gps_points[-1].longitude) if gps_points else None,
        "entries_summary": "\n".join(summary_lines),
    }


def _category_for_state(state: str) -> str:
    if state == "ASHORE":
        return "excursion"
    if state in ("MOORED", "ANCHORED"):
        return "anchor" if state == "ANCHORED" else "port"
    if state == "UNDERWAY_MOTOR":
        return "engine"
    return "navigation"


async def evaluate_vessel_automation(
    db: Session,
    vessel: Vessel,
    logbook: Logbook,
    *,
    now_utc: Optional[datetime] = None,
    weather_fetcher: Optional[Callable[[float, float], Awaitable[Optional[Dict[str, Any]]]]] = None,
    geocode_fetcher: Optional[Callable[[float, float], Awaitable[Dict[str, Any]]]] = None,
    terrain_fetcher: Optional[Callable[..., Awaitable[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Evaluate vessel state transitions, storm alerts, periodic logs, chronicle & morning briefing."""
    now = _to_utc_naive(now_utc) if now_utc else _utcnow_naive()
    now_prague = now.replace(tzinfo=timezone.utc).astimezone(PRAGUE_TZ)
    today_str = now_prague.date().isoformat()
    time_str = now_prague.strftime("%d. %m. %Y %H:%M %Z")

    state_row = get_or_create_automation_state(db, vessel.id)
    actions: List[str] = []

    recent_cutoff = now - timedelta(minutes=15)
    recent_points = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == vessel.id, GpsPoint.timestamp >= recent_cutoff)
        .order_by(GpsPoint.timestamp)
    ).scalars().all()

    latest_point = recent_points[-1] if recent_points else db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == vessel.id)
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()

    if latest_point is None:
        return {"state": state_row.state, "actions": actions}

    lat, lng = float(latest_point.latitude), float(latest_point.longitude)
    state_row.last_lat = lat
    state_row.last_lng = lng

    active_anchor = db.execute(
        select(AnchorLog.id).where(AnchorLog.vessel_id == vessel.id, AnchorLog.status == "dropped").limit(1)
    ).first() is not None

    w_fn = weather_fetcher or fetch_marine_and_weather
    g_fn = geocode_fetcher or get_location_details
    t_fn = terrain_fetcher or classify_point_terrain

    # Only fetch external weather/geocoding when we actually need it (keeps loops fast)
    weather = await w_fn(lat, lng) or {}
    loc_info = (
        await g_fn(lat, lng)
        if (len(recent_points) >= 2 or active_anchor)
        else {"display_name": "otevřené moře", "place_name": "", "place_type": "open_sea", "is_inland_place": False, "locality": ""}
    )
    alt_val = float(latest_point.altitude) if latest_point.altitude is not None else None
    if latest_point.terrain in ("water", "land"):
        terrain_info = {
            "terrain": latest_point.terrain,
            "water_depth_m": latest_point.water_depth_m,
            "source": "stored",
        }
    else:
        terrain_info = await t_fn(lat, lng, altitude_m=alt_val, place_info=loc_info)
        latest_point.terrain = terrain_info.get("terrain")
        if terrain_info.get("water_depth_m") is not None:
            latest_point.water_depth_m = terrain_info.get("water_depth_m")

    old_state = state_row.state or "UNKNOWN"
    new_state = old_state
    if len(recent_points) >= 2 or active_anchor:
        new_state = classify_vessel_state(
            recent_points=recent_points,
            active_anchor=active_anchor,
            place_type=loc_info.get("place_type", "open_sea"),
            wind_speed_kn=weather.get("wind_speed"),
            wind_dir_deg=weather.get("wind_direction_deg"),
            prev_state=old_state,
            terrain=terrain_info.get("terrain", "unknown"),
            is_inland_place=bool(loc_info.get("is_inland_place", False)),
            altitude_m=alt_val,
        )

    # Backfill activity_mode / terrain on latest point and unclassified recent points
    latest_point.activity_mode = new_state
    for rp in recent_points:
        if rp.activity_mode is None:
            rp.activity_mode = new_state
        if rp.terrain is None and terrain_info.get("terrain") in ("water", "land"):
            rp.terrain = terrain_info.get("terrain")

    # 1. State transition event-driven log entry
    if new_state != old_state:
        state_row.state = new_state
        state_row.state_since = now
        state_row.last_state_change_at = now
        actions.append(f"state:{old_state}->{new_state}")
        if (
            state_row.auto_log_enabled
            and old_state != "UNKNOWN"
            and logbook.status == "active"
        ):
            text, _ = await generate_state_transition_entry(
                vessel_name=vessel.name,
                old_state=old_state,
                new_state=new_state,
                time_str=time_str,
                lat=lat,
                lng=lng,
                location_info=loc_info,
                speed_kn=float(latest_point.speed or 0.0),
                course_deg=latest_point.course,
                weather_snapshot=weather,
            )
            db.add(LogEntry(
                logbook_id=logbook.id,
                timestamp=now,
                latitude=lat,
                longitude=lng,
                course=latest_point.course,
                speed=latest_point.speed,
                wind_direction=weather.get("wind_direction_deg"),
                wind_speed=weather.get("wind_speed"),
                pressure=weather.get("pressure"),
                temperature=weather.get("temperature"),
                sea_state=None if new_state == "ASHORE" else weather.get("sea_state"),
                notes=text,
                category=_category_for_state(new_state),
                created_at=now,
            ))
            state_row.last_auto_entry_at = now
            actions.append("entry:transition")

    # 2. Rapid barometric pressure drop storm alert (cooldown 6h)
    pt = weather.get("pressure_trend") or {}
    if (
        state_row.auto_log_enabled
        and logbook.status == "active"
        and pt.get("is_storm_warning")
        and (state_row.last_pressure_alert_at is None or (now - state_row.last_pressure_alert_at).total_seconds() >= 6 * 3600)
    ):
        delta = pt.get("delta_3h_hpa", -3.0)
        db.add(LogEntry(
            logbook_id=logbook.id,
            timestamp=now,
            latitude=lat,
            longitude=lng,
            pressure=weather.get("pressure"),
            wind_direction=weather.get("wind_direction_deg"),
            wind_speed=weather.get("wind_speed"),
            sea_state=weather.get("sea_state"),
            notes=f"⚠️ Barometrický alarm: Prudký pokles tlaku o {delta:+.1f} hPa za 3 hodiny ({pt.get('label', 'riziko bouřky')}).",
            category="safety",
            created_at=now,
        ))
        state_row.last_pressure_alert_at = now
        actions.append("entry:pressure_alert")

    # 3. Periodic underway or moving shore excursion log entry
    interval_sec = max(15, int(state_row.hourly_interval_min or 60)) * 60
    if (
        state_row.auto_log_enabled
        and logbook.status == "active"
        and state_row.state == "ASHORE"
        and len(recent_points) >= 2
        and (state_row.last_auto_entry_at is None or (now - state_row.last_auto_entry_at).total_seconds() >= interval_sec)
    ):
        ref_pt = recent_points[0]
        spread_m = max(
            (haversine_meters(ref_pt.latitude, ref_pt.longitude, p.latitude, p.longitude) for p in recent_points[1:]),
            default=0.0,
        )
        if spread_m > 80.0:
            ex_dist_m = sum(
                haversine_meters(recent_points[i - 1].latitude, recent_points[i - 1].longitude, recent_points[i].latitude, recent_points[i].longitude)
                for i in range(1, len(recent_points))
            )
            text, _ = await generate_shore_excursion_entry(
                vessel_name=vessel.name,
                time_str=time_str,
                lat=lat,
                lng=lng,
                location_info=loc_info,
                distance_km=round(ex_dist_m / 1000.0, 2),
                altitude_m=alt_val,
                weather_snapshot=weather,
            )
            db.add(LogEntry(
                logbook_id=logbook.id,
                timestamp=now,
                latitude=lat,
                longitude=lng,
                pressure=weather.get("pressure"),
                temperature=weather.get("temperature"),
                sea_state=None,
                notes=text,
                category="excursion",
                created_at=now,
            ))
            state_row.last_auto_entry_at = now
            actions.append("entry:excursion")
    elif (
        state_row.auto_log_enabled
        and logbook.status == "active"
        and state_row.state in ("UNDERWAY_SAIL", "UNDERWAY_MOTOR")
        and (state_row.last_auto_entry_at is None or (now - state_row.last_auto_entry_at).total_seconds() >= interval_sec)
    ):
        last_entries = db.execute(
            select(LogEntry)
            .where(LogEntry.logbook_id == logbook.id)
            .order_by(LogEntry.timestamp.desc())
            .limit(2)
        ).scalars().all()
        speeds = [float(p.speed) for p in recent_points if p.speed is not None]
        avg_spd = sum(speeds) / len(speeds) if speeds else float(latest_point.speed or 0.0)
        narrative = await generate_hourly_log_entry(
            vessel_name=vessel.name,
            current_time_str=time_str,
            lat=lat,
            lng=lng,
            location_info=loc_info,
            avg_speed=avg_spd,
            weather=weather,
            last_entries=last_entries,
        )
        db.add(LogEntry(
            logbook_id=logbook.id,
            timestamp=now,
            latitude=lat,
            longitude=lng,
            course=latest_point.course,
            speed=round(avg_spd, 2),
            wind_direction=weather.get("wind_direction_deg"),
            wind_speed=weather.get("wind_speed"),
            pressure=weather.get("pressure"),
            temperature=weather.get("temperature"),
            sea_state=weather.get("sea_state"),
            notes=narrative,
            category=_category_for_state(state_row.state),
            created_at=now,
        ))
        state_row.last_auto_entry_at = now
        actions.append("entry:periodic")

    # 4. Evening chronicle (20:30–22:00 Europe/Prague)
    minutes_local = now_prague.hour * 60 + now_prague.minute
    if (
        state_row.evening_chronicle_enabled
        and logbook.status == "active"
        and (20 * 60 + 30) <= minutes_local <= (22 * 60)
        and state_row.last_chronicle_date != today_str
    ):
        stats = compute_day_stats(db, logbook, now_prague.date())
        if stats["gps_points_count"] > 0 or stats["entries_count"] > 0:
            chron_text, _ = await generate_evening_chronicle(
                vessel_name=vessel.name,
                date_str=today_str,
                stats=stats,
                entries_summary=stats["entries_summary"],
                weather_snapshot=weather,
            )
            db.add(LogEntry(
                logbook_id=logbook.id,
                timestamp=now,
                latitude=lat,
                longitude=lng,
                notes=chron_text,
                category="navigation",
                created_at=now,
            ))
            state_row.last_chronicle_date = today_str
            actions.append("entry:chronicle")

    # 5. Morning AI Weather Briefing (06:30–08:30 Europe/Prague)
    if (
        state_row.morning_briefing_enabled
        and (6 * 60 + 30) <= minutes_local <= (8 * 60 + 30)
        and state_row.last_briefing_date != today_str
    ):
        brief_text, _ = await generate_morning_weather_briefing(
            vessel_name=vessel.name,
            time_str=time_str,
            lat=lat,
            lng=lng,
            weather_snapshot=weather,
        )
        state_row.last_briefing_text = brief_text
        state_row.last_briefing_date = today_str
        state_row.last_briefing_at = now
        actions.append("briefing:generated")

    state_row.updated_at = now
    db.flush()
    return {"state": state_row.state, "actions": actions}
