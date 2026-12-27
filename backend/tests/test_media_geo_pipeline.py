"""Tests for media geo enrichment: GPS time-matching, DJI .SRT, GoPro GPMF, and upload API."""
from datetime import datetime, timedelta
from io import BytesIO
import struct
import uuid

from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
import pytest

from app.database import Base, get_db
from app.main import app
from app.api.v1 import media as media_api
from app.models import GpsPoint, Logbook, User, Vessel
from app.api.v1.auth import get_current_user
from app.services.media_geo_service import (
    extract_gopro_gpmf_gps,
    interpolate_gps_for_timestamp,
    parse_dji_srt,
)


def _klv(key: bytes, type_ch: bytes, struct_size: int, repeat: int, payload: bytes) -> bytes:
    pad = (-len(payload)) % 4
    return key + type_ch + bytes([struct_size]) + struct.pack(">H", repeat) + payload + (b"\x00" * pad)


def _make_jpeg_bytes(color=(30, 120, 200)) -> bytes:
    img = Image.new("RGB", (64, 48), color=color)
    buf = BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture()
def ctx(tmp_path, monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(media_api, "MEDIA_DIR", tmp_path)

    db = TestingSession()
    user = User(
        id=str(uuid.uuid4()),
        username="skipper",
        email="skipper@example.com",
        password_hash="x",
        role="admin",
        is_active=True,
    )
    vessel = Vessel(id=str(uuid.uuid4()), name="SV Test", owner_id=user.id)
    lb = Logbook(
        id=str(uuid.uuid4()),
        vessel_id=vessel.id,
        vessel_name=vessel.name,
        title="Test Voyage",
        status="active",
        started_at=datetime(2026, 7, 10, 8, 0, 0),
    )
    db.add_all([user, vessel, lb])
    db.commit()

    def override_db():
        s = TestingSession()
        try:
            yield s
            s.commit()
        finally:
            s.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: user

    try:
        yield TestClient(app), db, vessel, lb
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_parse_dji_srt_modern_brackets():
    srt = (
        "1\n"
        "00:00:00,000 --> 00:00:01,000\n"
        "2026-07-10 10:15:30.123\n"
        "[latitude: 38.829512] [longitude: 20.713410] [rel_alt: 42.5 abs_alt: 48.0]\n\n"
        "2\n"
        "00:00:01,000 --> 00:00:02,000\n"
        "2026-07-10 10:15:31.123\n"
        "[latitude: 38.829600] [longitude: 20.713500] [rel_alt: 65.2 abs_alt: 70.7]\n"
    ).encode("utf-8")
    res = parse_dji_srt(srt)
    assert res["gps_latitude"] == 38.829512
    assert res["gps_longitude"] == 20.71341
    assert res["altitude_m"] == 65.2
    assert res["taken_at"] == "2026-07-10T10:15:30"
    assert res["points_count"] == 2


def test_parse_dji_srt_classic_and_invalid():
    srt = (
        "1\n"
        "00:00:00,000 --> 00:00:01,000\n"
        "HOME(20.70,38.80) 2026.07.10 10:00:00 GPS (20.7145, 38.8312, 31.4)\n"
    ).encode("utf-8")
    res = parse_dji_srt(srt)
    assert res["gps_latitude"] == 38.8312
    assert res["gps_longitude"] == 20.7145
    assert res["altitude_m"] == 31.4
    assert parse_dji_srt(b"not a valid srt file") == {}


def test_extract_gopro_gpmf_gps5():
    scal = _klv(b"SCAL", b"l", 4, 5, struct.pack(">5i", 10000000, 10000000, 1000, 1000, 100))
    gpsu = _klv(b"GPSU", b"U", 16, 1, b"260710123045.000")
    gps5 = _klv(
        b"GPS5",
        b"l",
        20,
        1,
        struct.pack(">5i", 388312340, 207145670, 12500, 0, 0),
    )
    strm = _klv(b"STRM", b"\x00", 1, len(scal + gpsu + gps5), scal + gpsu + gps5)
    devc = _klv(b"DEVC", b"\x00", 1, len(strm), strm)
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64 + devc + b"\x00" * 32

    res = extract_gopro_gpmf_gps(fake_mp4)
    assert res["gps_latitude"] == 38.831234
    assert res["gps_longitude"] == 20.714567
    assert res["altitude_m"] == 12.5
    assert res["taken_at"] == "2026-07-10T12:30:45"
    assert extract_gopro_gpmf_gps(b"\x00\x00\x00\x18ftypmp42plainvideo") == {}


def test_interpolate_gps_for_timestamp(ctx):
    _client, db, vessel, _lb = ctx
    t0 = datetime(2026, 7, 10, 10, 0, 0)
    t1 = t0 + timedelta(minutes=20)
    db.add_all([
        GpsPoint(vessel_id=vessel.id, latitude=38.0, longitude=20.0, timestamp=t0),
        GpsPoint(vessel_id=vessel.id, latitude=39.0, longitude=22.0, timestamp=t1),
    ])
    db.commit()

    lat, lon, src = interpolate_gps_for_timestamp(db, vessel.id, t0 + timedelta(minutes=10))
    assert lat == 38.5 and lon == 21.0 and src == "track_interpolated"

    # Single-sided inside max_gap
    lat2, lon2, src2 = interpolate_gps_for_timestamp(db, vessel.id, t1 + timedelta(minutes=15))
    assert lat2 == 39.0 and lon2 == 22.0 and src2 == "track_interpolated"

    # Outside max_gap returns None
    assert interpolate_gps_for_timestamp(db, vessel.id, t1 + timedelta(hours=3)) == (None, None, None)


def test_upload_time_matching_and_dji_srt(ctx):
    client, db, vessel, lb = ctx
    t0 = datetime(2026, 7, 10, 14, 0, 0)
    db.add_all([
        GpsPoint(vessel_id=vessel.id, latitude=43.5, longitude=16.0, timestamp=t0),
        GpsPoint(vessel_id=vessel.id, latitude=43.7, longitude=16.4, timestamp=t0 + timedelta(minutes=20)),
    ])
    db.commit()

    # 1. Photo without EXIF + taken_at_hint -> interpolated from vessel track
    r1 = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": lb.id, "taken_at_hint": "2026-07-10T14:10:00Z"},
        files={"file": ("cam.jpg", _make_jpeg_bytes(), "image/jpeg")},
    )
    assert r1.status_code == 201, r1.text
    d1 = r1.json()
    assert d1["gps_latitude"] == 43.6
    assert d1["gps_longitude"] == 16.2
    assert d1["gps_source"] == "track_interpolated"

    # 2. Photo + DJI .SRT sidecar -> dji_srt GPS + altitude
    srt = (
        "1\n00:00:00,000 --> 00:00:01,000\n2026-07-10 15:00:00\n"
        "[latitude: 38.901234] [longitude: 20.654321] [rel_alt: 58.3 abs_alt: 60.0]\n"
    ).encode("utf-8")
    r2 = client.post(
        "/api/v1/media/upload",
        data={"logbook_id": lb.id},
        files={
            "file": ("DJI_0001.jpg", _make_jpeg_bytes((10, 90, 180)), "image/jpeg"),
            "srt_file": ("DJI_0001.SRT", srt, "text/plain"),
        },
    )
    assert r2.status_code == 201, r2.text
    d2 = r2.json()
    assert d2["gps_latitude"] == 38.901234
    assert d2["gps_longitude"] == 20.654321
    assert d2["altitude_m"] == 58.3
    assert d2["gps_source"] == "dji_srt"
