"""Dashboard routes."""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import select, func

from app.access import accessible_vessel_ids
from app.database import get_db
from app.models import Vessel, Logbook, LogEntry, Module
from app.schemas import DashboardStatsResponse
from app.api.v1.auth import get_current_user

router = APIRouter()


@router.get("/stats", response_model=DashboardStatsResponse)
def get_dashboard_stats(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ids = accessible_vessel_ids(db, current_user)
    if ids:
        vessels_count = len(ids)
        logbooks_count = db.execute(
            select(func.count()).select_from(Logbook).where(Logbook.vessel_id.in_(ids))
        ).scalar() or 0
        entries_count = db.execute(
            select(func.count())
            .select_from(LogEntry)
            .join(Logbook, LogEntry.logbook_id == Logbook.id)
            .where(Logbook.vessel_id.in_(ids))
        ).scalar() or 0
    else:
        vessels_count = 0
        logbooks_count = 0
        entries_count = 0

    active_modules_count = db.execute(
        select(func.count()).select_from(Module).where(Module.is_active == True)
    ).scalar() or 0

    return {
        "vessels": vessels_count,
        "logbooks": logbooks_count,
        "entries": entries_count,
        "activeModules": active_modules_count,
    }
