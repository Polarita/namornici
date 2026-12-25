"""Seed database with default modules and an optional sample vessel/logbook."""
import sys
from datetime import datetime, timezone
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parent
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.database import Base, engine, SessionLocal
from app.models import User, Vessel, Logbook
from app.services.seed_modules import seed_default_modules


def seed():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_default_modules(db)
        users = db.query(User).all()
        if not users:
            print("No users found in database; default modules seeded.")
            return
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for user in users:
            vessel = db.query(Vessel).filter(Vessel.owner_id == user.id).first()
            if not vessel:
                vessel = Vessel(
                    owner_id=user.id,
                    name="Moje loď",
                    port="D-Marin Lefkas",
                    vessel_type="Sailing Yacht",
                    length=14.5,
                    beam=4.25,
                    draft=2.1,
                    year_built=2022,
                    flag_state="CZ",
                    created_at=now,
                )
                db.add(vessel)
                db.flush()
                print(f"Created sample vessel for {user.username}")
            logbook = db.query(Logbook).filter(Logbook.vessel_id == vessel.id, Logbook.status == "active").first()
            if not logbook:
                lb = Logbook(
                    vessel_id=vessel.id,
                    vessel_name=vessel.name,
                    title=f"Plavba - {vessel.name}",
                    voyage_from=vessel.port or "Start",
                    voyage_to="Cíl",
                    status="active",
                    is_public=False,
                    started_at=now,
                    created_at=now,
                )
                db.add(lb)
                print(f"Created sample active logbook for {user.username}")
        db.commit()
        print("Database seeding completed successfully.")
    finally:
        db.close()


if __name__ == "__main__":
    seed()
