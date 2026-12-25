"""AI routes: narrative generation, voice-to-log, automation settings, briefing & evening chronicle."""
from datetime import date, datetime, timezone
import logging
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.config import settings
from app.access import require_logbook, require_vessel
from app.database import get_db
from app.models import GpsPoint, LogEntry, Vessel
from app.schemas import (
    AiGenerateRequest,
    AiGenerateResponse,
    ChronicleRequest,
    VesselAutomationResponse,
    VesselAutomationUpdate,
)
from app.api.v1.auth import get_current_user
from app.services.ai_rate_limit import check_ai_rate_limit
from app.services.ai_service import (
    generate_evening_chronicle,
    generate_morning_weather_briefing,
    generate_narrative_from_gps,
    get_ai_status,
    infer_voice_category,
    is_voice_ai_configured,
    transcribe_voice_note,
)
from app.services.marine_weather_service import fetch_marine_and_weather
from app.services.voyage_state_machine import compute_day_stats, get_or_create_automation_state

router = APIRouter()
logger = logging.getLogger(__name__)
MAX_AUDIO_BYTES = 20 * 1024 * 1024  # 20 MiB
PRAGUE_TZ = ZoneInfo("Europe/Prague")


@router.post("/generate-entry", response_model=AiGenerateResponse)
async def generate_entry(
    data: AiGenerateRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Generate AI log entry from GPS and weather data."""
    logbook = require_logbook(db, data.logbook_id, current_user)

    if not settings.AI_ENABLED:
        raise HTTPException(503, "AI is disabled")

    check_ai_rate_limit(str(current_user.id), bucket="general")

    query = select(GpsPoint).where(GpsPoint.vessel_id == logbook.vessel_id)
    if data.start_time:
        query = query.where(GpsPoint.timestamp >= data.start_time)
    if data.end_time:
        query = query.where(GpsPoint.timestamp <= data.end_time)
    query = query.order_by(GpsPoint.timestamp)

    gps_points = db.execute(query).scalars().all()
    if not gps_points:
        raise HTTPException(status_code=404, detail="No GPS data for the specified time range")

    speeds = [p.speed for p in gps_points if p.speed is not None]
    avg_speed = sum(speeds) / len(speeds) if speeds else 0.0
    max_speed = max(speeds) if speeds else 0.0

    start = gps_points[0]
    end = gps_points[-1]
    start_time_str = start.timestamp.isoformat() if hasattr(start.timestamp, "isoformat") else str(start.timestamp)
    end_time_str = end.timestamp.isoformat() if hasattr(end.timestamp, "isoformat") else str(end.timestamp)

    narrative = await generate_narrative_from_gps(
        start_time_str=start_time_str,
        end_time_str=end_time_str,
        start_lat=start.latitude,
        start_lng=start.longitude,
        end_lat=end.latitude,
        end_lng=end.longitude,
        avg_speed=avg_speed,
        max_speed=max_speed,
        gps_points_count=len(gps_points),
        language=data.language,
    )
    return AiGenerateResponse(text=narrative)


@router.post("/voice-to-log")
async def voice_to_log(
    file: UploadFile = File(...),
    current_user=Depends(get_current_user),
):
    """Transcribe and format voice note into structured text using Gemini Audio API."""
    if not settings.AI_ENABLED:
        raise HTTPException(503, "AI is disabled")
    if not is_voice_ai_configured():
        raise HTTPException(503, "AI hlasový přepis není nakonfigurován")

    check_ai_rate_limit(str(current_user.id), bucket="voice")

    mime_type = file.content_type
    if not mime_type or not mime_type.startswith("audio/"):
        filename = (file.filename or "").lower()
        if filename.endswith(".mp3"):
            mime_type = "audio/mp3"
        elif filename.endswith(".wav"):
            mime_type = "audio/wav"
        elif filename.endswith(".m4a"):
            mime_type = "audio/m4a"
        elif filename.endswith(".ogg"):
            mime_type = "audio/ogg"
        elif filename.endswith(".webm"):
            mime_type = "audio/webm"
        else:
            raise HTTPException(status_code=400, detail="Invalid file type. Must be an audio file.")

    chunks = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > MAX_AUDIO_BYTES:
            raise HTTPException(status_code=413, detail="Audio file is too large (max 20 MB)")
        chunks.append(chunk)
    audio_bytes = b"".join(chunks)

    try:
        transcription = await transcribe_voice_note(audio_bytes, mime_type)
        return {
            "text": transcription,
            "suggested_category": infer_voice_category(transcription),
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except RuntimeError:
        logger.exception("Voice transcription upstream error")
        raise HTTPException(status_code=502, detail="AI transcription service failed")
    except Exception:
        logger.exception("Unexpected error in voice_to_log")
        raise HTTPException(status_code=500, detail="Unexpected error during transcription")


# ── Automation state, AI Weather Briefing & Evening Chronicle ───────────

@router.get("/vessel/{vessel_id}/automation", response_model=VesselAutomationResponse)
def get_vessel_automation(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    return get_or_create_automation_state(db, str(vessel_id))


@router.put("/vessel/{vessel_id}/automation", response_model=VesselAutomationResponse)
def update_vessel_automation(
    vessel_id: UUID,
    data: VesselAutomationUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user, owner_only=True)
    row = get_or_create_automation_state(db, str(vessel_id))
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is not None:
            setattr(row, field, value)
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.flush()
    return row


@router.post("/vessel/{vessel_id}/briefing")
async def generate_vessel_briefing(
    vessel_id: UUID,
    language: str = "cs",
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vessel = require_vessel(db, vessel_id, current_user)
    check_ai_rate_limit(str(current_user.id), bucket="general")
    row = get_or_create_automation_state(db, str(vessel_id))

    latest_point = db.execute(
        select(GpsPoint)
        .where(GpsPoint.vessel_id == str(vessel_id))
        .order_by(GpsPoint.timestamp.desc())
        .limit(1)
    ).scalar_one_or_none()
    lat = float(latest_point.latitude) if latest_point else 38.8300
    lng = float(latest_point.longitude) if latest_point else 20.7150

    weather = await fetch_marine_and_weather(lat, lng) or {}
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    now_prague = now_utc.replace(tzinfo=timezone.utc).astimezone(PRAGUE_TZ)
    time_str = now_prague.strftime("%d. %m. %Y %H:%M %Z")

    text, ai_powered = await generate_morning_weather_briefing(
        vessel_name=vessel.name,
        time_str=time_str,
        lat=lat,
        lng=lng,
        weather_snapshot=weather,
        language=language,
    )

    row.last_briefing_text = text
    row.last_briefing_date = now_prague.date().isoformat()
    row.last_briefing_at = now_utc
    row.updated_at = now_utc
    db.flush()

    return {
        "briefing": text,
        "ai_powered": ai_powered,
        "generated_at": now_utc.isoformat(),
        "comfort_index": weather.get("comfort_index"),
        "pressure_trend": weather.get("pressure_trend"),
        "marine": weather.get("marine"),
    }


@router.post("/logbook/{logbook_id}/chronicle")
async def generate_logbook_chronicle(
    logbook_id: UUID,
    data: ChronicleRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    check_ai_rate_limit(str(current_user.id), bucket="general")
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    now_prague = now_utc.replace(tzinfo=timezone.utc).astimezone(PRAGUE_TZ)

    target_date = now_prague.date()
    if data.date:
        try:
            target_date = date.fromisoformat(data.date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format (expected YYYY-MM-DD)")

    vessel = db.get(Vessel, logbook.vessel_id) if logbook.vessel_id else None
    vessel_name = vessel.name if vessel else (logbook.vessel_name or "Loď")
    stats = compute_day_stats(db, logbook, target_date)

    weather = {}
    end_pos = stats.get("end_pos")
    if end_pos:
        weather = await fetch_marine_and_weather(end_pos[0], end_pos[1]) or {}

    text, ai_powered = await generate_evening_chronicle(
        vessel_name=vessel_name,
        date_str=target_date.isoformat(),
        stats=stats,
        entries_summary=stats.get("entries_summary", ""),
        weather_snapshot=weather,
        language=data.language,
    )

    saved_entry_id = None
    if data.save_as_entry:
        if logbook.status == "closed":
            raise HTTPException(status_code=400, detail="Logbook is closed")
        entry = LogEntry(
            logbook_id=logbook.id,
            timestamp=now_utc,
            latitude=end_pos[0] if end_pos else None,
            longitude=end_pos[1] if end_pos else None,
            notes=text,
            category="navigation",
            created_at=now_utc,
        )
        db.add(entry)
        db.flush()
        saved_entry_id = entry.id
        if vessel:
            row = get_or_create_automation_state(db, vessel.id)
            row.last_chronicle_date = target_date.isoformat()
            db.flush()

    return {
        "text": text,
        "stats": {k: v for k, v in stats.items() if k != "entries_summary"},
        "entry_id": saved_entry_id,
        "ai_powered": ai_powered,
    }


@router.get("/status")
async def ai_status(
    refresh: bool = False,
    current_user=Depends(get_current_user),
):
    """Return AI provider and agy bridge health status."""
    return await get_ai_status(refresh=refresh)
