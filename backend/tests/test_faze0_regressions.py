"""Synthetic Phase 0 regression tests covering all audited bugs & fixes.
Never opens or touches the production database.
"""
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from test_access import data, SessionLocal
from app.api.v1.auth import get_password_hash, verify_password, needs_rehash, create_refresh_token
from app.models import (
    AuditLog, CrewMember, GalleyDuty, GpsPoint, Logbook, LogEntry,
    User, Vessel, WatchGroup, WatchSchedule,
)


def test_hash_chain_utc_close_lock_hmac_and_audit_record_id(data):
    c, d = data
    h = d["headers"]["owner"]
    # Create a fresh active logbook with UI-style omitted started_at
    r_lb = c.post("/api/v1/logbooks", headers=h, json={"vessel_id": d["vessel"], "title": "Faze0 Voyage", "is_public": True})
    assert r_lb.status_code == 201, r_lb.text
    lb = r_lb.json()
    assert lb["started_at"] is not None

    # Public GPS endpoint must succeed (not 409) for UI-created logbooks
    assert c.get(f"/api/v1/gps/public/logbook/{lb['id']}").status_code == 200

    # Insert 2 entries with timezone-aware UTC timestamps and Idempotency-Key
    e1 = c.post(
        f"/api/v1/entries/logbook/{lb['id']}",
        headers={**h, "Idempotency-Key": str(uuid4())},
        json={
            "logbook_id": lb["id"],
            "timestamp": "2026-07-01T10:00:00Z",
            "latitude": 38.83,
            "longitude": 20.715,
            "temperature": 26.5,
            "engine_hours": 1420.5,
            "fuel_level": 80.0,
            "battery_level": 12.8,
            "notes": "Vyplutí z Lefkady",
        },
    )
    assert e1.status_code == 201, e1.text
    # LogEntryResponse must return the 4 telemetry fields
    body1 = e1.json()
    assert body1["temperature"] == 26.5
    assert body1["engine_hours"] == 1420.5
    assert body1["fuel_level"] == 80.0
    assert body1["battery_level"] == 12.8

    e2 = c.post(
        f"/api/v1/entries/logbook/{lb['id']}",
        headers={**h, "Idempotency-Key": str(uuid4())},
        json={
            "logbook_id": lb["id"],
            "timestamp": "2026-07-01T12:00:00+02:00",
            "latitude": 38.75,
            "longitude": 20.70,
            "speed": 6.4,
            "notes": "Plavba na jih",
        },
    )
    assert e2.status_code == 201, e2.text

    # AuditLog.record_id must never be literal "None"
    with SessionLocal() as db:
        audits = db.query(AuditLog).filter(AuditLog.action == "insert").all()
        assert audits and all(a.record_id and a.record_id != "None" for a in audits)

    # Verify chain BEFORE closing (must pass despite tz-aware input!)
    v1 = c.get(f"/api/v1/logbooks/{lb['id']}/verify", headers=h)
    assert v1.status_code == 200 and v1.json()["verified"] is True, v1.text

    # Close & sign atomically
    cl = c.post(f"/api/v1/logbooks/{lb['id']}/close", headers=h)
    assert cl.status_code == 200 and cl.json()["status"] == "closed", cl.text

    # Verify chain + HMAC signature AFTER closing
    v2 = c.get(f"/api/v1/logbooks/{lb['id']}/verify", headers=h)
    assert v2.status_code == 200 and v2.json()["verified"] is True and v2.json().get("signature_valid") is True

    # Closed logbook must reject new/updated/deleted entries
    assert c.post(
        f"/api/v1/entries/logbook/{lb['id']}",
        headers=h,
        json={"logbook_id": lb["id"], "timestamp": "2026-07-01T13:00:00Z", "notes": "Forbidden"},
    ).status_code == 400
    assert c.put(f"/api/v1/entries/{body1['id']}", headers=h, json={"notes": "Tamper"}).status_code == 400
    assert c.delete(f"/api/v1/entries/{body1['id']}", headers=h).status_code == 400


