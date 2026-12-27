"""Tests for Polarita HardwareTracker provisioning, single-use QR claim, and gateway ingest."""
import uuid
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.api.v1.auth import get_current_user
from app.models import GpsPoint, User, Vessel, VesselTelemetrySnapshot


def test_iot_provision_claim_and_ingest(monkeypatch):
    monkeypatch.setattr(settings, "IOT_GATEWAY_KEY", "unit-test-gateway-key-secret")
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng, expire_on_commit=False)
    db = Sess()

    admin = User(id=str(uuid.uuid4()), username="adm", email="a@ex.com", password_hash="x", role="admin", is_active=True)
    vessel = Vessel(id=str(uuid.uuid4()), name="SV Polarita", owner_id=admin.id)
    db.add_all([admin, vessel])
    db.commit()

    def ov_db():
        s = Sess()
        try:
            yield s
            s.commit()
        finally:
            s.close()

    app.dependency_overrides[get_db] = ov_db
    app.dependency_overrides[get_current_user] = lambda: admin
    try:
        client = TestClient(app)
        imei = "359632101234567"

        rp = client.post("/api/v1/iot/admin/provision", json={"imei": imei, "model": "Teltonika FMC234"})
        assert rp.status_code == 201, rp.text
        prov = rp.json()
        code = prov["claim_code"]
        assert prov["qr_payload"].startswith(f"polarita://claim?imei={imei}&code=")

        ru = client.post(
            "/api/v1/iot/ingest",
            headers={"X-IoT-Gateway-Key": "unit-test-gateway-key-secret"},
            json={"imei": imei, "protocol": "codec8e", "records": []},
        )
        assert ru.status_code == 200 and ru.json()["status"] == "unassigned"

        r401 = client.post(
            "/api/v1/iot/ingest",
            headers={"X-IoT-Gateway-Key": "wrong"},
            json={"imei": imei, "records": []},
        )
        assert r401.status_code == 401

        rc = client.post("/api/v1/iot/claim", json={"imei": imei, "claim_code": code, "vessel_id": vessel.id, "label": "Kokpit"})
        assert rc.status_code == 200, rc.text
        assert rc.json()["claimed"] is True

        rc2 = client.post("/api/v1/iot/claim", json={"imei": imei, "claim_code": code, "vessel_id": vessel.id})
        assert rc2.status_code == 404

        ri = client.post(
            "/api/v1/iot/ingest",
            headers={"X-IoT-Gateway-Key": "unit-test-gateway-key-secret"},
            json={
                "imei": imei,
                "protocol": "codec8e",
                "records": [{
                    "timestamp": "2026-07-15T10:00:00Z",
                    "latitude": 38.5001,
                    "longitude": 20.5001,
                    "speed_kn": 6.2,
                    "course": 180.0,
                    "battery_v": 13.4,
                    "backup_battery_v": 4.05,
                    "ignition_on": True,
                    "bilge_alarm": False,
                    "ble_temp_c": 22.3,
                    "ble_humidity_pct": 58.0,
                    "gsm_signal": 4,
                    "satellites": 11,
                }],
            },
        )
        assert ri.status_code == 200, ri.text
        assert ri.json()["accepted"] == 1

        pts = db.query(GpsPoint).all()
        assert len(pts) == 1
        assert pts[0].source == "iot:codec8e"
        snap = db.query(VesselTelemetrySnapshot).first()
        assert snap is not None and snap.battery_v == 13.4 and snap.temperature_c == 22.3
    finally:
        app.dependency_overrides.clear()
        db.close()
