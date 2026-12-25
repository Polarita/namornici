"""Njořðr AI CLI Document Ingestion Tool."""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.database import SessionLocal
from app.models import VoyageDocument
from app.services.document_ai import process_voyage_document_ai


def ingest_path(target_path: str, vessel_id: str | None = None, logbook_id: str | None = None) -> bool:
    if not os.path.exists(target_path):
        print(f"Error: path '{target_path}' does not exist.")
        return False

    db = SessionLocal()
    try:
        title = os.path.basename(target_path.rstrip("/\\"))
        doc_type = "folder" if os.path.isdir(target_path) else "file"
        doc = VoyageDocument(
            vessel_id=vessel_id,
            logbook_id=logbook_id,
            doc_type=doc_type,
            title=f"Plavební balíček: {title}",
            file_path=os.path.abspath(target_path),
            ai_status="pending",
        )
        db.add(doc)
        db.flush()
        result = process_voyage_document_ai(db, doc.id)
        db.commit()
        if result.get("status") != "success":
            print(f"Ingestion failed/skipped: {result}")
            return False
        print(result.get("summary") or "Ingestion completed.")
        return True
    except Exception as exc:
        db.rollback()
        print(f"Error during ingestion: {exc}")
        return False
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", help="File or folder path to ingest")
    parser.add_argument("--vessel-id", default=None)
    parser.add_argument("--logbook-id", default=None)
    args = parser.parse_args()
    sys.exit(0 if ingest_path(args.path, args.vessel_id, args.logbook_id) else 1)
