"""Authentication routes."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from sqlalchemy import select, delete, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import (
    User, Vessel, Logbook, LogEntry, WatchGroup, WatchSchedule, GalleyDuty,
    GpsPoint, CrewMember, AuditLog, AisTarget, GeofenceZone, CashboxExpense,
    AnchorLog, VoyageDocument, VesselTracker, VesselAutomationState, VesselTelemetrySnapshot, Media,
    PlannedRoute, RouteWaypoint,
)
from app.schemas import UserCreate, UserLogin, RefreshTokenRequest, UserResponse, TokenResponse

router = APIRouter()
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

_SCRYPT_N = 16384
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_password_hash(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return f"scrypt:{salt.hex()}:{derived.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if not hashed_password:
        return False
    if hashed_password.startswith("scrypt:"):
        parts = hashed_password.split(":", 2)
        if len(parts) != 3:
            return False
        try:
            salt = bytes.fromhex(parts[1])
            expected = bytes.fromhex(parts[2])
        except ValueError:
            return False
        derived = hashlib.scrypt(
            plain_password.encode("utf-8"),
            salt=salt,
            n=_SCRYPT_N,
            r=_SCRYPT_R,
            p=_SCRYPT_P,
            dklen=len(expected),
        )
        return hmac.compare_digest(derived, expected)
    if hashed_password.startswith(("$2a$", "$2b$", "$2y$")):
        try:
            return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
        except Exception:
            return False
    if hashed_password.startswith("sha256:"):
        parts = hashed_password.split(":", 2)
        if len(parts) == 3:
            salt, stored_hash = parts[1], parts[2]
            computed = hashlib.sha256((salt + plain_password).encode("utf-8")).hexdigest()
            return hmac.compare_digest(computed, stored_hash)
    return False


def needs_rehash(hashed_password: str) -> bool:
    return not (hashed_password or "").startswith("scrypt:")


def create_access_token(data: dict, expires_delta: timedelta = None) -> str:
    to_encode = data.copy()
    expire = _utcnow() + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = _utcnow() + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def _find_user_by_identifier(db: Session, identifier: str):
    ident = (identifier or "").strip()
    if not ident:
        return None
    ident_lower = ident.lower()
    return (
        db.query(User)
        .filter(or_(func.lower(User.username) == ident_lower, func.lower(User.email) == ident_lower))
        .first()
    )


def _issue_tokens(user: User) -> TokenResponse:
    token_data = {"sub": user.id, "username": user.username, "role": user.role}
    return TokenResponse(
        access_token=create_access_token(token_data),
        refresh_token=create_refresh_token(token_data),
    )


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None or payload.get("type") != "access":
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    user = db.query(User).filter(User.id == user_id).first()
    if user is None or not user.is_active:
        raise credentials_exception
    return user


@router.post("/register", response_model=UserResponse, status_code=201)
def register(user_data: UserCreate, db: Session = Depends(get_db)):
    has_users = db.query(User.id).first() is not None
    invite_ok = bool(
        settings.REGISTRATION_INVITE_CODE
        and user_data.invite_code
        and hmac.compare_digest(user_data.invite_code.strip(), settings.REGISTRATION_INVITE_CODE)
    )
    bootstrap_ok = bool(settings.ALLOW_FIRST_USER_BOOTSTRAP and not has_users)
    if not (settings.ALLOW_PUBLIC_REGISTRATION or bootstrap_ok or invite_ok):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Veřejná registrace je vypnuta. Kontaktujte správce lodi.",
        )
    clean_username = user_data.username.strip()
    clean_email = user_data.email.strip()
    if db.query(User).filter(func.lower(User.username) == clean_username.lower()).first():
        raise HTTPException(status_code=400, detail="Username already registered")
    if db.query(User).filter(func.lower(User.email) == clean_email.lower()).first():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        username=clean_username,
        email=clean_email,
        password_hash=get_password_hash(user_data.password),
        full_name=user_data.full_name,
        phone=user_data.phone,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=400, detail="Username or email already registered")
    return user


@router.post("/login", response_model=TokenResponse)
def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    user = _find_user_by_identifier(db, form_data.username)
    if not user or not verify_password(form_data.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Account is inactive")
    if needs_rehash(user.password_hash):
        user.password_hash = get_password_hash(form_data.password)
        db.flush()
    return _issue_tokens(user)


@router.post("/login/json", response_model=TokenResponse)
def login_json(
    credentials: UserLogin,
    db: Session = Depends(get_db),
):
    user = _find_user_by_identifier(db, credentials.username)
    if user is None or not verify_password(credentials.password, str(user.password_hash or "")):
        raise HTTPException(status_code=401, detail="Incorrect username or password")
    if not user.is_active:
        raise HTTPException(status_code=401, detail="Account is inactive")
    if needs_rehash(user.password_hash):
        user.password_hash = get_password_hash(credentials.password)
        db.flush()
    return _issue_tokens(user)


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    credentials: RefreshTokenRequest,
    db: Session = Depends(get_db),
):
    try:
        payload = jwt.decode(credentials.refresh_token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        if payload.get("type") != "refresh":
            raise HTTPException(status_code=401, detail="Invalid token type")
        user_id = payload.get("sub")
        if not user_id:
            raise HTTPException(status_code=401, detail="Invalid token payload")
        user = db.query(User).filter(User.id == str(user_id)).first()
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        if not user.is_active:
            raise HTTPException(status_code=401, detail="Account is inactive")
        return _issue_tokens(user)
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid refresh token")


@router.get("/me", response_model=UserResponse)
def get_me(current_user: User = Depends(get_current_user)):
    return current_user


@router.delete("/me")
def delete_me(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Delete current user account and all associated vessel/logbook data.
    EntryCreateReceipt rows are intentionally retained as tombstones.
    """
    from app.api.v1.documents import remove_document_file
    from app.api.v1.media import remove_media_files

    user = db.query(User).filter(User.id == current_user.id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    vessels = list(db.query(Vessel).filter(Vessel.owner_id == str(user.id)).all())
    vessel_ids = [v.id for v in vessels]

    if vessel_ids:
        logbook_ids = db.execute(
            select(Logbook.id).where(Logbook.vessel_id.in_(vessel_ids))
        ).scalars().all()

        if logbook_ids:
            docs_lb = db.query(VoyageDocument).filter(VoyageDocument.logbook_id.in_(logbook_ids)).all()
            for doc in docs_lb:
                remove_document_file(db, doc)
                db.delete(doc)
            db.execute(delete(WatchSchedule).where(WatchSchedule.logbook_id.in_(logbook_ids)))
            db.execute(delete(GalleyDuty).where(GalleyDuty.logbook_id.in_(logbook_ids)))
            db.execute(delete(AisTarget).where(AisTarget.logbook_id.in_(logbook_ids)))
            db.execute(delete(GeofenceZone).where(GeofenceZone.logbook_id.in_(logbook_ids)))
            for m in db.query(Media).join(LogEntry, Media.entry_id == LogEntry.id).filter(LogEntry.logbook_id.in_(logbook_ids)).all():
                remove_media_files(m)
            # Delete logbooks via ORM so LogEntry + Media cascades fire
            for lb in db.query(Logbook).filter(Logbook.id.in_(logbook_ids)).all():
                db.delete(lb)

        docs_v = db.query(VoyageDocument).filter(VoyageDocument.vessel_id.in_(vessel_ids)).all()
        for doc in docs_v:
            remove_document_file(db, doc)
            db.delete(doc)

        for wg in db.query(WatchGroup).filter(WatchGroup.vessel_id.in_(vessel_ids)).all():
            db.execute(delete(WatchSchedule).where(WatchSchedule.watch_group_id == wg.id))
            wg.members = []
            db.delete(wg)

        db.execute(delete(CashboxExpense).where(CashboxExpense.vessel_id.in_(vessel_ids)))
        db.execute(delete(AnchorLog).where(AnchorLog.vessel_id.in_(vessel_ids)))
        db.execute(delete(GpsPoint).where(GpsPoint.vessel_id.in_(vessel_ids)))
        db.execute(delete(VesselTracker).where(VesselTracker.vessel_id.in_(vessel_ids)))
        db.execute(delete(VesselAutomationState).where(VesselAutomationState.vessel_id.in_(vessel_ids)))
        db.execute(delete(VesselTelemetrySnapshot).where(VesselTelemetrySnapshot.vessel_id.in_(vessel_ids)))
        route_ids = db.execute(
            select(PlannedRoute.id).where(PlannedRoute.vessel_id.in_(vessel_ids))
        ).scalars().all()
        if route_ids:
            db.execute(delete(RouteWaypoint).where(RouteWaypoint.route_id.in_(route_ids)))
            db.execute(delete(PlannedRoute).where(PlannedRoute.id.in_(route_ids)))

    # Remove crew memberships on other vessels (clearing references first)
    memberships = db.query(CrewMember).filter(CrewMember.user_id == str(user.id)).all()
    for m in memberships:
        db.execute(delete(GalleyDuty).where((GalleyDuty.cook_id == m.id) | (GalleyDuty.cleaner_id == m.id)))
        for wg in db.query(WatchGroup).filter(WatchGroup.vessel_id == m.vessel_id).all():
            if m in wg.members:
                wg.members.remove(m)
        db.delete(m)

    for vessel in vessels:
        db.delete(vessel)

    db.execute(delete(AuditLog).where(AuditLog.user_id == str(user.id)))
    db.delete(user)
    db.commit()
    return {"status": "deleted"}
