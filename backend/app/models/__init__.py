"""SQLAlchemy database models (SQLite-compatible)."""
import uuid
from datetime import datetime
from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, Text,
    ForeignKey, BigInteger, JSON
)
from sqlalchemy.types import TypeDecorator, UserDefinedType
from sqlalchemy.orm import relationship
from geoalchemy2 import Geography

from app.database import Base


class SQLiteGeography(UserDefinedType):
    def get_col_spec(self, **kw):
        return 'TEXT'


class SQLiteCompatibleGeography(TypeDecorator):
    impl = SQLiteGeography
    cache_ok = True

    def __init__(self, *args, **kwargs):
        super().__init__()
        self.geo_type = Geography(*args, **kwargs)

    def load_dialect_impl(self, dialect):
        if dialect.name == 'postgresql':
            return dialect.type_descriptor(self.geo_type)
        return dialect.type_descriptor(SQLiteGeography())


def gen_uuid():

    return str(uuid.uuid4())


class User(Base):
    __tablename__ = "users"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    username = Column(String(50), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    full_name = Column(String(255))
    phone = Column(String(50))
    role = Column(String(20), default="user")
    preferred_language = Column(String(5), default="cs")
    avatar_url = Column(Text)
    is_active = Column(Boolean, default=True)
    mfa_enabled = Column(Boolean, default=False)
    mfa_secret = Column(String(255))
    handle = Column(String(40), unique=True, nullable=True, index=True)
    bio = Column(Text, nullable=True)
    home_port = Column(String(120), nullable=True)
    traveler_mode = Column(String(20), default="sailor")
    social_links = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vessels = relationship("Vessel", back_populates="owner")
    crew_memberships = relationship("CrewMember", back_populates="user")


class Vessel(Base):
    __tablename__ = "vessels"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    owner_id = Column(String(36), ForeignKey("users.id"))
    name = Column(String(255), nullable=False)
    imo = Column(String(20))
    mmsi = Column(String(20))
    call_sign = Column(String(20))
    port = Column(String(100))
    vessel_type = Column(String(50))
    length = Column(Float)
    beam = Column(Float)
    draft = Column(Float)
    year_built = Column(Integer)
    flag_state = Column(String(5))
    created_at = Column(DateTime, default=datetime.utcnow)

    owner = relationship("User", back_populates="vessels")
    logbooks = relationship("Logbook", back_populates="vessel")
    crew = relationship("CrewMember", back_populates="vessel", cascade="all, delete-orphan")


class CrewMember(Base):
    __tablename__ = "crew_members"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"))
    user_id = Column(String(36), ForeignKey("users.id"))
    first_name = Column(String(100))
    last_name = Column(String(100))
    nickname = Column(String(100))
    name = Column(String(255), nullable=False)
    role = Column(String(50))
    nationality = Column(String(5))
    passport_number = Column(String(50))
    date_of_birth = Column(DateTime)
    include_in_watches = Column(Boolean, default=True, server_default="1")
    include_in_galley = Column(Boolean, default=True, server_default="1")
    joined_at = Column(DateTime, default=datetime.utcnow)

    vessel = relationship("Vessel", back_populates="crew")
    user = relationship("User", back_populates="crew_memberships")


class Logbook(Base):
    __tablename__ = "logbooks"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id", ondelete="SET NULL"), nullable=True)
    vessel_name = Column(String(255), nullable=True)
    title = Column(String(255), nullable=False)
    voyage_from = Column(String(255))
    voyage_to = Column(String(255))
    status = Column(String(20), default="active")
    started_at = Column(DateTime)
    ended_at = Column(DateTime)
    closed_at = Column(DateTime)
    signed_hash = Column(String(255))
    is_public = Column(Boolean, default=True, server_default="1")
    slug = Column(String(100), nullable=True, index=True)
    visibility = Column(String(20), nullable=True)
    voyage_type = Column(String(20), default="sailing")
    youtube_video_urls = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    vessel = relationship("Vessel", back_populates="logbooks")
    entries = relationship("LogEntry", back_populates="logbook", cascade="all, delete-orphan")


class LogEntry(Base):
    __tablename__ = "log_entries"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"))
    timestamp = Column(DateTime, nullable=False, index=True)
    latitude = Column(Float)
    longitude = Column(Float)
    position = Column(SQLiteCompatibleGeography('POINT', srid=4326), nullable=True)
    course = Column(Float)
    speed = Column(Float)
    wind_direction = Column(Float)
    wind_speed = Column(Float)
    pressure = Column(Float)
    visibility = Column(Float)
    sea_state = Column(String(50))
    temperature = Column(Float)
    engine_hours = Column(Float)
    fuel_level = Column(Float)
    battery_level = Column(Float)
    notes = Column(Text)
    ai_comment = Column(Text)
    category = Column(String(50))
    is_locked = Column(Boolean, default=False)
    entry_hash = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    modified_at = Column(DateTime)
    modified_by = Column(String(36), ForeignKey("users.id"))

    logbook = relationship("Logbook", back_populates="entries")
    media = relationship("Media", back_populates="entry", cascade="all, delete-orphan")


class EntryCreateReceipt(Base):
    """Durable create identity; retained even if the entry is later deleted."""
    __tablename__ = "entry_create_receipts"

    user_id = Column(String(36), primary_key=True)
    logbook_id = Column(String(36), primary_key=True)
    request_key = Column(String(36), primary_key=True)
    request_hash = Column(String(64), nullable=False)
    # Intentionally no cascade/FK: deletion must not make an old key reusable.
    entry_id = Column(String(36), nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class GpsPoint(Base):
    __tablename__ = "gps_points"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), index=True)
    timestamp = Column(DateTime, nullable=False, index=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    speed = Column(Float)
    course = Column(Float)
    altitude = Column(Float)
    raw_nmea = Column(Text)
    source = Column(String(50), default="gps")
    terrain = Column(String(16), nullable=True)
    activity_mode = Column(String(24), nullable=True)
    water_depth_m = Column(Float, nullable=True)


class Media(Base):
    __tablename__ = "media"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    entry_id = Column(String(36), ForeignKey("log_entries.id"))
    type = Column(String(20))
    url = Column(Text, nullable=False)
    thumbnail_url = Column(Text)
    file_size = Column(Integer)
    gps_latitude = Column(Float)
    gps_longitude = Column(Float)
    meta = Column(JSON)
    created_at = Column(DateTime, default=datetime.utcnow)

    entry = relationship("LogEntry", back_populates="media")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    table_name = Column(String(100), nullable=False)
    record_id = Column(String(36), nullable=False)
    action = Column(String(20), nullable=False)
    old_value = Column(JSON)
    new_value = Column(JSON)
    user_id = Column(String(36), ForeignKey("users.id"))
    ip_address = Column(String(45))
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)


