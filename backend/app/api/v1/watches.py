"""Watch management routes."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import select, delete

from app.access import require_logbook, require_vessel, require_related
from app.database import get_db
from app.models import WatchGroup, WatchSchedule, CrewMember
from app.schemas import (
    WatchGroupCreate, WatchGroupResponse, WatchGroupUpdate,
    WatchScheduleCreate, WatchScheduleResponse, WatchScheduleUpdate,
    AutoScheduleGenerateRequest,
)
from app.api.v1.auth import get_current_user
from app.services.schedule_generator import auto_generate_schedules

router = APIRouter()


@router.get("/vessel/{vessel_id}", response_model=list[WatchGroupResponse])
def list_watch_groups(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    groups = db.execute(select(WatchGroup).where(WatchGroup.vessel_id == str(vessel_id))).scalars().all()
    for group in groups:
        require_related(db, WatchGroup, group.id, vessel_id)
    return groups


def format_group_name_with_members(group: WatchGroup, base_name: str | None = None) -> str:
    raw = base_name if base_name is not None else group.name
    clean_base = raw.split(" (")[0].strip() if raw else "Hlídka"
    if group.members:
        member_names = []
        for m in group.members:
            parts = []
            if m.first_name:
                parts.append(m.first_name)
            if m.last_name:
                parts.append(m.last_name)
            m_str = " ".join(parts) if parts else (m.name or "")
            if m.nickname:
                m_str += f' „{m.nickname}“'
            member_names.append(m_str)
        return f"{clean_base} ({', '.join(member_names)})"[:100]
    return clean_base[:100]


@router.post("/group", response_model=WatchGroupResponse, status_code=201)
def create_watch_group(
    data: WatchGroupCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user, owner_only=True)
    group = WatchGroup(vessel_id=str(data.vessel_id), name=data.name[:100])
    unique_ids = list(dict.fromkeys(data.member_ids or []))
    if unique_ids:
        group.members = [require_related(db, CrewMember, mid, group.vessel_id) for mid in unique_ids]
    group.name = format_group_name_with_members(group, data.name)
    db.add(group)
    db.flush()
    db.refresh(group)
    return group


@router.delete("/group/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch_group(
    group_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    group = db.query(WatchGroup).filter(WatchGroup.id == str(group_id)).first()
    if not group:
        raise HTTPException(status_code=404, detail="Watch group not found")
    require_vessel(db, group.vessel_id, current_user, owner_only=True)
    db.execute(delete(WatchSchedule).where(WatchSchedule.watch_group_id == str(group_id)))
    group.members = []
    db.delete(group)
    db.flush()
    return


@router.get("/schedule/{logbook_id}", response_model=list[WatchScheduleResponse])
def list_watch_schedules(
    logbook_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, logbook_id, current_user)
    schedules = db.execute(
        select(WatchSchedule)
        .where(WatchSchedule.logbook_id == str(logbook_id))
        .order_by(WatchSchedule.start_time.asc())
    ).scalars().all()
    for schedule in schedules:
        require_related(db, WatchGroup, schedule.watch_group_id, logbook.vessel_id)
    return schedules


@router.post("/schedule", response_model=WatchScheduleResponse, status_code=201)
def create_watch_schedule(
    data: WatchScheduleCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    logbook = require_logbook(db, data.logbook_id, current_user)
    if data.end_time <= data.start_time:
        raise HTTPException(status_code=400, detail="End time must be after start time")
    require_related(db, WatchGroup, data.watch_group_id, logbook.vessel_id)

    schedule = WatchSchedule(
        logbook_id=str(data.logbook_id),
        watch_group_id=str(data.watch_group_id),
        start_time=data.start_time,
        end_time=data.end_time,
        notes=data.notes,
    )
    db.add(schedule)
    db.flush()
    db.refresh(schedule)
    return schedule


@router.put("/group/{group_id}", response_model=WatchGroupResponse)
def update_watch_group(
    group_id: UUID,
    data: WatchGroupUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    group = db.query(WatchGroup).filter(WatchGroup.id == str(group_id)).first()
    if not group:
        raise HTTPException(status_code=404, detail="Watch group not found")
    require_vessel(db, group.vessel_id, current_user, owner_only=True)
    if data.member_ids is not None:
        unique_ids = list(dict.fromkeys(data.member_ids))
        group.members = [require_related(db, CrewMember, mid, group.vessel_id) for mid in unique_ids]
    new_base_name = data.name if data.name is not None else group.name
    group.name = format_group_name_with_members(group, new_base_name)
    db.flush()
    db.refresh(group)
    return group


@router.delete("/schedule/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watch_schedule(
    schedule_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    schedule = db.query(WatchSchedule).filter(WatchSchedule.id == str(schedule_id)).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Schedule entry not found")
    require_logbook(db, schedule.logbook_id, current_user)
    db.delete(schedule)
    db.flush()
    return


@router.put("/schedule/{schedule_id}", response_model=WatchScheduleResponse)
def update_watch_schedule(
    schedule_id: UUID,
    data: WatchScheduleUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    schedule = db.query(WatchSchedule).filter(WatchSchedule.id == str(schedule_id)).first()
    if not schedule:
        raise HTTPException(status_code=404, detail="Schedule entry not found")
    logbook = require_logbook(db, schedule.logbook_id, current_user)

    if data.watch_group_id is not None:
        require_related(db, WatchGroup, data.watch_group_id, logbook.vessel_id)
        schedule.watch_group_id = str(data.watch_group_id)
    new_start = data.start_time if data.start_time is not None else schedule.start_time
    new_end = data.end_time if data.end_time is not None else schedule.end_time
    if new_end <= new_start:
        raise HTTPException(status_code=400, detail="End time must be after start time")
    schedule.start_time = new_start
    schedule.end_time = new_end
    if data.notes is not None:
        schedule.notes = data.notes

    db.flush()
    db.refresh(schedule)
    return schedule


@router.post("/auto-generate")
def generate_auto_schedules(
    data: AutoScheduleGenerateRequest,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_logbook(db, data.logbook_id, current_user, owner_only=True)
    try:
        return auto_generate_schedules(
            db=db,
            logbook_id=str(data.logbook_id),
            started_at=data.started_at,
            ended_at=data.ended_at,
            watch_duration_hours=data.watch_duration_hours,
            persons_per_watch=data.persons_per_watch,
            watch_start_hour=data.watch_start_hour,
            watch_start_minute=data.watch_start_minute,
            clear_existing=bool(data.clear_existing),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
