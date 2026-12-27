"""Public creator portal API: discovery, @handle profiles, voyage pages, and RSS 2.0 feeds."""
from datetime import datetime, timezone
from email.utils import format_datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID
from xml.sax.saxutils import escape as xml_escape

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse
from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models import GpsPoint, LogEntry, Logbook, Media, PlannedRoute, User, Vessel
from app.services.tracking_service import haversine_meters

router = APIRouter()

AVATAR_DIR = Path("./uploads/avatars")
_AVATAR_MIMES = (("png", "image/png"), ("jpg", "image/jpeg"), ("webp", "image/webp"))
_PUBLIC_SOCIAL_KEYS = ("youtube_url", "facebook_url", "instagram_url", "website_url")


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _public_social_links(raw: Any) -> Dict[str, str]:
    """Return strictly public social links; NEVER expose webhook_url or email."""
    if not isinstance(raw, dict):
        return {}
    return {
        key: str(raw[key]).strip()
        for key in _PUBLIC_SOCIAL_KEYS
        if raw.get(key) and str(raw[key]).strip()
    }


def _public_logbook_clause():
    return or_(
        Logbook.visibility == "public",
        and_(Logbook.visibility.is_(None), Logbook.is_public.is_(True)),
    )


def _is_logbook_public_only(lb: Logbook) -> bool:
    if lb.visibility is not None:
        return lb.visibility == "public"
    return lb.is_public is True


def _is_logbook_accessible_by_link(lb: Logbook) -> bool:
    if lb.visibility is not None:
        return lb.visibility in ("public", "unlisted")
    return lb.is_public is True


def _owner_display_name(user: User) -> str:
    return (user.full_name or "").strip() or user.username


def _owner_summary(user: User) -> Dict[str, Any]:
    """Public-safe creator profile (no email, no phone, no webhook_url)."""
    return {
        "handle": user.handle,
        "display_name": _owner_display_name(user),
        "bio": user.bio,
        "home_port": user.home_port,
        "traveler_mode": user.traveler_mode or "sailor",
        "social_links": _public_social_links(user.social_links),
        "avatar_url": user.avatar_url,
    }


def _downsample_coords(coords: List[List[float]], max_points: int = 150) -> List[List[float]]:
    if len(coords) <= max_points:
        return coords
    if max_points <= 2:
        return [coords[0], coords[-1]]
    step = (len(coords) - 1) / (max_points - 1)
    sampled = [coords[int(round(i * step))] for i in range(max_points - 1)]
    sampled.append(coords[-1])
    return sampled


def _filtered_gps_points(db: Session, lb: Logbook, *, allow_unlisted_self: bool = False) -> List[GpsPoint]:
    if not lb.vessel_id or not lb.started_at:
        return []
    end_dt = lb.ended_at or _utcnow_naive()
    if allow_unlisted_self:
        hidden_clause = or_(
            Logbook.visibility == "private",
            and_(
                Logbook.visibility.is_(None),
                or_(Logbook.is_public.is_(False), Logbook.is_public.is_(None)),
            ),
        )
    else:
        hidden_clause = or_(
            Logbook.visibility.in_(("private", "unlisted")),
            and_(
                Logbook.visibility.is_(None),
                or_(Logbook.is_public.is_(False), Logbook.is_public.is_(None)),
            ),
        )
    overlap_exists = exists(
        select(Logbook.id).where(
            Logbook.vessel_id == lb.vessel_id,
            Logbook.id != lb.id,
            hidden_clause,
            or_(Logbook.started_at.is_(None), Logbook.started_at <= GpsPoint.timestamp),
            or_(Logbook.ended_at.is_(None), Logbook.ended_at >= GpsPoint.timestamp),
        )
    )
    return db.execute(
        select(GpsPoint)
        .where(
            GpsPoint.vessel_id == lb.vessel_id,
            GpsPoint.timestamp >= lb.started_at,
            GpsPoint.timestamp <= end_dt,
            not_(overlap_exists),
        )
        .order_by(GpsPoint.timestamp)
    ).scalars().all()


