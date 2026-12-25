"""Logbook routes."""
from datetime import datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select, delete, update

from app.database import get_db
from app.models import (
    Logbook, Vessel, CrewMember, WatchSchedule, GalleyDuty,
    AisTarget, GeofenceZone, AnchorLog, VoyageDocument, LogEntry, Media,
)
from app.schemas import LogbookCreate, LogbookResponse
from app.api.v1.auth import get_current_user
from app.access import require_logbook, require_vessel, accessible_vessel_ids

router = APIRouter()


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

    logbook = Logbook(**dump)
    db.add(logbook)
    db.flush()
    db.refresh(logbook)
    return logbook


@router.get("/public/list", response_model=list[dict])
def list_public_logbooks(db: Session = Depends(get_db)):
    """List all active public logbooks (anonymous access)."""
    query = (
        select(Logbook, Vessel.name.label("vessel_name"))
        .outerjoin(Vessel, Logbook.vessel_id == Vessel.id)
        .where(Logbook.status == "active", Logbook.is_public == True)
        .order_by(Logbook.created_at.desc())
    )
    result = db.execute(query)
    logbooks_list = []
    for logbook, joined_vessel_name in result:
        logbooks_list.append({
            "id": logbook.id,
            "vessel_id": logbook.vessel_id,
            "vessel_name": joined_vessel_name or logbook.vessel_name or "Neznámá loď",
            "title": logbook.title,
            "voyage_from": logbook.voyage_from,
            "voyage_to": logbook.voyage_to,
            "status": logbook.status,
            "is_public": logbook.is_public,
            "started_at": logbook.started_at.isoformat() if logbook.started_at else None,
            "created_at": logbook.created_at.isoformat() if logbook.created_at else None,
        })
    return logbooks_list


@router.get("/public/{logbook_id}", response_model=dict)
def get_public_logbook(logbook_id: UUID, db: Session = Depends(get_db)):
    """Get single public logbook details."""
    logbook = require_logbook(db, logbook_id, public=True)
    vessel_name = logbook.vessel.name if logbook.vessel else (logbook.vessel_name or "Neznámá loď")
    return {
        "id": logbook.id,
        "vessel_id": logbook.vessel_id,
        "vessel_name": vessel_name,
        "title": logbook.title,
        "voyage_from": logbook.voyage_from,
        "voyage_to": logbook.voyage_to,
        "status": logbook.status,
        "is_public": logbook.is_public,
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
    db.execute(update(AnchorLog).where(AnchorLog.logbook_id == lb_id).values(logbook_id=None))

    for m in db.query(Media).join(LogEntry, Media.entry_id == LogEntry.id).filter(LogEntry.logbook_id == lb_id).all():
        remove_media_files(m)

    db.delete(logbook)
    db.flush()
    return {"status": "deleted"}
