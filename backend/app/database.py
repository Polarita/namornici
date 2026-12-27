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
    """Idempotently add new nullable columns to existing SQLite tables."""
    eng = target_engine or engine
    if eng.dialect.name != "sqlite":
        return
    desired = (
        ("gps_points", "terrain", "TEXT"),
        ("gps_points", "activity_mode", "TEXT"),
        ("gps_points", "water_depth_m", "REAL"),
    )
    with eng.begin() as conn:
        for table_name, col_name, col_type in desired:
            rows = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if not rows:
                continue
            existing = {row[1] for row in rows}
            if col_name not in existing:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}"))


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
