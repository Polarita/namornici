"""Tests for Etapa 1 (Portal, @handle profiles, visibility, RSS) and Etapa 2 (AI Content Studio)."""
import base64
from datetime import datetime
import socket
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from io import BytesIO
from PIL import Image

import app.main as app_main
from app.api.v1 import auth as auth_api
from app.api.v1 import portal as portal_api
from app.api.v1 import studio as studio_api
from app.config import settings
from app.database import Base, ensure_schema_columns, get_db
from app.models import GpsPoint, LogEntry, Logbook, User, Vessel
from app.services import slug_service
from app.services.ai_rate_limit import reset_ai_rate_limits


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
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

    app_main.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(app_main, "engine", engine)
    monkeypatch.setattr(app_main, "SessionLocal", TestingSession)
    monkeypatch.setattr(studio_api, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(auth_api, "AVATAR_DIR", tmp_path / "avatars")
    monkeypatch.setattr(portal_api, "AVATAR_DIR", tmp_path / "avatars")
    monkeypatch.setattr(settings, "ENABLE_GARMIN_POLLER", False)
    monkeypatch.setattr(settings, "ALLOW_PUBLIC_REGISTRATION", True)
    monkeypatch.setattr(settings, "AI_ENABLED", True)
    monkeypatch.setattr(settings, "GOOGLE_API_KEY", None)
    monkeypatch.setattr(settings, "OPENROUTER_API_KEY", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_SOCKET", None)
    monkeypatch.setattr(settings, "AGY_BRIDGE_URL", None)
    reset_ai_rate_limits()

    with TestClient(app_main.app) as client:
        yield client, TestingSession, tmp_path

    reset_ai_rate_limits()
    app_main.app.dependency_overrides.clear()
    engine.dispose()


def _register_and_login(client: TestClient, username: str, email: str | None = None):
    em = email or f"{username}@secret.example.invalid"
    r = client.post("/api/v1/auth/register", json={
        "username": username,
        "email": em,
        "password": "StrongPass123!",
        "full_name": f"Kapitán {username}",
    })
    assert r.status_code == 201, r.text
    t = client.post("/api/v1/auth/login/json", json={"username": username, "password": "StrongPass123!"})
    assert t.status_code == 200, t.text
    return r.json(), {"Authorization": f"Bearer {t.json()['access_token']}"}


def test_slug_service_diacritics_reserved_and_ssrf(monkeypatch):
    assert slug_service.slugify_ascii("Řecké ostrovy 2026: Lefkáda → Ithaka!") == "recke-ostrovy-2026-lefkada-ithaka"
    assert slug_service.validate_handle("kapitan-jarda") == "kapitan-jarda"

    for bad in ("ab", "admin", "www", "denik", "api", "studio", "-bad", "bad-", "bad_name", "a" * 33):
        with pytest.raises(ValueError):
            slug_service.validate_handle(bad)

    assert slug_service.validate_http_url("https://example.com/path") == "https://example.com/path"
    for bad_url in ("ftp://example.com", "https://example.com/with space", "javascript:alert(1)", "https://" + "a" * 500):
        with pytest.raises(ValueError):
            slug_service.validate_http_url(bad_url)

    # SSRF checks: reject non-HTTPS, userinfo, private, loopback, link-local, Tailscale CGNAT
    for blocked in (
        "http://93.184.216.34/hook",
        "https://user:pass@93.184.216.34/hook",
        "https://127.0.0.1/hook",
        "https://10.39.0.140/hook",
        "https://192.168.1.1/hook",
        "https://169.254.169.254/latest/meta-data",
        "https://100.93.168.123/hook",
        "https://localhost/hook",
    ):
        assert slug_service.is_safe_public_webhook_url(blocked) is False, f"Should block {blocked}"

    # DNS resolving to Tailscale or private IP must be blocked
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.93.168.123", port))],
    )
    assert slug_service.is_safe_public_webhook_url("https://hooks.example.com/abc") is False

    # DNS resolving to a public IP passes
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )
    assert slug_service.is_safe_public_webhook_url("https://hooks.example.com/abc") is True


