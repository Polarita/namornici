"""Crew management routes."""
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import select, delete

from app.access import require_vessel
from app.database import get_db
from app.models import CrewMember, GalleyDuty, WatchGroup
from app.schemas import CrewMemberCreate, CrewMemberUpdate, CrewMemberResponse
from app.api.v1.auth import get_current_user

router = APIRouter()


def _compose_display_name(
    first_name: str | None,
    last_name: str | None,
    nickname: str | None,
    explicit_name: str | None,
) -> str:
    if explicit_name and explicit_name.strip():
        return explicit_name.strip()
    parts = []
    if first_name:
        parts.append(first_name.strip())
    if nickname:
        parts.append(f"'{nickname.strip()}'")
    if last_name:
        parts.append(last_name.strip())
    return " ".join(parts) if parts else "Člen posádky"


@router.get("/vessel/{vessel_id}", response_model=list[CrewMemberResponse])
def list_crew(
    vessel_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, vessel_id, current_user)
    result = db.execute(select(CrewMember).where(CrewMember.vessel_id == str(vessel_id)))
    return result.scalars().all()


@router.post("", response_model=CrewMemberResponse, status_code=201)
def create_crew_member(
    data: CrewMemberCreate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    require_vessel(db, data.vessel_id, current_user, owner_only=True)
    display_name = _compose_display_name(data.first_name, data.last_name, data.nickname, data.name)

    crew_member = CrewMember(
        vessel_id=str(data.vessel_id),
        first_name=data.first_name,
        last_name=data.last_name,
        nickname=data.nickname,
        name=display_name,
        role=data.role,
        nationality=data.nationality,
        passport_number=data.passport_number,
        date_of_birth=data.date_of_birth,
        include_in_watches=data.include_in_watches,
        include_in_galley=data.include_in_galley,
    )
    db.add(crew_member)
    db.flush()
    return crew_member


@router.put("/{crew_member_id}", response_model=CrewMemberResponse)
def update_crew_member(
    crew_member_id: UUID,
    data: CrewMemberUpdate,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    crew_member = db.execute(
        select(CrewMember).where(CrewMember.id == str(crew_member_id))
    ).scalar_one_or_none()
    if not crew_member:
        raise HTTPException(status_code=404, detail="Crew member not found")
    require_vessel(db, crew_member.vessel_id, current_user, owner_only=True)

    if data.first_name is not None:
        crew_member.first_name = data.first_name
    if data.last_name is not None:
        crew_member.last_name = data.last_name
    if data.nickname is not None:
        crew_member.nickname = data.nickname
    if data.name is not None or data.first_name is not None or data.last_name is not None or data.nickname is not None:
        crew_member.name = _compose_display_name(
            crew_member.first_name,
            crew_member.last_name,
            crew_member.nickname,
            data.name,
        )

    if data.role is not None:
        crew_member.role = data.role
    if data.nationality is not None:
        crew_member.nationality = data.nationality
    if data.passport_number is not None:
        crew_member.passport_number = data.passport_number
    if data.date_of_birth is not None:
        crew_member.date_of_birth = data.date_of_birth
    if data.include_in_watches is not None:
        crew_member.include_in_watches = data.include_in_watches
    if data.include_in_galley is not None:
        crew_member.include_in_galley = data.include_in_galley

    db.flush()
    return crew_member


@router.delete("/{crew_member_id}")
def delete_crew_member(
    crew_member_id: UUID,
    current_user=Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from app.api.v1.watches import format_group_name_with_members

    crew_member = db.execute(
        select(CrewMember).where(CrewMember.id == str(crew_member_id))
    ).scalar_one_or_none()
    if not crew_member:
        raise HTTPException(status_code=404, detail="Crew member not found")
    require_vessel(db, crew_member.vessel_id, current_user, owner_only=True)

    # Remove dependent galley duties so GET /galley/schedule/{id} never fails with 404
    db.execute(
        delete(GalleyDuty).where(
            (GalleyDuty.cook_id == crew_member.id) | (GalleyDuty.cleaner_id == crew_member.id)
        )
    )

    # Remove crew member from watch groups and refresh generated display names
    groups = db.query(WatchGroup).filter(WatchGroup.vessel_id == crew_member.vessel_id).all()
    for group in groups:
        if crew_member in group.members:
            group.members.remove(crew_member)
            group.name = format_group_name_with_members(group)

    db.delete(crew_member)
    db.flush()
    return {"status": "deleted"}
