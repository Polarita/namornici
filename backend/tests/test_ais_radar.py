"""Tests for modular AIS & Polarita Fleet Radar service and API endpoints."""
from datetime import datetime, timedelta, timezone
import math
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.auth import get_current_user
from app.config import settings
from app.database import Base, get_db
from app.main import app
from app.models import AisTarget, GpsPoint, Logbook, User, Vessel
from app.services import ais_service
from app.services.tracking_service import generate_tracking_token, get_or_create_tracker


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def test_parse_signalk_ais_delta():
    assert ais_service.parse_signalk_ais_delta({"context": "vessels.self", "updates": []}) is None
    assert ais_service.parse_signalk_ais_delta({"updates": []}) is None

    delta = {
        "context": "vessels.urn:mrn:imo:mmsi:240207600",
        "updates": [
            {
                "timestamp": "2026-12-27T18:20:00Z",
                "values": [
                    {"path": "navigation.position", "value": {"latitude": 38.95, "longitude": 20.76}},
                    {"path": "navigation.speedOverGround", "value": 5.14444},
                    {"path": "navigation.courseOverGroundTrue", "value": math.radians(180)},
                    {"path": "navigation.headingTrue", "value": math.radians(178)},
                    {"path": "name", "value": "SV OPERA"},
                    {"path": "communication.callsignVhf", "value": "SVA9508"},
                    {"path": "design.aisShipType", "value": {"id": 36, "name": "Sailing"}},
                ],
            }
        ],
    }
    parsed = ais_service.parse_signalk_ais_delta(delta)
    assert parsed is not None
    assert parsed["mmsi"] == "240207600"
    assert parsed["name"] == "SV OPERA"
    assert parsed["call_sign"] == "SVA9508"
    assert abs(parsed["speed"] - 10.0) < 0.05
    assert abs(parsed["course"] - 180.0) < 0.2
    assert parsed["ship_type"] == "Sailing"


