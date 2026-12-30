"""Tests for Teltonika ATC700 provisioning, H02 10-digit ID fallback, and GT06 ingest."""
from uuid import uuid4

from fastapi.testclient import TestClient

from app.config import settings
from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import HardwareTracker, User, Vessel


def _make_admin_and_vessel(db):
    from app.api.v1.auth import create_access_token
    user = User(
        email=f"iot-test-{uuid4().hex[:8]}@namornici.online",
        username=f"iot_{uuid4().hex[:8]}",
        password_hash="not-used-in-token-test",
        role="admin",
        is_active=True,
    )
    db.add(user)
    db.flush()
    vessel = Vessel(name="SY Test IoT", owner_id=str(user.id))
    db.add(vessel)
    db.flush()
    token = create_access_token({"sub": str(user.id)})
    return user, vessel, token


def test_iot_atc700_h02_gt06_full_flow(monkeypatch):
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(settings, "IOT_GATEWAY_KEY", "test-gateway-secret-key")
    client = TestClient(app)

    db = SessionLocal()
    imei = "359632109998887"
    short_h02 = imei[4:14]  # 3210999888 (10 digits)
    try:
        user, vessel, token = _make_admin_and_vessel(db)
        db.commit()
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Provision default Teltonika ATC700
        res = client.post("/api/v1/iot/admin/provision", json={"imei": imei, "label": "Test ATC700"}, headers=headers)
        assert res.status_code == 201, res.text
        data = res.json()
        assert data["tracker"]["model"] == "Teltonika ATC700"
        claim_code = data["claim_code"]

        # 2. Claim to vessel
        res_claim = client.post(
            "/api/v1/iot/claim",
            json={"imei": imei, "claim_code": claim_code, "vessel_id": str(vessel.id)},
            headers=headers,
        )
        assert res_claim.status_code == 200, res_claim.text
        assert res_claim.json()["claimed"] is True

        # 3. Wrong gateway key rejected
        bad = client.post(
            "/api/v1/iot/ingest",
            json={"imei": imei, "protocol": "codec8e", "records": []},
            headers={"X-IoT-Gateway-Key": "wrong"},
        )
        assert bad.status_code == 401

        gw_headers = {"X-IoT-Gateway-Key": "test-gateway-secret-key"}

        # 4. Codec 8E ingest
        r1 = client.post(
            "/api/v1/iot/ingest",
            json={
                "imei": imei,
                "protocol": "codec8e",
                "records": [{
                    "timestamp": "2026-07-15T10:00:00+00:00",
                    "latitude": 38.829512,
                    "longitude": 20.713410,
                    "speed_kn": 5.4,
                    "course": 180.0,
                    "battery_v": 4.05,
                    "ignition_on": False,
                }],
            },
            headers=gw_headers,
        )
        assert r1.status_code == 200, r1.text
        assert r1.json()["status"] == "ok" and r1.json()["accepted"] == 1

        # 5. H02 10-digit ID fallback matches unique IMEI[4:14]
        r2 = client.post(
            "/api/v1/iot/ingest",
            json={
                "imei": short_h02,
                "protocol": "h02",
                "records": [{
                    "timestamp": "2026-07-15T10:05:00+00:00",
                    "latitude": 38.8310,
                    "longitude": 20.7150,
                    "speed_kn": 6.1,
                    "course": 190.0,
                    "ignition_on": True,
                }],
            },
            headers=gw_headers,
        )
        assert r2.status_code == 200, r2.text
        assert r2.json()["status"] == "ok" and r2.json()["accepted"] == 1

        # 6. GT06 ingest
        r3 = client.post(
            "/api/v1/iot/ingest",
            json={
                "imei": imei,
                "protocol": "gt06",
                "records": [{
                    "timestamp": "2026-07-15T10:10:00+00:00",
                    "latitude": 38.8325,
                    "longitude": 20.7165,
                    "speed_kn": 5.8,
                    "course": 185.0,
                    "backup_battery_v": 4.1,
                    "gsm_signal": 4,
                }],
            },
            headers=gw_headers,
        )
        assert r3.status_code == 200, r3.text
        assert r3.json()["status"] == "ok" and r3.json()["accepted"] == 1

        db.expire_all()
        tr = db.query(HardwareTracker).filter_by(imei=imei).one()
        assert tr.backup_battery_v == 4.1
        assert tr.gsm_signal == 4
        assert abs(tr.last_latitude - 38.8325) < 1e-4

        # cleanup tracker
        db.delete(tr)
        db.delete(vessel)
        db.delete(user)
        db.commit()
    finally:
        db.close()
