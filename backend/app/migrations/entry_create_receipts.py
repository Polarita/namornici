"""Explicit additive upgrade. Does not import main, seed data or run services.

python -m app.migrations.entry_create_receipts /absolute/path/to/synthetic.sqlite
Production use requires its own authorized migration/backup/restore procedure.
"""
import argparse
from pathlib import Path
from sqlalchemy import create_engine, inspect
from app.models import EntryCreateReceipt


def upgrade(database: Path):
    database = database.resolve(strict=True)  # Never silently create a wrong DB.
    engine = create_engine('sqlite:///' + str(database))
    try:
        if 'log_entries' not in inspect(engine).get_table_names():
            raise ValueError('Expected existing logbook database')
        EntryCreateReceipt.__table__.create(bind=engine, checkfirst=True)
        with engine.connect() as connection:
            if connection.exec_driver_sql('PRAGMA integrity_check').scalar() != 'ok':
                raise ValueError('Database integrity check failed')
    finally:
        engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('database', type=Path)
    upgrade(parser.parse_args().database)
    print('Additive entry receipt schema ready; integrity_check=ok')
