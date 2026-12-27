"""Njořðr AI Content Studio API: social drafts, SSRF-safe webhook publishing, MP4 recap video."""
import base64
from datetime import datetime, timezone
from io import BytesIO
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import uuid
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
import httpx
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.access import require_logbook
from app.api.v1.auth import get_current_user
from app.config import settings
from app.database import get_db
from app.models import GpsPoint, LogEntry, Logbook, Media, SocialDraft, User
from app.schemas import (
    SocialDraftGenerateRequest,
    SocialDraftResponse,
    SocialDraftUpdate,
    VideoRecapRequest,
)
from app.services.ai_rate_limit import check_ai_rate_limit
from app.services.ai_service import generate_social_draft_content, render_recap_video_via_bridge
from app.services.slug_service import is_safe_public_webhook_url
from app.services.tracking_service import haversine_meters

router = APIRouter()
logger = logging.getLogger(__name__)

# Module-level directory so tests can monkeypatch safely
MEDIA_DIR = Path("./uploads/media")

_ALLOWED_DRAFT_STATUSES = frozenset({"draft", "ready", "published", "archived"})
_ASPECT_SIZES: Dict[str, Tuple[int, int]] = {
    "16:9": (1280, 720),
    "9:16": (720, 1280),
}
_FONT_BOLD_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)
_FONT_REG_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)
_MAX_RECAP_BYTES = 80 * 1024 * 1024


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _safe_recap_path(filename: str) -> Optional[Path]:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    base = (MEDIA_DIR / "recaps").resolve()
    target = (base / filename).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def _safe_source_media_path(filename: str) -> Optional[Path]:
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    base = MEDIA_DIR.resolve()
    target = (base / filename).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    return target


def _draft_to_response(draft: SocialDraft) -> Dict[str, Any]:
    return {
        "id": draft.id,
        "logbook_id": draft.logbook_id,
        "user_id": draft.user_id,
        "channel": draft.channel,
        "title": draft.title,
        "body": draft.body,
        "hashtags": draft.hashtags if isinstance(draft.hashtags, list) else [],
        "status": draft.status or "draft",
        "media_ids": draft.media_ids if isinstance(draft.media_ids, list) else [],
        "video_filename": draft.video_filename,
        "video_aspect": draft.video_aspect,
        "video_url": f"/api/v1/studio/recap/{draft.id}/video" if draft.video_filename else None,
        "ai_powered": bool(draft.ai_powered),
        "webhook_sent_at": draft.webhook_sent_at,
        "created_at": draft.created_at,
        "updated_at": draft.updated_at,
    }


def _compute_logbook_stats_and_summary(db: Session, logbook: Logbook) -> Tuple[Dict[str, Any], str]:
    sea_m = 0.0
    ashore_m = 0.0
    if logbook.vessel_id and logbook.started_at:
        end_dt = logbook.ended_at or _utcnow_naive()
        pts = db.execute(
            select(GpsPoint)
            .where(
                GpsPoint.vessel_id == logbook.vessel_id,
                GpsPoint.timestamp >= logbook.started_at,
                GpsPoint.timestamp <= end_dt,
            )
            .order_by(GpsPoint.timestamp)
        ).scalars().all()
        for i in range(1, len(pts)):
            p_prev, p_cur = pts[i - 1], pts[i]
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

    entries = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == logbook.id)
        .order_by(LogEntry.timestamp.desc())
        .limit(30)
    ).scalars().all()
    entries_count = db.execute(
        select(func.count(LogEntry.id)).where(LogEntry.logbook_id == logbook.id)
    ).scalar() or 0
    media_count = db.execute(
        select(func.count(Media.id))
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == logbook.id)
    ).scalar() or 0

    lines: List[str] = []
    for e in reversed(entries):
        note = (e.notes or "").strip().replace("\n", " ")[:180]
        if note:
            ts_str = e.timestamp.strftime("%d.%m. %H:%M") if e.timestamp else ""
            lines.append(f"[{ts_str}] {note}".strip())

    stats = {
        "sea_distance_nm": round(sea_m / 1852.0, 2),
        "ashore_distance_km": round(ashore_m / 1000.0, 2),
        "entries_count": int(entries_count),
        "media_count": int(media_count),
        "voyage_from": logbook.voyage_from,
        "voyage_to": logbook.voyage_to,
    }
    return stats, "\n".join(lines[:15])