def test_profile_update_validation_and_first_user_admin(env):
    client, _ts, _tmp = env
    user1, h1 = _register_and_login(client, "Prvni")
    user2, h2 = _register_and_login(client, "Druhy")

    assert user1["role"] == "admin"
    assert user1["handle"] == "prvni"
    assert user1["traveler_mode"] == "sailor"
    assert user2["role"] == "user"

    # Update profile
    r = client.put("/api/v1/auth/me/profile", json={
        "full_name": "Wendy",
        "handle": "kapitan-wendy",
        "bio": "Plavby po Jónském moři",
        "home_port": "Lefkada",
        "traveler_mode": "traveler",
        "social_links": {
            "youtube_url": "https://youtube.com/@wendy",
            "webhook_url": "https://hooks.example.com/secret-webhook",
        },
    }, headers=h1)
    assert r.status_code == 200, r.text
    prof = r.json()
    assert prof["handle"] == "kapitan-wendy"
    assert prof["traveler_mode"] == "traveler"
    assert prof["social_links"]["youtube_url"] == "https://youtube.com/@wendy"

    # Clear key with empty string
    r_clr = client.put("/api/v1/auth/me/profile", json={"social_links": {"youtube_url": ""}}, headers=h1)
    assert r_clr.status_code == 200
    assert "youtube_url" not in (r_clr.json()["social_links"] or {})
    assert "webhook_url" in r_clr.json()["social_links"]

    # Reserved handle -> 400
    assert client.put("/api/v1/auth/me/profile", json={"handle": "admin"}, headers=h2).status_code == 400
    # Collision -> 400
    assert client.put("/api/v1/auth/me/profile", json={"handle": "kapitan-wendy"}, headers=h2).status_code == 400
    # Invalid traveler_mode -> 400
    assert client.put("/api/v1/auth/me/profile", json={"traveler_mode": "astronaut"}, headers=h2).status_code == 400


def test_visibility_portal_discover_profile_and_rss_privacy(env):
    client, TestingSession, _tmp = env
    secret_email = "topsecret-captain@private.example.invalid"
    secret_webhook = "https://100.93.168.123/do-not-leak"
    _user, headers = _register_and_login(client, "jarda", email=secret_email)

    r_prof = client.put("/api/v1/auth/me/profile", json={
        "handle": "jarda-sail",
        "bio": "Námořní deník",
        "social_links": {
            "instagram_url": "https://instagram.com/jardasail",
            "webhook_url": secret_webhook,
        },
    }, headers=headers)
    assert r_prof.status_code == 200

    v = client.post("/api/v1/vessels", json={"name": "SV Bora"}, headers=headers).json()

    lb_pub = client.post("/api/v1/logbooks", json={
        "vessel_id": v["id"],
        "title": "Lefkáda 2026",
        "voyage_from": "Lefkada",
        "voyage_to": "Ithaka",
        "visibility": "public",
        "voyage_type": "sailing",
        "started_at": "2026-06-01T00:00:00",
        "ended_at": "2026-06-05T00:00:00",
    }, headers=headers).json()
    lb_unl = client.post("/api/v1/logbooks", json={
        "vessel_id": v["id"],
        "title": "Skrytá trasa",
        "visibility": "unlisted",
        "started_at": "2026-06-10T00:00:00",
        "ended_at": "2026-06-12T00:00:00",
    }, headers=headers).json()
    lb_priv = client.post("/api/v1/logbooks", json={
        "vessel_id": v["id"],
        "title": "Soukromá plavba",
        "visibility": "private",
        "started_at": "2026-06-20T00:00:00",
        "ended_at": "2026-06-22T00:00:00",
    }, headers=headers).json()

    # Seed GPS points (public sea + shore + private overlap)
    with TestingSession() as db:
        db.add_all([
            GpsPoint(vessel_id=v["id"], timestamp=datetime(2026, 6, 1, 10, 0), latitude=38.83, longitude=20.71, speed=5.5, terrain="sea"),
            GpsPoint(vessel_id=v["id"], timestamp=datetime(2026, 6, 1, 12, 0), latitude=38.70, longitude=20.68, speed=5.8, terrain="sea"),
            GpsPoint(vessel_id=v["id"], timestamp=datetime(2026, 6, 2, 10, 0), latitude=38.69, longitude=20.67, speed=2.0, terrain="land", activity_mode="ASHORE"),
            GpsPoint(vessel_id=v["id"], timestamp=datetime(2026, 6, 21, 10, 0), latitude=40.00, longitude=21.00, speed=6.0, terrain="sea"),
        ])
        db.commit()

    # Private -> 403 everywhere public
    assert client.get(f"/api/v1/logbooks/public/{lb_priv['id']}").status_code == 403
    assert client.get(f"/api/v1/portal/u/jarda-sail/{lb_priv['slug']}").status_code == 403

    # Unlisted -> excluded from /public/list and /discover, accessible by direct link
    pub_list = client.get("/api/v1/logbooks/public/list").json()
    pub_ids = {x["id"] for x in pub_list}
    assert lb_pub["id"] in pub_ids
    assert lb_unl["id"] not in pub_ids
    assert lb_priv["id"] not in pub_ids

    disc = client.get("/api/v1/portal/discover").json()
    assert secret_email not in str(disc)
    assert secret_webhook not in str(disc)
    assert {x["id"] for x in disc["voyages"]} == {lb_pub["id"]}
    assert disc["creators"][0]["handle"] == "jarda-sail"

    assert client.get(f"/api/v1/logbooks/public/{lb_unl['id']}").status_code == 200
    unl_detail = client.get(f"/api/v1/portal/u/jarda-sail/{lb_unl['slug']}")
    assert unl_detail.status_code == 200
    assert unl_detail.json()["logbook"]["visibility"] == "unlisted"

    # Profile endpoint: public only, preview coords present, no secrets
    prof_res = client.get("/api/v1/portal/u/jarda-sail")
    assert prof_res.status_code == 200
    prof_json = prof_res.json()
    assert secret_email not in str(prof_json)
    assert secret_webhook not in str(prof_json)
    assert "webhook_url" not in (prof_json["social_links"] or {})
    assert prof_json["social_links"]["instagram_url"] == "https://instagram.com/jardasail"
    assert len(prof_json["voyages"]) == 1
    assert len(prof_json["voyages"][0]["preview_coords"]) == 3
    assert prof_json["stats"]["total_sea_nm"] > 0
    assert prof_json["stats"]["total_ashore_km"] > 0

    # RSS feed: valid XML, public only, no email, no webhook_url
    rss_res = client.get("/api/v1/portal/u/jarda-sail/rss.xml")
    assert rss_res.status_code == 200
    assert "application/rss+xml" in rss_res.headers["content-type"]
    rss_text = rss_res.text
    assert secret_email not in rss_text
    assert secret_webhook not in rss_text
    assert "Skrytá trasa" not in rss_text
    assert "Soukromá plavba" not in rss_text
    root = ET.fromstring(rss_text)
    items = root.findall("./channel/item")
    assert len(items) == 1
    assert items[0].findtext("title") == "Lefkáda 2026"


