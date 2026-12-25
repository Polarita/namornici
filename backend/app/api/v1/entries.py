"""Log entry routes."""
from uuid import UUID
from datetime import datetime, timezone
import hashlib
import json
import re
from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy.orm import Session
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.database import get_db
from app.models import LogEntry, EntryCreateReceipt
from app.schemas import LogEntryCreate, LogEntryUpdate, LogEntryResponse
from app.api.v1.auth import get_current_user
from app.access import require_logbook

router = APIRouter()


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


@router.get("/logbook/{logbook_id}", response_model=list[LogEntryResponse])
def list_entries(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_logbook(db, logbook_id, current_user)
    result = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == str(logbook_id))
        .order_by(LogEntry.timestamp, LogEntry.created_at, LogEntry.id)
    )
    return result.scalars().all()


@router.post("/logbook/{logbook_id}", response_model=LogEntryResponse, status_code=201)
def create_entry(
    logbook_id: UUID,
    data: LogEntryCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    # Authorization always precedes receipt lookup, including replay/conflict.
    logbook = require_logbook(db, logbook_id, current_user)
    if data.logbook_id != logbook_id:
        raise HTTPException(status_code=422, detail="Body logbook does not match target")
    if logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Logbook is closed")

    values = data.model_dump(exclude={"logbook_id"})
    stamp = values["timestamp"]
    stamp_utc = stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)
    # Store naive UTC consistently so SQLite storage matches hash chain verification.
    values["timestamp"] = stamp_utc.replace(tzinfo=None)

    if idempotency_key is None:  # Legacy clients keep their previous contract.
        entry = LogEntry(**values, logbook_id=str(logbook_id))
        db.add(entry)
        db.flush()
        return entry

    if not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", idempotency_key):
        raise HTTPException(status_code=422, detail="Idempotency-Key must be a lowercase UUIDv4")

    # Preserve exact v1 canonical digest format (UTC ISO with +00:00).
    canonical = {**values, "timestamp": stamp_utc.isoformat()}
    try:
        digest = hashlib.sha256(("entry-create-v1:" + json.dumps(
            canonical, sort_keys=True, separators=(",", ":"), allow_nan=False
        )).encode()).hexdigest()
    except ValueError:
        raise HTTPException(status_code=422, detail="Entry numbers must be finite")
    identity = (str(current_user.id), str(logbook_id), idempotency_key)

    def replay(receipt):
        if receipt.request_hash != digest:
            raise HTTPException(status_code=409, detail="Idempotency key content conflict")
        original = db.get(LogEntry, receipt.entry_id)
        if original is None:
            raise HTTPException(status_code=410, detail="Original entry was deleted")
        return original

    previous = db.get(EntryCreateReceipt, identity)
    if previous is not None:
        return replay(previous)
    entry = LogEntry(**values, logbook_id=str(logbook_id))
    try:
        # The entry and receipt are in one transaction. The database composite
        # primary key arbitrates races across threads, processes and API restarts.
        db.add(entry)
        db.flush()
        db.add(EntryCreateReceipt(
            user_id=identity[0],
            logbook_id=identity[1],
            request_key=identity[2],
            request_hash=digest,
            entry_id=entry.id,
        ))
        db.flush()
        db.commit()
    except IntegrityError:
        db.rollback()  # Also removes the losing provisional entry.
        previous = db.get(EntryCreateReceipt, identity)
        if previous is None:
            raise
        return replay(previous)
    return entry


@router.put("/{entry_id}", response_model=LogEntryResponse)
def update_entry(
    entry_id: UUID,
    data: LogEntryUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    result = db.execute(select(LogEntry).where(LogEntry.id == str(entry_id)))
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    logbook = require_logbook(db, entry.logbook_id, current_user)
    if entry.is_locked or logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Entry is locked")

    updates = data.model_dump(exclude_unset=True, exclude={"logbook_id"})
    if "timestamp" in updates and updates["timestamp"] is not None:
        updates["timestamp"] = _to_naive_utc(updates["timestamp"])
    for key, value in updates.items():
        setattr(entry, key, value)
    entry.modified_by = str(current_user.id)
    entry.modified_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.flush()
    return entry


@router.delete("/{entry_id}")
def delete_entry(
    entry_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    result = db.execute(select(LogEntry).where(LogEntry.id == str(entry_id)))
    entry = result.scalar_one_or_none()
    if not entry:
        raise HTTPException(status_code=404, detail="Entry not found")
    logbook = require_logbook(db, entry.logbook_id, current_user)
    if entry.is_locked or logbook.status == "closed":
        raise HTTPException(status_code=400, detail="Entry is locked")
    db.delete(entry)
    db.flush()
    return {"status": "deleted"}


@router.get("/public/logbook/{logbook_id}", response_model=list[LogEntryResponse])
def list_public_entries(
    logbook_id: UUID,
    db: Session = Depends(get_db),
):
    """List entries only after checking this specific logbook is public."""
    require_logbook(db, logbook_id, public=True)
    result = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == str(logbook_id))
        .order_by(LogEntry.timestamp, LogEntry.created_at, LogEntry.id)
    )
    return result.scalars().all()