def _compute_distance_stats(gps_points: List[GpsPoint]) -> Tuple[float, float]:
    sea_m = 0.0
    ashore_m = 0.0
    for i in range(1, len(gps_points)):
        p_prev, p_cur = gps_points[i - 1], gps_points[i]
        seg_m = haversine_meters(p_prev.latitude, p_prev.longitude, p_cur.latitude, p_cur.longitude)
        if (
            p_prev.terrain == "land"
            or p_cur.terrain == "land"
            or p_prev.activity_mode == "ASHORE"
            or p_cur.activity_mode == "ASHORE"
        ):
            ashore_m += seg_m
        else:
            sea_m += seg_m
    return round(sea_m / 1852.0, 2), round(ashore_m / 1000.0, 2)


def _logbook_counts(db: Session, lb_id: str) -> Tuple[int, int]:
    entries_count = db.execute(
        select(func.count(LogEntry.id)).where(LogEntry.logbook_id == lb_id)
    ).scalar() or 0
    media_count = db.execute(
        select(func.count(Media.id))
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == lb_id)
    ).scalar() or 0
    return int(entries_count), int(media_count)


@router.get("/avatar/{user_id}")
def get_creator_avatar(user_id: UUID):
    """Serve a creator's uploaded avatar image safely by UUID."""
    base = AVATAR_DIR.resolve()
    for ext, mime in _AVATAR_MIMES:
        candidate = (base / f"{user_id}.{ext}").resolve()
        if candidate.is_relative_to(base) and candidate.is_file():
            return FileResponse(
                candidate,
                media_type=mime,
                headers={
                    "X-Content-Type-Options": "nosniff",
                    "Cache-Control": "public, max-age=300",
                },
            )
    raise HTTPException(status_code=404, detail="Avatar nenalezen")


@router.get("/discover")
def discover_portal(db: Session = Depends(get_db)):
    """Anonymous discovery feed: strictly public creators and public voyages."""
    rows = db.execute(
        select(Logbook, Vessel, User)
        .outerjoin(Vessel, Logbook.vessel_id == Vessel.id)
        .outerjoin(User, Vessel.owner_id == User.id)
        .where(_public_logbook_clause())
        .order_by(Logbook.created_at.desc())
    ).all()

    voyages: List[Dict[str, Any]] = []
    creators_map: Dict[str, Dict[str, Any]] = {}

    for lb, vessel, owner in rows:
        gps_pts = _filtered_gps_points(db, lb, allow_unlisted_self=False)
        sea_nm, ashore_km = _compute_distance_stats(gps_pts)
        entries_cnt, media_cnt = _logbook_counts(db, lb.id)
        vessel_name = (vessel.name if vessel else None) or lb.vessel_name or "Neznámá loď"
        vis = lb.visibility or "public"
        owner_handle = owner.handle if owner else None
        owner_name = _owner_display_name(owner) if owner else None

        voyages.append({
            "id": lb.id,
            "title": lb.title,
            "slug": lb.slug,
            "vessel_name": vessel_name,
            "voyage_from": lb.voyage_from,
            "voyage_to": lb.voyage_to,
            "voyage_type": lb.voyage_type or "sailing",
            "visibility": vis,
            "status": lb.status,
            "owner_handle": owner_handle,
            "owner_name": owner_name,
            "started_at": lb.started_at.isoformat() if lb.started_at else None,
            "ended_at": lb.ended_at.isoformat() if lb.ended_at else None,
            "sea_distance_nm": sea_nm,
            "ashore_distance_km": ashore_km,
            "entries_count": entries_cnt,
            "media_count": media_cnt,
            "youtube_video_urls": lb.youtube_video_urls or [],
        })

        if owner and owner.handle:
            entry = creators_map.get(owner.id)
            if entry is None:
                entry = {
                    **_owner_summary(owner),
                    "voyages_count": 0,
                    "total_sea_nm": 0.0,
                    "total_ashore_km": 0.0,
                }
                creators_map[owner.id] = entry
            entry["voyages_count"] += 1
            entry["total_sea_nm"] = round(entry["total_sea_nm"] + sea_nm, 2)
            entry["total_ashore_km"] = round(entry["total_ashore_km"] + ashore_km, 2)

    creators = sorted(
        creators_map.values(),
        key=lambda c: (c["voyages_count"], c["total_sea_nm"] + c["total_ashore_km"]),
        reverse=True,
    )
    return {"creators": creators, "voyages": voyages}


