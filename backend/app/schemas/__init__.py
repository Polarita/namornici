"""Pydantic schemas for API request/response validation."""
import re
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime
from uuid import UUID

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ── User ──────────────────────────────────────────────

class UserCreate(BaseModel):
    username: str = Field(..., min_length=3, max_length=50)
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8)
    full_name: Optional[str] = None
    phone: Optional[str] = None
    invite_code: Optional[str] = None

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        val = (v or "").strip()
        if not _EMAIL_RE.match(val):
            raise ValueError("Invalid email address")
        return val


class UserLogin(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    password: str = Field(..., min_length=1)

    @model_validator(mode="after")
    def _ensure_identifier(self):
        ident = (self.username or self.email or "").strip()
        if not ident:
            raise ValueError("Username or email is required")
        self.username = ident
        return self


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    username: str
    email: str
    full_name: Optional[str] = None
    role: str
    preferred_language: str
    is_active: bool
    handle: Optional[str] = None
    bio: Optional[str] = None
    home_port: Optional[str] = None
    traveler_mode: Optional[str] = "sailor"
    social_links: Optional[Dict[str, Any]] = None
    avatar_url: Optional[str] = None
    created_at: datetime


class UserProfileUpdate(BaseModel):
    full_name: Optional[str] = Field(None, max_length=255)
    handle: Optional[str] = Field(None, max_length=40)
    bio: Optional[str] = Field(None, max_length=600)
    home_port: Optional[str] = Field(None, max_length=120)
    traveler_mode: Optional[str] = None
    social_links: Optional[Dict[str, Any]] = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


# ── Vessel ────────────────────────────────────────────

class VesselCreate(BaseModel):
    name: str = Field(..., max_length=255)
    imo: Optional[str] = None
    mmsi: Optional[str] = None
    call_sign: Optional[str] = None
    port: Optional[str] = None
    vessel_type: Optional[str] = None
    length: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    beam: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    draft: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    year_built: Optional[int] = Field(None, ge=1800, le=2200)
    flag_state: Optional[str] = Field(None, max_length=5)


class VesselUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    imo: Optional[str] = None
    mmsi: Optional[str] = None
    call_sign: Optional[str] = None
    port: Optional[str] = None
    vessel_type: Optional[str] = None
    length: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    beam: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    draft: Optional[float] = Field(None, gt=0, allow_inf_nan=False)
    year_built: Optional[int] = Field(None, ge=1800, le=2200)
    flag_state: Optional[str] = Field(None, max_length=5)


class VesselResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_id: UUID
    name: str
    imo: Optional[str] = None
    mmsi: Optional[str] = None
    call_sign: Optional[str] = None
    port: Optional[str] = None
    vessel_type: Optional[str] = None
    length: Optional[float] = None
    beam: Optional[float] = None
    draft: Optional[float] = None
    year_built: Optional[int] = None
    flag_state: Optional[str] = None
    created_at: datetime


# ── Logbook ───────────────────────────────────────────

class LogbookCreate(BaseModel):
    vessel_id: Optional[UUID] = None
    title: str = Field(..., max_length=255)
    voyage_from: Optional[str] = None
    voyage_to: Optional[str] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    is_public: Optional[bool] = True
    slug: Optional[str] = Field(None, max_length=100)
    visibility: Optional[str] = None
    voyage_type: Optional[str] = None
    youtube_video_urls: Optional[List[str]] = None


class LogbookUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=255)
    voyage_from: Optional[str] = None
    voyage_to: Optional[str] = None
    slug: Optional[str] = Field(None, max_length=100)
    visibility: Optional[str] = None
    is_public: Optional[bool] = None
    voyage_type: Optional[str] = None
    youtube_video_urls: Optional[List[str]] = None


class LogbookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: Optional[UUID] = None
    vessel_name: Optional[str] = None
    title: str
    voyage_from: Optional[str] = None
    voyage_to: Optional[str] = None
    status: str
    is_public: bool
    slug: Optional[str] = None
    visibility: Optional[str] = "public"
    voyage_type: Optional[str] = "sailing"
    youtube_video_urls: Optional[List[str]] = None
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    created_at: datetime


# ── Log Entry ─────────────────────────────────────────

class LogEntryCreate(BaseModel):
    logbook_id: UUID
    timestamp: datetime
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0, allow_inf_nan=False)
    course: Optional[float] = Field(None, allow_inf_nan=False)
    speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    wind_direction: Optional[float] = Field(None, allow_inf_nan=False)
    wind_speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    pressure: Optional[float] = Field(None, allow_inf_nan=False)
    visibility: Optional[float] = Field(None, allow_inf_nan=False)
    sea_state: Optional[str] = None
    temperature: Optional[float] = Field(None, allow_inf_nan=False)
    engine_hours: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    fuel_level: Optional[float] = Field(None, allow_inf_nan=False)
    battery_level: Optional[float] = Field(None, allow_inf_nan=False)
    notes: Optional[str] = None
    category: Optional[str] = "navigation"


class LogEntryUpdate(BaseModel):
    logbook_id: Optional[UUID] = None
    timestamp: Optional[datetime] = None
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0, allow_inf_nan=False)
    course: Optional[float] = Field(None, allow_inf_nan=False)
    speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    wind_direction: Optional[float] = Field(None, allow_inf_nan=False)
    wind_speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    pressure: Optional[float] = Field(None, allow_inf_nan=False)
    visibility: Optional[float] = Field(None, allow_inf_nan=False)
    sea_state: Optional[str] = None
    temperature: Optional[float] = Field(None, allow_inf_nan=False)
    engine_hours: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    fuel_level: Optional[float] = Field(None, allow_inf_nan=False)
    battery_level: Optional[float] = Field(None, allow_inf_nan=False)
    notes: Optional[str] = None
    category: Optional[str] = None


class LogEntryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    logbook_id: UUID
    timestamp: datetime
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    course: Optional[float] = None
    speed: Optional[float] = None
    wind_direction: Optional[float] = None
    wind_speed: Optional[float] = None
    pressure: Optional[float] = None
    visibility: Optional[float] = None
    sea_state: Optional[str] = None
    temperature: Optional[float] = None
    engine_hours: Optional[float] = None
    fuel_level: Optional[float] = None
    battery_level: Optional[float] = None
    notes: Optional[str] = None
    ai_comment: Optional[str] = None
    category: Optional[str] = "navigation"
    is_locked: Optional[bool] = False
    created_at: Optional[datetime] = None


# ── GPS ───────────────────────────────────────────────

class GpsPointCreate(BaseModel):
    vessel_id: UUID
    timestamp: datetime
    latitude: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    course: Optional[float] = Field(None, allow_inf_nan=False)
    altitude: Optional[float] = Field(None, allow_inf_nan=False)


class GpsPointResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vessel_id: UUID
    timestamp: datetime
    latitude: float
    longitude: float
    speed: Optional[float] = None
    course: Optional[float] = None
    altitude: Optional[float] = None
    source: Optional[str] = None
    terrain: Optional[str] = None
    activity_mode: Optional[str] = None
    water_depth_m: Optional[float] = None


# ── AI ────────────────────────────────────────────────

class AiGenerateRequest(BaseModel):
    logbook_id: UUID
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    language: str = "cs"


class AiGenerateResponse(BaseModel):
    text: str
    entry_id: Optional[UUID] = None


# ── Export ────────────────────────────────────────────

class ExportRequest(BaseModel):
    logbook_id: UUID
    format: str = "pdf"
    language: str = "cs"


# ── Dashboard ─────────────────────────────────────────

class DashboardStatsResponse(BaseModel):
    vessels: int
    logbooks: int
    entries: int
    activeModules: int