class Module(Base):
    __tablename__ = "modules"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    name = Column(String(100), unique=True, nullable=False)
    slug = Column(String(100), unique=True, nullable=False)
    version = Column(String(20), default="1.0.0")
    description = Column(Text)
    icon = Column(String(50))
    is_active = Column(Boolean, default=False)
    is_installed = Column(Boolean, default=False)
    config = Column(JSON, default=dict)
    installed_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)


from sqlalchemy import Table

watch_group_members = Table(
    "watch_group_members",
    Base.metadata,
    Column("watch_group_id", String(36), ForeignKey("watch_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("crew_member_id", String(36), ForeignKey("crew_members.id", ondelete="CASCADE"), primary_key=True)
)


class WatchGroup(Base):
    __tablename__ = "watch_groups"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"))
    name = Column(String(100), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

    members = relationship("CrewMember", secondary=watch_group_members)


class WatchSchedule(Base):
    __tablename__ = "watch_schedules"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"))
    watch_group_id = Column(String(36), ForeignKey("watch_groups.id"))
    start_time = Column(DateTime, nullable=False)
    end_time = Column(DateTime, nullable=False)
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

    watch_group = relationship("WatchGroup")


class GalleyDuty(Base):
    __tablename__ = "galley_duties"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"))
    date = Column(DateTime, nullable=False)
    cook_id = Column(String(36), ForeignKey("crew_members.id"))
    cleaner_id = Column(String(36), ForeignKey("crew_members.id"))
    notes = Column(Text)
    created_at = Column(DateTime, default=datetime.utcnow)

    cook = relationship("CrewMember", foreign_keys=[cook_id])
    cleaner = relationship("CrewMember", foreign_keys=[cleaner_id])


class AisTarget(Base):
    __tablename__ = "ais_targets"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), index=True)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"))
    source = Column(String(32), default="ais")
    mmsi = Column(String(20), nullable=False)
    name = Column(String(100))
    call_sign = Column(String(20))
    ship_type = Column(String(50))
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    speed = Column(Float)
    course = Column(Float)
    heading = Column(Float)
    cpa = Column(Float)
    tcpa = Column(Float)
    is_danger = Column(Boolean, default=False)
    timestamp = Column(DateTime, default=datetime.utcnow, index=True)

    logbook = relationship("Logbook")


class GeofenceZone(Base):
    __tablename__ = "geofence_zones"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"), index=True)
    name = Column(String(100), nullable=False)
    zone_type = Column(String(50), default="anchor_watch") # anchor_watch, marina, danger_zone
    latitude = Column(Float) # center latitude for circular zones
    longitude = Column(Float) # center longitude for circular zones
    radius = Column(Float) # radius in meters for circular zones
    polygon_coordinates = Column(JSON) # JSON list: [[lat, lng], [lat, lng], ...] for polygons
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)

    logbook = relationship("Logbook")


