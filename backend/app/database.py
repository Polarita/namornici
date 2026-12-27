"""Database connection and session management."""
import sqlite3
import uuid
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, DeclarativeBase

# Register UUID adapter for SQLite compatibility
sqlite3.register_adapter(uuid.UUID, str)

from app.config import settings

DATABASE_URL = settings.DATABASE_URL

if DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False, "timeout": 30}
else:
    connect_args = {}

engine = create_engine(DATABASE_URL, echo=settings.DEBUG, connect_args=connect_args)

if DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA busy_timeout=5000")
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
            except Exception:
                # Read-only or immutable SQLite connections cannot change journal mode
                pass
        finally:
            cursor.close()

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def ensure_schema_columns(target_engine=None) -> None:
    """Idempotently add new nullable columns and backfill defaults on existing SQLite tables."""
    eng = target_engine or engine
    if eng.dialect.name != "sqlite":
        return
    desired = (
        ("gps_points", "terrain", "TEXT"),
        ("gps_points", "activity_mode", "TEXT"),
        ("gps_points", "water_depth_m", "REAL"),
        ("users", "handle", "TEXT"),
        ("users", "bio", "TEXT"),
        ("users", "home_port", "TEXT"),
        ("users", "traveler_mode", "TEXT"),
        ("users", "social_links", "TEXT"),
        ("logbooks", "slug", "TEXT"),
        ("logbooks", "visibility", "TEXT"),
        ("logbooks", "voyage_type", "TEXT"),
        ("logbooks", "youtube_video_urls", "TEXT"),
        ("ais_targets", "vessel_id", "TEXT"),
        ("ais_targets", "source", "TEXT"),
    )
    from app.services.slug_service import RESERVED_HANDLES, slugify_ascii

    with eng.begin() as conn:
        existing_tables = set()
        for table_name, col_name, col_type in desired:
            rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if not rows:
                continue
            existing_tables.add(table_name)
            existing = {row[1] for row in rows}
            if col_name not in existing:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))

        if "users" in existing_tables:
            conn.execute(text(
                "UPDATE users SET traveler_mode = 'sailor' "
                "WHERE traveler_mode IS NULL OR TRIM(traveler_mode) = ''"
            ))
            user_rows = conn.execute(text(
                "SELECT id, username, handle FROM users ORDER BY created_at, id"
            )).fetchall()
            used_handles = {
                str(r[2]).strip().lower() for r in user_rows if r[2] and str(r[2]).strip()
            }
            for uid, username, handle in user_rows:
                if handle and str(handle).strip():
                    continue
                base = slugify_ascii(username or "kapitan", max_len=28) or "kapitan"
                if len(base) < 3 or base in RESERVED_HANDLES:
                    base = slugify_ascii(f"kapitan-{base}", max_len=28)
                    if len(base) < 3 or base in RESERVED_HANDLES:
                        base = "kapitan"
                candidate = base
                idx = 2
                while candidate in used_handles or candidate in RESERVED_HANDLES:
                    suffix = f"-{idx}"
                    candidate = f"{base[:32 - len(suffix)].rstrip('-')}{suffix}"
                    idx += 1
                used_handles.add(candidate)
                conn.execute(
                    text("UPDATE users SET handle = :h WHERE id = :id"),
                    {"h": candidate, "id": uid},
                )
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_handle ON users (handle)"))

        if "logbooks" in existing_tables:
            conn.execute(text(
                "UPDATE logbooks SET visibility = CASE WHEN is_public = 1 THEN 'public' ELSE 'private' END "
                "WHERE visibility IS NULL OR TRIM(visibility) = ''"
            ))
            conn.execute(text(
                "UPDATE logbooks SET voyage_type = 'sailing' "
                "WHERE voyage_type IS NULL OR TRIM(voyage_type) = ''"
            ))
            has_vessels = bool(conn.execute(text("PRAGMA table_info(vessels)")).fetchall())
            if has_vessels:
                lb_rows = conn.execute(text(
                    "SELECT lb.id, lb.title, lb.slug, v.owner_id "
                    "FROM logbooks lb LEFT JOIN vessels v ON lb.vessel_id = v.id "
                    "ORDER BY lb.created_at, lb.id"
                )).fetchall()
            else:
                lb_rows = conn.execute(text(
                    "SELECT id, title, slug, NULL FROM logbooks ORDER BY created_at, id"
                )).fetchall()
            used_by_owner = {}
            for _lid, _title, slug, owner_id in lb_rows:
                key = str(owner_id or "__none__")
                used_by_owner.setdefault(key, set())
                if slug and str(slug).strip():
                    used_by_owner[key].add(str(slug).strip().lower())
            for lid, title, slug, owner_id in lb_rows:
                if slug and str(slug).strip():
                    continue
                key = str(owner_id or "__none__")
                used = used_by_owner.setdefault(key, set())
                base = slugify_ascii(title or "plavba", max_len=80) or "plavba"
                candidate = base
                idx = 2
                while candidate in used:
                    suffix = f"-{idx}"
                    candidate = f"{base[:100 - len(suffix)].rstrip('-')}{suffix}"
                    idx += 1
                used.add(candidate)
                conn.execute(
                    text("UPDATE logbooks SET slug = :s WHERE id = :id"),
                    {"s": candidate, "id": lid},
                )
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_logbooks_slug ON logbooks (slug)"))


def get_db():
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
