"""Explicit additive upgrade. Does not import app.main, app.config, seed data or run services.

python -m app.migrations.entry_create_receipts /absolute/path/to/synthetic.sqlite
Production use requires its own authorized migration/backup/restore procedure.
"""
import argparse
from pathlib import Path
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL


_CREATE_DDL = """
CREATE TABLE IF NOT EXISTS entry_create_receipts (
    user_id VARCHAR(36) NOT NULL,
    logbook_id VARCHAR(36) NOT NULL,
    request_key VARCHAR(36) NOT NULL,
    request_hash VARCHAR(64) NOT NULL,
    entry_id VARCHAR(36) NOT NULL,
    created_at DATETIME NOT NULL,
    PRIMARY KEY (user_id, logbook_id, request_key)
)
"""


def upgrade(database: Path):
    database = database.resolve(strict=True)
    url = URL.create("sqlite", database=str(database))
    engine = create_engine(url, connect_args={"timeout": 30})
    try:
        if "log_entries" not in inspect(engine).get_table_names():
            raise ValueError("Expected existing logbook database")
        with engine.begin() as connection:
            connection.execute(text(_CREATE_DDL))
        with engine.connect() as connection:
            if connection.exec_driver_sql("PRAGMA integrity_check").scalar() != "ok":
                raise ValueError("Database integrity check failed")
    finally:
        engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    upgrade(parser.parse_args().database)
    print("Additive entry receipt schema ready; integrity_check=ok")