class CashboxExpense(Base):
    __tablename__ = "cashbox_expenses"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), index=True)
    payer_name = Column(String(255), nullable=True)
    category = Column(String(50), default="proviant") # proviant, palivo, pristav, oprava, ostatni
    amount = Column(Float, nullable=False)
    currency = Column(String(10), default="EUR")
    description = Column(String(255), nullable=False)
    date = Column(DateTime, default=datetime.utcnow)
    created_at = Column(DateTime, default=datetime.utcnow)

    vessel = relationship("Vessel")


class AnchorLog(Base):
    __tablename__ = "anchor_logs"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), index=True)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"), nullable=True)
    status = Column(String(20), default="dropped") # dropped, raised
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    depth = Column(Float, nullable=True)
    chain_length = Column(Float, nullable=True)
    alarm_radius = Column(Float, default=30.0)
    notes = Column(Text, nullable=True)
    dropped_at = Column(DateTime, default=datetime.utcnow)
    raised_at = Column(DateTime, nullable=True)

    vessel = relationship("Vessel")
    logbook = relationship("Logbook")


class VoyageDocument(Base):
    __tablename__ = "voyage_documents"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id"), nullable=True, index=True)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), nullable=True, index=True)
    doc_type = Column(String(20), default="file") # file, folder, url
    title = Column(String(255), nullable=False)
    file_path = Column(Text, nullable=True)
    url = Column(Text, nullable=True)
    file_size = Column(BigInteger, nullable=True)
    file_type = Column(String(100), nullable=True)
    ai_status = Column(String(20), default="pending") # pending, processing, completed, error
    ai_summary = Column(Text, nullable=True)
    extracted_data = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    logbook = relationship("Logbook")
    vessel = relationship("Vessel")


