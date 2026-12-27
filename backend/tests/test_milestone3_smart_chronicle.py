"""Milestone 3 tests: schema migration, terrain water/land, ASHORE state machine, video & AI vision media."""
import asyncio
import base64
from datetime import datetime, timedelta
from io import BytesIO

from fastapi.testclient import TestClient
from PIL import Image
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.api.v1 import media as media_api
from app.config import settings
from app.database import Base, ensure_schema_columns, get_db
from app.main import app
from app.models import GpsPoint, Logbook, LogEntry, Vessel
from app.services import ai_service, terrain_service
from app.services.voyage_state_machine import (
    classify_vessel_state,
    compute_day_stats,
    evaluate_vessel_automation,
)


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns(engine)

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
    monkeypatch.setattr(media_api, "MEDIA_DIR", tmp_path / "media")
    terrain_service.clear_terrain_cache()

    with TestClient(app) as client:
        yield client, TestingSession

    app.dependency_overrides.clear()
    engine.dispose()


def _login(client: TestClient, username: str = "m3_user"):
    r = client.post("/api/v1/auth/register", json={
        "username": username, "email": f"{username}@example.invalid", "password": "StrongPass123!",
    })
    assert r.status_code == 201
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": "StrongPass123!"})
    return {"Authorization": f"Bearer {t.json()['access_token']}"}


def _jpeg_bytes() -> bytes:
    buf = BytesIO()
    Image.new("RGB", (64, 48), color=(30, 120, 200)).save(buf, format="JPEG")
    return buf.getvalue()


def test_ensure_schema_columns_is_idempotent():
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with eng.begin() as conn:
        conn.execute(text(
            "CREATE TABLE gps_points (id INTEGER PRIMARY KEY, vessel_id TEXT, timestamp TEXT, latitude REAL, longitude REAL)"
        ))
    ensure_schema_columns(eng)
    ensure_schema_columns(eng)  # second run must be a no-op
    with eng.connect() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(gps_points)")).fetchall()}
    assert {"terrain", "activity_mode", "water_depth_m"}.issubset(cols)
    eng.dispose()


def test_terrain_classification_and_marina_exception(monkeypatch):
    terrain_service.clear_terrain_cache()

    # Altitude > 15m => land immediately
    alt_res = asyncio.run(terrain_service.classify_point_terrain(38.73, 20.66, altitude_m=42.0))
    assert alt_res["terrain"] == "land"
    assert alt_res["source"] == "altitude"

    # Mocked 40m mesh
    async def fake_mesh(points):
        return [{"in_mesh": True, "is_water": True, "depth_m": 12.0, "areas": []}]

    monkeypatch.setattr(terrain_service, "query_weather_router_depth", fake_mesh)
    w_res = asyncio.run(terrain_service.classify_point_terrain(38.70, 20.75))
    assert w_res["terrain"] == "water"
    assert w_res["water_depth_m"] == 12.0

    # Outside mesh fallback to Nominatim inland place
    async def fake_outside(points):
        return [{"in_mesh": False, "is_water": None, "depth_m": None, "areas": []}]

    monkeypatch.setattr(terrain_service, "query_weather_router_depth", fake_outside)
    n_res = asyncio.run(terrain_service.classify_point_terrain(
        14.0, -61.0, place_info={"is_inland_place": True, "place_type": "attraction"}
    ))
    assert n_res["terrain"] == "land"
    assert n_res["source"] == "nominatim"

    # Marina exception: stationary boat touching dock mesh stays MOORED
    now = datetime(2026, 7, 20, 10, 0, 0)
    moored_pts = [
        GpsPoint(vessel_id="v1", timestamp=now - timedelta(minutes=5), latitude=38.83, longitude=20.71, speed=0.1),
        GpsPoint(vessel_id="v1", timestamp=now, latitude=38.83001, longitude=20.71001, speed=0.1),
    ]
    assert classify_vessel_state(
        recent_points=moored_pts, active_anchor=False, place_type="marina",
        wind_speed_kn=5.0, wind_dir_deg=180.0, terrain="land", altitude_m=1.0,
    ) == "MOORED"

    # Walking ashore away from marina => ASHORE
    walk_pts = [
        GpsPoint(vessel_id="v1", timestamp=now - timedelta(minutes=5), latitude=38.831, longitude=20.705, speed=2.5),
        GpsPoint(vessel_id="v1", timestamp=now, latitude=38.833, longitude=20.704, speed=2.6),
    ]
    assert classify_vessel_state(
        recent_points=walk_pts, active_anchor=False, place_type="historic",
        wind_speed_kn=5.0, wind_dir_deg=180.0, terrain="land", is_inland_place=True, altitude_m=18.0,
    ) == "ASHORE"


