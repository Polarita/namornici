"""Audit logging service for tracking database changes."""
import datetime
from decimal import Decimal
from uuid import UUID
from sqlalchemy import event, inspect, text
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import get_history
from app.models import Logbook, LogEntry, AuditLog, gen_uuid
from app.services.integrity_service import calculate_canonical_hash


def get_clean_val(val):
    """Serialize non-JSON types safely for JSON storage."""
    if isinstance(val, (datetime.datetime, datetime.date)):
        return val.isoformat()
    if isinstance(val, UUID):
        return str(val)
    if isinstance(val, Decimal):
        return float(val)
    return val


def audit_session_changes(session, flush_context, instances):
    """Scan session changes before flushing and create audit log entries."""
    new_audits = []
    now_utc = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

    # 1. New records (Insert) — assign UUID early so record_id is never "None"
    for obj in list(session.new):
        if isinstance(obj, (Logbook, LogEntry)):
            if not obj.id:
                obj.id = gen_uuid()
            new_val = {}
            state = inspect(obj)
            for attr in state.mapper.column_attrs:
                val = getattr(obj, attr.key)
                if val is not None:
                    new_val[attr.key] = get_clean_val(val)

            new_audits.append(AuditLog(
                table_name=obj.__tablename__,
                record_id=str(obj.id),
                action="insert",
                new_value=new_val,
                timestamp=now_utc,
            ))

    # 2. Modified records (Update)
    for obj in list(session.dirty):
        if isinstance(obj, (Logbook, LogEntry)):
            state = inspect(obj)
            old_val = {}
            new_val = {}
            for attr in state.mapper.column_attrs:
                history = get_history(obj, attr.key)
                if history.has_changes():
                    if history.deleted:
                        old_val[attr.key] = get_clean_val(history.deleted[0])
                    if history.added:
                        new_val[attr.key] = get_clean_val(history.added[0])

            if old_val or new_val:
                new_audits.append(AuditLog(
                    table_name=obj.__tablename__,
                    record_id=str(obj.id),
                    action="update",
                    old_value=old_val,
                    new_value=new_val,
                    timestamp=now_utc,
                ))

    # 3. Deleted records (Delete)
    for obj in list(session.deleted):
        if isinstance(obj, (Logbook, LogEntry)):
            old_val = {}
            state = inspect(obj)
            for attr in state.mapper.column_attrs:
                val = getattr(obj, attr.key)
                if val is not None:
                    old_val[attr.key] = get_clean_val(val)

            new_audits.append(AuditLog(
                table_name=obj.__tablename__,
                record_id=str(obj.id),
                action="delete",
                old_value=old_val,
                timestamp=now_utc,
            ))

    for audit in new_audits:
        session.add(audit)


def before_log_entry_insert(mapper, connection, target):
    """Automatically calculate the chain hash for the new log entry before insert."""
    cursor = connection.execute(
        text(
            "SELECT entry_hash FROM log_entries "
            "WHERE logbook_id = :logbook_id "
            "ORDER BY timestamp DESC, created_at DESC, id DESC LIMIT 1"
        ),
        {"logbook_id": target.logbook_id},
    )
    row = cursor.fetchone()
    prev_hash = row[0] if (row and row[0]) else "0" * 64

    target.entry_hash = calculate_canonical_hash(
        logbook_id=target.logbook_id,
        timestamp_str=target.timestamp,
        lat=target.latitude,
        lng=target.longitude,
        speed=target.speed,
        notes=target.notes,
        prev_hash=prev_hash,
    )


def register_audit_listeners():
    if not event.contains(Session, "before_flush", audit_session_changes):
        event.listen(Session, "before_flush", audit_session_changes)
    if not event.contains(LogEntry, "before_insert", before_log_entry_insert):
        event.listen(LogEntry, "before_insert", before_log_entry_insert)