class VesselTracker(Base):
    __tablename__ = "vessel_trackers"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), unique=True, nullable=False, index=True)
    token_hash = Column(String(64), nullable=True, index=True)
    token_prefix = Column(String(16), nullable=True)
    is_enabled = Column(Boolean, default=True, server_default="1")
    garmin_kml_url = Column(Text, nullable=True)
    garmin_password = Column(Text, nullable=True)
    garmin_poll_interval_sec = Column(Integer, default=300)
    last_garmin_poll_at = Column(DateTime, nullable=True)
    last_garmin_status = Column(String(255), nullable=True)
    last_point_at = Column(DateTime, nullable=True)
    last_source = Column(String(50), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vessel = relationship("Vessel")


class VesselAutomationState(Base):
    __tablename__ = "vessel_automation_states"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), unique=True, nullable=False, index=True)
    state = Column(String(30), default="UNKNOWN")  # UNKNOWN, MOORED, ANCHORED, UNDERWAY_SAIL, UNDERWAY_MOTOR
    state_since = Column(DateTime, nullable=True)
    auto_log_enabled = Column(Boolean, default=True, server_default="1")
    hourly_interval_min = Column(Integer, default=60)
    evening_chronicle_enabled = Column(Boolean, default=True, server_default="1")
    morning_briefing_enabled = Column(Boolean, default=True, server_default="1")
    last_auto_entry_at = Column(DateTime, nullable=True)
    last_state_change_at = Column(DateTime, nullable=True)
    last_chronicle_date = Column(String(10), nullable=True)
    last_briefing_date = Column(String(10), nullable=True)
    last_briefing_text = Column(Text, nullable=True)
    last_briefing_at = Column(DateTime, nullable=True)
    last_pressure_alert_at = Column(DateTime, nullable=True)
    last_lat = Column(Float, nullable=True)
    last_lng = Column(Float, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vessel = relationship("Vessel")


class VesselTelemetrySnapshot(Base):
    __tablename__ = "vessel_telemetry_snapshots"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id"), unique=True, nullable=False, index=True)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)
    wind_speed_kn = Column(Float, nullable=True)
    wind_dir_deg = Column(Float, nullable=True)
    depth_m = Column(Float, nullable=True)
    pressure_hpa = Column(Float, nullable=True)
    temperature_c = Column(Float, nullable=True)
    engine_hours = Column(Float, nullable=True)
    fuel_pct = Column(Float, nullable=True)
    battery_v = Column(Float, nullable=True)
    source = Column(String(50), default="signalk")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vessel = relationship("Vessel")


class PlannedRoute(Base):
    __tablename__ = "planned_routes"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    vessel_id = Column(String(36), ForeignKey("vessels.id", ondelete="CASCADE"), nullable=False, index=True)
    logbook_id = Column(String(36), ForeignKey("logbooks.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(160), nullable=False)
    description = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="draft")
    is_public = Column(Boolean, nullable=False, default=False)
    routing_engine = Column(String(32), nullable=False, default="manual")
    avg_speed_kn = Column(Float, nullable=False, default=5.5)
    min_depth_m = Column(Float, nullable=True)
    vessel_polar_id = Column(String(120), nullable=True)
    planned_departure_at = Column(DateTime, nullable=True)
    total_distance_nm = Column(Float, nullable=False, default=0.0)
    estimated_duration_hours = Column(Float, nullable=False, default=0.0)
    geometry_json = Column(Text, nullable=True)
    metadata_json = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    vessel = relationship("Vessel")
    logbook = relationship("Logbook")
    waypoints = relationship(
        "RouteWaypoint",
        back_populates="route",
        cascade="all, delete-orphan",
        order_by="RouteWaypoint.seq_index",
    )


class RouteWaypoint(Base):
    __tablename__ = "route_waypoints"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    route_id = Column(String(36), ForeignKey("planned_routes.id", ondelete="CASCADE"), nullable=False, index=True)
    seq_index = Column(Integer, nullable=False)
    name = Column(String(120), nullable=True)
    latitude = Column(Float, nullable=False)
    longitude = Column(Float, nullable=False)
    notes = Column(Text, nullable=True)

    route = relationship("PlannedRoute", back_populates="waypoints")


class SocialDraft(Base):
    __tablename__ = "social_drafts"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    logbook_id = Column(String(36), ForeignKey("logbooks.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(String(24), nullable=False)
    title = Column(String(255), nullable=True)
    body = Column(Text, nullable=True)
    hashtags = Column(JSON, nullable=True)
    status = Column(String(20), default="draft")
    media_ids = Column(JSON, nullable=True)
    video_filename = Column(String(255), nullable=True)
    video_aspect = Column(String(16), nullable=True)
    ai_powered = Column(Boolean, default=False)
    webhook_sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    logbook = relationship("Logbook")
    user = relationship("User")


class HardwareTracker(Base):
    __tablename__ = "hardware_trackers"

    id = Column(String(36), primary_key=True, default=gen_uuid)
    imei = Column(String(20), unique=True, nullable=False, index=True)
    model = Column(String(64), default="Teltonika FMC234")
    label = Column(String(120), nullable=True)
    claim_code_hash = Column(String(64), nullable=True)
    owner_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    vessel_id = Column(String(36), ForeignKey("vessels.id", ondelete="SET NULL"), nullable=True, index=True)
    is_enabled = Column(Boolean, default=True, server_default="1")
    last_seen_at = Column(DateTime, nullable=True)
    last_latitude = Column(Float, nullable=True)
    last_longitude = Column(Float, nullable=True)
    battery_v = Column(Float, nullable=True)
    backup_battery_v = Column(Float, nullable=True)
    ignition_on = Column(Boolean, nullable=True)
    bilge_alarm = Column(Boolean, nullable=True)
    ble_temp_c = Column(Float, nullable=True)
    ble_humidity_pct = Column(Float, nullable=True)
    gsm_signal = Column(Integer, nullable=True)
    satellites = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    owner = relationship("User")
    vessel = relationship("Vessel")
