"""Phase 2 regression tests: Open-Meteo Marine, Comfort Index, State Machine, AI Briefing/Chronicle, EXIF Media."""
import asyncio
from datetime import datetime, timedelta, timezone
from io import BytesIO
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from PIL.TiffImagePlugin import IFDRational
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.main import app
from app.config import settings
from app.database import Base, get_db
from app.models import AnchorLog, GpsPoint, LogEntry, Logbook, Media, Vessel
from app.api.v1 import media as media_router
from app.api.v1 import weather as weather_router
from app.api.v1 import ai as ai_router
from app.services.marine_weather_service import compute_comfort_index, compute_pressure_trend
from app.services.voyage_state_machine import classify_vessel_state, evaluate_vessel_automation
from app.services.ai_service import infer_voice_category


@pytest.fixture()
def env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_URL", None)
    monkeypatch.setattr(media_router, "MEDIA_DIR", tmp_path / "media")

    with TestClient(app) as client:
        yield client, TestingSession, tmp_path

    app.dependency_overrides.clear()
    engine.dispose()


def _register_and_login(client: TestClient, username: str, password: str = "StrongPass123!"):
    r = client.post("/api/v1/auth/register", json={
        "username": username,
        "email": f"{username}@example.invalid",
        "password": password,
    })
    assert r.status_code == 201, r.text
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": password})
    assert t.status_code == 200, t.text
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def _create_vessel_and_logbook(client: TestClient, headers: dict, *, is_public: bool = True):
    v = client.post("/api/v1/vessels", json={"name": "SV Njoror"}, headers=headers).json()
    lb = client.post(
        "/api/v1/logbooks",
        json={"vessel_id": v["id"], "title": "Ionian Test", "is_public": is_public, "started_at": "2026-12-25T00:00:00"},
        headers=headers,
    ).json()
    return v, lb


def _make_jpeg_with_exif_gps() -> bytes:
    """Create an in-memory JPEG containing EXIF GPS N 38.8300, E 20.7150 and DateTimeOriginal."""
    img = Image.new("RGB", (640, 480), color=(30, 120, 200))
    exif = img.getexif()
    exif[271] = "TestCam"
    exif[272] = "MarineX"
    exif[36867] = "2026:12:25 10:15:00"
    # GPS IFD (34853)
    gps_ifd = {
        1: "N",
        2: (IFDRational(38, 1), IFDRational(49, 1), IFDRational(4800, 100)),  # 38.83
        3: "E",
        4: (IFDRational(20, 1), IFDRational(42, 1), IFDRational(5400, 100)),  # 20.715
    }
    exif[34853] = gps_ifd
    buf = BytesIO()
    img.save(buf, format="JPEG", exif=exif)
    return buf.getvalue()