def test_public_logbook_survives_vessel_deletion(data):
    c, d = data
    # Create second vessel with public logbook, then delete the vessel
    v_res = c.post("/api/v1/vessels", headers=d["headers"]["owner"], json={"name": "Archived Yacht"})
    assert v_res.status_code == 201
    vid = v_res.json()["id"]
    lb_res = c.post("/api/v1/logbooks", headers=d["headers"]["owner"], json={"vessel_id": vid, "title": "Old Public", "is_public": True})
    assert lb_res.status_code == 201
    lbid = lb_res.json()["id"]
    assert c.delete(f"/api/v1/vessels/{vid}", headers=d["headers"]["owner"]).status_code == 200

    # Public detail & list must NOT 500 and must preserve vessel_name
    pub = c.get(f"/api/v1/logbooks/public/{lbid}")
    assert pub.status_code == 200 and pub.json()["vessel_name"] == "Archived Yacht"
    pub_list = c.get("/api/v1/logbooks/public/list").json()
    assert any(x["id"] == lbid and x["vessel_name"] == "Archived Yacht" for x in pub_list)


def test_schedule_generator_bounds_and_preserves_other_logbook_groups(data):
    c, d = data
    h = d["headers"]["owner"]
    # Invalid watch_duration_hours <= 0 rejected
    bad = c.post(
        "/api/v1/watches/auto-generate",
        headers=h,
        json={
            "logbook_id": d["private"],
            "started_at": "2026-01-01T00:00:00Z",
            "ended_at": "2026-01-02T00:00:00Z",
            "watch_duration_hours": 0,
        },
    )
    assert bad.status_code in (400, 422)

    # Create a watch group + schedule on public logbook
    with SessionLocal() as db:
        member = db.query(CrewMember).filter_by(vessel_id=d["vessel"]).first()
        wg = WatchGroup(vessel_id=d["vessel"], name="KeepMe", members=[member])
        db.add(wg)
        db.flush()
        wg_id = wg.id
        db.add(WatchSchedule(
            logbook_id=d["public"],
            watch_group_id=wg_id,
            start_time=datetime(2026, 1, 1, 20, 0),
            end_time=datetime(2026, 1, 1, 22, 0),
        ))
        db.commit()

    # Regenerate private logbook with clear_existing=True
    ok = c.post(
        "/api/v1/watches/auto-generate",
        headers=h,
        json={
            "logbook_id": d["private"],
            "started_at": "2026-01-05T00:00:00Z",
            "ended_at": "2026-01-06T00:00:00Z",
            "watch_duration_hours": 2,
            "persons_per_watch": 1,
            "clear_existing": True,
        },
    )
    assert ok.status_code == 200, ok.text
    # Public logbook schedule must still load cleanly with 200 (not 404!)
    pub_sched = c.get(f"/api/v1/watches/schedule/{d['public']}", headers=h)
    assert pub_sched.status_code == 200 and len(pub_sched.json()) == 1


def test_crew_delete_cleans_galley_and_watch_groups(data):
    c, d = data
    h = d["headers"]["owner"]
    with SessionLocal() as db:
        m = CrewMember(vessel_id=d["vessel"], first_name="Karel", last_name="Test", name="Karel Test")
        db.add(m)
        db.flush()
        m_id = m.id
        db.add(GalleyDuty(logbook_id=d["private"], cook_id=m_id, cleaner_id=m_id, date=datetime(2026, 1, 2)))
        db.commit()

    assert c.delete(f"/api/v1/crew/{m_id}", headers=h).status_code == 200
    g = c.get(f"/api/v1/galley/schedule/{d['private']}", headers=h)
    assert g.status_code == 200 and g.json() == []


def test_exports_preserve_zero_coords_degree_sign_and_csv_safety(data):
    c, d = data
    h = d["headers"]["owner"]
    r = c.post(
        f"/api/v1/entries/logbook/{d['private']}",
        headers=h,
        json={
            "logbook_id": d["private"],
            "timestamp": "2026-01-02T10:00:00Z",
            "latitude": 0.0,
            "longitude": 0.0,
            "course": 0.0,
            "speed": 0.0,
            "wind_speed": 0.0,
            "notes": "=SUM(A1:A2)",
        },
    )
    assert r.status_code == 201, r.text

    # GPX must include lat="0.0" lon="0.0" and speed 0.0
    gpx = c.get(f"/api/v1/export/gpx/{d['private']}", headers=h)
    assert gpx.status_code == 200
    assert 'lat="0.0" lon="0.0"' in gpx.text and "<speed>0.0</speed>" in gpx.text

    # CSV must keep 0.0 values and neutralize formula injection
    csv_r = c.get(f"/api/v1/export/csv/{d['private']}", headers=h)
    assert csv_r.status_code == 200
    assert ",0.0,0.0,0.0,0.0," in csv_r.text
    assert "'=SUM(A1:A2)" in csv_r.text

    # PDF must render and keep degree character format helper valid
    pdf_r = c.get(f"/api/v1/export/pdf/{d['private']}", headers=h)
    assert pdf_r.status_code == 200 and pdf_r.content.startswith(b"%PDF")
    from app.api.v1.export import format_coordinate, clean_pdf_text
    assert clean_pdf_text(format_coordinate(43.508333, True)) == "43\xb030.50' N"