# ── Crew Member ───────────────────────────────────────

class CrewMemberCreate(BaseModel):
    vessel_id: UUID
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)
    nickname: Optional[str] = Field(None, max_length=100)
    name: Optional[str] = Field(None, max_length=255)
    role: Optional[str] = None
    nationality: Optional[str] = Field(None, max_length=5)
    passport_number: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    include_in_watches: bool = True
    include_in_galley: bool = True


class CrewMemberUpdate(BaseModel):
    first_name: Optional[str] = Field(None, max_length=100)
    last_name: Optional[str] = Field(None, max_length=100)
    nickname: Optional[str] = Field(None, max_length=100)
    name: Optional[str] = Field(None, max_length=255)
    role: Optional[str] = None
    nationality: Optional[str] = Field(None, max_length=5)
    passport_number: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    include_in_watches: Optional[bool] = None
    include_in_galley: Optional[bool] = None


class CrewMemberResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: UUID
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    nickname: Optional[str] = None
    name: Optional[str] = "Člen posádky"
    role: Optional[str] = None
    nationality: Optional[str] = None
    passport_number: Optional[str] = None
    date_of_birth: Optional[datetime] = None
    include_in_watches: bool = True
    include_in_galley: bool = True
    joined_at: Optional[datetime] = None


# ── Weather ───────────────────────────────────────────

class WeatherResponse(BaseModel):
    temperature: float
    humidity: float
    pressure: float
    wind_speed: float
    wind_direction: str
    visibility: float
    sea_state: str
    clouds: float
    is_fallback: bool = False


# ── Watch Groups & Schedules ──────────────────────────

class WatchGroupCreate(BaseModel):
    vessel_id: UUID
    name: str = Field(..., max_length=100)
    member_ids: List[UUID] = []


class WatchGroupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: UUID
    name: str
    members: List[CrewMemberResponse] = []
    created_at: datetime


class WatchScheduleCreate(BaseModel):
    logbook_id: UUID
    watch_group_id: UUID
    start_time: datetime
    end_time: datetime
    notes: Optional[str] = None


class WatchScheduleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    logbook_id: UUID
    watch_group_id: UUID
    watch_group: WatchGroupResponse
    start_time: datetime
    end_time: datetime
    notes: Optional[str] = None
    created_at: datetime


class AutoScheduleGenerateRequest(BaseModel):
    logbook_id: UUID
    started_at: datetime
    ended_at: datetime
    watch_duration_hours: float = Field(2.0, ge=0.25, le=24.0, allow_inf_nan=False)
    persons_per_watch: int = Field(2, ge=1, le=50)
    watch_start_hour: int = Field(20, ge=0, le=23)
    watch_start_minute: int = Field(0, ge=0, le=59)
    clear_existing: Optional[bool] = True


# ── Galley Duties ─────────────────────────────────────

class GalleyDutyCreate(BaseModel):
    logbook_id: UUID
    date: datetime
    cook_id: UUID
    cleaner_id: UUID
    notes: Optional[str] = None


class GalleyDutyUpdate(BaseModel):
    date: Optional[datetime] = None
    cook_id: Optional[UUID] = None
    cleaner_id: Optional[UUID] = None
    notes: Optional[str] = None


class WatchGroupUpdate(BaseModel):
    name: Optional[str] = Field(None, max_length=100)
    member_ids: Optional[List[UUID]] = None


class WatchScheduleUpdate(BaseModel):
    watch_group_id: Optional[UUID] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    notes: Optional[str] = None


class GalleyDutyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    logbook_id: UUID
    date: datetime
    cook_id: UUID
    cook: CrewMemberResponse
    cleaner_id: UUID
    cleaner: CrewMemberResponse
    notes: Optional[str] = None
    created_at: datetime


# ── AIS ───────────────────────────────────────────────

