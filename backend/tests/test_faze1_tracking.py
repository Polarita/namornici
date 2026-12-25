"""Phase 1 regression tests: Tracking tokens, OwnTracks/OsmAnd ingest, Garmin KML/SSRF, SSE hub & auth."""
import asyncio
import base64
from datetime import datetime, timezone
import sys
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.main import app
from app.config import settings
from app.database import Base, get_db
from app.models import User, Vessel, Logbook, GpsPoint, VesselTracker
from app.api.v1 import tracking as tracking_router
from app.services.sse_hub import TrackingSSEHub, format_sse, tracking_hub
from app.services.tracking_service import (
    validate_garmin_kml_url,
    parse_garmin_kml,
    ingest_gps_point,
    poll_garmin_tracker,
)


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
    # Ensure lifespan and SSE short-session helper stay isolated on synthetic DB
    monkeypatch.setattr(app_main, "engine", engine)
    monkeypatch.setattr(app_main, "SessionLocal", TestingSession)
    monkeypatch.setattr(settings, "ENABLE_GARMIN_POLLER", False)
    monkeypatch.setattr(tracking_router, "SessionLocal", TestingSession)

    with TestClient(app) as client:
        yield client, TestingSession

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
    token = t.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, token


def _create_vessel(client: TestClient, headers: dict, name: str = "SV Polarita"):
    r = client.post("/api/v1/vessels", json={"name": name}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def test_tracking_token_lifecycle_and_rbac(env):
    client, Session = env
    owner_h, _ = _register_and_login(client, "owner1")
    other_h, _ = _register_and_login(client, "stranger1")
    vessel = _create_vessel(client, owner_h)
    vid = vessel["id"]

    # Non-owner cannot view/rotate/revoke config
    assert client.get(f"/api/v1/tracking/vessel/{vid}/config", headers=other_h).status_code == 403
    assert client.post(f"/api/v1/tracking/vessel/{vid}/token/rotate", headers=other_h).status_code == 403
    assert client.delete(f"/api/v1/tracking/vessel/{vid}/token", headers=other_h).status_code == 403

    # Owner gets default config
    cfg = client.get(f"/api/v1/tracking/vessel/{vid}/config", headers=owner_h)
    assert cfg.status_code == 200
    assert cfg.json()["has_token"] is False

    # Rotate token reveals plaintext once
    rot = client.post(f"/api/v1/tracking/vessel/{vid}/token/rotate", headers=owner_h)
    assert rot.status_code == 200
    raw_token = rot.json()["token"]
    assert raw_token.startswith("lbk_")
    assert rot.json()["config"]["has_token"] is True
    assert rot.json()["config"]["token_prefix"] == raw_token[:12]

    # DB stores only hash, never plaintext token
    with Session() as db:
        tr = db.query(VesselTracker).filter(VesselTracker.vessel_id == vid).one()
        assert tr.token_hash != raw_token
        assert raw_token not in str(tr.token_hash)

    # Subsequent GET config never reveals plaintext token
    cfg2 = client.get(f"/api/v1/tracking/vessel/{vid}/config", headers=owner_h).json()
    assert "token" not in cfg2
    assert cfg2["has_token"] is True

    # Revoke invalidates token
    assert client.delete(f"/api/v1/tracking/vessel/{vid}/token", headers=owner_h).status_code == 200
    bad = client.post(
        "/api/v1/tracking/ingest/owntracks",
        headers={"X-Tracking-Token": raw_token},
        json={"_type": "location", "lat": 38.83, "lon": 20.71, "tst": 1700000000},
    )
    assert bad.status_code == 401


def test_owntracks_ingest_auth_methods_conversion_and_dedupe(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "owner2")
    vessel = _create_vessel(client, owner_h)
    vid = vessel["id"]
    raw_token = client.post(f"/api/v1/tracking/vessel/{vid}/token/rotate", headers=owner_h).json()["token"]

    # Missing token -> 401
    r0 = client.post("/api/v1/tracking/ingest/owntracks", json={"_type": "location", "lat": 38.83, "lon": 20.71})
    assert r0.status_code == 401

    # Non-location message ignored -> 200 []
    lwt = client.post(
        "/api/v1/tracking/ingest/owntracks",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={"_type": "lwt", "tst": 1700000000},
    )
    assert lwt.status_code == 200
    assert lwt.json() == []

    # Bearer token ingest: vel in km/h (18.52 km/h == 10.0 kn)
    r1 = client.post(
        "/api/v1/tracking/ingest/owntracks",
        headers={"Authorization": f"Bearer {raw_token}"},
        json={"_type": "location", "lat": 38.8300, "lon": 20.7150, "vel": 18.52, "cog": 145, "alt": 2, "tst": 1700000000},
    )
    assert r1.status_code == 200
    assert r1.json() == []

    # Duplicate within ±2s & <1e-5° via X-Tracking-Token is skipped
    r_dup = client.post(
        "/api/v1/tracking/ingest/owntracks",
        headers={"X-Tracking-Token": raw_token},
        json={"_type": "location", "lat": 38.830001, "lon": 20.715001, "vel": 18.52, "tst": 1700000001},
    )
    assert r_dup.status_code == 200

    # Basic auth (token as password) accepted for second point
    b64 = base64.b64encode(f"user:{raw_token}".encode()).decode()
    r2 = client.post(
        "/api/v1/tracking/ingest/owntracks",
        headers={"Authorization": f"Basic {b64}"},
        json={"_type": "location", "lat": 38.8400, "lon": 20.7250, "vel": 9.26, "tst": 1700000300},
    )
    assert r2.status_code == 200

    track = client.get(f"/api/v1/gps/vessel/{vid}", headers=owner_h).json()
    assert len(track) == 2
    assert track[0]["source"] == "owntracks"
    assert abs(track[0]["speed"] - 10.0) < 0.05
    assert abs(track[1]["speed"] - 5.0) < 0.05


def test_osmand_get_post_auto_sog_cog_and_validation(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "owner3")
    vessel = _create_vessel(client, owner_h)
    vid = vessel["id"]
    raw_token = client.post(f"/api/v1/tracking/vessel/{vid}/token/rotate", headers=owner_h).json()["token"]

    # Invalid coordinates -> 400
    bad = client.get(f"/api/v1/tracking/ingest/osmand?id={raw_token}&lat=999&lon=20")
    assert bad.status_code == 400

    # First point via GET (no speed/bearing)
    r1 = client.get(f"/api/v1/tracking/ingest/osmand?id={raw_token}&lat=40.0000&lon=20.0000&timestamp=1700000000")
    assert r1.status_code == 200
    assert r1.json()["created"] is True

    # Second point north ~1 NM (0.016667° lat) 600s later -> ~6.0 kn, bearing ~0°
    r2 = client.post(
        "/api/v1/tracking/ingest/osmand",
        json={"token": raw_token, "lat": 40.016667, "lon": 20.0000, "timestamp": 1700000600},
    )
    assert r2.status_code == 200
    assert r2.json()["created"] is True

    # Duplicate via POST -> created=False
    r_dup = client.post(
        "/api/v1/tracking/ingest/osmand",
        json={"token": raw_token, "lat": 40.016667, "lon": 20.0000, "timestamp": 1700000601},
    )
    assert r_dup.status_code == 200
    assert r_dup.json()["created"] is False

    track = client.get(f"/api/v1/gps/vessel/{vid}", headers=owner_h).json()
    assert len(track) == 2
    assert track[1]["source"] == "osmand"
    assert track[1]["speed"] is not None and 5.5 <= track[1]["speed"] <= 6.5
    assert track[1]["course"] is not None and (track[1]["course"] <= 2.0 or track[1]["course"] >= 358.0)


def test_garmin_ssrf_validation_and_kml_parser(env):
    client, _ = env
    owner_h, _ = _register_and_login(client, "owner4")
    vid = _create_vessel(client, owner_h)["id"]

    # Rejected SSRF URLs
    for bad_url in [
        "http://share.garmin.com/Feed/Share/abc",
        "file:///etc/passwd",
        "https://127.0.0.1/Feed/Share/abc",
        "https://evil.invalid/Feed/Share/abc",
        "https://user:pass@share.garmin.com/Feed/Share/abc",
        "https://share.garmin.com/Feed/Share/abc#frag",
        "https://share.garmin.com:8443/Feed/Share/abc",
    ]:
        with pytest.raises(ValueError):
            validate_garmin_kml_url(bad_url)
        r = client.put(
            f"/api/v1/tracking/vessel/{vid}/config",
            headers=owner_h,
            json={"garmin_kml_url": bad_url},
        )
        assert r.status_code == 400, f"Should reject {bad_url}"

    # Accepted Garmin URL + password masking + clear
    good_url = "https://share.garmin.com/Feed/Share/PolaritaTest"
    r_ok = client.put(
        f"/api/v1/tracking/vessel/{vid}/config",
        headers=owner_h,
        json={"garmin_kml_url": good_url, "garmin_password": "secret-mapshare-pass", "garmin_poll_interval_sec": 120},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["garmin_kml_url"] == good_url
    assert body["has_garmin_password"] is True
    assert "secret-mapshare-pass" not in str(body)

    r_clr = client.put(
        f"/api/v1/tracking/vessel/{vid}/config",
        headers=owner_h,
        json={"clear_garmin_password": True},
    )
    assert r_clr.status_code == 200
    assert r_clr.json()["has_garmin_password"] is False

    # Valid KML parsing (defusedxml)
    kml = b"""<?xml version="1.0" encoding="UTF-8"?>
    <kml xmlns="http://www.opengis.net/kml/2.2">
      <Document>
        <Placemark>
          <TimeStamp><when>2026-12-25T10:00:00Z</when></TimeStamp>
          <ExtendedData>
            <Data name="Velocity"><value>11.112 km/h</value></Data>
            <Data name="Course"><value>215.5 deg true</value></Data>
            <Data name="Elevation"><value>4.2 m from MSL</value></Data>
          </ExtendedData>
          <Point><coordinates>20.715,38.830,4.2</coordinates></Point>
        </Placemark>
      </Document>
    </kml>"""
    parsed = parse_garmin_kml(kml)
    assert len(parsed) == 1
    assert parsed[0]["latitude"] == pytest.approx(38.830)
    assert parsed[0]["longitude"] == pytest.approx(20.715)
    assert parsed[0]["speed"] == pytest.approx(6.0, abs=0.05)
    assert parsed[0]["course"] == pytest.approx(215.5)

    # XXE / entity expansion rejected safely by defusedxml
    xxe = b"""<?xml version="1.0"?>
    <!DOCTYPE lolz [ <!ENTITY lol "lol"> ]>
    <kml><Placemark><Point><coordinates>20,38</coordinates></Point></Placemark></kml>"""
    with pytest.raises(Exception):
        parse_garmin_kml(xxe)


def test_sse_hub_and_stream_auth(env):
    client, Session = env
    owner_h, owner_token = _register_and_login(client, "owner5")
    other_h, _ = _register_and_login(client, "stranger5")
    vid = _create_vessel(client, owner_h)["id"]

    # Private stream auth checks (401 unauth, 403 stranger)
    assert client.get(f"/api/v1/tracking/stream/vessel/{vid}").status_code == 401
    assert client.get(f"/api/v1/tracking/stream/vessel/{vid}", headers=other_h).status_code == 403

    # Public logbook without vessel_id/started_at -> 409 (insert directly since API defaults vessel/started_at)
    lb_no_date_id = str(uuid.uuid4())
    with Session() as db:
        db.add(Logbook(id=lb_no_date_id, title="Public no vessel", vessel_id=None, started_at=None, is_public=True))
        db.commit()
    assert client.get(f"/api/v1/tracking/stream/public/logbook/{lb_no_date_id}").status_code == 409

    # Private logbook (covers 2026-12-25 12:00..18:00) -> 403
    lb_priv = client.post(
        "/api/v1/logbooks",
        headers=owner_h,
        json={
            "vessel_id": vid,
            "title": "Private voyage",
            "is_public": False,
            "started_at": "2026-12-25T12:00:00",
            "ended_at": "2026-12-25T18:00:00",
        },
    )
    assert lb_priv.status_code == 201
    assert client.get(f"/api/v1/tracking/stream/public/logbook/{lb_priv.json()['id']}").status_code == 403

    # Public logbook (covers 2026-12-25 00:00..23:59)
    lb_pub = client.post(
        "/api/v1/logbooks",
        headers=owner_h,
        json={
            "vessel_id": vid,
            "title": "Public voyage",
            "is_public": True,
            "started_at": "2026-12-25T00:00:00",
            "ended_at": "2026-12-25T23:59:59",
        },
    )
    assert lb_pub.status_code == 201
    pub_lb_id = lb_pub.json()["id"]

    # Direct async verification of owner & public SSE StreamingResponse generators
    async def _run_sse_streams():
        # Owner stream
        resp_priv = await tracking_router.stream_vessel_gps(uuid.UUID(vid), token=owner_token)
        assert resp_priv.media_type == "text/event-stream"
        assert resp_priv.headers.get("x-accel-buffering") == "no"
        gen_priv = resp_priv.body_iterator
        first_frame = await gen_priv.__anext__()
        assert "event: connected" in first_frame
        assert tracking_hub.subscriber_count(vid) == 1

        tracking_hub.publish(vid, "gps_point", {"id": 101, "latitude": 38.83, "longitude": 20.71, "timestamp": "2026-12-25T10:00:00"})
        pt_frame = await asyncio.wait_for(gen_priv.__anext__(), timeout=2.0)
        assert "event: gps_point" in pt_frame
        assert '"id": 101' in pt_frame

        await gen_priv.aclose()
        assert tracking_hub.subscriber_count(vid) == 0

        # Public stream filters out private-window & out-of-range events
        resp_pub = await tracking_router.stream_public_logbook_gps(uuid.UUID(pub_lb_id))
        assert resp_pub.media_type == "text/event-stream"
        assert resp_pub.headers.get("x-accel-buffering") == "no"
        gen_pub = resp_pub.body_iterator
        pub_first = await gen_pub.__anext__()
        assert "event: connected" in pub_first
        assert tracking_hub.subscriber_count(vid) == 1

        # 1) Outside public window (2026-12-24) -> filtered out
        tracking_hub.publish(vid, "gps_point", {"id": 201, "latitude": 38.80, "longitude": 20.70, "timestamp": "2026-12-24T10:00:00"})
        # 2) Inside overlapping private window (2026-12-25 14:00) -> filtered out
        tracking_hub.publish(vid, "gps_point", {"id": 202, "latitude": 38.81, "longitude": 20.71, "timestamp": "2026-12-25T14:00:00"})
        # 3) Inside public non-overlapping window (2026-12-25 10:00) -> delivered
        tracking_hub.publish(vid, "gps_point", {"id": 203, "latitude": 38.82, "longitude": 20.72, "timestamp": "2026-12-25T10:00:00"})

        pub_frame = await asyncio.wait_for(gen_pub.__anext__(), timeout=2.0)
        assert "event: gps_point" in pub_frame
        assert '"id": 203' in pub_frame
        assert '"id": 201' not in pub_frame
        assert '"id": 202' not in pub_frame

        await gen_pub.aclose()
        assert tracking_hub.subscriber_count(vid) == 0

    asyncio.run(_run_sse_streams())

    # SSE hub pub/sub & drop-oldest semantics
    async def _run_hub():
        hub = TrackingSSEHub(max_queue_size=2)
        q = hub.subscribe("v-test")
        assert hub.subscriber_count("v-test") == 1
        hub.publish("v-test", "gps_point", {"id": 1})
        hub.publish("v-test", "gps_point", {"id": 2})
        hub.publish("v-test", "gps_point", {"id": 3})  # drops oldest (1)
        m1 = q.get_nowait()
        m2 = q.get_nowait()
        assert m1["data"]["id"] == 2
        assert m2["data"]["id"] == 3
        frame = format_sse(m2["event"], m2["data"])
        assert frame.startswith("event: gps_point\ndata: ") and frame.endswith("\n\n")
        hub.unsubscribe("v-test", q)
        assert hub.subscriber_count("v-test") == 0

    asyncio.run(_run_hub())