def test_studio_generate_crud_webhook_ssrf_and_video_recap(env, monkeypatch):
    client, _ts, _tmp = env
    _u1, owner_h = _register_and_login(client, "studioowner")
    _u2, other_h = _register_and_login(client, "studioother")

    v = client.post("/api/v1/vessels", json={"name": "SV Njoror"}, headers=owner_h).json()
    lb = client.post("/api/v1/logbooks", json={
        "vessel_id": v["id"],
        "title": "Jónské moře",
        "voyage_from": "Preveza",
        "voyage_to": "Fiskardo",
        "visibility": "public",
        "started_at": "2026-07-01T00:00:00",
    }, headers=owner_h).json()

    client.post(f"/api/v1/entries/logbook/{lb['id']}", json={
        "logbook_id": lb["id"],
        "timestamp": "2026-07-01T12:00:00",
        "notes": "Krásný zadobok 14 kn, kotvení v zátoce.",
    }, headers=owner_h)

    # All 4 channels with deterministic fallback
    draft_ids = {}
    for ch in ("facebook", "instagram", "article", "youtube"):
        r = client.post(
            f"/api/v1/studio/logbook/{lb['id']}/generate",
            json={"channel": ch, "language": "cs"},
            headers=owner_h,
        )
        assert r.status_code == 201, r.text
        d = r.json()
        assert d["channel"] == ch
        assert d["ai_powered"] is False
        assert d["body"]
        assert d["hashtags"]
        draft_ids[ch] = d["id"]

    # List drafts
    listed = client.get(f"/api/v1/studio/logbook/{lb['id']}/drafts", headers=owner_h).json()
    assert len(listed) == 4

    # Other user cannot modify/delete
    fb_id = draft_ids["facebook"]
    assert client.put(f"/api/v1/studio/drafts/{fb_id}", json={"title": "Hack"}, headers=other_h).status_code == 403
    assert client.delete(f"/api/v1/studio/drafts/{fb_id}", headers=other_h).status_code == 403

    # Owner updates draft
    upd = client.put(f"/api/v1/studio/drafts/{fb_id}", json={
        "title": "Upravený titulek",
        "status": "ready",
        "hashtags": ["#test", "#plavba"],
    }, headers=owner_h)
    assert upd.status_code == 200
    assert upd.json()["title"] == "Upravený titulek"
    assert upd.json()["status"] == "ready"

    # Webhook blocked when SSRF target is set (Tailscale IP)
    client.put("/api/v1/auth/me/profile", json={
        "social_links": {"webhook_url": "https://100.93.168.123/hook"}
    }, headers=owner_h)
    r_ssrf = client.post(f"/api/v1/studio/drafts/{fb_id}/publish-webhook", headers=owner_h)
    assert r_ssrf.status_code == 400
    assert "SSRF" in r_ssrf.json()["detail"]

    # Webhook succeeds for safe public target (mocked DNS + mocked httpx.AsyncClient.post)
    client.put("/api/v1/auth/me/profile", json={
        "social_links": {"webhook_url": "https://hooks.example.com/publish"}
    }, headers=owner_h)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, type=0: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))],
    )

    sent_payloads = []

    async def fake_post(self, url, json=None, **kwargs):
        sent_payloads.append((url, json))
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    r_pub = client.post(f"/api/v1/studio/drafts/{fb_id}/publish-webhook", headers=owner_h)
    assert r_pub.status_code == 200, r_pub.text
    assert r_pub.json()["status"] == "published"
    assert r_pub.json()["draft"]["webhook_sent_at"] is not None
    assert len(sent_payloads) == 1
    assert sent_payloads[0][1]["channel"] == "facebook"

    # Video recap render via mocked bridge
    fake_mp4 = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom"

    async def fake_render(payload):
        assert payload["aspect"] == "16:9"
        assert len(payload["slides"]) >= 2
        return {"video_base64": base64.b64encode(fake_mp4).decode("ascii")}

    monkeypatch.setattr(studio_api, "render_recap_video_via_bridge", fake_render)
    r_vid = client.post(f"/api/v1/studio/logbook/{lb['id']}/render-video", json={
        "aspect": "16:9",
        "slide_duration_s": 2.5,
    }, headers=owner_h)
    assert r_vid.status_code == 201, r_vid.text
    vid_draft = r_vid.json()
    assert vid_draft["channel"] == "video_recap"
    assert vid_draft["video_filename"].endswith(".mp4")
    recap_file = studio_api.MEDIA_DIR / "recaps" / vid_draft["video_filename"]
    assert recap_file.exists()

    # Download recap video
    dl = client.get(vid_draft["video_url"], headers=owner_h)
    assert dl.status_code == 200
    assert dl.headers["content-type"].startswith("video/mp4")
    assert dl.content == fake_mp4

    # Other user cannot download
    assert client.get(vid_draft["video_url"], headers=other_h).status_code == 403

    # Delete removes both DB row and MP4 file
    assert client.delete(f"/api/v1/studio/drafts/{vid_draft['id']}", headers=owner_h).status_code == 200
    assert not recap_file.exists()