class AisTargetCreate(BaseModel):
    logbook_id: UUID
    mmsi: str = Field(..., max_length=20)
    name: Optional[str] = None
    call_sign: Optional[str] = None
    ship_type: Optional[str] = None
    latitude: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    speed: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    course: Optional[float] = Field(None, allow_inf_nan=False)
    heading: Optional[float] = Field(None, allow_inf_nan=False)


class AisTargetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: Optional[UUID] = None
    logbook_id: Optional[UUID] = None
    source: Optional[str] = "ais"
    mmsi: str
    name: Optional[str] = None
    call_sign: Optional[str] = None
    ship_type: Optional[str] = None
    latitude: float
    longitude: float
    speed: Optional[float] = None
    course: Optional[float] = None
    heading: Optional[float] = None
    cpa: Optional[float] = None
    tcpa: Optional[float] = None
    is_danger: bool
    timestamp: datetime


class AisOwnPosition(BaseModel):
    latitude: float
    longitude: float
    speed: Optional[float] = None
    course: Optional[float] = None
    timestamp: Optional[datetime] = None


class AisLiveVesselResponse(BaseModel):
    id: str
    source: str
    mmsi: str
    name: Optional[str] = None
    call_sign: Optional[str] = None
    ship_type: Optional[str] = None
    flag: Optional[str] = None
    length_m: Optional[float] = None
    beam_m: Optional[float] = None
    destination: Optional[str] = None
    latitude: float
    longitude: float
    speed: Optional[float] = None
    course: Optional[float] = None
    heading: Optional[float] = None
    distance_nm: Optional[float] = None
    cpa: Optional[float] = None
    tcpa: Optional[float] = None
    is_danger: bool = False
    timestamp: Optional[datetime] = None
    vessel_id: Optional[str] = None
    public_url: Optional[str] = None
    skipper_handle: Optional[str] = None


class AisLiveFeedResponse(BaseModel):
    vessel_id: str
    own_position: Optional[AisOwnPosition] = None
    ais_targets: List[AisLiveVesselResponse]
    fleet_targets: List[AisLiveVesselResponse]
    external_targets: List[AisLiveVesselResponse]
    danger_count: int
    external_provider: str
    external_enabled: bool
    attribution: List[str]
    updated_at: datetime


# ── Geofence Zones ────────────────────────────────────

class GeofenceZoneCreate(BaseModel):
    logbook_id: UUID
    name: str = Field(..., max_length=100)
    zone_type: str = Field("anchor_watch", max_length=50)
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0, allow_inf_nan=False)
    radius: Optional[float] = Field(None, gt=0.0, allow_inf_nan=False)
    polygon_coordinates: Optional[List[List[float]]] = None
    is_active: Optional[bool] = True


class GeofenceZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    logbook_id: UUID
    name: str
    zone_type: str
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    radius: Optional[float] = None
    polygon_coordinates: Optional[List[List[float]]] = None
    is_active: bool
    created_at: datetime


# ── Cashbox Expenses ─────────────────────────────────

class CashboxExpenseCreate(BaseModel):
    vessel_id: UUID
    payer_name: Optional[str] = "Kapitán"
    category: str = "proviant"
    amount: float = Field(..., gt=0.0, allow_inf_nan=False)
    currency: str = Field("EUR", max_length=10)
    description: str = Field(..., min_length=1, max_length=255)
    date: Optional[datetime] = None


class CashboxExpenseResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: UUID
    payer_name: Optional[str] = None
    category: str
    amount: float
    currency: str
    description: str
    date: datetime
    created_at: datetime


# ── Anchor Log & Alarm ────────────────────────────────

class AnchorLogCreate(BaseModel):
    vessel_id: UUID
    latitude: float = Field(..., ge=-90.0, le=90.0, allow_inf_nan=False)
    longitude: float = Field(..., ge=-180.0, le=180.0, allow_inf_nan=False)
    depth: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    chain_length: Optional[float] = Field(None, ge=0.0, allow_inf_nan=False)
    alarm_radius: Optional[float] = Field(30.0, gt=0.0, le=50000.0, allow_inf_nan=False)
    notes: Optional[str] = None


class AnchorLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    vessel_id: UUID
    status: str
    latitude: float
    longitude: float
    depth: Optional[float] = None
    chain_length: Optional[float] = None
    alarm_radius: Optional[float] = None
    notes: Optional[str] = None
    dropped_at: datetime
    raised_at: Optional[datetime] = None


# ── Live Tracking & Garmin inReach ────────────────────

class VesselTrackerConfigUpdate(BaseModel):
    is_enabled: Optional[bool] = None
    garmin_kml_url: Optional[str] = None
    garmin_password: Optional[str] = None
    clear_garmin_password: Optional[bool] = False
    garmin_poll_interval_sec: Optional[int] = Field(None, ge=60, le=3600)


class VesselTrackerConfigResponse(BaseModel):
    vessel_id: UUID
    has_token: bool
    token_prefix: Optional[str] = None
    is_enabled: bool
    garmin_kml_url: Optional[str] = None
    has_garmin_password: bool
    garmin_poll_interval_sec: int
    last_garmin_poll_at: Optional[datetime] = None
    last_garmin_status: Optional[str] = None
    last_point_at: Optional[datetime] = None
    last_source: Optional[str] = None
    owntracks_url: str
    osmand_url: str
    signalk_url: str
    ais_url: Optional[str] = None


class TrackingTokenRotateResponse(BaseModel):
    token: str
    token_prefix: str
    config: VesselTrackerConfigResponse


# ── Automation, AI Chronicle & Media ──────────────────

class VesselAutomationUpdate(BaseModel):
    auto_log_enabled: Optional[bool] = None
    hourly_interval_min: Optional[int] = Field(None, ge=15, le=360)
    evening_chronicle_enabled: Optional[bool] = None
    morning_briefing_enabled: Optional[bool] = None


class VesselAutomationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    vessel_id: UUID
    state: str
    state_since: Optional[datetime] = None
    auto_log_enabled: bool
    hourly_interval_min: int
    evening_chronicle_enabled: bool
    morning_briefing_enabled: bool
    last_auto_entry_at: Optional[datetime] = None
    last_chronicle_date: Optional[str] = None
    last_briefing_date: Optional[str] = None
    last_briefing_text: Optional[str] = None
    last_briefing_at: Optional[datetime] = None


class ChronicleRequest(BaseModel):
    date: Optional[str] = None
    save_as_entry: bool = False
    language: str = "cs"


class MediaItemResponse(BaseModel):
    id: UUID
    entry_id: UUID
    logbook_id: Optional[UUID] = None
    type: Optional[str] = None
    url: str
    thumbnail_url: Optional[str] = None
    file_size: Optional[int] = None
    gps_latitude: Optional[float] = None
    gps_longitude: Optional[float] = None
    gps_source: Optional[str] = None
    altitude_m: Optional[float] = None
    caption: Optional[str] = None
    taken_at: Optional[str] = None
    camera: Optional[str] = None
    duration_s: Optional[float] = None
    ai_captioned: Optional[bool] = False
    created_at: Optional[datetime] = None


class VesselTelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    vessel_id: UUID
    timestamp: datetime
    wind_speed_kn: Optional[float] = None
    wind_dir_deg: Optional[float] = None
    depth_m: Optional[float] = None
    pressure_hpa: Optional[float] = None
    temperature_c: Optional[float] = None
    engine_hours: Optional[float] = None
    fuel_pct: Optional[float] = None
    battery_v: Optional[float] = None
    source: Optional[str] = None
    updated_at: Optional[datetime] = None


# ── Maritime Route Planning Schemas ─────────────────────────────────────