def test_marine_weather_comfort_index_and_pressure_trend(env, monkeypatch):
    client, _, _ = env
    owner_h = _register_and_login(client, "wowner")
    v, _ = _create_vessel_and_logbook(client, owner_h)

    # Pressure trend: rapid drop (-4.0 hPa in 3h) triggers storm warning
    times = ["2026-12-25T06:00", "2026-12-25T07:00", "2026-12-25T08:00", "2026-12-25T09:00"]
    pressures = [1014.0, 1013.0, 1011.5, 1010.0]
    pt = compute_pressure_trend(times, pressures, "2026-12-25T09:00", 1010.0)
    assert pt["delta_3h_hpa"] == -4.0
    assert pt["trend"] == "rapid_drop"
    assert pt["is_storm_warning"] is True

    # Comfort Index: calm vs rough storm
    calm = compute_comfort_index(wind_kn=8.0, wave_height_m=0.3, wave_period_s=6.0, pressure_delta_3h=0.2)
    storm = compute_comfort_index(wind_kn=32.0, wave_height_m=3.5, wave_period_s=5.0, pressure_delta_3h=-4.5)
    assert calm["score"] >= 85 and calm["level"] == "excellent"
    assert storm["score"] <= 25 and storm["level"] in ("rough", "dangerous")

    # Enriched weather endpoint
    async def fake_fetch(lat, lng, **kwargs):
        return {
            "temperature": 19.0, "humidity": 65.0, "pressure": 1010.0,
            "wind_speed": 14.0, "wind_gusts": 21.0, "wind_direction": "NW", "wind_direction_deg": 315.0,
            "visibility": 10.0, "sea_state": "2 — Smooth", "clouds": 40.0,
            "location": {"lat": lat, "lng": lng}, "wind_barb": {"symbol": "14"},
            "marine": {"wave_height": 0.9, "wave_period": 5.5, "swell_wave_height": 0.5, "current_speed_kn": 0.8, "sea_surface_temp": 18.2},
            "pressure_trend": pt, "comfort_index": calm, "forecast": [], "is_fallback": False,
        }

    monkeypatch.setattr(weather_router, "fetch_marine_and_weather", fake_fetch)
    res = client.get(f"/api/v1/weather/vessel/{v['id']}", headers=owner_h)
    assert res.status_code == 200
    body = res.json()
    assert body["is_fallback"] is False
    assert body["marine"]["wave_height"] == 0.9
    assert body["pressure_trend"]["is_storm_warning"] is True
    assert body["comfort_index"]["score"] == calm["score"]

    # Fallback when upstream returns None still returns HTTP 200
    async def fail_fetch(lat, lng, **kwargs):
        return None

    monkeypatch.setattr(weather_router, "fetch_marine_and_weather", fail_fetch)
    fb = client.get(f"/api/v1/weather/vessel/{v['id']}", headers=owner_h)
    assert fb.status_code == 200
    assert fb.json()["is_fallback"] is True
    assert fb.json()["marine"] is None