def test_user_avatar_upload_and_public_fetch(env):
    client, _ts, _tmp = env
    user, headers = _register_and_login(client, "avatarcap")

    # Invalid bytes -> 400
    r_bad = client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("bad.png", b"not-an-image", "image/png")},
        headers=headers,
    )
    assert r_bad.status_code == 400

    # Valid PNG -> 200 with avatar_url
    buf = BytesIO()
    Image.new("RGBA", (64, 64), (30, 167, 255, 255)).save(buf, format="PNG")
    png_bytes = buf.getvalue()

    r_ok = client.post(
        "/api/v1/auth/me/avatar",
        files={"file": ("logo.png", png_bytes, "image/png")},
        headers=headers,
    )
    assert r_ok.status_code == 200, r_ok.text
    avatar_url = r_ok.json()["avatar_url"]
    assert avatar_url == f"/api/v1/portal/avatar/{user['id']}"

    # Public avatar endpoint serves PNG
    r_get = client.get(avatar_url)
    assert r_get.status_code == 200
    assert r_get.headers["content-type"].startswith("image/png")
    assert r_get.headers.get("x-content-type-options") == "nosniff"

    # Profile endpoint includes avatar_url
    r_prof = client.get("/api/v1/portal/u/avatarcap")
    assert r_prof.status_code == 200
    assert r_prof.json()["avatar_url"] == avatar_url

    # Missing UUID -> 404
    assert client.get("/api/v1/portal/avatar/00000000-0000-0000-0000-000000000000").status_code == 404
