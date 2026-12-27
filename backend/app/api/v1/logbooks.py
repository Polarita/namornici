"""Logbook routes."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select, delete, update, or_, and_

from app.database import get_db
from app.models import (
    Logbook, Vessel, User, CrewMember, WatchSchedule, GalleyDuty,
    AisTarget, GeofenceZone, AnchorLog, VoyageDocument, LogEntry, Media, SocialDraft,
)
from app.schemas import LogbookCreate, LogbookUpdate, LogbookResponse
from app.api.v1.auth import get_current_user
from app.access import require_logbook, require_vessel, accessible_vessel_ids
from app.services.slug_service import ensure_unique_logbook_slug, validate_http_url

router = APIRouter()

_ALLOWED_VISIBILITY = frozenset({"public", "unlisted", "private"})
_ALLOWED_VOYAGE_TYPES = frozenset({"sailing", "travel"})


def _normalize_visibility(visibility: str | None, is_public: bool | None) -> tuple[str, bool]:
    if visibility is not None:
        vis = visibility.strip().lower()
        if vis not in _ALLOWED_VISIBILITY:
            raise HTTPException(status_code=400, detail="Neplatná viditelnost (public, unlisted, private).")
        return vis, (vis == "public")
    if is_public is False:
        return "private", False
    return "public", True


def _normalize_voyage_type(voyage_type: str | None) -> str:
    if voyage_type is None or not voyage_type.strip():
        return "sailing"
    vt = voyage_type.strip().lower()
    if vt not in _ALLOWED_VOYAGE_TYPES:
        raise HTTPException(status_code=400, detail="Neplatný typ cesty (sailing, travel).")
    return vt


def _normalize_youtube_urls(urls: list[str] | None) -> list[str] | None:
    if urls is None:
        return None
    if len(urls) > 20:
        raise HTTPException(status_code=400, detail="Maximálně 20 YouTube URL.")
    cleaned = []
    for raw in urls:
        val = (raw or "").strip()
        if not val:
            continue
        try:
            cleaned.append(validate_http_url(val))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Neplatná video URL: {exc}")
    return cleaned or None


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("", response_model=list[LogbookResponse])
def list_logbooks(
    vessel_id: UUID = None,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if vessel_id:
        require_vessel(db, vessel_id, current_user)
        query = select(Logbook).where(Logbook.vessel_id == str(vessel_id))
    else:
        ids = accessible_vessel_ids(db, current_user)
        if not ids:
            return []
        query = select(Logbook).where(Logbook.vessel_id.in_(ids))
    return db.execute(query.order_by(Logbook.created_at.desc())).scalars().all()


@router.post("", response_model=LogbookResponse, status_code=201)
def create_logbook(
    data: LogbookCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    dump = data.model_dump()
    vessel_id = dump.get("vessel_id")

    if vessel_id:
        vessel = require_vessel(db, vessel_id, current_user, owner_only=True)
        dump["vessel_id"] = vessel.id
        dump["vessel_name"] = vessel.name
    else:
        first_vessel = db.query(Vessel).filter(Vessel.owner_id == str(current_user.id)).first()
        if not first_vessel:
            raise HTTPException(400, "Create an owned vessel before creating a logbook")
        dump["vessel_id"] = first_vessel.id
        dump["vessel_name"] = first_vessel.name

    if dump.get("started_at") is None:
        dump["started_at"] = datetime.now(timezone.utc).replace(tzinfo=None)
    else:
        dump["started_at"] = _to_naive_utc(dump["started_at"])

    if dump.get("ended_at") is not None:
        dump["ended_at"] = _to_naive_utc(dump["ended_at"])
        if dump["ended_at"] <= dump["started_at"]:
            raise HTTPException(400, "End time must be after start time")

    vis, is_pub = _normalize_visibility(dump.get("visibility"), dump.get("is_public"))
    dump["visibility"] = vis
    dump["is_public"] = is_pub
    dump["voyage_type"] = _normalize_voyage_type(dump.get("voyage_type"))
    dump["slug"] = ensure_unique_logbook_slug(db, str(current_user.id), dump.get("slug") or dump["title"])
    dump["youtube_video_urls"] = _normalize_youtube_urls(dump.get("youtube_video_urls"))

    logbook = Logbook(**dump)
    db.add(logbook)
    db.flush()
    db.refresh(logbook)
    return logbook


@router.put("/{logbook_id}", response_model=LogbookResponse)
def update_logbook(
    logbook_id: UUID,
    data: LogbookUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user, owner_only=True)
    fields_set = data.model_fields_set

    if "title" in fields_set and data.title is not None:
        clean_title = data.title.strip()
        if not clean_title:
            raise HTTPException(status_code=400, detail="Název knihy nesmí být prázdný.")
        logbook.title = clean_title
    if "voyage_from" in fields_set:
        logbook.voyage_from = data.voyage_from
    if "voyage_to" in fields_set:
        logbook.voyage_to = data.voyage_to
    if "slug" in fields_set and data.slug is not None:
        logbook.slug = ensure_unique_logbook_slug(
            db, str(current_user.id), data.slug or logbook.title, exclude_logbook_id=logbook.id
        )
    if "visibility" in fields_set and data.visibility is not None:
        vis, is_pub = _normalize_visibility(data.visibility, None)
        logbook.visibility = vis
        logbook.is_public = is_pub
    elif "is_public" in fields_set and data.is_public is not None:
        vis, is_pub = _normalize_visibility(None, data.is_public)
        logbook.visibility = vis
        logbook.is_public = is_pub
    if "voyage_type" in fields_set and data.voyage_type is not None:
        logbook.voyage_type = _normalize_voyage_type(data.voyage_type)
    if "youtube_video_urls" in fields_set:
        logbook.youtube_video_urls = _normalize_youtube_urls(data.youtube_video_urls)

    db.flush()
    db.refresh(logbook)
    return logbook


@router.get("/public/list", response_model=list[dict])
def list_public_logbooks(db: Session = Depends(get_db)):
    """List all active public logbooks (anonymous access; excludes unlisted and private)."""
    query = (
        select(
            Logbook,
            Vessel.name.label("vessel_name"),
            User.handle.label("owner_handle"),
            User.full_name.label("owner_full_name"),
            User.username.label("owner_username"),
        )
        .outerjoin(Vessel, Logbook.vessel_id == Vessel.id)
        .outerjoin(User, Vessel.owner_id == User.id)
        .where(
            Logbook.status == "active",
            or_(
                Logbook.visibility == "public",
                and_(Logbook.visibility.is_(None), Logbook.is_public.is_(True)),
            ),
        )
        .order_by(Logbook.created_at.desc())
    )
    result = db.execute(query)
    logbooks_list = []
    for logbook, joined_vessel_name, owner_handle, owner_full_name, owner_username in result:
        logbooks_list.append({
            "id": logbook.id,
            "vessel_id": logbook.vessel_id,
            "vessel_name": joined_vessel_name or logbook.vessel_name or "Neznámá loď",
            "title": logbook.title,
            "slug": logbook.slug,
            "voyage_from": logbook.voyage_from,
            "voyage_to": logbook.voyage_to,
            "voyage_type": logbook.voyage_type or "sailing",
            "visibility": logbook.visibility or "public",
            "owner_handle": owner_handle,
            "owner_name": owner_full_name or owner_username,
            "status": logbook.status,
            "is_public": bool(logbook.is_public),
            "started_at": logbook.started_at.isoformat() if logbook.started_at else None,
            "created_at": logbook.created_at.isoformat() if logbook.created_at else None,
        })
    return logbooks_list


@router.get("/public/{logbook_id}", response_model=dict)
def get_public_logbook(logbook_id: UUID, db: Session = Depends(get_db)):
    """Get single public or unlisted logbook details."""
    logbook = require_logbook(db, logbook_id, public=True)
    vessel_name = logbook.vessel.name if logbook.vessel else (logbook.vessel_name or "Neznámá loď")
    owner = logbook.vessel.owner if (logbook.vessel and logbook.vessel.owner) else None
    vis = logbook.visibility or ("public" if logbook.is_public else "private")
    return {
        "id": logbook.id,
        "vessel_id": logbook.vessel_id,
        "vessel_name": vessel_name,
        "title": logbook.title,
        "slug": logbook.slug,
        "voyage_from": logbook.voyage_from,
        "voyage_to": logbook.voyage_to,
        "voyage_type": logbook.voyage_type or "sailing",
        "visibility": vis,
        "owner_handle": owner.handle if owner else None,
        "owner_name": (owner.full_name or owner.username) if owner else None,
        "youtube_video_urls": logbook.youtube_video_urls or [],
        "status": logbook.status,
        "is_public": bool(logbook.is_public),
        "started_at": logbook.started_at.isoformat() if logbook.started_at else None,
    }


@router.get("/{logbook_id}", response_model=LogbookResponse)
def get_logbook(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return require_logbook(db, logbook_id, current_user)


@router.post("/{logbook_id}/close")
def close_logbook(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services.integrity_service import sign_logbook

    require_logbook(db, logbook_id, current_user, owner_only=True)
    try:
        signature = sign_logbook(str(logbook_id), db)
        return {"status": "closed", "signature": signature}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/{logbook_id}/verify")
def verify_logbook(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.services.integrity_service import verify_logbook_integrity

    require_logbook(db, logbook_id, current_user)
    return verify_logbook_integrity(str(logbook_id), db)


@router.delete("/{logbook_id}")
def delete_logbook(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.api.v1.documents import remove_document_file
    from app.api.v1.media import remove_media_files

    logbook = require_logbook(db, logbook_id, current_user, owner_only=True)
    lb_id = str(logbook_id)

    docs = db.query(VoyageDocument).filter(VoyageDocument.logbook_id == lb_id).all()
    for doc in docs:
        remove_document_file(db, doc)
        db.delete(doc)

    db.execute(delete(WatchSchedule).where(WatchSchedule.logbook_id == lb_id))
    db.execute(delete(GalleyDuty).where(GalleyDuty.logbook_id == lb_id))
    db.execute(delete(AisTarget).where(AisTarget.logbook_id == lb_id))
    db.execute(delete(GeofenceZone).where(GeofenceZone.logbook_id == lb_id))
    db.execute(delete(SocialDraft).where(SocialDraft.logbook_id == lb_id))
    db.execute(update(AnchorLog).where(AnchorLog.logbook_id == lb_id).values(logbook_id=None))

    for m in db.query(Media).join(LogEntry, Media.entry_id == LogEntry.id).filter(LogEntry.logbook_id == lb_id).all():
        remove_media_files(m)

    db.delete(logbook)
    db.flush()
    return {"status": "deleted"}