class WaypointIn(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    notes: Optional[str] = None


class WaypointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    seq_index: int
    name: Optional[str] = None
    latitude: float
    longitude: float
    notes: Optional[str] = None


class RouteLegOut(BaseModel):
    from_index: int
    to_index: int
    from_name: str
    to_name: str
    distance_nm: float
    bearing_deg: float
    duration_hours: float
    eta_utc: Optional[str] = None


class PlannedRouteCreate(BaseModel):
    vessel_id: UUID
    logbook_id: Optional[UUID] = None
    name: str = Field(..., min_length=1, max_length=160)
    description: Optional[str] = None
    status: str = Field(default="draft", max_length=20)
    is_public: bool = False
    routing_engine: str = Field(default="manual", max_length=32)
    avg_speed_kn: float = Field(default=5.5, gt=0.1, le=50.0)
    min_depth_m: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    vessel_polar_id: Optional[str] = Field(default=None, max_length=120)
    planned_departure_at: Optional[datetime] = None
    waypoints: List[WaypointIn] = Field(default_factory=list, max_length=100)
    geometry_coordinates: Optional[List[List[float]]] = None
    metadata: Optional[Dict[str, Any]] = None


class PlannedRouteUpdate(BaseModel):
    logbook_id: Optional[UUID] = None
    name: Optional[str] = Field(default=None, min_length=1, max_length=160)
    description: Optional[str] = None
    status: Optional[str] = Field(default=None, max_length=20)
    is_public: Optional[bool] = None
    routing_engine: Optional[str] = Field(default=None, max_length=32)
    avg_speed_kn: Optional[float] = Field(default=None, gt=0.1, le=50.0)
    min_depth_m: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    vessel_polar_id: Optional[str] = Field(default=None, max_length=120)
    planned_departure_at: Optional[datetime] = None
    waypoints: Optional[List[WaypointIn]] = Field(default=None, max_length=100)
    geometry_coordinates: Optional[List[List[float]]] = None
    metadata: Optional[Dict[str, Any]] = None


class PlannedRouteResponse(BaseModel):
    id: UUID
    vessel_id: UUID
    logbook_id: Optional[UUID] = None
    name: str
    description: Optional[str] = None
    status: str
    is_public: bool
    routing_engine: str
    avg_speed_kn: float
    min_depth_m: Optional[float] = None
    vessel_polar_id: Optional[str] = None
    planned_departure_at: Optional[datetime] = None
    total_distance_nm: float
    estimated_duration_hours: float
    waypoints: List[WaypointOut] = Field(default_factory=list)
    legs: List[RouteLegOut] = Field(default_factory=list)
    geometry_coordinates: List[List[float]] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class AutorouteRequest(BaseModel):
    engine: str = Field(default="asw", max_length=32)
    waypoints: List[WaypointIn] = Field(..., min_length=2, max_length=30)
    shore_buffer_nm: float = Field(default=0.2, ge=0.0, le=5.0)
    canals: bool = True
    avg_speed_kn: float = Field(default=5.5, gt=0.1, le=50.0)
    planned_departure_at: Optional[datetime] = None
    options: Optional[Dict[str, Any]] = None


class AutorouteResponse(BaseModel):
    engine: str
    geometry_coordinates: List[List[float]]
    total_distance_nm: float
    estimated_duration_hours: float
    legs: List[RouteLegOut]
    land_legs: List[int] = Field(default_factory=list)
    warnings: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)


class BestDepartureRequest(BaseModel):
    waypoints: List[WaypointIn] = Field(..., min_length=2, max_length=15)
    boat_id: Optional[int] = None
    pace: float = Field(default=1.0, ge=0.5, le=1.2)
    depart_utc: Optional[datetime] = None
    min_depth_m: Optional[float] = Field(default=None, ge=0.0, le=30.0)
    tack_penalty_sec: int = Field(default=60, ge=0, le=600)
    motor_speed_kn: float = Field(default=5.5, ge=0.0, le=15.0)
    motor_wind_kn: float = Field(default=4.0, ge=0.0, le=20.0)
    max_wind_kn: float = Field(default=35.0, ge=10.0, le=60.0)
    max_waves_m: float = Field(default=3.5, ge=0.5, le=10.0)
    offsets_hours: List[float] = Field(default_factory=lambda: [0, 3, 6, 12, 24], max_length=6)