def _logbook_owner_handle(db: Session, logbook: Logbook, fallback_user: User) -> str:
    if logbook.vessel and logbook.vessel.owner and logbook.vessel.owner.handle:
        return logbook.vessel.owner.handle
    return fallback_user.handle or fallback_user.username


def _public_voyage_url(handle: str, logbook: Logbook) -> str:
    base = settings.APP_PUBLIC_URL.rstrip("/")
    slug_or_id = logbook.slug or logbook.id
    return f"{base}/@{handle}/{slug_or_id}"


def _load_font(size: int, *, bold: bool = False):
    candidates = _FONT_BOLD_CANDIDATES if bold else _FONT_REG_CANDIDATES
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _img_to_jpeg_b64(img: Image.Image) -> str:
    buf = BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _render_text_slide(
    size: Tuple[int, int],
    *,
    eyebrow: str,
    title: str,
    subtitle: str,
    stats_text: str,
    footer: str,
) -> str:
    w, h = size
    img = Image.new("RGB", (w, h), color="#0b1220")
    draw = ImageDraw.Draw(img)

    # Subtle marine accent bar
    pad = max(48, w // 14)
    draw.rectangle([pad, pad, pad + 96, pad + 8], fill="#38bdf8")

    font_eye = _load_font(max(20, min(w, h) // 28), bold=True)
    font_title = _load_font(max(34, min(w, h) // 13), bold=True)
    font_sub = _load_font(max(22, min(w, h) // 24), bold=False)
    font_stats = _load_font(max(22, min(w, h) // 25), bold=True)
    font_footer = _load_font(max(18, min(w, h) // 32), bold=False)

    y = pad + 40
    draw.text((pad, y), eyebrow, fill="#7dd3fc", font=font_eye)
    y += max(42, h // 14)

    # Simple word wrap for title
    max_chars = max(14, int((w - 2 * pad) / max(18, min(w, h) // 23)))
    words = (title or "Plavba").split()
    lines: List[str] = []
    cur = ""
    for word in words:
        cand = f"{cur} {word}".strip()
        if len(cand) <= max_chars or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    for line in lines[:3]:
        draw.text((pad, y), line, fill="#f8fafc", font=font_title)
        y += max(48, min(w, h) // 10)

    if subtitle:
        y += 14
        draw.text((pad, y), subtitle[:80], fill="#cbd5e1", font=font_sub)
        y += max(40, h // 16)

    if stats_text:
        y += 16
        draw.text((pad, y), stats_text[:90], fill="#38bdf8", font=font_stats)

    draw.line([pad, h - pad - 44, w - pad, h - pad - 44], fill="#1e293b", width=2)
    draw.text((pad, h - pad - 28), footer[:90], fill="#94a3b8", font=font_footer)
    return _img_to_jpeg_b64(img)


def _fit_media_slide(raw_bytes: bytes, size: Tuple[int, int]) -> Optional[str]:
    try:
        with Image.open(BytesIO(raw_bytes)) as src:
            src = ImageOps.exif_transpose(src).convert("RGB")
            fitted = ImageOps.fit(src, size, method=Image.Resampling.LANCZOS)
            return _img_to_jpeg_b64(fitted)
    except Exception:
        return None


@router.get("/logbook/{logbook_id}/drafts", response_model=List[SocialDraftResponse])
def list_logbook_drafts(
    logbook_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_logbook(db, logbook_id, current_user)
    drafts = db.execute(
        select(SocialDraft)
        .where(SocialDraft.logbook_id == str(logbook_id))
        .order_by(SocialDraft.created_at.desc())
    ).scalars().all()
    return [_draft_to_response(d) for d in drafts]


@router.post("/logbook/{logbook_id}/generate", response_model=SocialDraftResponse, status_code=201)
async def generate_draft(
    logbook_id: UUID,
    data: SocialDraftGenerateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    check_ai_rate_limit(str(current_user.id), bucket="general")

    stats, entries_summary = _compute_logbook_stats_and_summary(db, logbook)
    handle = _logbook_owner_handle(db, logbook, current_user)
    public_url = _public_voyage_url(handle, logbook)
    vessel_name = logbook.vessel.name if logbook.vessel else (logbook.vessel_name or "Plavidlo")

    generated = await generate_social_draft_content(
        channel=data.channel,
        vessel_name=vessel_name,
        voyage_title=logbook.title,
        stats=stats,
        entries_summary=entries_summary,
        public_url=public_url,
        language=data.language,
    )

    draft = SocialDraft(
        logbook_id=logbook.id,
        user_id=str(current_user.id),
        channel=data.channel,
        title=generated["title"],
        body=generated["body"],
        hashtags=generated["hashtags"],
        status="draft",
        ai_powered=bool(generated.get("ai_powered", False)),
    )
    db.add(draft)
    db.flush()
    db.refresh(draft)
    return _draft_to_response(draft)


@router.put("/drafts/{draft_id}", response_model=SocialDraftResponse)
def update_draft(
    draft_id: UUID,
    data: SocialDraftUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    draft = db.get(SocialDraft, str(draft_id))
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    require_logbook(db, draft.logbook_id, current_user, owner_only=True)

    fields_set = data.model_fields_set
    if "title" in fields_set:
        draft.title = data.title
    if "body" in fields_set:
        draft.body = data.body
    if "hashtags" in fields_set:
        draft.hashtags = [str(t).strip() for t in (data.hashtags or []) if str(t).strip()]
    if "status" in fields_set and data.status is not None:
        st = data.status.strip().lower()
        if st not in _ALLOWED_DRAFT_STATUSES:
            raise HTTPException(status_code=400, detail="Neplatný stav draftu.")
        draft.status = st

    draft.updated_at = _utcnow_naive()
    db.flush()
    db.refresh(draft)
    return _draft_to_response(draft)


@router.delete("/drafts/{draft_id}")
def delete_draft(
    draft_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    draft = db.get(SocialDraft, str(draft_id))
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    require_logbook(db, draft.logbook_id, current_user, owner_only=True)

    if draft.video_filename:
        video_path = _safe_recap_path(draft.video_filename)
        if video_path is not None and video_path.exists():
            try:
                video_path.unlink()
            except OSError as exc:
                logger.warning("Failed to remove recap video %s: %s", video_path, exc)

    db.delete(draft)
    db.flush()
    return {"status": "deleted"}


@router.post("/drafts/{draft_id}/publish-webhook")
async def publish_draft_webhook(
    draft_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    draft = db.get(SocialDraft, str(draft_id))
    if draft is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    logbook = require_logbook(db, draft.logbook_id, current_user, owner_only=True)

    social_links = current_user.social_links if isinstance(current_user.social_links, dict) else {}
    webhook_url = str(social_links.get("webhook_url") or "").strip()
    if not webhook_url:
        raise HTTPException(status_code=400, detail="Nejprve nastavte webhook_url ve svém profilu.")

    if not is_safe_public_webhook_url(webhook_url):
        raise HTTPException(status_code=400, detail="Webhook URL je blokována bezpečnostní kontrolou (SSRF).")

    handle = _logbook_owner_handle(db, logbook, current_user)
    payload = {
        "event": "social_draft.publish",
        "channel": draft.channel,
        "title": draft.title or logbook.title,
        "body": draft.body or "",
        "hashtags": draft.hashtags if isinstance(draft.hashtags, list) else [],
        "voyage_url": _public_voyage_url(handle, logbook),
        "author_handle": handle,
    }

    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=False) as client:
            resp = await client.post(webhook_url, json=payload)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Webhook se nepodařilo doručit: {type(exc).__name__}")

    if resp.status_code < 200 or resp.status_code >= 300:
        raise HTTPException(status_code=502, detail=f"Webhook vrátil chybu HTTP {resp.status_code}")

    draft.webhook_sent_at = _utcnow_naive()
    draft.status = "published"
    draft.updated_at = _utcnow_naive()
    db.flush()
    db.refresh(draft)
    return {"status": "published", "webhook_status": resp.status_code, "draft": _draft_to_response(draft)}


@router.post("/logbook/{logbook_id}/render-video", response_model=SocialDraftResponse, status_code=201)
async def render_video_recap(
    logbook_id: UUID,
    data: VideoRecapRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user, owner_only=True)
    aspect = (data.aspect or "16:9").strip()
    if aspect not in _ASPECT_SIZES:
        raise HTTPException(status_code=400, detail="Nepodporovaný poměr stran (povoleno: 16:9, 9:16).")
    size = _ASPECT_SIZES[aspect]

    stats, _summary = _compute_logbook_stats_and_summary(db, logbook)
    handle = _logbook_owner_handle(db, logbook, current_user)
    vessel_name = logbook.vessel.name if logbook.vessel else (logbook.vessel_name or "Plavidlo")
    route_str = (
        f"{logbook.voyage_from} → {logbook.voyage_to}"
        if (logbook.voyage_from and logbook.voyage_to)
        else (logbook.voyage_from or logbook.voyage_to or vessel_name)
    )
    stats_line = f"{stats['sea_distance_nm']:.1f} NM"
    if stats["ashore_distance_km"] > 0:
        stats_line += f"  •  {stats['ashore_distance_km']:.1f} km souš"

    slides: List[Dict[str, Any]] = [
        {
            "image_base64": _render_text_slide(
                size,
                eyebrow=vessel_name.upper(),
                title=logbook.title,
                subtitle=route_str,
                stats_text=stats_line,
                footer=f"denik.namornici.online/@{handle}",
            ),
            "duration_s": float(data.slide_duration_s),
        }
    ]

    media_q = (
        select(Media)
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == logbook.id)
    )
    if data.media_ids:
        wanted = [str(mid) for mid in data.media_ids[:8]]
        media_q = media_q.where(Media.id.in_(wanted))
    media_rows = db.execute(media_q.order_by(Media.created_at.asc()).limit(8)).scalars().all()

    used_media_ids: List[str] = []
    for m in media_rows:
        thumb_path = _safe_source_media_path(f"{m.id}_thumb.jpg")
        b64 = None
        if thumb_path is not None and thumb_path.exists():
            b64 = _fit_media_slide(thumb_path.read_bytes(), size)
        if b64 is None:
            meta = m.meta or {}
            ext = str(meta.get("ext") or "jpg").lower()
            if ext in ("jpg", "jpeg", "png", "webp"):
                full_path = _safe_source_media_path(f"{m.id}.{ext}")
                if full_path is not None and full_path.exists():
                    b64 = _fit_media_slide(full_path.read_bytes(), size)
        if b64 is not None:
            slides.append({"image_base64": b64, "duration_s": float(data.slide_duration_s)})
            used_media_ids.append(m.id)

    slug_or_id = logbook.slug or logbook.id
    slides.append({
        "image_base64": _render_text_slide(
            size,
            eyebrow="SOUHRN CESTY",
            title=logbook.title,
            subtitle=f"{stats['entries_count']} zápisů  •  {stats['media_count']} médií",
            stats_text=stats_line,
            footer=f"denik.namornici.online/@{handle}/{slug_or_id}",
        ),
        "duration_s": float(data.slide_duration_s),
    })

    try:
        bridge_res = await render_recap_video_via_bridge({
            "aspect": aspect,
            "slides": slides,
        })
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc))

    video_b64 = bridge_res.get("video_base64")
    if not isinstance(video_b64, str) or not video_b64.strip():
        raise HTTPException(status_code=502, detail="Video renderer nevrátil data videa.")
    try:
        video_bytes = base64.b64decode(video_b64, validate=False)
    except Exception:
        raise HTTPException(status_code=502, detail="Video renderer vrátil poškozený výstup.")
    if not video_bytes or len(video_bytes) > _MAX_RECAP_BYTES:
        raise HTTPException(status_code=502, detail="Vygenerované video má neplatnou velikost.")

    draft_id = str(uuid.uuid4())
    filename = f"{draft_id}.mp4"
    recap_dir = (MEDIA_DIR / "recaps").resolve()
    recap_dir.mkdir(parents=True, exist_ok=True)
    out_path = _safe_recap_path(filename)
    if out_path is None:
        raise HTTPException(status_code=500, detail="Nepodařilo se uložit video soubor.")
    out_path.write_bytes(video_bytes)

    draft = SocialDraft(
        id=draft_id,
        logbook_id=logbook.id,
        user_id=str(current_user.id),
        channel="video_recap",
        title=f"Video recap: {logbook.title}",
        body=f"Automatický video sestřih cesty {route_str} ({stats_line}, {len(used_media_ids)} záběrů).",
        hashtags=["#namornici", "#lodnidenik", "#recap"],
        status="ready",
        media_ids=used_media_ids,
        video_filename=filename,
        video_aspect=aspect,
        ai_powered=False,
    )
    db.add(draft)
    db.flush()
    db.refresh(draft)
    return _draft_to_response(draft)


@router.get("/recap/{draft_id}/video")
def download_recap_video(
    draft_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    draft = db.get(SocialDraft, str(draft_id))
    if draft is None or not draft.video_filename:
        raise HTTPException(status_code=404, detail="Video recap not found")
    require_logbook(db, draft.logbook_id, current_user)
    path = _safe_recap_path(draft.video_filename)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="Video file not found")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=draft.video_filename,
        headers={"X-Content-Type-Options": "nosniff"},
    )