def test_state_machine_ashore_transitions_and_split_stats(env, monkeypatch):
    client, Session = env
    db = Session()
    try:
        vessel = Vessel(name="Sophia")
        db.add(vessel)
        db.flush()
        lb = Logbook(vessel_id=vessel.id, title="Ionion 2026", status="active")
        db.add(lb)
        db.flush()

        base = datetime(2026, 7, 20, 10, 0, 0)
        # 2 sea points (~1.08 NM)
        db.add_all([
            GpsPoint(vessel_id=vessel.id, timestamp=base - timedelta(minutes=10), latitude=38.70, longitude=20.75, speed=5.5, terrain="water"),
            GpsPoint(vessel_id=vessel.id, timestamp=base - timedelta(minutes=2), latitude=38.718, longitude=20.75, speed=5.5, terrain="water"),
        ])
        db.commit()

        async def fake_weather(lat, lon):
            return {"wind_speed": 10.0, "wind_direction_deg": 270.0, "temperature": 26.0, "pressure": 1015.0, "sea_state": "2 — Smooth"}

        async def fake_geo_sea(lat, lon):
            return {"display_name": "Jónské moře", "place_name": "Jónské moře", "place_type": "sea", "is_inland_place": False, "locality": "Lefkada"}

        async def fake_terrain_water(lat, lon, **kw):
            return {"terrain": "water", "water_depth_m": 20.0, "source": "mesh"}

        res1 = asyncio.run(evaluate_vessel_automation(
            db, vessel, lb, now_utc=base,
            weather_fetcher=fake_weather, geocode_fetcher=fake_geo_sea, terrain_fetcher=fake_terrain_water,
        ))
        db.commit()
        assert res1["state"] == "UNDERWAY_SAIL"

        # Now crew walks ashore
        t2 = base + timedelta(minutes=15)
        db.add_all([
            GpsPoint(vessel_id=vessel.id, timestamp=t2 - timedelta(minutes=5), latitude=38.730, longitude=20.660, speed=2.7, altitude=45.0, terrain="land"),
            GpsPoint(vessel_id=vessel.id, timestamp=t2, latitude=38.739, longitude=20.660, speed=2.6, altitude=55.0, terrain="land"),
        ])
        db.commit()

        async def fake_geo_land(lat, lon):
            return {"display_name": "Karya, Lefkada", "place_name": "Karya", "place_type": "village", "is_inland_place": True, "locality": "Karya"}

        async def fake_terrain_land(lat, lon, **kw):
            return {"terrain": "land", "water_depth_m": 0.0, "source": "mesh"}

        res2 = asyncio.run(evaluate_vessel_automation(
            db, vessel, lb, now_utc=t2,
            weather_fetcher=fake_weather, geocode_fetcher=fake_geo_land, terrain_fetcher=fake_terrain_land,
        ))
        db.commit()
        assert res2["state"] == "ASHORE"
        assert "entry:transition" in res2["actions"]

        ex_entry = db.query(LogEntry).filter(LogEntry.logbook_id == lb.id, LogEntry.category == "excursion").first()
        assert ex_entry is not None
        assert ex_entry.sea_state is None

        # Verify split daily stats: sea NM separate from ashore km
        stats = compute_day_stats(db, lb, base.date())
        assert stats["distance_nm"] > 0.5
        assert stats["distance_nm"] < 2.0  # inland segment NOT counted as NM
        assert stats["ashore_distance_km"] > 1.0
        assert stats["ashore_points_count"] >= 2
    finally:
        db.close()


def test_video_upload_and_ai_vision_caption(env, monkeypatch):
    client, _ = env
    headers = _login(client)
    v = client.post("/api/v1/vessels", json={"name": "S/Y Test"}, headers=headers)
    assert v.status_code == 201
    lb = client.post("/api/v1/logbooks", json={"vessel_id": v.json()["id"], "title": "Media Test"}, headers=headers)
    assert lb.status_code == 201
    lb_id = lb.json()["id"]

    thumb_jpg = _jpeg_bytes()

    async def fake_process_video(video_bytes: bytes, filename: str) -> dict:
        assert len(video_bytes) > 12
        return {
            "duration_s": 14.5,
            "width": 1920,
            "height": 1080,
            "taken_at": "2026-07-20T14:30:00Z",
            "gps_latitude": 38.625,
            "gps_longitude": 20.715,
            "camera": "Apple iPhone 16 Pro",
            "thumbnail_base64": base64.b64encode(thumb_jpg).decode("ascii"),
        }

    async def fake_describe(img_bytes: bytes, mime_type: str = "image/jpeg", **kw):
        return "Plavba tyrkysovou zátokou za mírného větru."

    monkeypatch.setattr(media_api, "process_video_via_bridge", fake_process_video)
    monkeypatch.setattr(media_api, "describe_image_with_ai", fake_describe)

    # Synthetic MP4 with valid ftyp header
    fake_mp4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2mp41" + b"\x00" * 128
    up = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": lb_id, "auto_caption": "true"},
        files={"file": ("clip.mp4", fake_mp4, "video/mp4")},
        headers=headers,
    )
    assert up.status_code == 201, up.text
    item = up.json()
    assert item["type"] == "video"
    assert item["duration_s"] == 14.5
    assert item["gps_latitude"] == 38.625
    assert item["gps_longitude"] == 20.715
    assert item["ai_captioned"] is True
    assert "tyrkysovou" in (item["caption"] or "")

    # Serve video stream
    f_res = client.get(item["url"], headers=headers)
    assert f_res.status_code == 200
    assert f_res.headers["content-type"] == "video/mp4"

    # Upload photo without caption, then trigger POST /describe
    up_img = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": lb_id, "auto_caption": "false"},
        files={"file": ("photo.jpg", thumb_jpg, "image/jpeg")},
        headers=headers,
    )
    assert up_img.status_code == 201
    img_item = up_img.json()
    assert img_item["ai_captioned"] is False

    desc_res = client.post(f"/api/v1/media/{img_item['id']}/describe", headers=headers)
    assert desc_res.status_code == 200
    assert desc_res.json()["ai_captioned"] is True
    assert "tyrkysovou" in (desc_res.json()["caption"] or "")
