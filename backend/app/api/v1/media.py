"""Media upload, EXIF GPS extraction, automatic log entry pinning & gallery API."""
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

from app.access import require_logbook
from app.api.v1.auth import get_current_user
from app.database import get_db
from app.models import LogEntry, Logbook, Media
from app.schemas import MediaItemResponse

router = APIRouter()
logger = logging.getLogger(__name__)

# Module-level directory so tests can monkeypatch safely
MEDIA_DIR = Path("./uploads/media")
MAX_IMAGE_BYTES = 15 * 1024 * 1024  # 15 MiB

_FORMAT_TO_EXT = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp"}
_EXT_TO_MIME = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "webp": "image/webp"}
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

        # GPS IFD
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

        # Capture timestamp
        dt_raw = exif.get(_DT_ORIG_TAG_ID)
        if not dt_raw and hasattr(exif, "get_ifd"):
            try:
                exif_ifd = exif.get_ifd(34665)  # ExifOffset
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


def _safe_media_path(filename: str) -> Optional[Path]:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    base = MEDIA_DIR.resolve()
    target = (base / filename).resolve()
    if not target.is_relative_to(base):
        return None
    return target


def remove_media_files(media_obj: Media) -> None:
    """Safely remove original image and thumbnail files belonging to a Media row."""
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
        caption=meta.get("caption"),
        taken_at=meta.get("taken_at"),
        camera=meta.get("camera"),
        created_at=media_obj.created_at,
    )


@router.post("/upload", response_model=MediaItemResponse, status_code=201)
async def upload_photo(
    file: UploadFile = File(...),
    logbook_id: UUID = Form(...),
    entry_id: Optional[UUID] = Form(None),
    caption: Optional[str] = Form(None),
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    if logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Logbook is closed")

    chunks = []
    total = 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image file is too large (max 15 MB)")
        chunks.append(chunk)
    raw = b"".join(chunks)
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")

    try:
        img = Image.open(BytesIO(raw))
        fmt = (img.format or "").upper()
        if fmt not in _FORMAT_TO_EXT:
            raise HTTPException(status_code=400, detail="Unsupported image format (JPEG, PNG, WEBP only)")
        img.load()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid or corrupted image file")

    ext = _FORMAT_TO_EXT[fmt]
    exif_meta = extract_exif_metadata(img)
    now_utc = datetime.now(timezone.utc).replace(tzinfo=None)

    taken_dt = now_utc
    if exif_meta["taken_at"]:
        try:
            taken_dt = datetime.fromisoformat(exif_meta["taken_at"])
        except ValueError:
            taken_dt = now_utc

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
            note_text = (caption or "").strip() or "📸 Připnutá fotografie"
            target_entry = LogEntry(
                logbook_id=logbook.id,
                timestamp=taken_dt,
                latitude=exif_meta["gps_latitude"],
                longitude=exif_meta["gps_longitude"],
                notes=note_text,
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
    try:
        oriented = ImageOps.exif_transpose(img)
        if oriented.mode not in ("RGB", "L"):
            oriented = oriented.convert("RGB")
        oriented.thumbnail((480, 480))
        oriented.save(thumb_path, format="JPEG", quality=82)
    except Exception as exc:
        logger.warning("Thumbnail generation failed: %s", exc)
        thumb_path.write_bytes(raw)

    media_obj = Media(
        id=media_id,
        entry_id=target_entry.id,
        type="photo",
        url=f"/api/v1/media/{media_id}/file",
        thumbnail_url=f"/api/v1/media/{media_id}/thumb",
        file_size=len(raw),
        gps_latitude=exif_meta["gps_latitude"],
        gps_longitude=exif_meta["gps_longitude"],
        meta={
            "caption": (caption or "").strip()[:255] or None,
            "taken_at": exif_meta["taken_at"],
            "camera": exif_meta["camera"],
            "ext": ext,
            "logbook_id": logbook.id,
        },
        created_at=now_utc,
    )
    db.add(media_obj)
    db.flush()
    return _serialize_media(media_obj, logbook.id, public=False)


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
