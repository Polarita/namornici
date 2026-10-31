"""Object access checks shared by logbook, entry, GPS and export routes."""
from fastapi import HTTPException
from sqlalchemy import or_
from app.models import Logbook, Vessel, CrewMember


def require_vessel(db, vessel_id, user, *, owner_only=False):
    vessel = db.get(Vessel, str(vessel_id))
    if vessel is None:
        raise HTTPException(404, "Vessel not found")
    owner = vessel.owner_id == str(user.id)
    crew = not owner_only and db.query(CrewMember).filter(
        CrewMember.vessel_id == vessel.id, CrewMember.user_id == str(user.id)
    ).first() is not None
    if not owner and not crew:
        raise HTTPException(403, "Not authorized for this vessel")
    return vessel


def require_logbook(db, logbook_id, user=None, *, public=False, owner_only=False):
    logbook = db.get(Logbook, str(logbook_id))
    if logbook is None:
        raise HTTPException(404, "Logbook not found")
    if public:
        if logbook.is_public is not True:
            raise HTTPException(403, "This logbook is private")
    else:
        # Unassigned historical logbooks have no provable owner: fail closed.
        if not logbook.vessel_id or user is None:
            raise HTTPException(403, "Logbook has no authorized vessel")
        require_vessel(db, logbook.vessel_id, user, owner_only=owner_only)
    return logbook