def test_voyage_state_machine_transitions_and_automation_entries(env):
    client, Session, _ = env
    owner_h = _register_and_login(client, "smowner")
    v, lb = _create_vessel_and_logbook(client, owner_h)

    t0 = datetime(2026, 12, 25, 10, 0, 0)

    def make_pts(speed, course, count=3):
        return [
            GpsPoint(vessel_id=v["id"], timestamp=t0 + timedelta(minutes=i * 3), latitude=38.83, longitude=20.715, speed=speed, course=course)
            for i in range(count)
        ]

    # Pure state classification
    assert classify_vessel_state(recent_points=make_pts(0.1, 0), active_anchor=False, place_type="marina", wind_speed_kn=5.0, wind_dir_deg=180.0, prev_state="UNKNOWN") == "MOORED"
    assert classify_vessel_state(recent_points=make_pts(0.2, 0), active_anchor=True, place_type="bay", wind_speed_kn=12.0, wind_dir_deg=180.0, prev_state="MOORED") == "ANCHORED"
    assert classify_vessel_state(recent_points=make_pts(5.8, 90), active_anchor=False, place_type="open_sea", wind_speed_kn=14.0, wind_dir_deg=180.0, prev_state="MOORED") == "UNDERWAY_SAIL"
    # Dead upwind (<35°) or light wind -> UNDERWAY_MOTOR
    assert classify_vessel_state(recent_points=make_pts(5.5, 180), active_anchor=False, place_type="open_sea", wind_speed_kn=14.0, wind_dir_deg=190.0, prev_state="MOORED") == "UNDERWAY_MOTOR"
    # Hysteresis band (0.9 kn) keeps previous state
    assert classify_vessel_state(recent_points=make_pts(0.9, 90), active_anchor=False, place_type="open_sea", wind_speed_kn=14.0, wind_dir_deg=180.0, prev_state="UNDERWAY_SAIL") == "UNDERWAY_SAIL"

    # Full DB evaluation: MOORED -> UNDERWAY_SAIL + rapid drop alarm + cooldown idempotency
    async def fake_weather(lat, lng):
        return {
            "wind_speed": 14.0, "wind_direction": "S", "wind_direction_deg": 180.0,
            "pressure": 1005.0, "temperature": 18.0, "sea_state": "2 — Smooth",
            "marine": {"wave_height": 0.8},
            "pressure_trend": {"delta_3h_hpa": -3.5, "trend": "rapid_drop", "label": "Prudký pokles tlaku", "is_storm_warning": True},
            "comfort_index": {"score": 55, "level": "moderate", "label": "Zvýšená náročnost", "advice": "Refujte."},
        }

    async def fake_geo_marina(lat, lng):
        return {"display_name": "D-Marin Lefkas", "place_name": "D-Marin Lefkas", "place_type": "marina"}

    async def fake_geo_sea(lat, lng):
        return {"display_name": "Ionian Sea", "place_name": "", "place_type": "open_sea"}

    with Session() as db:
        vessel = db.get(Vessel, v["id"])
        logbook = db.get(Logbook, lb["id"])
        for p in make_pts(0.1, 0):
            db.add(p)
        db.commit()

        # First evaluation initializes state MOORED (no transition entry from UNKNOWN)
        r1 = asyncio.run(evaluate_vessel_automation(
            db, vessel, logbook, now_utc=t0 + timedelta(minutes=8),
            weather_fetcher=fake_weather, geocode_fetcher=fake_geo_marina,
        ))
        db.commit()
        assert r1["state"] == "MOORED"
        assert "entry:pressure_alert" in r1["actions"]

        # Move vessel underway under sail
        t1 = t0 + timedelta(minutes=30)
        for i in range(3):
            db.add(GpsPoint(vessel_id=v["id"], timestamp=t1 + timedelta(minutes=i * 3), latitude=38.85 + i * 0.005, longitude=20.73, speed=6.2, course=90.0))
        db.commit()

        r2 = asyncio.run(evaluate_vessel_automation(
            db, vessel, logbook, now_utc=t1 + timedelta(minutes=8),
            weather_fetcher=fake_weather, geocode_fetcher=fake_geo_sea,
        ))
        db.commit()
        assert r2["state"] == "UNDERWAY_SAIL"
        assert "entry:transition" in r2["actions"]
        # Pressure alert cooldown prevents duplicate safety entry
        assert "entry:pressure_alert" not in r2["actions"]

        # Re-running 2 min later produces no duplicate entry
        r3 = asyncio.run(evaluate_vessel_automation(
            db, vessel, logbook, now_utc=t1 + timedelta(minutes=10),
            weather_fetcher=fake_weather, geocode_fetcher=fake_geo_sea,
        ))
        db.commit()
        assert "entry:transition" not in r3["actions"]
        assert "entry:periodic" not in r3["actions"]


def test_ai_briefing_chronicle_and_automation_rbac(env, monkeypatch):
    client, _, _ = env
    owner_h = _register_and_login(client, "aiowner")
    other_h = _register_and_login(client, "aistranger")
    v, lb = _create_vessel_and_logbook(client, owner_h)

    async def fake_w(lat, lng):
        return {
            "wind_speed": 10.0, "wind_gusts": 14.0, "wind_direction": "NW", "pressure": 1015.0,
            "marine": {"wave_height": 0.4, "wave_period": 5.0, "swell_wave_height": 0.2, "current_speed_kn": 0.5, "sea_surface_temp": 19.0},
            "pressure_trend": {"delta_3h_hpa": 0.3, "label": "Stabilní tlak", "is_storm_warning": False},
            "comfort_index": {"score": 88, "level": "excellent", "label": "Výborné podmínky", "advice": "Příjemná plavba."},
        }

    monkeypatch.setattr(ai_router, "fetch_marine_and_weather", fake_w)

    # RBAC checks
    assert client.get(f"/api/v1/ai/vessel/{v['id']}/automation", headers=other_h).status_code == 403
    assert client.put(f"/api/v1/ai/vessel/{v['id']}/automation", json={"auto_log_enabled": False}, headers=other_h).status_code == 403
    assert client.post(f"/api/v1/ai/vessel/{v['id']}/briefing", headers=other_h).status_code == 403
    assert client.post(f"/api/v1/ai/logbook/{lb['id']}/chronicle", json={}, headers=other_h).status_code == 403

    # Update automation settings
    upd = client.put(
        f"/api/v1/ai/vessel/{v['id']}/automation",
        json={"auto_log_enabled": False, "hourly_interval_min": 30},
        headers=owner_h,
    )
    assert upd.status_code == 200
    assert upd.json()["auto_log_enabled"] is False
    assert upd.json()["hourly_interval_min"] == 30

    # Morning briefing deterministic fallback without API key
    br = client.post(f"/api/v1/ai/vessel/{v['id']}/briefing", headers=owner_h)
    assert br.status_code == 200
    assert br.json()["ai_powered"] is False
    assert "Comfort Index: 88/100" in br.json()["briefing"]

    # Evening chronicle + save as LogEntry
    ch = client.post(
        f"/api/v1/ai/logbook/{lb['id']}/chronicle",
        json={"date": "2026-12-25", "save_as_entry": True, "language": "cs"},
        headers=owner_h,
    )
    assert ch.status_code == 200
    assert ch.json()["ai_powered"] is False
    assert ch.json()["entry_id"] is not None

    # Voice-to-log returns 503 when GOOGLE_API_KEY is missing
    v_res = client.post(
        "/api/v1/ai/voice-to-log",
        files={"file": ("note.webm", b"fake-audio", "audio/webm")},
        headers=owner_h,
    )
    assert v_res.status_code == 503
    assert infer_voice_category("Spustili jsme kotvu na 40 m řetězu") == "anchor"


