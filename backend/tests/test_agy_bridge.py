"""Tests for agy bridge integration: model routing, voice-to-log, document extraction, and fallback."""
import asyncio
import json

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
from app.api.v1 import ai as ai_router
from app.services import ai_service, document_ai
from app.services.ai_rate_limit import reset_ai_rate_limits


@pytest.fixture()
def test_env(monkeypatch):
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
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", "/tmp/mock-agy.sock")
    monkeypatch.setattr(settings, "AGY_BRIDGE_URL", None)
    monkeypatch.setattr(settings, "AGY_MODEL_DEFAULT", "gemini-helium-high")
    monkeypatch.setattr(settings, "AGY_MODEL_COMPLEX", "gemini-4-neon-high")

    reset_ai_rate_limits()
    with TestClient(app) as client:
        yield client
    reset_ai_rate_limits()

    app.dependency_overrides.clear()
    engine.dispose()


def _register_and_login(client: TestClient, username: str = "agyuser"):
    r = client.post("/api/v1/auth/register", json={
        "username": username,
        "email": f"{username}@example.invalid",
        "password": "StrongPass123!",
    })
    assert r.status_code == 201, r.text
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": "StrongPass123!"})
    assert t.status_code == 200, t.text
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_model_routing_default_vs_complex(monkeypatch):
    calls = []

    async def fake_generate(prompt, *, tier="default", json_schema=None):
        calls.append({"tier": tier, "model": ai_service._agy_model_for_tier(tier), "json_schema": json_schema})
        return {"text": "Testovací zápis.", "structured_output": None}

    def fake_generate_sync(prompt, *, tier="default", json_schema=None):
        calls.append({"tier": tier, "model": ai_service._agy_model_for_tier(tier), "json_schema": json_schema})
        return {"text": "{}", "structured_output": {"vessel_name": "SV Njoror", "voyage_from": "Lefkada"}}

    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", "/tmp/mock-agy.sock")
    monkeypatch.setattr(settings, "AGY_MODEL_DEFAULT", "gemini-helium-high")
    monkeypatch.setattr(settings, "AGY_MODEL_COMPLEX", "gemini-4-neon-high")
    monkeypatch.setattr(ai_service, "call_agy_generate", fake_generate)
    monkeypatch.setattr(document_ai, "call_agy_generate_sync", fake_generate_sync)

    asyncio.run(ai_service.generate_hourly_log_entry("SV Njoror", "10:00", 38.8, 20.7, {}, 5.5, {}))
    asyncio.run(ai_service.generate_state_transition_entry("SV Njoror", "MOORED", "UNDERWAY_SAIL", "10:15", 38.8, 20.7, {}, 5.2, 180, {}))
    asyncio.run(ai_service.generate_narrative_from_gps("10:00", "12:00", 38.8, 20.7, 38.9, 20.8, 5.1, 6.4, 20))
    asyncio.run(ai_service.generate_morning_weather_briefing("SV Njoror", "07:00", 38.8, 20.7, {}))
    asyncio.run(ai_service.generate_evening_chronicle("SV Njoror", "2026-12-25", {"distance_nm": 12.3}, "", {}))
    extracted = document_ai.analyze_document_with_gemini("Charter contract for SV Njoror from Lefkada")

    assert extracted["vessel_name"] == "SV Njoror"
    assert [(c["tier"], c["model"]) for c in calls] == [
        ("default", "gemini-helium-high"),
        ("default", "gemini-helium-high"),
        ("default", "gemini-helium-high"),
        ("complex", "gemini-4-neon-high"),
        ("complex", "gemini-4-neon-high"),
        ("complex", "gemini-4-neon-high"),
    ]
    assert calls[-1]["json_schema"] is document_ai.DOCUMENT_EXTRACTION_SCHEMA


