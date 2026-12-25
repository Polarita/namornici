"""Automated Watch & Galley Duty Scheduler for Logbook Voyages."""
import math
from datetime import datetime, timedelta, time, timezone
from typing import List, Dict, Any, Set
from sqlalchemy.orm import Session
from sqlalchemy import delete, select

from app.models import Logbook, CrewMember, WatchGroup, WatchSchedule, GalleyDuty

MAX_SPAN_DAYS = 365
MAX_WATCH_SLOTS = 5000


def _to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def auto_generate_schedules(
    db: Session,
    logbook_id: str,
    started_at: datetime,
    ended_at: datetime,
    watch_duration_hours: float = 2.0,
    persons_per_watch: int = 2,
    watch_start_hour: int = 20,
    watch_start_minute: int = 0,
    clear_existing: bool = True,
) -> Dict[str, Any]:
    """Calculate and create fair Watch Schedules and Galley Duties for a voyage."""
    if not started_at or not ended_at:
        raise ValueError("started_at and ended_at are required")

    started_at = _to_naive_utc(started_at)
    ended_at = _to_naive_utc(ended_at)

    if ended_at <= started_at:
        raise ValueError("ended_at must be after started_at")
    if (ended_at - started_at).days > MAX_SPAN_DAYS:
        raise ValueError(f"Voyage duration cannot exceed {MAX_SPAN_DAYS} days")
    if not math.isfinite(watch_duration_hours) or not (0.25 <= watch_duration_hours <= 24.0):
        raise ValueError("watch_duration_hours must be between 0.25 and 24")
    if not (1 <= persons_per_watch <= 50):
        raise ValueError("persons_per_watch must be between 1 and 50")
    if not (0 <= watch_start_hour <= 23 and 0 <= watch_start_minute <= 59):
        raise ValueError("watch_start_hour/minute out of range")

    total_hours = (ended_at - started_at).total_seconds() / 3600.0
    if total_hours / watch_duration_hours > MAX_WATCH_SLOTS:
        raise ValueError(f"Too many watch slots requested (max {MAX_WATCH_SLOTS})")

    logbook = db.query(Logbook).filter(Logbook.id == str(logbook_id)).first()
    if not logbook:
        raise ValueError("Logbook not found")

    vessel_id = logbook.vessel_id
    if not vessel_id:
        raise ValueError("Logbook has no authorized vessel")

    logbook.started_at = started_at
    logbook.ended_at = ended_at

    crew_list = db.query(CrewMember).filter(CrewMember.vessel_id == str(vessel_id)).all()
    watch_crew = [c for c in crew_list if c.include_in_watches is not False]
    galley_crew = [c for c in crew_list if c.include_in_galley is not False]

    if clear_existing:
        db.execute(delete(WatchSchedule).where(WatchSchedule.logbook_id == str(logbook_id)))
        db.execute(delete(GalleyDuty).where(GalleyDuty.logbook_id == str(logbook_id)))
        db.flush()

        # Only delete WatchGroups that are NOT referenced by any other logbook's schedule
        referenced_group_ids = set(
            db.execute(
                select(WatchSchedule.watch_group_id).where(WatchSchedule.logbook_id != str(logbook_id))
            ).scalars().all()
        )
        vessel_groups = db.query(WatchGroup).filter(WatchGroup.vessel_id == str(vessel_id)).all()
        for wg in vessel_groups:
            if wg.id not in referenced_group_ids:
                wg.members = []
                db.delete(wg)
        db.flush()

    created_groups_count = 0
    created_watches_count = 0
    created_galley_count = 0

    # ── 1. GALLEY DUTIES (24h rotation, roles swap fairly even for even crew sizes) ──
    galley_busy_by_date: Dict[Any, Set[str]] = {}
    if galley_crew:
        current_date = started_at.date()
        end_date = ended_at.date()
        cook_idx = 0
        n_crew = len(galley_crew)

        while current_date <= end_date:
            duty_datetime = datetime.combine(current_date, time(0, 0, 0))
            cook = galley_crew[cook_idx % n_crew]
            cleaner_idx = (cook_idx + 1) % n_crew if n_crew > 1 else 0
            cleaner = galley_crew[cleaner_idx]

            db.add(GalleyDuty(
                logbook_id=str(logbook_id),
                date=duty_datetime,
                cook_id=str(cook.id),
                cleaner_id=str(cleaner.id),
                notes="Automatická služba v kuchyni (24h od 00:00 do 24:00)",
            ))
            created_galley_count += 1
            galley_busy_by_date[current_date] = {str(cook.id), str(cleaner.id)}

            current_date += timedelta(days=1)
            cook_idx += 1

    # ── 2. WATCH GROUPS ───────────────────────────────────────────────────────────────
    if watch_crew:
        def get_member_name_str(m: CrewMember) -> str:
            parts = []
            if m.first_name:
                parts.append(m.first_name)
            if m.last_name:
                parts.append(m.last_name)
            m_str = " ".join(parts) if parts else (m.name or "")
            if m.nickname:
                m_str += f' „{m.nickname}“'
            return m_str

        n_per_watch = max(1, persons_per_watch)
        groups_members: List[List[CrewMember]] = []
        for i in range(0, len(watch_crew), n_per_watch):
            chunk = watch_crew[i:i + n_per_watch]
            if len(chunk) < n_per_watch and groups_members:
                groups_members[-1].extend(chunk)
            else:
                groups_members.append(chunk)

        group_names = ["Hlídka Alfa", "Hlídka Beta", "Hlídka Gama", "Hlídka Delta", "Hlídka Epsilon"]
        db_watch_groups: List[WatchGroup] = []

        for idx, members in enumerate(groups_members):
            base_n = group_names[idx] if idx < len(group_names) else f"Hlídka {idx + 1}"
            member_names = [get_member_name_str(m) for m in members]
            full_wg_name = f"{base_n} ({', '.join(member_names)})"[:100]

            wg = WatchGroup(vessel_id=str(vessel_id), name=full_wg_name)
            wg.members = members
            db.add(wg)
            db.flush()
            created_groups_count += 1
            db_watch_groups.append(wg)

        # ── 3. WATCH SCHEDULES (exclude galley crew for start AND end day) ────────────
        day1_watch_start = datetime.combine(
            started_at.date(),
            time(hour=watch_start_hour, minute=watch_start_minute),
        )
        current_watch_time = started_at if day1_watch_start < started_at else day1_watch_start
        step_delta = timedelta(hours=watch_duration_hours)
        watch_slot_counter: Dict[Any, int] = {}

        while current_watch_time < ended_at:
            watch_end = min(current_watch_time + step_delta, ended_at)
            watch_start_date = current_watch_time.date()
            watch_end_date = (watch_end - timedelta(seconds=1)).date()
            busy_set = galley_busy_by_date.get(watch_start_date, set()) | galley_busy_by_date.get(watch_end_date, set())

            available_groups = [
                g for g in db_watch_groups
                if not any(str(m.id) in busy_set for m in g.members)
            ]
            if not available_groups:
                available_groups = db_watch_groups

            counter = watch_slot_counter.get(watch_start_date, 0)
            assigned_group = available_groups[counter % len(available_groups)]
            watch_slot_counter[watch_start_date] = counter + 1

            db.add(WatchSchedule(
                logbook_id=str(logbook_id),
                watch_group_id=assigned_group.id,
                start_time=current_watch_time,
                end_time=watch_end,
                notes=f"Automatická hlídka ({watch_duration_hours:g}h)",
            ))
            created_watches_count += 1
            current_watch_time = watch_end

    db.flush()

    return {
        "status": "success",
        "logbook_id": str(logbook_id),
        "started_at": started_at.isoformat(),
        "ended_at": ended_at.isoformat(),
        "created_groups": created_groups_count,
        "created_watches": created_watches_count,
        "created_galley_duties": created_galley_count,
    }