def test_auth_scrypt_legacy_rehash_and_inactive_user_blocked(data):
    c, d = data
    # New hash uses scrypt
    h_new = get_password_hash("StrongPass123!")
    assert h_new.startswith("scrypt:") and verify_password("StrongPass123!", h_new)
    assert not verify_password("wrong", h_new) and not needs_rehash(h_new)

    # Legacy sha256 hash verifies and gets upgraded on login
    import hashlib
    legacy = "sha256:abcdef:" + hashlib.sha256(b"abcdefLegacyPass1!").hexdigest()
    with SessionLocal() as db:
        u = User(username="legacyuser", email="legacy@example.invalid", password_hash=legacy)
        db.add(u)
        db.commit()
    res = c.post("/api/v1/auth/login/json", json={"username": "legacyuser", "password": "LegacyPass1!"})
    assert res.status_code == 200
    with SessionLocal() as db:
        u = db.query(User).filter_by(username="legacyuser").first()
        assert u.password_hash.startswith("scrypt:")
        # Deactivate user — login & refresh must be rejected
        u.is_active = False
        db.commit()
        uid = u.id
    assert c.post("/api/v1/auth/login/json", json={"username": "legacyuser", "password": "LegacyPass1!"}).status_code == 401
    assert c.post("/api/v1/auth/refresh", json={"refresh_token": create_refresh_token({"sub": uid})}).status_code == 401


def test_anchoring_latest_gps_and_no_stale_alarm_and_ais_stationary(data):
    c, d = data
    h = d["headers"]["owner"]
    # Unanchored status must include latest_gps
    st0 = c.get(f"/api/v1/anchoring/vessel/{d['vessel']}/status", headers=h)
    assert st0.status_code == 200 and st0.json()["is_anchored"] is False
    assert "latest_gps" in st0.json() and st0.json()["latest_gps"] is not None

    # Drop anchor far away from old pre-drop GPS points — must NOT alarm on stale GPS!
    drop = c.post(
        "/api/v1/anchoring/drop",
        headers=h,
        json={"vessel_id": d["vessel"], "latitude": 38.83, "longitude": 20.715, "alarm_radius": 30},
    )
    assert drop.status_code == 201
    st1 = c.get(f"/api/v1/anchoring/vessel/{d['vessel']}/status", headers=h)
    assert st1.status_code == 200 and st1.json()["alarm_triggered"] is False

    # Stationary vessels within 0.2 NM must NOT trigger AIS collision danger
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    with SessionLocal() as db:
        db.add(GpsPoint(vessel_id=d["vessel"], timestamp=now, latitude=38.83, longitude=20.715, speed=0.0, course=0.0))
        db.commit()
    ais = c.post(
        "/api/v1/ais/targets",
        headers=h,
        json={"logbook_id": d["private"], "mmsi": "999888777", "latitude": 38.831, "longitude": 20.716, "speed": 0.0, "course": 0.0},
    )
    assert ais.status_code == 201
    assert ais.json()["is_danger"] is False and ais.json()["tcpa"] is None


def test_migration_runs_with_require_file_secrets_without_secret_file(tmp_path):
    from sqlalchemy import create_engine, text
    db_file = tmp_path / "mig.sqlite"
    eng = create_engine(f"sqlite:///{db_file}")
    with eng.begin() as conn:
        conn.execute(text("CREATE TABLE log_entries (id VARCHAR(36) PRIMARY KEY)"))
    eng.dispose()
    env = {k: v for k, v in os.environ.items() if k not in ("SECRET_KEY_FILE", "GOOGLE_API_KEY_FILE")}
    env["REQUIRE_FILE_SECRETS"] = "true"
    proc = subprocess.run(
        [sys.executable, "-m", "app.migrations.entry_create_receipts", str(db_file)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout
