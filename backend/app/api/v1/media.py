"""Media upload (photos & videos), EXIF/ISO6709 GPS extraction, AI captions & gallery API."""
import base64
from datetime import datetime, timedelta, timezone
from io import BytesIO
import logging
import math
from pathlib import Path
from typing import Any, Dict, List, Optional
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import ExifTags, Image, ImageOps
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.access import require_logbook
from app.api.v1.auth import get_current_user
from app.database import get_db
from app.models import LogEntry, Media
from app.schemas import MediaItemResponse
from app.services.ai_rate_limit import check_ai_rate_limit
from app.services.ai_service import describe_image_with_ai, process_video_via_bridge
from app.services.media_geo_service import (
    extract_gopro_gpmf_gps,
    interpolate_gps_for_timestamp,
    parse_dji_srt,
)

router = APIRouter()
logger = logging.getLogger(__name__)

# Module-level directory so tests can monkeypatch safely
MEDIA_DIR = Path("./uploads/media")
MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MiB
MAX_VIDEO_BYTES = 50 * 1024 * 1024  # 50 MiB
MAX_SRT_BYTES = 5 * 1024 * 1024  # 5 MiB

_FORMAT_TO_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
_EXT_TO_MIME = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "mp4": "video/mp4",
    "mov": "video/quicktime",
    "webm": "video/webm",
}
_GPS_TAG_ID = next((k for k, v in ExifTags.TAGS.items() if v == "GPSInfo"), 34853)
_DT_ORIG_TAG_ID = next((k for k, v in ExifTags.TAGS.items() if v == "DateTimeOriginal"), 36867)
_MAKE_TAG_ID = next((k for k, v in ExifTags.TAGS.items() if v == "Make"), 271)
_MODEL_TAG_ID = next((k for k, v in ExifTags.TAGS.items() if v == "Model"), 272)


def _ratio_to_float(val: Any) -> Optional[float]:
    try:
        if isinstance(val, tuple) and len(val) == 2:
            denom = float(val[1])
            return float(val[0]) / denom if denom != 0 else None
        res = float(val)
        return res if math.isfinite(res) else None
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _dms_to_decimal(dms: Any, ref: Any) -> Optional[float]:
    if not dms or len(dms) < 3:
        return None
    deg = _ratio_to_float(dms[0])
    minutes = _ratio_to_float(dms[1])
    seconds = _ratio_to_float(dms[2])
    if deg is None or minutes is None or seconds is None:
        return None
    dec = deg + minutes / 60.0 + seconds / 3600.0
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", errors="ignore")
    ref_str = str(ref or "").strip().upper()
    if ref_str in ("S", "W"):
        dec = -dec
    return dec if math.isfinite(dec) else None


def extract_exif_metadata(img: Image.Image) -> Dict[str, Any]:
    """Safely extract GPS coordinates, DateTimeOriginal and camera info from Pillow Image."""
    result: Dict[str, Any] = {
        "gps_latitude": None,
        "gps_longitude": None,
        "taken_at": None,
        "camera": None,
    }
    try:
        exif = img.getexif()
        if not exif:
            return result

        gps_info = None
        if hasattr(exif, "get_ifd"):
            try:
                gps_info = exif.get_ifd(_GPS_TAG_ID)
            except Exception:
                gps_info = None
        if not gps_info and _GPS_TAG_ID in exif:
            raw_gps = exif.get(_GPS_TAG_ID)
            if isinstance(raw_gps, dict):
                gps_info = raw_gps

        if gps_info:
            named_gps = {ExifTags.GPSTAGS.get(k, k): v for k, v in gps_info.items()}
            lat = _dms_to_decimal(named_gps.get("GPSLatitude"), named_gps.get("GPSLatitudeRef"))
            lon = _dms_to_decimal(named_gps.get("GPSLongitude"), named_gps.get("GPSLongitudeRef"))
            if lat is not None and lon is not None and -90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0:
                result["gps_latitude"] = round(lat, 6)
                result["gps_longitude"] = round(lon, 6)

        dt_raw = exif.get(_DT_ORIG_TAG_ID)
        if not dt_raw and hasattr(exif, "get_ifd"):
            try:
                exif_ifd = exif.get_ifd(34665)
                if exif_ifd:
                    dt_raw = exif_ifd.get(_DT_ORIG_TAG_ID)
            except Exception:
                pass
        if dt_raw:
            try:
                dt = datetime.strptime(str(dt_raw).strip(), "%Y:%m:%d %H:%M:%S")
                result["taken_at"] = dt.isoformat()
            except ValueError:
                pass

        make = str(exif.get(_MAKE_TAG_ID) or "").strip()
        model = str(exif.get(_MODEL_TAG_ID) or "").strip()
        cam = f"{make} {model}".strip()
        if cam:
            result["camera"] = cam[:120]
    except Exception as exc:
        logger.debug("EXIF extraction skipped: %s", exc)
    return result


def _detect_video_ext(raw: bytes, filename: str, content_type: str) -> Optional[str]:
    """Validate video container magic bytes (MP4/MOV ftyp or WebM EBML)."""
    fname = (filename or "").lower()
    ctype = (content_type or "").lower()
    if len(raw) >= 12 and raw[4:8] == b"ftyp":
        brand = raw[8:12]
        if brand == b"qt  " or fname.endswith(".mov") or "quicktime" in ctype:
            return "mov"
        return "mp4"
    if len(raw) >= 4 and raw[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    return None


def _parse_iso_naive_utc(raw_ts: Optional[str]) -> Optional[datetime]:
    if not raw_ts:
        return None
    try:
        dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        return None


def _safe_media_path(filename: str) -> Optional[Path]:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    base = MEDIA_DIR.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base):
        return None
    return target


def remove_media_files(media_obj: Media) -> None:
    """Safely remove original media file and thumbnail belonging to a Media row."""
    meta = media_obj.meta or {}
    ext = meta.get("ext")
    if ext:
        p = _safe_media_path(f"{media_obj.id}.{ext}")
        if p and p.exists():
            try:
                p.unlink()
            except OSError:
                pass
    thumb = _safe_media_path(f"{media_obj.id}_thumb.jpg")
    if thumb and thumb.exists():
        try:
            thumb.unlink()
        except OSError:
            pass


def _serialize_media(media_obj: Media, logbook_id: str, *, public: bool = False) -> MediaItemResponse:
    meta = media_obj.meta or {}
    prefix = "/api/v1/media/public" if public else "/api/v1/media"
    return MediaItemResponse(
        id=media_obj.id,
        entry_id=media_obj.entry_id,
        logbook_id=logbook_id,
        type=media_obj.type,
        url=f"{prefix}/{media_obj.id}/file",
        thumbnail_url=f"{prefix}/{media_obj.id}/thumb",
        file_size=media_obj.file_size,
        gps_latitude=media_obj.gps_latitude,
        gps_longitude=media_obj.gps_longitude,
        gps_source=meta.get("gps_source"),
        altitude_m=meta.get("altitude_m"),
        caption=meta.get("caption"),
        taken_at=meta.get("taken_at"),
        camera=meta.get("camera"),
        duration_s=meta.get("duration_s"),
        ai_captioned=bool(meta.get("ai_captioned", False)),
        created_at=media_obj.created_at,
    )


@router.post("/upload", response_model=MediaItemResponse, status_code=201)
async def upload_media(
    file: UploadFile = File(...),
    logbook_id: UUID = Form(...),
    entry_id: Optional[UUID] = Form(None),
    caption: Optional[str] = Form(None),
    auto_caption: bool = Form(False),
    taken_at_hint: Optional[str] = Form(None),
    srt_file: Optional[UploadFile] = File(None),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    if logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Logbook is closed")

    filename = file.filename or ""
    content_type = (file.content_type or "").lower()
    is_video_hint = content_type.startswith("video/") or filename.lower().endswith((".mp4", ".mov", ".webm"))
    max_bytes = MAX_VIDEO_BYTES if is_video_hint else MAX_IMAGE_BYTES

    chunks = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            limit_mb = max_bytes // (1024 * 1024)
            raise HTTPException(status_code=413, detail=f"File is too large (max {limit_mb} MB)")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")

    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
    video_ext = _detect_video_ext(raw, filename, content_type)
    media_type = "photo"
    ext = ""
    meta_extracted: Dict[str, Any] = {
        "gps_latitude": None,
        "gps_longitude": None,
        "taken_at": None,
        "camera": None,
    }
    duration_s: Optional[float] = None
    thumb_bytes: Optional[bytes] = None
    gps_source: Optional[str] = None
    altitude_m: Optional[float] = None
    drone_points_count: Optional[int] = None

    if video_ext is not None:
        media_type = "video"
        ext = video_ext
        try:
            v_info = await process_video_via_bridge(raw, filename or f"video.{ext}")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            logger.warning("Video processing failed: %s", exc)
            raise HTTPException(status_code=503, detail="Zpracování videa je dočasně nedostupné")
        meta_extracted = {
            "gps_latitude": v_info.get("gps_latitude"),
            "gps_longitude": v_info.get("gps_longitude"),
            "taken_at": v_info.get("taken_at"),
            "camera": v_info.get("camera"),
        }
        if meta_extracted.get("gps_latitude") is not None and meta_extracted.get("gps_longitude") is not None:
            gps_source = "iso6709"
        duration_s = v_info.get("duration_s")
        tb64 = v_info.get("thumbnail_base64")
        if isinstance(tb64, str) and tb64:
            try:
                thumb_bytes = base64.b64decode(tb64)
            except Exception:
                thumb_bytes = None
    else:
        if is_video_hint:
            raise HTTPException(status_code=400, detail="Unsupported or invalid video format (MP4, MOV, WEBM only)")
        try:
            img = Image.open(BytesIO(raw))
            fmt = (img.format or "").upper()
            if fmt not in _FORMAT_TO_EXT:
                raise HTTPException(status_code=400, detail="Unsupported media format (JPEG, PNG, WEBP, MP4, MOV, WEBM only)")
            img.load()
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=400, detail="Invalid or corrupted image file")

        ext = _FORMAT_TO_EXT[fmt]
        meta_extracted = extract_exif_metadata(img)
        if meta_extracted.get("gps_latitude") is not None and meta_extracted.get("gps_longitude") is not None:
            gps_source = "exif"
        try:
            oriented = ImageOps.exif_transpose(img)
            if oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            oriented.thumbnail((640, 640))
            buf = BytesIO()
            oriented.save(buf, format="JPEG", quality=82)
            thumb_bytes = buf.getvalue()
        except Exception as exc:
            logger.warning("Thumbnail generation failed: %s", exc)
            thumb_bytes = raw if ext == "jpg" else None

    # Optional DJI .SRT sidecar telemetry
    if srt_file is not None:
        srt_raw = await srt_file.read(MAX_SRT_BYTES + 1)
        if len(srt_raw) > MAX_SRT_BYTES:
            raise HTTPException(status_code=413, detail="SRT file is too large (max 5 MB)")
        srt_meta = parse_dji_srt(srt_raw)
        if srt_meta:
            if srt_meta.get("points_count"):
                drone_points_count = int(srt_meta["points_count"])
            if srt_meta.get("altitude_m") is not None:
                altitude_m = float(srt_meta["altitude_m"])
            if not meta_extracted.get("taken_at") and srt_meta.get("taken_at"):
                meta_extracted["taken_at"] = srt_meta["taken_at"]
            if (
                meta_extracted.get("gps_latitude") is None
                and srt_meta.get("gps_latitude") is not None
                and srt_meta.get("gps_longitude") is not None
            ):
                meta_extracted["gps_latitude"] = srt_meta["gps_latitude"]
                meta_extracted["gps_longitude"] = srt_meta["gps_longitude"]
                gps_source = "dji_srt"

    # Optional GoPro GPMF binary telemetry inside MP4/MOV
    if media_type == "video" and meta_extracted.get("gps_latitude") is None:
        gpmf_meta = extract_gopro_gpmf_gps(raw)
        if gpmf_meta:
            if gpmf_meta.get("gps_latitude") is not None and gpmf_meta.get("gps_longitude") is not None:
                meta_extracted["gps_latitude"] = gpmf_meta["gps_latitude"]
                meta_extracted["gps_longitude"] = gpmf_meta["gps_longitude"]
                gps_source = "gopro_gpmf"
            if altitude_m is None and gpmf_meta.get("altitude_m") is not None:
                altitude_m = float(gpmf_meta["altitude_m"])
            if not meta_extracted.get("taken_at") and gpmf_meta.get("taken_at"):
                meta_extracted["taken_at"] = gpmf_meta["taken_at"]

    # Fallback timestamp from client file.lastModified when camera stripped EXIF time
    hint_dt = _parse_iso_naive_utc(taken_at_hint)
    if not meta_extracted.get("taken_at") and hint_dt is not None:
        meta_extracted["taken_at"] = hint_dt.isoformat()

    # Time-matching GPS fallback against vessel track when media has no embedded GPS
    match_dt = _parse_iso_naive_utc(meta_extracted.get("taken_at"))
    if (
        meta_extracted.get("gps_latitude") is None
        and logbook.vessel_id
        and match_dt is not None
    ):
        i_lat, i_lon, i_src = interpolate_gps_for_timestamp(db, str(logbook.vessel_id), match_dt)
        if i_lat is not None and i_lon is not None:
            meta_extracted["gps_latitude"] = i_lat
            meta_extracted["gps_longitude"] = i_lon
            gps_source = i_src

    final_caption = (caption or "").strip()[:255] or None
    ai_captioned = False
    if auto_caption and not final_caption and thumb_bytes:
        check_ai_rate_limit(str(current_user.id), bucket="general")
        ctx_parts = [f"Typ: {'video' if media_type == 'video' else 'fotografie'}"]
        if meta_extracted.get("taken_at"):
            ctx_parts.append(f"Čas: {meta_extracted['taken_at']}")
        if meta_extracted.get("gps_latitude") is not None and meta_extracted.get("gps_longitude") is not None:
            ctx_parts.append(f"GPS: {meta_extracted['gps_latitude']}, {meta_extracted['gps_longitude']}")
        ai_cap = await describe_image_with_ai(thumb_bytes, "image/jpeg", context="; ".join(ctx_parts))
        if ai_cap:
            final_caption = ai_cap[:255]
            ai_captioned = True

    taken_dt = _parse_iso_naive_utc(meta_extracted.get("taken_at")) or now_utc

    # Resolve target LogEntry: explicit -> nearest ±60 min -> create new entry
    target_entry: Optional[LogEntry] = None
    if entry_id is not None:
        target_entry = db.get(LogEntry, str(entry_id))
        if target_entry is None:
            raise HTTPException(status_code=404, detail="Target log entry not found")
        if target_entry.logbook_id != logbook.id:
            raise HTTPException(status_code=403, detail="Entry does not belong to this logbook")
    else:
        window_start = taken_dt - timedelta(minutes=60)
        window_end = taken_dt + timedelta(minutes=60)
        candidates = db.execute(
            select(LogEntry).where(
                LogEntry.logbook_id == logbook.id,
                LogEntry.timestamp >= window_start,
                LogEntry.timestamp <= window_end,
            )
        ).scalars().all()
        if candidates:
            target_entry = min(candidates, key=lambda e: abs((e.timestamp - taken_dt).total_seconds()))
        else:
            default_note = "🎬 Připnuté video" if media_type == "video" else "📸 Připnutá fotografie"
            target_entry = LogEntry(
                logbook_id=logbook.id,
                timestamp=taken_dt,
                latitude=meta_extracted["gps_latitude"],
                longitude=meta_extracted["gps_longitude"],
                notes=final_caption or default_note,
                category="navigation",
                created_at=now_utc,
            )
            db.add(target_entry)
            db.flush()

    media_id = str(uuid.uuid4())
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    orig_path = _safe_media_path(f"{media_id}.{ext}")
    thumb_path = _safe_media_path(f"{media_id}_thumb.jpg")
    if orig_path is None or thumb_path is None:
        raise HTTPException(status_code=500, detail="Media storage error")

    orig_path.write_bytes(raw)
    if thumb_bytes:
        thumb_path.write_bytes(thumb_bytes)

    media_obj = Media(
        id=media_id,
        entry_id=target_entry.id,
        type=media_type,
        url=f"/api/v1/media/{media_id}/file",
        thumbnail_url=f"/api/v1/media/{media_id}/thumb",
        file_size=len(raw),
        gps_latitude=meta_extracted["gps_latitude"],
        gps_longitude=meta_extracted["gps_longitude"],
        meta={
            "caption": final_caption,
            "ai_captioned": ai_captioned,
            "taken_at": meta_extracted["taken_at"],
            "camera": meta_extracted["camera"],
            "duration_s": duration_s,
            "gps_source": gps_source,
            "altitude_m": altitude_m,
            "drone_points_count": drone_points_count,
            "ext": ext,
            "logbook_id": logbook.id,
        },
        created_at=now_utc,
    )
    db.add(media_obj)
    db.flush()
    return _serialize_media(media_obj, logbook.id, public=False)


