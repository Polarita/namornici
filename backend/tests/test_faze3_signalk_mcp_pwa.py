"""Phase 3 regression tests: Signal K delta bridge, telemetry RBAC, public widget privacy, read-only MCP JSON-RPC."""
import json
import math

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.main import app
from app.config import settings
from app.database import Base, get_db
from app.models import GpsPoint


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(app_main, "engine", engine)
    monkeypatch.setattr(app_main, "SessionLocal", TestingSession)
    monkeypatch.setattr(settings, "ENABLE_GARMIN_POLLER", False)

    with TestClient(app) as client:
        yield client, TestingSession

    app.dependency_overrides.clear()
    engine.dispose()


def _register_and_login(client: TestClient, username: str, password: str = "StrongPass123!"):
    assert client.post("/api/v1/auth/register", json={
        "username": username,
        "email": f"{username}@example.invalid",
        "password": password,
    }).status_code == 201
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": password})
    assert t.status_code == 200
    tok = t.json()["access_token"]
    return {"Authorization": f"Bearer {tok}"}, tok


def _create_vessel(client: TestClient, headers: dict, name: str = "SV SignalK"):
    r = client.post("/api/v1/vessels", json={"name": name}, headers=headers)
    assert r.status_code == 201
    return r.json()


def test_signalk_delta_ingest_and_telemetry(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "skowner")
    other_h, _ = _register_and_login(client, "skstranger")
    v = _create_vessel(client, owner_h)
    vid = v["id"]

    # Rotate token & verify signalk_url in config
    rot = client.post(f"/api/v1/tracking/vessel/{vid}/token/rotate", headers=owner_h)
    assert rot.status_code == 200
    raw_token = rot.json()["token"]
    assert rot.json()["config"]["signalk_url"].endswith("/api/v1/tracking/ingest/signalk")

    # Missing token -> 401
    assert client.post("/api/v1/tracking/ingest/signalk", json={"updates": []}).status_code == 401

    delta = {
        "context": "vessels.self",
        "updates": [
            {
                "timestamp": "2026-12-25T12:00:00Z",
                "values": [
                    {"path": "navigation.position", "value": {"latitude": 38.83, "longitude": 20.715}},
                    {"path": "navigation.speedOverGround", "value": 3.086667},   # 6.0 kn
                    {"path": "navigation.courseOverGroundTrue", "value": math.pi / 2},  # 90.0 deg
                    {"path": "environment.wind.speedTrue", "value": 5.14444},     # 10.0 kn
                    {"path": "environment.wind.directionTrue", "value": math.pi}, # 180.0 deg
                    {"path": "environment.depth.belowKeel", "value": 8.4},
                    {"path": "environment.outside.pressure", "value": 101325},    # 1013.25 hPa
                    {"path": "environment.outside.temperature", "value": 293.15}, # 20.0 C
                    {"path": "propulsion.main.runTime", "value": 36000},          # 10.0 h
                    {"path": "tanks.fuel.0.currentLevel", "value": 0.72},         # 72.0 %
                    {"path": "electrical.batteries.house.voltage", "value": 12.8},
                ],
            }
        ],
    }
    res = client.post(
        "/api/v1/tracking/ingest/signalk",
        headers={"X-Tracking-Token": raw_token},
        json=delta,
    )
    assert res.status_code == 200, res.text
    assert res.json()["point_created"] is True
    assert res.json()["telemetry_updated"] is True

    track = client.get(f"/api/v1/gps/vessel/{vid}", headers=owner_h).json()
    assert len(track) == 1
    assert track[0]["source"] == "signalk"
    assert track[0]["speed"] == pytest.approx(6.0, abs=0.05)
    assert track[0]["course"] == pytest.approx(90.0, abs=0.1)

    # RBAC on telemetry read
    assert client.get(f"/api/v1/tracking/vessel/{vid}/telemetry", headers=other_h).status_code == 403
    tel = client.get(f"/api/v1/tracking/vessel/{vid}/telemetry", headers=owner_h)
    assert tel.status_code == 200
    body = tel.json()
    assert body["wind_speed_kn"] == pytest.approx(10.0, abs=0.05)
    assert body["wind_dir_deg"] == pytest.approx(180.0, abs=0.1)
    assert body["depth_m"] == pytest.approx(8.4)
    assert body["pressure_hpa"] == pytest.approx(1013.2, abs=0.2)
    assert body["temperature_c"] == pytest.approx(20.0, abs=0.1)
    assert body["engine_hours"] == pytest.approx(10.0)
    assert body["fuel_pct"] == pytest.approx(72.0)
    assert body["battery_v"] == pytest.approx(12.8)