def test_media_exif_gps_upload_pinning_access_and_delete(env):
    client, Session, tmp_path = env
    owner_h = _register_and_login(client, "photoowner")
    other_h = _register_and_login(client, "photostranger")
    _, pub_lb = _create_vessel_and_logbook(client, owner_h, is_public=True)
    _, priv_lb = _create_vessel_and_logbook(client, owner_h, is_public=False)

    # Reject non-image upload
    bad = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": pub_lb["id"]},
        files={"file": ("notes.txt", b"not an image", "text/plain")},
        headers=owner_h,
    )
    assert bad.status_code == 400

    # Upload JPEG with EXIF GPS
    jpeg_bytes = _make_jpeg_with_exif_gps()
    up = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": pub_lb["id"], "caption": "Západ v Lefkadě"},
        files={"file": ("sunset.jpg", jpeg_bytes, "image/jpeg")},
        headers=owner_h,
    )
    assert up.status_code == 201, up.text
    item = up.json()
    media_id = item["id"]
    assert item["gps_latitude"] == pytest.approx(38.83, abs=0.001)
    assert item["gps_longitude"] == pytest.approx(20.715, abs=0.001)
    assert item["camera"] == "TestCam MarineX"

    # Thumbnail & original exist on disk
    assert (tmp_path / "media" / f"{media_id}.jpg").exists()
    assert (tmp_path / "media" / f"{media_id}_thumb.jpg").exists()

    # Auto-created LogEntry carries EXIF coordinates
    entries = client.get(f"/api/v1/entries/logbook/{pub_lb['id']}", headers=owner_h).json()
    assert len(entries) == 1
    assert entries[0]["latitude"] == pytest.approx(38.83, abs=0.001)

    # RBAC: stranger forbidden; public read allowed for public logbook
    assert client.get(f"/api/v1/media/logbook/{pub_lb['id']}", headers=other_h).status_code == 403
    assert client.get(f"/api/v1/media/{media_id}/file", headers=other_h).status_code == 403
    assert client.get(f"/api/v1/media/public/{media_id}/file").status_code == 200
    assert client.get(f"/api/v1/media/public/{media_id}/thumb").status_code == 200
    assert client.get(f"/api/v1/media/public/logbook/{priv_lb['id']}").status_code == 403

    # Delete removes DB row AND files on disk
    assert client.delete(f"/api/v1/media/{media_id}", headers=owner_h).status_code == 200
    assert not (tmp_path / "media" / f"{media_id}.jpg").exists()
    assert not (tmp_path / "media" / f"{media_id}_thumb.jpg").exists()