@router.post("/{media_id}/describe", response_model=MediaItemResponse)
async def describe_media(
    media_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    logbook = require_logbook(db, entry.logbook_id, current_user)
    if logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Logbook is closed")

    check_ai_rate_limit(str(current_user.id), bucket="general")
    thumb_path = _safe_media_path(f"{m.id}_thumb.jpg")
    if thumb_path is None or not thumb_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail unavailable for AI description")

    meta = dict(m.meta or {})
    ctx_parts = [f"Typ: {'video' if m.type == 'video' else 'fotografie'}"]
    if meta.get("taken_at"):
        ctx_parts.append(f"Čas: {meta['taken_at']}")
    if m.gps_latitude is not None and m.gps_longitude is not None:
        ctx_parts.append(f"GPS: {m.gps_latitude}, {m.gps_longitude}")

    ai_cap = await describe_image_with_ai(thumb_path.read_bytes(), "image/jpeg", context="; ".join(ctx_parts))
    if not ai_cap:
        raise HTTPException(status_code=503, detail="AI popis je dočasně nedostupný")

    meta["caption"] = ai_cap[:255]
    meta["ai_captioned"] = True
    m.meta = meta
    flag_modified(m, "meta")
    db.flush()
    return _serialize_media(m, logbook.id, public=False)


@router.get("/logbook/{logbook_id}", response_model=List[MediaItemResponse])
def list_logbook_media(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    rows = db.execute(
        select(Media)
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == logbook.id)
        .order_by(Media.created_at.desc())
    ).scalars().all()
    return [_serialize_media(m, logbook.id, public=False) for m in rows]


@router.get("/public/logbook/{logbook_id}", response_model=List[MediaItemResponse])
def list_public_logbook_media(logbook_id: UUID, db: Session = Depends(get_db)):
    logbook = require_logbook(db, logbook_id, public=True)
    rows = db.execute(
        select(Media)
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == logbook.id)
        .order_by(Media.created_at.desc())
    ).scalars().all()
    return [_serialize_media(m, logbook.id, public=True) for m in rows]


