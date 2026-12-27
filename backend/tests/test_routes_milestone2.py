"""Milestone 2 tests: WeatherRoutingProvider, ORC polars, polar autoroute, and best departure."""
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
from app.services import routing_providers


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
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
    monkeypatch.setattr(settings, "WEATHER_ROUTER_URL", "http://mock-weather:3001")
    monkeypatch.setattr(settings, "WEATHER_ROUTER_API_KEY", "synthetic-weather-key")

    with TestClient(app) as client:
        yield client

    app.dependency_overrides.clear()
    engine.dispose()


def _login(client: TestClient, username: str = "wr_user"):
    r = client.post("/api/v1/auth/register", json={
        "username": username, "email": f"{username}@example.invalid", "password": "StrongPass123!",
    })
    assert r.status_code == 201
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": "StrongPass123!"})
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_weather_router_polars_route_and_best_departure(env, monkeypatch):
    client = env
    assert client.get("/api/v1/routes/polars").status_code == 401
    headers = _login(client)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "boats_count": 7381})
        assert request.headers.get("X-Api-Key") == "synthetic-weather-key"
        if request.url.path == "/boats":
            return httpx.Response(200, json={
                "total": 7381,
                "boats": [{"id": 42, "type": "Bavaria Cruiser 46", "name": "Demo", "sailnumber": "CRO1", "draft": 2.1, "length": 14.27}],
            })
        if request.url.path == "/route":
            return httpx.Response(200, json={
                "engine": "weather",
                "geometry_coordinates": [[20.73, 38.75], [20.66, 38.60], [20.58, 38.46]],
                "total_distance_nm": 22.4,
                "estimated_duration_hours": 3.85,
                "leg_distances_nm": [22.4],
                "tacks": 2,
                "gybes": 1,
                "motor_hours": 0.4,
                "comfort_min": 64,
                "comfort_avg": 81,
                "comfort_max": 92,
                "boat": {"id": 42, "type": "Bavaria Cruiser 46", "draft": 2.1, "length": 14.27},
                "warnings": ["Check official charts."],
            })
        if request.url.path == "/best-departure":
            return httpx.Response(200, json={
                "boat": {"id": 42, "type": "Bavaria Cruiser 46"},
                "options": [
                    {"offset_hours": 0, "duration_hours": 4.2, "comfort_avg": 75, "is_fastest": False, "is_most_comfortable": False},
                    {"offset_hours": 6, "duration_hours": 3.6, "comfort_avg": 88, "is_fastest": True, "is_most_comfortable": True},
                ],
            })
        return httpx.Response(404)

    wr = routing_providers._PROVIDERS["weather"]
    monkeypatch.setattr(
        wr, "_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://mock-weather:3001", timeout=timeout),
    )

    pol = client.get("/api/v1/routes/polars?q=Bavaria+46", headers=headers)
    assert pol.status_code == 200 and pol.json()["boats"][0]["id"] == 42

    ar = client.post("/api/v1/routes/autoroute", json={
        "engine": "weather",
        "avg_speed_kn": 5.5,
        "waypoints": [
            {"name": "Lefkada", "latitude": 38.75, "longitude": 20.73},
            {"name": "Fiskardo", "latitude": 38.46, "longitude": 20.58},
        ],
        "options": {"boat_id": 42, "min_depth_m": 2.6, "tack_penalty_sec": 60},
    }, headers=headers)
    assert ar.status_code == 200, ar.text
    b = ar.json()
    assert b["estimated_duration_hours"] == 3.85
    assert b["metadata"]["tacks"] == 2 and b["metadata"]["comfort_avg"] == 81

    bd = client.post("/api/v1/routes/best-departure", json={
        "boat_id": 42,
        "waypoints": [
            {"latitude": 38.75, "longitude": 20.73},
            {"latitude": 38.46, "longitude": 20.58},
        ],
    }, headers=headers)
    assert bd.status_code == 200
    assert bd.json()["options"][1]["is_fastest"] is True

    # Unconfigured returns 503
    monkeypatch.setattr(settings, "WEATHER_ROUTER_URL", None)
    assert client.get("/api/v1/routes/polars", headers=headers).status_code == 503


def test_weather_router_out_of_mesh_returns_400(env, monkeypatch):
    client = env
    headers = _login(client, "wr_oom")

    def oom_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "Mimo evropský mesh"})

    wr = routing_providers._PROVIDERS["weather"]
    monkeypatch.setattr(
        wr, "_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(oom_handler), base_url="http://mock-weather:3001", timeout=timeout),
    )
    res = client.post("/api/v1/routes/autoroute", json={
        "engine": "weather",
        "waypoints": [{"latitude": 14.0, "longitude": -61.0}, {"latitude": 13.5, "longitude": -61.1}],
    }, headers=headers)
    assert res.status_code == 400 and "mesh" in res.json()["detail"].lower()
