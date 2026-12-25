"""Vessel routes."""
from uuid import UUID
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from sqlalchemy import select, delete

from app.access import require_vessel, accessible_vessel_ids
from app.database import get_db
from app.models import (
    Vessel, Logbook, GpsPoint, CashboxExpense, AnchorLog,
    VoyageDocument, WatchGroup, WatchSchedule, VesselTracker, VesselAutomationState, VesselTelemetrySnapshot,
)
from app.schemas import VesselCreate, VesselUpdate, VesselResponse
from app.api.v1.auth import get_current_user

router = APIRouter()


@router.get("", response_model=list[VesselResponse])
def list_vessels(
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ids = accessible_vessel_ids(db, current_user)
    if not ids:
        return []
    result = db.execute(select(Vessel).where(Vessel.id.in_(ids)))
    return result.scalars().all()


@router.post("", response_model=VesselResponse, status_code=201)
def create_vessel(
    data: VesselCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vessel = Vessel(**data.model_dump(), owner_id=str(current_user.id))
    db.add(vessel)
    db.flush()
    return vessel


@router.get("/{vessel_id}", response_model=VesselResponse)
def get_vessel(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return require_vessel(db, vessel_id, current_user)


@router.put("/{vessel_id}", response_model=VesselResponse)
def update_vessel(
    vessel_id: UUID,
    data: VesselUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    vessel = require_vessel(db, vessel_id, current_user, owner_only=True)
    for key, value in data.model_dump(exclude_unset=True).items():
        setattr(vessel, key, value)
    db.flush()
    return vessel


@router.delete("/{vessel_id}")
def delete_vessel(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.api.v1.documents import remove_document_file

    vessel = require_vessel(db, vessel_id, current_user, owner_only=True)
    v_id = str(vessel_id)

    # Preserve historical logbooks by unlinking vessel_id and storing vessel_name
    logbooks = db.query(Logbook).filter(Logbook.vessel_id == v_id).all()
    for lb in logbooks:
        if not lb.vessel_name:
            lb.vessel_name = vessel.name
        lb.vessel_id = None

    # Clean up vessel-scoped records and uploaded documents
    docs = db.query(VoyageDocument).filter(VoyageDocument.vessel_id == v_id).all()
    for doc in docs:
        remove_document_file(db, doc)
        db.delete(doc)

    for wg in db.query(WatchGroup).filter(WatchGroup.vessel_id == v_id).all():
        db.execute(delete(WatchSchedule).where(WatchSchedule.watch_group_id == wg.id))
        wg.members = []
        db.delete(wg)

    db.execute(delete(CashboxExpense).where(CashboxExpense.vessel_id == v_id))
    db.execute(delete(AnchorLog).where(AnchorLog.vessel_id == v_id))
    db.execute(delete(GpsPoint).where(GpsPoint.vessel_id == v_id))
    db.execute(delete(VesselTracker).where(VesselTracker.vessel_id == v_id))
    db.execute(delete(VesselAutomationState).where(VesselAutomationState.vessel_id == v_id))
    db.execute(delete(VesselTelemetrySnapshot).where(VesselTelemetrySnapshot.vessel_id == v_id))

    db.delete(vessel)
    db.flush()
    return {"status": "deleted"}