# ── Content Studio & Social Drafts ───────────────────

class SocialDraftGenerateRequest(BaseModel):
    channel: Literal["facebook", "instagram", "article", "youtube"]
    language: str = Field(default="cs", max_length=10)


class SocialDraftUpdate(BaseModel):
    title: Optional[str] = Field(None, max_length=255)
    body: Optional[str] = None
    hashtags: Optional[List[str]] = None
    status: Optional[str] = Field(None, max_length=20)


class SocialDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    logbook_id: UUID
    user_id: UUID
    channel: str
    title: Optional[str] = None
    body: Optional[str] = None
    hashtags: Optional[List[str]] = None
    status: str
    media_ids: Optional[List[str]] = None
    video_filename: Optional[str] = None
    video_aspect: Optional[str] = None
    video_url: Optional[str] = None
    ai_powered: bool = False
    webhook_sent_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class VideoRecapRequest(BaseModel):
    aspect: str = Field(default="16:9", max_length=16)
    slide_duration_s: float = Field(default=3.0, ge=1.0, le=10.0)
    media_ids: Optional[List[str]] = None


class HardwareTrackerProvisionRequest(BaseModel):
    imei: str = Field(..., min_length=15, max_length=24)
    model: str = Field(default="Teltonika FMC234", max_length=64)
    label: Optional[str] = Field(None, max_length=120)


class HardwareTrackerClaimRequest(BaseModel):
    imei: str = Field(..., min_length=15, max_length=24)
    claim_code: str = Field(..., min_length=6, max_length=32)
    vessel_id: UUID
    label: Optional[str] = Field(None, max_length=120)


class HardwareTrackerUpdateRequest(BaseModel):
    vessel_id: Optional[UUID] = None
    label: Optional[str] = Field(None, max_length=120)
    is_enabled: Optional[bool] = None


class HardwareTrackerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    imei: str
    model: str
    label: Optional[str] = None
    owner_id: Optional[UUID] = None
    vessel_id: Optional[UUID] = None
    vessel_name: Optional[str] = None
    is_enabled: bool = True
    claimed: bool = False
    last_seen_at: Optional[datetime] = None
    last_latitude: Optional[float] = None
    last_longitude: Optional[float] = None
    battery_v: Optional[float] = None
    backup_battery_v: Optional[float] = None
    ignition_on: Optional[bool] = None
    bilge_alarm: Optional[bool] = None
    ble_temp_c: Optional[float] = None
    ble_humidity_pct: Optional[float] = None
    gsm_signal: Optional[int] = None
    satellites: Optional[int] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class HardwareTrackerProvisionResponse(BaseModel):
    tracker: HardwareTrackerResponse
    claim_code: str
    qr_payload: str


class IoTGatewayRecord(BaseModel):
    timestamp: str
    latitude: float
    longitude: float
    altitude_m: Optional[float] = None
    course: Optional[float] = None
    speed_kn: Optional[float] = None
    satellites: Optional[int] = None
    battery_v: Optional[float] = None
    backup_battery_v: Optional[float] = None
    ignition_on: Optional[bool] = None
    bilge_alarm: Optional[bool] = None
    ble_temp_c: Optional[float] = None
    ble_humidity_pct: Optional[float] = None
    gsm_signal: Optional[int] = None


class IoTGatewayIngestRequest(BaseModel):
    imei: str = Field(..., min_length=15, max_length=24)
    protocol: str = Field(default="codec8e", max_length=32)
    records: List[IoTGatewayRecord] = Field(default_factory=list, max_length=200)
