"""Milestone 1 regression tests: PlannedRoute CRUD/RBAC, GPX 1.1, ASW provider, AI analysis."""
import json
from io import BytesIO

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.main import app
from app.config import settings
from app.database import Base, get_db
from app.services import ai_service, route_service, routing_providers
from app.services.ai_rate_limit import reset_ai_rate_limits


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
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_URL", None)
    monkeypatch.setattr(settings, "SEAROUTER_URL", "http://mock-asw:3000")
    monkeypatch.setattr(settings, "SEAROUTER_API_KEY", "synthetic-asw-key")
    reset_ai_rate_limits()

    with TestClient(app) as client:
        yield client

    reset_ai_rate_limits()
    app.dependency_overrides.clear()
    engine.dispose()


def _login(client: TestClient, username: str):
    r = client.post("/api/v1/auth/register", json={
        "username": username,
        "email": f"{username}@example.invalid",
        "password": "StrongPass123!",
    })
    assert r.status_code == 201, r.text
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": "StrongPass123!"})
    assert t.status_code == 200, t.text
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def _create_vessel_and_logbook(client: TestClient, headers: dict, *, is_public: bool = True):
    v = client.post("/api/v1/vessels", json={"name": "SV Sophia"}, headers=headers).json()
    lb = client.post(
        "/api/v1/logbooks",
        json={"vessel_id": v["id"], "title": "Lefkada 2026", "is_public": is_public, "started_at": "2026-06-13T00:00:00"},
        headers=headers,
    ).json()
    return v, lb


def test_geodesy_and_gpx_roundtrip_and_xxe_safety():
    # Lefkada -> Fiskardo straight line ~23 NM south-southwest
    d = route_service.haversine_nm(38.83, 20.715, 38.46, 20.58)
    b = route_service.initial_bearing_deg(38.83, 20.715, 38.46, 20.58)
    assert 20.0 < d < 26.0
    assert 185.0 < b < 210.0

    wps = [
        {"name": "Lefkada", "latitude": 38.83, "longitude": 20.715, "notes": "Start"},
        {"name": "Fiskardo", "latitude": 38.46, "longitude": 20.58, "notes": "Cíl"},
    ]
    gpx_str = route_service.build_route_gpx(
        "Lefkada - Fiskardo", wps, [[20.715, 38.83], [20.7, 38.65], [20.58, 38.46]], "Test trasa"
    )
    name, parsed, ds = route_service.parse_gpx_bytes(gpx_str.encode("utf-8"))
    assert name == "Lefkada - Fiskardo" and not ds
    assert len(parsed) == 2 and parsed[0]["name"] == "Lefkada"

    # Reject XXE entity expansion
    xxe = b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><gpx><rte><rtept lat="38" lon="20"><name>&xxe;</name></rtept></rte></gpx>'
    with pytest.raises(ValueError):
        route_service.parse_gpx_bytes(xxe)


def test_routes_crud_rbac_gpx_export_and_public_view(env):
    client = env
    owner_h = _login(client, "r_owner")
    other_h = _login(client, "r_other")
    v, pub_lb = _create_vessel_and_logbook(client, owner_h, is_public=True)
    _, priv_lb = _create_vessel_and_logbook(client, owner_h, is_public=False)

    created = client.post("/api/v1/routes", json={
        "vessel_id": v["id"],
        "logbook_id": pub_lb["id"],
        "name": "Den 1: Lefkada → Sivota",
        "is_public": True,
        "routing_engine": "asw",
        "avg_speed_kn": 6.0,
        "waypoints": [
            {"name": "Lefkada", "latitude": 38.83, "longitude": 20.715},
            {"name": "Sivota", "latitude": 38.62, "longitude": 20.68},
        ],
    }, headers=owner_h)
    assert created.status_code == 201, created.text
    rid = created.json()["id"]
    assert created.json()["total_distance_nm"] > 10.0
    assert len(created.json()["legs"]) == 1

    # Stranger cannot read, update, export, or delete
    assert client.get(f"/api/v1/routes/{rid}", headers=other_h).status_code == 403
    assert client.put(f"/api/v1/routes/{rid}", json={"name": "Hack"}, headers=other_h).status_code == 403
    assert client.delete(f"/api/v1/routes/{rid}", headers=other_h).status_code == 403

    # Public endpoint exposes public routes on public logbook only
    pub_res = client.get(f"/api/v1/routes/public/logbook/{pub_lb['id']}")
    assert pub_res.status_code == 200 and len(pub_res.json()) == 1
    assert client.get(f"/api/v1/routes/public/logbook/{priv_lb['id']}").status_code == 403

    # GPX export & re-import roundtrip
    exp = client.get(f"/api/v1/routes/{rid}/export.gpx", headers=owner_h)
    assert exp.status_code == 200 and "application/gpx+xml" in exp.headers["content-type"]
    imp = client.post(
        "/api/v1/routes/import-gpx",
        files={"file": ("den1.gpx", exp.content, "application/gpx+xml")},
        headers=owner_h,
    )
    assert imp.status_code == 200 and len(imp.json()["waypoints"]) == 2

    # Update & delete
    upd = client.put(f"/api/v1/routes/{rid}", json={"avg_speed_kn": 5.0}, headers=owner_h)
    assert upd.status_code == 200 and upd.json()["avg_speed_kn"] == 5.0
    assert client.delete(f"/api/v1/routes/{rid}", headers=owner_h).status_code == 200
    assert client.get(f"/api/v1/routes/{rid}", headers=owner_h).status_code == 404