def test_voice_to_log_via_agy_bridge_and_503_when_unconfigured(test_env, monkeypatch):
    client = test_env
    headers = _register_and_login(client)
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/transcribe"
        body = json.loads(request.content.decode("utf-8"))
        seen["model"] = body["model"]
        seen["mime_type"] = body["mime_type"]
        return httpx.Response(200, json={"text": "Spustili jsme kotvu na 35 metrů řetězu."})

    def fake_client(timeout: float):
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://agy-bridge", timeout=timeout)

    monkeypatch.setattr(ai_service, "_agy_async_client", fake_client)

    ok = client.post(
        "/api/v1/ai/voice-to-log",
        files={"file": ("note.webm", b"fake-webm-bytes", "audio/webm")},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["text"] == "Spustili jsme kotvu na 35 metrů řetězu."
    assert ok.json()["suggested_category"] == "anchor"
    assert seen == {"model": "gemini-helium-high", "mime_type": "audio/webm"}

    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_URL", None)
    missing = client.post(
        "/api/v1/ai/voice-to-log",
        files={"file": ("note.webm", b"fake-webm-bytes", "audio/webm")},
        headers=headers,
    )
    assert missing.status_code == 503


def test_agy_bridge_failure_falls_back_gracefully(monkeypatch):
    async def boom(prompt, *, tier="default", json_schema=None):
        raise RuntimeError("bridge unavailable")

    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", "/tmp/mock-agy.sock")
    monkeypatch.setattr(ai_service, "call_agy_generate", boom)

    briefing, b_ai = asyncio.run(ai_service.generate_morning_weather_briefing("SV Njoror", "07:00", 38.8, 20.7, {}))
    chronicle, c_ai = asyncio.run(ai_service.generate_evening_chronicle("SV Njoror", "2026-12-25", {"distance_nm": 10.0}, "", {}))
    assert b_ai is False and "Ranní briefing" in briefing
    assert c_ai is False and "Večerní kronika" in chronicle


def test_registration_guard_bootstrap_and_invite(test_env, monkeypatch):
    client = test_env
    monkeypatch.setattr(settings, "ALLOW_PUBLIC_REGISTRATION", False)
    monkeypatch.setattr(settings, "ALLOW_FIRST_USER_BOOTSTRAP", True)
    monkeypatch.setattr(settings, "REGISTRATION_INVITE_CODE", "SECRET-INVITE-2026")

    # First user succeeds via bootstrap
    r1 = client.post("/api/v1/auth/register", json={
        "username": "captain1",
        "email": "captain1@example.invalid",
        "password": "StrongPass123!",
    })
    assert r1.status_code == 201, r1.text

    # Second user without invite fails with 403
    r2 = client.post("/api/v1/auth/register", json={
        "username": "stranger1",
        "email": "stranger1@example.invalid",
        "password": "StrongPass123!",
    })
    assert r2.status_code == 403

    # Second user with wrong invite fails with 403
    r3 = client.post("/api/v1/auth/register", json={
        "username": "stranger2",
        "email": "stranger2@example.invalid",
        "password": "StrongPass123!",
        "invite_code": "WRONG",
    })
    assert r3.status_code == 403

    # Second user with valid invite succeeds
    r4 = client.post("/api/v1/auth/register", json={
        "username": "crew2",
        "email": "crew2@example.invalid",
        "password": "StrongPass123!",
        "invite_code": "SECRET-INVITE-2026",
    })
    assert r4.status_code == 201, r4.text

    # Bootstrap disabled blocks even the first user if DB were empty
    monkeypatch.setattr(settings, "ALLOW_FIRST_USER_BOOTSTRAP", False)
    monkeypatch.setattr(settings, "REGISTRATION_INVITE_CODE", None)
    r5 = client.post("/api/v1/auth/register", json={
        "username": "blocked3",
        "email": "blocked3@example.invalid",
        "password": "StrongPass123!",
    })
    assert r5.status_code == 403


def test_ai_rate_limits_general_and_voice_per_user(test_env, monkeypatch):
    client = test_env
    h1 = _register_and_login(client, "rluser1")
    h2 = _register_and_login(client, "rluser2")
    v1 = client.post("/api/v1/vessels", json={"name": "SV Limit 1"}, headers=h1).json()
    v2 = client.post("/api/v1/vessels", json={"name": "SV Limit 2"}, headers=h2).json()

    async def fake_w(lat, lng):
        return {"wind_speed": 10.0, "pressure": 1015.0}

    async def fake_gen(prompt, *, tier="default", json_schema=None):
        return {"text": "Krátký briefing.", "structured_output": None}

    def voice_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "Kotvíme v zátoce."})

    monkeypatch.setattr(ai_router, "fetch_marine_and_weather", fake_w)
    monkeypatch.setattr(ai_service, "call_agy_generate", fake_gen)
    monkeypatch.setattr(
        ai_service,
        "_agy_async_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(voice_handler), base_url="http://agy-bridge", timeout=timeout),
    )
    monkeypatch.setattr(settings, "AI_RATE_LIMIT_PER_HOUR", 2)
    monkeypatch.setattr(settings, "AI_VOICE_RATE_LIMIT_PER_HOUR", 1)

    assert client.post(f"/api/v1/ai/vessel/{v1['id']}/briefing", headers=h1).status_code == 200
    assert client.post(f"/api/v1/ai/vessel/{v1['id']}/briefing", headers=h1).status_code == 200
    r3 = client.post(f"/api/v1/ai/vessel/{v1['id']}/briefing", headers=h1)
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1

    # Different user has independent quota
    assert client.post(f"/api/v1/ai/vessel/{v2['id']}/briefing", headers=h2).status_code == 200

    # Voice bucket is independent from general bucket
    assert client.post("/api/v1/ai/voice-to-log", files={"file": ("n.webm", b"abc", "audio/webm")}, headers=h1).status_code == 200
    rv2 = client.post("/api/v1/ai/voice-to-log", files={"file": ("n.webm", b"abc", "audio/webm")}, headers=h1)
    assert rv2.status_code == 429
    assert int(rv2.headers["Retry-After"]) >= 1


def test_ai_status_endpoint_auth_ok_and_degraded(test_env, monkeypatch):
    client = test_env
    # Unauthenticated -> 401
    assert client.get("/api/v1/ai/status").status_code == 401

    headers = _register_and_login(client, "statususer")
    monkeypatch.setattr(settings, "ALLOW_PUBLIC_REGISTRATION", False)

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "ok": True,
            "logged_in": True,
            "ffmpeg": True,
            "models": {"default": "gemini-helium-high", "complex": "gemini-4-neon-high"},
        })

    monkeypatch.setattr(
        ai_service,
        "_agy_async_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(ok_handler), base_url="http://agy-bridge", timeout=timeout),
    )
    ok = client.get("/api/v1/ai/status", headers=headers)
    assert ok.status_code == 200, ok.text
    body = ok.json()
    assert body["bridge_ok"] is True
    assert body["logged_in"] is True
    assert body["ffmpeg"] is True
    assert body["provider"] == "agy_bridge"
    assert body["public_registration_enabled"] is False
    assert body["models"] == {"default": "gemini-helium-high", "complex": "gemini-4-neon-high"}

    def boom_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("socket down")

    monkeypatch.setattr(
        ai_service,
        "_agy_async_client",
        lambda timeout: httpx.AsyncClient(transport=httpx.MockTransport(boom_handler), base_url="http://agy-bridge", timeout=timeout),
    )
    deg = client.get("/api/v1/ai/status?refresh=true", headers=headers)
    assert deg.status_code == 200
    assert deg.json()["bridge_ok"] is False
    assert deg.json()["bridge_error"] == "ConnectError"