def test_public_widget_respects_private_overlap(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "wdowner")
    vid = _create_vessel(client, owner_h, name="SV Public")['id']

    # Public voyage covers whole day; private voyage covers 12:00..18:00
    pub = client.post("/api/v1/logbooks", headers=owner_h, json={
        "vessel_id": vid, "title": "Veřejná plavba", "is_public": True,
        "started_at": "2026-12-25T00:00:00", "ended_at": "2026-12-25T23:59:59",
    })
    assert pub.status_code == 201
    priv = client.post("/api/v1/logbooks", headers=owner_h, json={
        "vessel_id": vid, "title": "Soukromá zátoka", "is_public": False,
        "started_at": "2026-12-25T12:00:00", "ended_at": "2026-12-25T18:00:00",
    })
    assert priv.status_code == 201

    # Add earlier public point (10:00) and later private-overlap point (14:00)
    client.post("/api/v1/gps", headers=owner_h, json={
        "vessel_id": vid, "timestamp": "2026-12-25T10:00:00Z", "latitude": 38.80, "longitude": 20.70, "speed": 5.0,
    })
    client.post("/api/v1/gps", headers=owner_h, json={
        "vessel_id": vid, "timestamp": "2026-12-25T14:00:00Z", "latitude": 39.99, "longitude": 21.99, "speed": 1.0,
    })

    w = client.get("/api/v1/tracking/public/widget")
    assert w.status_code == 200
    voyages = w.json()["voyages"]
    assert len(voyages) == 1
    assert voyages[0]["title"] == "Veřejná plavba"
    # Latest exposed point MUST be 10:00 (38.80), never 14:00 (39.99) inside private voyage
    assert voyages[0]["latest_point"]["latitude"] == pytest.approx(38.80)


def test_mcp_readonly_jsonrpc_jwt_and_tracking_token_rbac(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "mcpowner")
    other_h, _ = _register_and_login(client, "mcpother")
    v1 = _create_vessel(client, owner_h, name="Loď 1")["id"]
    v2 = _create_vessel(client, other_h, name="Loď 2")["id"]
    lb1 = client.post("/api/v1/logbooks", headers=owner_h, json={
        "vessel_id": v1, "title": "Plavba 1", "is_public": True, "started_at": "2026-12-25T00:00:00",
    }).json()["id"]
    client.post(f"/api/v1/entries/logbook/{lb1}", headers=owner_h, json={
        "logbook_id": lb1, "timestamp": "2026-12-25T09:00:00Z", "notes": "Vyplutí na jih",
    })
    tok1 = client.post(f"/api/v1/tracking/vessel/{v1}/token/rotate", headers=owner_h).json()["token"]

    # Discovery GET
    disc = client.get("/api/v1/mcp")
    assert disc.status_code == 200
    assert disc.json()["readOnly"] is True
    assert len(disc.json()["tools"]) == 5

    # Anonymous POST -> 401
    assert client.post("/api/v1/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401

    # Initialize & tools/list via JWT
    init = client.post("/api/v1/mcp", headers=owner_h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize"}).json()
    assert init["result"]["serverInfo"]["name"] == "namornici-logbook-mcp"

    tools = client.post("/api/v1/mcp", headers=owner_h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()
    assert len(tools["result"]["tools"]) == 5
    assert all(t["annotations"]["readOnlyHint"] is True for t in tools["result"]["tools"])

    # list_vessels scoped to tracking token (only v1)
    tr_h = {"X-Tracking-Token": tok1}
    lv = client.post("/api/v1/mcp", headers=tr_h, json={
        "jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_vessels", "arguments": {}},
    }).json()
    parsed = json.loads(lv["result"]["content"][0]["text"])
    assert [x["id"] for x in parsed["vessels"]] == [v1]

    # Foreign vessel rejected with JSON-RPC -32003
    forb = client.post("/api/v1/mcp", headers=tr_h, json={
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "get_vessel_status", "arguments": {"vessel_id": v2}},
    }).json()
    assert forb["error"]["code"] == -32003

    # get_logbook_entries returns entry for authorized vessel
    ent = client.post("/api/v1/mcp", headers=tr_h, json={
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "get_logbook_entries", "arguments": {"vessel_id": v1, "limit": 5}},
    }).json()
    assert "Vyplutí na jih" in ent["result"]["content"][0]["text"]

    # Unknown method -> -32601
    unk = client.post("/api/v1/mcp", headers=owner_h, json={"jsonrpc": "2.0", "id": 6, "method": "resources/write"}).json()
    assert unk["error"]["code"] == -32601