def test_asw_provider_multi_leg_warnings_and_unconfigured_503(env, monkeypatch):
    client = env
    headers = _login(client, "asw_user")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/ready":
            return httpx.Response(200, text="ok")
        assert request.headers.get("X-Api-Key") == "synthetic-asw-key"
        return httpx.Response(200, json={
            "distance_nm": 12.5,
            "land_legs": [0],
            "geometry": {
                "type": "LineString",
                "coordinates": [[20.715, 38.83], [20.73, 38.72], [20.68, 38.62]],
            },
        })

    asw = routing_providers._PROVIDERS["asw"]
    monkeypatch.setattr(
        asw, "_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://mock-asw:3000", timeout=timeout),
    )

    provs = client.get("/api/v1/routes/providers", headers=headers)
    assert provs.status_code == 200
    by_id = {p["id"]: p for p in provs.json()["providers"]}
    assert by_id["manual"]["available"] is True
    assert by_id["asw"]["available"] is True

    ar = client.post("/api/v1/routes/autoroute", json={
        "engine": "asw",
        "shore_buffer_nm": 0.3,
        "canals": True,
        "avg_speed_kn": 5.0,
        "waypoints": [
            {"name": "WP1", "latitude": 38.83, "longitude": 20.715},
            {"name": "WP2", "latitude": 38.62, "longitude": 20.68},
            {"name": "WP3", "latitude": 38.46, "longitude": 20.58},
        ],
    }, headers=headers)
    assert ar.status_code == 200, ar.text
    body = ar.json()
    assert body["total_distance_nm"] == 25.0
    assert body["estimated_duration_hours"] == 5.0
    assert len(body["land_legs"]) == 2
    assert body["warnings"]

    # Unconfigured ASW returns 503
    monkeypatch.setattr(settings, "SEAROUTER_URL", None)
    miss = client.post("/api/v1/routes/autoroute", json={
        "engine": "asw",
        "waypoints": [
            {"latitude": 38.83, "longitude": 20.715},
            {"latitude": 38.62, "longitude": 20.68},
        ],
    }, headers=headers)
    assert miss.status_code == 503


def test_route_weather_ai_analysis_and_fallback(env, monkeypatch):
    client = env
    headers = _login(client, "ai_route_user")
    v, lb = _create_vessel_and_logbook(client, headers)
    rid = client.post("/api/v1/routes", json={
        "vessel_id": v["id"],
        "logbook_id": lb["id"],
        "name": "Test AI Trasa",
        "waypoints": [
            {"name": "Lefkada", "latitude": 38.83, "longitude": 20.715},
            {"name": "Vathi", "latitude": 38.36, "longitude": 20.72},
        ],
    }, headers=headers).json()["id"]

    async def fake_w(lat, lng):
        return {
            "wind_speed": 15.0, "wind_gusts": 22.0, "wind_direction": "NW", "wind_direction_deg": 315.0,
            "pressure": 1012.0,
            "marine": {"wave_height": 0.9, "swell_wave_height": 0.4},
            "pressure_trend": {"delta_3h_hpa": -1.2, "is_storm_warning": False},
            "comfort_index": {"score": 71, "label": "Dobré"},
        }

    monkeypatch.setattr(route_service, "fetch_marine_and_weather", fake_w)

    # Deterministic fallback when no AI provider configured
    fb = client.post(f"/api/v1/routes/{rid}/analyze", headers=headers)
    assert fb.status_code == 200
    assert fb.json()["ai_powered"] is False
    assert len(fb.json()["checkpoints"]) >= 2

    # With AI configured
    async def fake_llm(prompt, *, tier="default"):
        assert tier == "complex"
        return "Ideální zadobok z NW, mějte připravený první ref."

    monkeypatch.setattr(route_service, "is_ai_configured", lambda: True)
    monkeypatch.setattr(route_service, "call_llm", fake_llm)
    ai_ok = client.post(f"/api/v1/routes/{rid}/analyze", headers=headers)
    assert ai_ok.status_code == 200
    assert ai_ok.json()["ai_powered"] is True
    assert "zadobok" in ai_ok.json()["summary"]