def test_ais_ingest_signalk_fleet_external_and_delete(monkeypatch):
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    Sess = sessionmaker(bind=eng, expire_on_commit=False)
    db = Sess()

    u1 = User(id=str(uuid.uuid4()), username="vaclav", handle="vaclav", email="v@ex.com", password_hash="x", role="admin", is_active=True)
    u2 = User(id=str(uuid.uuid4()), username="petr", handle="petr", email="p@ex.com", password_hash="x", role="user", is_active=True)
    v1 = Vessel(id=str(uuid.uuid4()), name="SV Polarita", owner_id=u1.id, mmsi="270111111")
    v2 = Vessel(id=str(uuid.uuid4()), name="SV Albatros", owner_id=u2.id, mmsi="270222222", vessel_type="Plachetnice")
    now = _utcnow()
    lb1 = Logbook(id=str(uuid.uuid4()), vessel_id=v1.id, title="Lefkada", slug="lefkada", status="active", is_public=True, started_at=now - timedelta(hours=4))
    lb2 = Logbook(id=str(uuid.uuid4()), vessel_id=v2.id, title="Jónské moře", slug="jonske-more", status="active", is_public=True, started_at=now - timedelta(hours=4))
    db.add_all([u1, u2, v1, v2, lb1, lb2])
    db.flush()

    # Own vessel heading North at 6 kn
    own_pt = GpsPoint(vessel_id=v1.id, timestamp=now, latitude=38.8000, longitude=20.7000, speed=6.0, course=0.0, source="gps")
    # Fleet vessel nearby
    fleet_pt = GpsPoint(vessel_id=v2.id, timestamp=now, latitude=38.8500, longitude=20.7200, speed=4.0, course=210.0, source="gps")
    db.add_all([own_pt, fleet_pt])

    raw_tok, tok_hash, tok_prefix = generate_tracking_token()
    tracker = get_or_create_tracker(db, v1.id)
    tracker.token_hash = tok_hash
    tracker.token_prefix = tok_prefix
    tracker.is_enabled = True
    db.commit()

    def ov_db():
        s = Sess()
        try:
            yield s
            s.commit()
        finally:
            s.close()

    async def fake_fetch_external(**kwargs):
        return (
            [
                {
                    "id": "ow:240999999",
                    "source": "openwaters",
                    "mmsi": "240999999",
                    "name": "BLUE HORIZON",
                    "call_sign": "SV99",
                    "ship_type": "Plachetnice",
                    "flag": "GR",
                    "length_m": 15.0,
                    "beam_m": 4.5,
                    "destination": "LEFKAS",
                    "latitude": 38.82,
                    "longitude": 20.70,
                    "speed": 6.0,
                    "course": 180.0,
                    "heading": 180.0,
                    "distance_nm": 1.2,
                    "cpa": 0.0,
                    "tcpa": 6.0,
                    "is_danger": True,
                    "timestamp": now,
                    "vessel_id": None,
                    "public_url": None,
                    "skipper_handle": None,
                }
            ],
            ["Open Waters AIS (https://openwaters.io/ais/)"],
        )

    monkeypatch.setattr(ais_service, "fetch_external_ais_targets", fake_fetch_external)
    monkeypatch.setattr("app.api.v1.ais.fetch_external_ais_targets", fake_fetch_external)
    monkeypatch.setattr(settings, "AIS_PROVIDER", "openwaters")

    app.dependency_overrides[get_db] = ov_db
    app.dependency_overrides[get_current_user] = lambda: u1
    try:
        client = TestClient(app)

        # 1. Signal K AIS delta for another MMSI must create AisTarget and NOT overwrite own GpsPoint
        r_sk = client.post(
            "/api/v1/tracking/ingest/signalk",
            headers={"X-Tracking-Token": raw_tok},
            json={
                "context": "vessels.urn:mrn:imo:mmsi:240207600",
                "updates": [{
                    "timestamp": now.isoformat() + "Z",
                    "values": [
                        {"path": "navigation.position", "value": {"latitude": 38.8167, "longitude": 20.7000}},
                        {"path": "navigation.speedOverGround", "value": 3.08666},
                        {"path": "navigation.courseOverGroundTrue", "value": math.radians(180)},
                        {"path": "name", "value": "HEADON SHIP"},
                    ],
                }],
            },
        )
        assert r_sk.status_code == 200, r_sk.text
        assert r_sk.json()["ais_ingested"] == 1
        assert r_sk.json()["is_danger"] is True
        assert db.query(GpsPoint).filter(GpsPoint.vessel_id == v1.id).count() == 1

        # 2. AIS-catcher JSON ingest (converging vs safe vessel)
        r_ais = client.post(
            "/api/v1/tracking/ingest/ais",
            headers={"X-Tracking-Token": raw_tok},
            json=[
                {"mmsi": 240555555, "lat": 38.90, "lon": 20.90, "speed": 5.0, "course": 90.0, "shipname": "SAFE BOAT", "shiptype": 37},
            ],
        )
        assert r_ais.status_code == 200, r_ais.text
        assert r_ais.json()["ingested"] == 1
        assert r_ais.json()["danger_count"] == 0

        # 3. Live combined feed
        r_live = client.get(f"/api/v1/ais/live/{v1.id}?min_lat=38.5&min_lon=20.3&max_lat=39.2&max_lon=21.2")
        assert r_live.status_code == 200, r_live.text
        feed = r_live.json()
        assert len(feed["ais_targets"]) == 2
        assert len(feed["fleet_targets"]) == 1
        assert feed["fleet_targets"][0]["name"] == "SV Albatros"
        assert feed["fleet_targets"][0]["public_url"] == "/@petr/jonske-more"
        assert len(feed["external_targets"]) == 1
        assert feed["external_targets"][0]["name"] == "BLUE HORIZON"
        assert feed["danger_count"] >= 2
        assert feed["attribution"] == ["Open Waters AIS (https://openwaters.io/ais/)"]

        # 4. Delete target
        tid = feed["ais_targets"][0]["id"]
        r_del = client.delete(f"/api/v1/ais/targets/{tid}")
        assert r_del.status_code == 200, r_del.text
        assert db.get(AisTarget, tid) is None
    finally:
        app.dependency_overrides.clear()
        db.close()
