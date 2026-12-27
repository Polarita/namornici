"""Object access checks. Public voyage visibility never grants private object access."""
from fastapi import HTTPException
from app.models import Logbook, Vessel, CrewMember, WatchGroup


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
        allowed = (
            logbook.visibility == "unlisted"
            or (logbook.visibility == "public" and logbook.is_public is not False)
            or (logbook.visibility is None and logbook.is_public is True)
        )
        if not allowed:
            raise HTTPException(403, "This logbook is private")
    else:
        # Unassigned historical logbooks have no provable owner: fail closed.
        if not logbook.vessel_id or user is None:
            raise HTTPException(403, "Logbook has no authorized vessel")
        require_vessel(db, logbook.vessel_id, user, owner_only=owner_only)
    return logbook


def accessible_vessel_ids(db, user):
    owned = db.query(Vessel.id).filter(Vessel.owner_id == str(user.id))
    crew = db.query(CrewMember.vessel_id).filter(CrewMember.user_id == str(user.id))
    return {row[0] for row in owned.union(crew).all()}


def require_related(db, model, object_id, vessel_id):
    """Resolve a submitted foreign key and keep it within the authorized vessel."""
    obj = db.get(model, str(object_id))
    if obj is None:
        raise HTTPException(404, "Related object not found")
    if obj.vessel_id != str(vessel_id):
        raise HTTPException(403, "Related object belongs to another vessel")
    if isinstance(obj, WatchGroup):
        for member in obj.members:
            require_related(db, CrewMember, member.id, vessel_id)
    return obj
