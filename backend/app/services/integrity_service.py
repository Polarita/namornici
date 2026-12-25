"""Integrity and cryptographic signature service for immutable logs."""
import hashlib
import hmac
from datetime import datetime, timezone
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.models import Logbook, LogEntry
from app.config import settings


def normalize_timestamp_iso(ts) -> str:
    """Normalize datetime to naive UTC ISO string so SQLite round-trips match hashes."""
    if ts is None:
        return ""
    if isinstance(ts, datetime):
        if ts.tzinfo is not None:
            ts = ts.astimezone(timezone.utc).replace(tzinfo=None)
        return ts.isoformat()
    return str(ts)


def calculate_canonical_hash(
    logbook_id: str,
    timestamp_str,
    lat: float,
    lng: float,
    speed: float,
    notes: str,
    prev_hash: str,
) -> str:
    """Calculate the canonical SHA-256 hash for a log entry."""
    ts_norm = normalize_timestamp_iso(timestamp_str)
    lat_val = lat if lat is not None else 0.0
    lng_val = lng if lng is not None else 0.0
    speed_val = speed if speed is not None else 0.0
    notes_val = notes if notes is not None else ""

    data_str = (
        f"logbook:{logbook_id}|"
        f"time:{ts_norm}|"
        f"lat:{lat_val:.6f}|"
        f"lng:{lng_val:.6f}|"
        f"speed:{speed_val:.1f}|"
        f"notes:{notes_val}|"
        f"prev:{prev_hash}"
    )
    return hashlib.sha256(data_str.encode("utf-8")).hexdigest()


def _compute_hmac_signature(logbook_id: str, head_hash: str) -> str:
    msg = f"signed_logbook:{logbook_id}|head:{head_hash}".encode("utf-8")
    return hmac.new(settings.SECRET_KEY.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _compute_legacy_signature(logbook_id: str, head_hash: str) -> str:
    signature_data = f"signed_logbook:{logbook_id}|head:{head_hash}|secret:{settings.SECRET_KEY}"
    return hashlib.sha256(signature_data.encode("utf-8")).hexdigest()


def _ordered_entries(logbook_id: str, db: Session):
    return db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == logbook_id)
        .order_by(LogEntry.timestamp.asc(), LogEntry.created_at.asc(), LogEntry.id.asc())
    ).scalars().all()


def rebuild_logbook_hash_chain(logbook_id: str, db: Session, *, commit: bool = True):
    """Rebuild the cryptographic hash chain in deterministic chronological order."""
    entries = _ordered_entries(logbook_id, db)
    prev_hash = "0" * 64
    for entry in entries:
        entry.entry_hash = calculate_canonical_hash(
            logbook_id=entry.logbook_id,
            timestamp_str=entry.timestamp,
            lat=entry.latitude,
            lng=entry.longitude,
            speed=entry.speed,
            notes=entry.notes,
            prev_hash=prev_hash,
        )
        prev_hash = entry.entry_hash
    if commit:
        db.commit()
    else:
        db.flush()
    return entries


def verify_logbook_integrity(logbook_id: str, db: Session) -> dict:
    """Verify the SHA-256 hash chain and optional HMAC signature of a logbook."""
    logbook = db.execute(select(Logbook).where(Logbook.id == logbook_id)).scalar_one_or_none()
    entries = _ordered_entries(logbook_id, db)

    if not entries:
        return {"verified": True, "message": "No entries to verify."}

    prev_hash = "0" * 64
    for idx, entry in enumerate(entries):
        expected_hash = calculate_canonical_hash(
            logbook_id=entry.logbook_id,
            timestamp_str=entry.timestamp,
            lat=entry.latitude,
            lng=entry.longitude,
            speed=entry.speed,
            notes=entry.notes,
            prev_hash=prev_hash,
        )
        if entry.entry_hash != expected_hash:
            return {
                "verified": False,
                "error_at_entry_id": str(entry.id),
                "error_at_index": idx,
                "expected_hash": expected_hash,
                "actual_hash": entry.entry_hash,
                "message": f"Integrity check failed at entry index {idx}.",
            }
        prev_hash = entry.entry_hash

    if logbook and logbook.signed_hash:
        expected_hmac = _compute_hmac_signature(logbook_id, prev_hash)
        expected_legacy = _compute_legacy_signature(logbook_id, prev_hash)
        if not (
            hmac.compare_digest(logbook.signed_hash, expected_hmac)
            or hmac.compare_digest(logbook.signed_hash, expected_legacy)
        ):
            return {
                "verified": False,
                "signature_valid": False,
                "message": "Logbook digital signature verification failed.",
            }
        return {
            "verified": True,
            "signature_valid": True,
            "message": "Logbook integrity and signature verified successfully.",
        }

    return {"verified": True, "message": "Logbook integrity verified successfully."}


def sign_logbook(logbook_id: str, db: Session) -> str:
    """Finalize hash chain, lock all entries, sign with HMAC-SHA256, and close atomically."""
    logbook = db.execute(select(Logbook).where(Logbook.id == logbook_id)).scalar_one_or_none()
    if not logbook:
        raise ValueError("Logbook not found")
    if logbook.status == "closed" and logbook.signed_hash:
        raise ValueError("Logbook is already closed and signed")

    entries = rebuild_logbook_hash_chain(logbook_id, db, commit=False)
    if not entries:
        raise ValueError("Cannot sign empty logbook")

    for entry in entries:
        entry.is_locked = True

    head_hash = entries[-1].entry_hash or ""
    signature = _compute_hmac_signature(logbook_id, head_hash)
    logbook.signed_hash = signature
    logbook.status = "closed"
    logbook.closed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    db.flush()
    return signature
