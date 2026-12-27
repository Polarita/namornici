"""Tests for logging in by either username or email (case-insensitive, trimmed)."""
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as app_main
from app.config import settings
from app.database import Base, get_db
from app.main import app


@pytest.fixture()
def client(monkeypatch):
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

    with TestClient(app) as c:
        yield c

    app.dependency_overrides.clear()
    engine.dispose()


def test_login_by_username_and_email_case_insensitive(client: TestClient):
    reg = client.post("/api/v1/auth/register", json={
        "username": "Kapitan",
        "email": "Kapitan@Namornici.Example",
        "password": "StrongPassword123!",
    })
    assert reg.status_code == 201

    # Duplicate email with different case must fail
    dup = client.post("/api/v1/auth/register", json={
        "username": "Other",
        "email": "kapitan@namornici.example",
        "password": "StrongPassword123!",
    })
    assert dup.status_code == 400

    # JSON login by username (different case + whitespace)
    r1 = client.post("/api/v1/auth/login/json", json={"username": "  kapitan ", "password": "StrongPassword123!"})
    assert r1.status_code == 200 and r1.json().get("access_token")

    # JSON login by email in username field (different case + whitespace)
    r2 = client.post("/api/v1/auth/login/json", json={"username": "  kapitan@namornici.example ", "password": "StrongPassword123!"})
    assert r2.status_code == 200 and r2.json().get("access_token")

    # JSON login by explicit email field
    r3 = client.post("/api/v1/auth/login/json", json={"email": "KAPITAN@namornici.example", "password": "StrongPassword123!"})
    assert r3.status_code == 200 and r3.json().get("access_token")

    # OAuth2 form login by email
    r4 = client.post("/api/v1/auth/login", data={"username": "kapitan@namornici.example", "password": "StrongPassword123!"})
    assert r4.status_code == 200 and r4.json().get("access_token")

    # Wrong password returns 401
    r5 = client.post("/api/v1/auth/login/json", json={"username": "kapitan@namornici.example", "password": "WrongPassword!"})
    assert r5.status_code == 401