@router.get("/u/{handle}")
def get_creator_profile(handle: str, db: Session = Depends(get_db)):
    """Public creator profile by @handle with strictly public voyages and preview map tracks."""
    user = db.execute(
        select(User).where(func.lower(User.handle) == handle.strip().lower())
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Profil nenalezen")

    rows = db.execute(
        select(Logbook, Vessel)
        .join(Vessel, Logbook.vessel_id == Vessel.id)
        .where(Vessel.owner_id == user.id, _public_logbook_clause())
        .order_by(Logbook.started_at.desc(), Logbook.created_at.desc())
    ).all()

    voyages: List[Dict[str, Any]] = []
    total_sea_nm = 0.0
    total_ashore_km = 0.0
    total_entries = 0
    total_media = 0

    for lb, vessel in rows:
        gps_pts = _filtered_gps_points(db, lb, allow_unlisted_self=False)
        sea_nm, ashore_km = _compute_distance_stats(gps_pts)
        entries_cnt, media_cnt = _logbook_counts(db, lb.id)
        raw_coords = [[float(p.longitude), float(p.latitude)] for p in gps_pts]
        preview_coords = _downsample_coords(raw_coords, max_points=150)

        total_sea_nm += sea_nm
        total_ashore_km += ashore_km
        total_entries += entries_cnt
        total_media += media_cnt

        voyages.append({
            "id": lb.id,
            "title": lb.title,
            "slug": lb.slug,
            "vessel_name": vessel.name if vessel else (lb.vessel_name or "Neznámá loď"),
            "voyage_from": lb.voyage_from,
            "voyage_to": lb.voyage_to,
            "voyage_type": lb.voyage_type or "sailing",
            "visibility": lb.visibility or "public",
            "status": lb.status,
            "started_at": lb.started_at.isoformat() if lb.started_at else None,
            "ended_at": lb.ended_at.isoformat() if lb.ended_at else None,
            "sea_distance_nm": sea_nm,
            "ashore_distance_km": ashore_km,
            "entries_count": entries_cnt,
            "media_count": media_cnt,
            "youtube_video_urls": lb.youtube_video_urls or [],
            "preview_coords": preview_coords,
        })

    return {
        **_owner_summary(user),
        "stats": {
            "voyages_count": len(voyages),
            "total_sea_nm": round(total_sea_nm, 2),
            "total_ashore_km": round(total_ashore_km, 2),
            "entries_count": total_entries,
            "media_count": total_media,
        },
        "voyages": voyages,
    }


@router.get("/u/{handle}/rss.xml")
def get_creator_rss(handle: str, db: Session = Depends(get_db)):
    """Valid RSS 2.0 feed of a creator's strictly public voyages (no email, no webhook_url)."""
    user = db.execute(
        select(User).where(func.lower(User.handle) == handle.strip().lower())
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Profil nenalezen")

    rows = db.execute(
        select(Logbook, Vessel)
        .join(Vessel, Logbook.vessel_id == Vessel.id)
        .where(Vessel.owner_id == user.id, _public_logbook_clause())
        .order_by(Logbook.started_at.desc(), Logbook.created_at.desc())
    ).all()

    base = settings.APP_PUBLIC_URL.rstrip("/")
    profile_url = f"{base}/@{user.handle}"
    display_name = _owner_display_name(user)
    channel_desc = (user.bio or f"Veřejné plavby a cesty autora {display_name}").strip()

    items_xml: List[str] = []
    for lb, vessel in rows:
        slug_or_id = lb.slug or lb.id
        item_link = f"{base}/@{user.handle}/{slug_or_id}"
        gps_pts = _filtered_gps_points(db, lb, allow_unlisted_self=False)
        sea_nm, ashore_km = _compute_distance_stats(gps_pts)
        entries_cnt, _media_cnt = _logbook_counts(db, lb.id)
        vessel_name = vessel.name if vessel else (lb.vessel_name or "Plavidlo")
        route_txt = ""
        if lb.voyage_from or lb.voyage_to:
            route_txt = f" ({lb.voyage_from or '?'} → {lb.voyage_to or '?'})"
        desc_parts = [f"{vessel_name}{route_txt}"]
        if sea_nm > 0 or ashore_km == 0:
            desc_parts.append(f"{sea_nm:.1f} NM")
        if ashore_km > 0:
            desc_parts.append(f"{ashore_km:.1f} km")
        desc_parts.append(f"{entries_cnt} zápisů")
        item_desc = " · ".join(desc_parts)

        pub_dt = lb.started_at or lb.created_at or _utcnow_naive()
        if pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
        pub_date = format_datetime(pub_dt)

        items_xml.append(
            "    <item>\n"
            f"      <title>{xml_escape(lb.title)}</title>\n"
            f"      <link>{xml_escape(item_link)}</link>\n"
            f"      <guid isPermaLink=\"true\">{xml_escape(item_link)}</guid>\n"
            f"      <description>{xml_escape(item_desc)}</description>\n"
            f"      <pubDate>{xml_escape(pub_date)}</pubDate>\n"
            "    </item>"
        )

    rss_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<rss version="2.0">\n'
        "  <channel>\n"
        f"    <title>{xml_escape(display_name)} — Lodní deník</title>\n"
        f"    <link>{xml_escape(profile_url)}</link>\n"
        f"    <description>{xml_escape(channel_desc)}</description>\n"
        "    <language>cs</language>\n"
        + ("\n".join(items_xml) + "\n" if items_xml else "")
        + "  </channel>\n"
        "</rss>\n"
    )
    return Response(content=rss_xml, media_type="application/rss+xml; charset=utf-8")


@router.get("/u/{handle}/{slug}")
def get_creator_voyage(handle: str, slug: str, db: Session = Depends(get_db)):
    """Public/unlisted voyage detail page by @handle/{slug} (private returns 403)."""
    user = db.execute(
        select(User).where(func.lower(User.handle) == handle.strip().lower())
    ).scalar_one_or_none()
    if user is None:
        raise HTTPException(status_code=404, detail="Profil nenalezen")

    row = db.execute(
        select(Logbook, Vessel)
        .join(Vessel, Logbook.vessel_id == Vessel.id)
        .where(Vessel.owner_id == user.id, func.lower(Logbook.slug) == slug.strip().lower())
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Plavba nenalezena")

    lb, vessel = row
    if not _is_logbook_accessible_by_link(lb):
        raise HTTPException(status_code=403, detail="This logbook is private")

    allow_unlisted_self = (lb.visibility == "unlisted")
    gps_pts = _filtered_gps_points(db, lb, allow_unlisted_self=allow_unlisted_self)
    sea_nm, ashore_km = _compute_distance_stats(gps_pts)

    entries_rows = db.execute(
        select(LogEntry)
        .where(LogEntry.logbook_id == lb.id)
        .order_by(LogEntry.timestamp.desc(), LogEntry.created_at.desc())
    ).scalars().all()

    media_rows = db.execute(
        select(Media)
        .join(LogEntry, Media.entry_id == LogEntry.id)
        .where(LogEntry.logbook_id == lb.id)
        .order_by(Media.created_at.desc())
    ).scalars().all()

    planned_rows = db.execute(
        select(PlannedRoute)
        .where(PlannedRoute.logbook_id == lb.id, PlannedRoute.is_public.is_(True))
        .order_by(PlannedRoute.created_at.desc())
    ).scalars().all()

    entries_out = [
        {
            "id": e.id,
            "timestamp": e.timestamp.isoformat() if e.timestamp else None,
            "latitude": e.latitude,
            "longitude": e.longitude,
            "speed": e.speed,
            "course": e.course,
            "wind_speed": e.wind_speed,
            "wind_direction": e.wind_direction,
            "pressure": e.pressure,
            "sea_state": e.sea_state,
            "temperature": e.temperature,
            "notes": e.notes,
            "ai_comment": e.ai_comment,
            "category": e.category or "navigation",
        }
        for e in entries_rows
    ]

    gps_out = [
        {
            "timestamp": p.timestamp.isoformat() if p.timestamp else None,
            "latitude": float(p.latitude),
            "longitude": float(p.longitude),
            "speed": float(p.speed) if p.speed is not None else None,
            "course": float(p.course) if p.course is not None else None,
            "altitude": float(p.altitude) if p.altitude is not None else None,
            "terrain": p.terrain,
            "activity_mode": p.activity_mode,
            "water_depth_m": float(p.water_depth_m) if p.water_depth_m is not None else None,
        }
        for p in gps_pts
    ]

    media_out = []
    for m in media_rows:
        meta = m.meta or {}
        media_out.append({
            "id": m.id,
            "entry_id": m.entry_id,
            "type": m.type,
            "url": f"/api/v1/media/public/{m.id}/file",
            "thumbnail_url": f"/api/v1/media/public/{m.id}/thumb",
            "gps_latitude": m.gps_latitude,
            "gps_longitude": m.gps_longitude,
            "caption": meta.get("caption"),
            "taken_at": meta.get("taken_at"),
            "duration_s": meta.get("duration_s"),
            "created_at": m.created_at.isoformat() if m.created_at else None,
        })

    routes_out = []
    for r in planned_rows:
        try:
            geom = json.loads(r.geometry_json) if r.geometry_json else []
        except Exception:
            geom = []
        routes_out.append({
            "id": r.id,
            "name": r.name,
            "description": r.description,
            "total_distance_nm": r.total_distance_nm,
            "estimated_duration_hours": r.estimated_duration_hours,
            "geometry_coordinates": geom if isinstance(geom, list) else [],
            "waypoints": [
                {
                    "seq_index": wp.seq_index,
                    "name": wp.name,
                    "latitude": wp.latitude,
                    "longitude": wp.longitude,
                }
                for wp in sorted(r.waypoints, key=lambda w: w.seq_index)
            ],
        })

    vis = lb.visibility or ("public" if lb.is_public else "private")
    return {
        "owner": _owner_summary(user),
        "logbook": {
            "id": lb.id,
            "title": lb.title,
            "slug": lb.slug,
            "vessel_name": vessel.name if vessel else (lb.vessel_name or "Neznámá loď"),
            "voyage_from": lb.voyage_from,
            "voyage_to": lb.voyage_to,
            "voyage_type": lb.voyage_type or "sailing",
            "visibility": vis,
            "status": lb.status,
            "started_at": lb.started_at.isoformat() if lb.started_at else None,
            "ended_at": lb.ended_at.isoformat() if lb.ended_at else None,
            "youtube_video_urls": lb.youtube_video_urls or [],
        },
        "stats": {
            "sea_distance_nm": sea_nm,
            "ashore_distance_km": ashore_km,
            "entries_count": len(entries_out),
            "media_count": len(media_out),
            "gps_points_count": len(gps_out),
        },
        "entries": entries_out,
        "gps_track": gps_out,
        "media": media_out,
        "planned_routes": routes_out,
    }
