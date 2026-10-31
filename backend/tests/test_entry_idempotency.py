"""Synthetic durable create contract, including database-enforced concurrency."""
import json
import os
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker, Session
from test_access import data, SessionLocal
from app.database import Base
from app.models import EntryCreateReceipt, LogEntry, Logbook, User, Vessel


def body(d, **extra):
    return {'logbook_id': d['private'], 'timestamp': '2026-10-31T10:00:00Z',
            'notes': 'POL57 synthetic idempotency', **extra}


def post(c, d, payload=None, key=None, actor='owner', book=None):
    h = {**d['headers'].get(actor, {})}
    if key is not None:
        h['Idempotency-Key'] = key
    return c.post('/api/v1/entries/logbook/' + (book or d['private']),
                  json=payload or body(d), headers=h)


def test_replay_conflict_distinct_keys_and_legacy(data):
    c, d = data; key = str(uuid4())
    first = post(c, d, key=key)
    assert first.status_code == 201
    again = post(c, d, key=key, payload=body(d, timestamp='2026-10-31T12:00:00+02:00', speed=None))
    assert again.status_code == 201 and again.json()['id'] == first.json()['id']
    assert post(c, d, key=key, payload=body(d, notes='Different')).status_code == 409
    with SessionLocal() as db:
        assert db.query(LogEntry).filter_by(notes=body(d)['notes']).count() == 1
        assert db.get(LogEntry, first.json()['id']).notes == body(d)['notes']
    second = post(c, d, key=str(uuid4()))
    assert second.status_code == 201 and second.json()['id'] != first.json()['id']
    # Optional header: legacy clients still create distinct entries.
    assert post(c, d).json()['id'] != post(c, d).json()['id']


def test_auth_before_replay_and_principal_logbook_scope(data):
    c, d = data; key = str(uuid4())
    first = post(c, d, key=key).json()['id']
    for actor, status in [('anonymous', 401), ('stranger', 403)]:
        response = post(c, d, key=key, actor=actor)
        assert response.status_code == status and first not in response.text
    crew = post(c, d, key=key, actor='crew')
    assert crew.status_code == 201 and crew.json()['id'] != first
    other = post(c, d, key=key, book=d['public'], payload=body(d, logbook_id=d['public']))
    assert other.status_code == 201 and other.json()['id'] != first
    assert post(c, d, key=key, book=d['public']).status_code == 422
    assert post(c, d, key=key, book=str(uuid4())).status_code == 404
    # Access revoked after successful create: no receipt result may escape.
    with SessionLocal() as db:
        db.get(Vessel, d['vessel']).owner_id = str(uuid4()); db.commit()
    assert post(c, d, key=key).status_code == 403


@pytest.mark.parametrize('key', ['', 'short', 'a'*200, str(uuid4()).upper(), 'bad\tkey'])
def test_invalid_key(data, key):
    c, d = data
    assert post(c, d, key=key).status_code == 422


def test_deletion_tombstone(data):
    c, d = data; key = str(uuid4())
    original = post(c, d, key=key).json()['id']
    assert c.delete('/api/v1/entries/'+original, headers=d['headers']['owner']).status_code == 200
    assert post(c, d, key=key).status_code == 410
    with SessionLocal() as db:
        assert db.query(EntryCreateReceipt).count() == 1
        assert not db.query(LogEntry).filter_by(notes=body(d)['notes']).count()


def test_concurrent_requests_use_database_constraint(data, monkeypatch):
    c, d = data; key = str(uuid4()); ready = Barrier(2)
    before_insert = Barrier(2)
    original_flush = Session.flush
    def competing_flush(session, *args, **kwargs):
        if any(isinstance(item, LogEntry) and item.notes == body(d)['notes'] for item in session.new):
            # Force both workers past their empty receipt lookup before writes.
            before_insert.wait(timeout=10)
        return original_flush(session, *args, **kwargs)
    monkeypatch.setattr(Session, 'flush', competing_flush)
    def send(_):
        ready.wait(timeout=10)
        response = post(c, d, key=key)
        assert response.status_code == 201
        return response.json()['id']
    with ThreadPoolExecutor(max_workers=2) as pool:
        identities = list(pool.map(send, range(2)))
    assert identities[0] == identities[1]
    with SessionLocal() as db:
        assert db.query(LogEntry).filter_by(notes=body(d)['notes']).count() == 1
        assert db.query(EntryCreateReceipt).count() == 1


def test_old_schema_upgrade_keeps_rows_and_constraints(tmp_path):
    # An existing schema is created without the new table, then upgraded exactly
    # as startup create_all does. No application/production database is opened.
    engine = create_engine('sqlite:///'+str(tmp_path/'old-synthetic.sqlite'))
    old_tables = [t for t in Base.metadata.sorted_tables if t.name != 'entry_create_receipts']
    Base.metadata.create_all(engine, tables=old_tables)
    local = sessionmaker(bind=engine)
    with local() as db:
        user = User(username='upgrade', email='upgrade@example.invalid', password_hash='synthetic')
        db.add(user); db.flush()
        boat = Vessel(name='Upgrade boat', owner_id=user.id); db.add(boat); db.flush()
        book = Logbook(vessel_id=boat.id, title='Old synthetic'); db.add(book); db.flush()
        entry = LogEntry(logbook_id=book.id, timestamp=datetime(2026, 1, 1), notes='Preserved before upgrade')
        db.add(entry); db.flush(); entry_id = entry.id; db.commit()
    assert 'entry_create_receipts' not in inspect(engine).get_table_names()
    from app.migrations.entry_create_receipts import upgrade
    upgrade(tmp_path/"old-synthetic.sqlite")
    upgrade(tmp_path/"old-synthetic.sqlite")  # repeatable
    assert inspect(engine).get_pk_constraint('entry_create_receipts')['constrained_columns'] == ['user_id', 'logbook_id', 'request_key']
    with local() as db:
        assert db.get(LogEntry, entry_id).notes == 'Preserved before upgrade'
        assert db.query(LogEntry).count() == 1
    with engine.connect() as conn:
        assert conn.exec_driver_sql('pragma integrity_check').scalar() == 'ok'
    if os.environ.get('TEST_EVIDENCE_DIR'):
        (Path(os.environ['TEST_EVIDENCE_DIR']) / 'migration.json').write_text(json.dumps({
            'scenario': 'existing synthetic SQLite -> receipt table; repeated upgrade',
            'old_entry_id': entry_id, 'before_count': 1, 'after_count': 1,
            'preserved_notes': 'Preserved before upgrade', 'integrity_check': 'ok',
            'database_primary_key': ['user_id', 'logbook_id', 'request_key'],
            'live_database_opened': False
        }, indent=2))
    engine.dispose()