def _serve_media_file(media_obj: Media, *, thumb: bool = False) -> FileResponse:
    meta = media_obj.meta or {}
    if thumb:
        path = _safe_media_path(f"{media_obj.id}_thumb.jpg")
        mime = "image/jpeg"
    else:
        ext = str(meta.get("ext") or "jpg").lower()
        path = _safe_media_path(f"{media_obj.id}.{ext}")
        mime = _EXT_TO_MIME.get(ext, "application/octet-stream")
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="Media file not found")
    return FileResponse(path, media_type=mime, headers={"X-Content-Type-Options": "nosniff"})


@router.get("/{media_id}/file")
def get_media_file(
    media_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    require_logbook(db, entry.logbook_id, current_user)
    return _serve_media_file(m, thumb=False)


@router.get("/{media_id}/thumb")
def get_media_thumb(
    media_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    require_logbook(db, entry.logbook_id, current_user)
    return _serve_media_file(m, thumb=True)


@router.get("/public/{media_id}/file")
def get_public_media_file(media_id: UUID, db: Session = Depends(get_db)):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    require_logbook(db, entry.logbook_id, public=True)
    return _serve_media_file(m, thumb=False)


@router.get("/public/{media_id}/thumb")
def get_public_media_thumb(media_id: UUID, db: Session = Depends(get_db)):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    require_logbook(db, entry.logbook_id, public=True)
    return _serve_media_file(m, thumb=True)


@router.delete("/{media_id}")
def delete_media(
    media_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    m = db.get(Media, str(media_id))
    if not m:
        raise HTTPException(status_code=404, detail="Media not found")
    entry = db.get(LogEntry, m.entry_id)
    if not entry:
        raise HTTPException(status_code=404, detail="Parent entry not found")
    logbook = require_logbook(db, entry.logbook_id, current_user)
    if entry.is_locked or logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Entry is locked")
    remove_media_files(m)
    db.delete(m)
    db.flush()
    return {"status": "deleted"}
