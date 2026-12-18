import uuid
from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import EmailStr, model_validator
from sqlalchemy import Column, Float, Index, LargeBinary, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlmodel import Field, SQLModel


def get_datetime_utc() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Tenancy
# ---------------------------------------------------------------------------
# Every domain row carries a ``tenant_id``. A tenant is a workspace (a single
# athlete, a club, a coaching group...). Users belong to exactly one tenant and
# every query on domain data is scoped by ``tenant_id`` (and by ``user_id`` for
# athlete-owned data). See ``app/api/deps.py::TenantScope``.


class TenantBase(SQLModel):
    name: str = Field(min_length=1, max_length=255)


class Tenant(TenantBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    created_at: datetime | None = Field(default_factory=get_datetime_utc)


class TenantPublic(TenantBase):
    id: uuid.UUID
    created_at: datetime | None = None


# ---------------------------------------------------------------------------
# Users
# ---------------------------------------------------------------------------


# Shared properties
class UserBase(SQLModel):
    email: EmailStr = Field(unique=True, index=True, max_length=255)
    is_active: bool = True
    is_superuser: bool = False
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on creation
class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)
    # When omitted a new personal tenant is created for the user
    tenant_id: uuid.UUID | None = None


class UserRegister(SQLModel):
    email: EmailStr = Field(max_length=255)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=255)


# Properties to receive via API on update, all are optional
class UserUpdate(SQLModel):
    email: EmailStr | None = Field(default=None, max_length=255)
    is_active: bool | None = None
    is_superuser: bool | None = None
    full_name: str | None = Field(default=None, max_length=255)
    password: str | None = Field(default=None, min_length=8, max_length=128)


class UserUpdateMe(SQLModel):
    full_name: str | None = Field(default=None, max_length=255)
    email: EmailStr | None = Field(default=None, max_length=255)


class UpdatePassword(SQLModel):
    current_password: str = Field(min_length=8, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


# Database model, database table inferred from class name
class User(UserBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    hashed_password: str
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )


# Properties to return via API, id is always required
class UserPublic(UserBase):
    id: uuid.UUID
    tenant_id: uuid.UUID
    created_at: datetime | None = None


class UsersPublic(SQLModel):
    data: list[UserPublic]
    count: int


# ---------------------------------------------------------------------------
# Athlete profile (physiological thresholds used for zones / load)
# ---------------------------------------------------------------------------

Sex = Literal["male", "female"]
HrZoneMethod = Literal["max_hr", "hrr", "lthr"]


class AthleteProfileBase(SQLModel):
    sex: str | None = Field(default=None, max_length=16)
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    weight_kg: float | None = Field(default=None, gt=20, lt=300)
    height_cm: float | None = Field(default=None, gt=80, lt=260)
    max_hr: int | None = Field(default=None, ge=100, le=240)
    resting_hr: int | None = Field(default=None, ge=25, le=120)
    lthr: int | None = Field(default=None, ge=80, le=230)
    # Lactate-threshold running speed (m/s). The UI edits it as a pace.
    threshold_speed_mps: float | None = Field(default=None, gt=1.0, lt=8.0)
    critical_power_w: float | None = Field(default=None, gt=50, lt=1000)
    hr_zone_method: str = Field(default="max_hr", max_length=16)


class AthleteProfile(AthleteProfileBase, table=True):
    __tablename__ = "athlete_profile"
    __table_args__ = (UniqueConstraint("tenant_id", "user_id"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    updated_at: datetime | None = Field(default_factory=get_datetime_utc)


class AthleteProfileUpdate(SQLModel):
    sex: Sex | None = None
    birth_year: int | None = Field(default=None, ge=1900, le=2100)
    weight_kg: float | None = Field(default=None, gt=20, lt=300)
    height_cm: float | None = Field(default=None, gt=80, lt=260)
    max_hr: int | None = Field(default=None, ge=100, le=240)
    resting_hr: int | None = Field(default=None, ge=25, le=120)
    lthr: int | None = Field(default=None, ge=80, le=230)
    threshold_speed_mps: float | None = Field(default=None, gt=1.0, lt=8.0)
    critical_power_w: float | None = Field(default=None, gt=50, lt=1000)
    hr_zone_method: HrZoneMethod | None = None

    @model_validator(mode="after")
    def _check_hr_order(self) -> AthleteProfileUpdate:
        if self.max_hr and self.resting_hr and self.resting_hr >= self.max_hr:
            raise ValueError("resting_hr must be lower than max_hr")
        if self.max_hr and self.lthr and self.lthr > self.max_hr:
            raise ValueError("lthr cannot be higher than max_hr")
        return self


class ThresholdValue(SQLModel):
    value: float
    source: Literal["profile", "estimated", "default"]


class EffectiveThresholds(SQLModel):
    max_hr: ThresholdValue
    resting_hr: ThresholdValue
    lthr: ThresholdValue
    threshold_speed_mps: ThresholdValue
    critical_power_w: ThresholdValue | None = None
    vdot: float | None = None


class ZoneBand(SQLModel):
    zone: int
    name: str
    low: float | None
    high: float | None


class AthleteProfilePublic(AthleteProfileBase):
    effective: EffectiveThresholds
    hr_zones: list[ZoneBand]
    pace_zones: list[ZoneBand]
    power_zones: list[ZoneBand]


# ---------------------------------------------------------------------------
# Activities
# ---------------------------------------------------------------------------

WorkoutType = Literal["recovery", "easy", "long", "tempo", "intervals", "race"]
WORKOUT_TYPES: tuple[str, ...] = (
    "recovery",
    "easy",
    "long",
    "tempo",
    "intervals",
    "race",
)


class ActivityBase(SQLModel):
    name: str = Field(min_length=1, max_length=255)
    notes: str | None = Field(default=None, max_length=5000)
    workout_type: str = Field(default="easy", max_length=32)
    rpe: int | None = Field(default=None, ge=1, le=10)


class ActivityMetrics(SQLModel):
    """Summary metrics computed at ingest time (all SI units)."""

    sport: str = Field(default="Running", max_length=32)
    device: str | None = Field(default=None, max_length=255)
    start_time: datetime = Field(index=True)
    workout_type_auto: str = Field(default="easy", max_length=32)

    elapsed_time_s: float = 0
    moving_time_s: float = 0
    distance_m: float = 0
    calories: int | None = None
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    altitude_min_m: float | None = None
    altitude_max_m: float | None = None

    avg_speed_mps: float | None = None
    max_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    pace_variability_pct: float | None = None
    split_type: str | None = Field(default=None, max_length=16)

    avg_hr: float | None = None
    max_hr: float | None = None
    avg_cadence_spm: float | None = None
    max_cadence_spm: float | None = None
    avg_stride_m: float | None = None
    avg_power_w: float | None = None
    max_power_w: float | None = None
    normalized_power_w: float | None = None

    efficiency_factor: float | None = None
    decoupling_pct: float | None = None
    trimp: float | None = None
    training_load: float | None = None
    intensity_factor: float | None = None
    vo2max_estimate: float | None = None

    has_gps: bool = False
    has_hr: bool = False
    has_power: bool = False
    has_cadence: bool = False
    has_altitude: bool = False


class Activity(ActivityBase, ActivityMetrics, table=True):
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", "file_hash"),
        Index("ix_activity_tenant_user_start", "tenant_id", "user_id", "start_time"),
    )

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    created_at: datetime | None = Field(default_factory=get_datetime_utc)
    source_filename: str | None = Field(default=None, max_length=255)
    file_hash: str = Field(max_length=64)

    hr_zones_s: list[float] | None = Field(default=None, sa_column=Column(JSONB))
    pace_zones_s: list[float] | None = Field(default=None, sa_column=Column(JSONB))
    power_zones_s: list[float] | None = Field(default=None, sa_column=Column(JSONB))
    best_efforts: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    mean_max_power: dict[str, float] | None = Field(
        default=None, sa_column=Column(JSONB)
    )
    mean_max_speed: dict[str, float] | None = Field(
        default=None, sa_column=Column(JSONB)
    )
    route_preview: list[list[float]] | None = Field(
        default=None, sa_column=Column(JSONB)
    )


class Lap(SQLModel, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    activity_id: uuid.UUID = Field(
        foreign_key="activity.id", nullable=False, ondelete="CASCADE", index=True
    )
    lap_index: int
    start_time: datetime
    start_offset_s: float
    end_offset_s: float
    start_distance_m: float
    duration_s: float
    moving_time_s: float
    distance_m: float
    avg_speed_mps: float | None = None
    max_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    avg_hr: float | None = None
    max_hr: float | None = None
    avg_cadence_spm: float | None = None
    avg_power_w: float | None = None
    max_power_w: float | None = None
    avg_stride_m: float | None = None
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    calories: int | None = None
    intensity: str | None = Field(default=None, max_length=32)
    trigger_method: str | None = Field(default=None, max_length=32)


class ActivityStream(SQLModel, table=True):
    """Columnar 1-row-per-activity storage of the raw sensor channels."""

    __tablename__ = "activity_stream"

    activity_id: uuid.UUID = Field(
        foreign_key="activity.id", primary_key=True, ondelete="CASCADE"
    )
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    time_s: list[float] = Field(sa_column=Column(ARRAY(Float), nullable=False))
    distance_m: list[float | None] = Field(
        sa_column=Column(ARRAY(Float), nullable=False)
    )
    latitude: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    longitude: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    altitude_m: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    heart_rate: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    speed_mps: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    cadence_spm: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )
    power_w: list[float | None] | None = Field(
        default=None, sa_column=Column(ARRAY(Float))
    )


class ActivityFile(SQLModel, table=True):
    """Original uploaded file (gzip-compressed) for download / re-processing."""

    __tablename__ = "activity_file"

    activity_id: uuid.UUID = Field(
        foreign_key="activity.id", primary_key=True, ondelete="CASCADE"
    )
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    filename: str = Field(max_length=255)
    size_bytes: int
    content_gzip: bytes = Field(sa_column=Column(LargeBinary, nullable=False))


class ActivityUpdate(SQLModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    notes: str | None = Field(default=None, max_length=5000)
    workout_type: WorkoutType | None = None
    rpe: int | None = Field(default=None, ge=1, le=10)


class BestEffort(SQLModel):
    time_s: float
    start_s: float
    start_m: float


class ActivityPublic(ActivityBase, ActivityMetrics):
    id: uuid.UUID
    created_at: datetime | None = None
    source_filename: str | None = None
    hr_zones_s: list[float] | None = None
    pace_zones_s: list[float] | None = None
    power_zones_s: list[float] | None = None
    best_efforts: dict[str, BestEffort] | None = None
    route_preview: list[list[float]] | None = None


class ActivitiesPublic(SQLModel):
    data: list[ActivityPublic]
    count: int


class LapPublic(SQLModel):
    lap_index: int
    start_time: datetime
    start_offset_s: float
    end_offset_s: float
    start_distance_m: float
    duration_s: float
    moving_time_s: float
    distance_m: float
    avg_speed_mps: float | None = None
    max_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    avg_hr: float | None = None
    max_hr: float | None = None
    avg_cadence_spm: float | None = None
    avg_power_w: float | None = None
    max_power_w: float | None = None
    avg_stride_m: float | None = None
    elevation_gain_m: float | None = None
    elevation_loss_m: float | None = None
    calories: int | None = None
    intensity: str | None = None
    trigger_method: str | None = None


class Split(SQLModel):
    index: int
    distance_m: float
    duration_s: float
    start_s: float
    start_m: float
    avg_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    avg_hr: float | None = None
    avg_cadence_spm: float | None = None
    avg_power_w: float | None = None
    elevation_delta_m: float | None = None


InsightSeverity = Literal["positive", "info", "warning", "critical"]


class Insight(SQLModel):
    code: str
    severity: InsightSeverity
    category: str
    title: str
    message: str
    recommendation: str | None = None
    metric: float | None = None


class ActivityDetail(ActivityPublic):
    laps: list[LapPublic]
    splits: list[Split]
    insights: list[Insight]
    mean_max_power: dict[str, float] | None = None
    mean_max_speed: dict[str, float] | None = None
    hr_zone_bands: list[ZoneBand]
    pace_zone_bands: list[ZoneBand]
    power_zone_bands: list[ZoneBand]


class ActivityStreams(SQLModel):
    """Columnar telemetry. ``None`` entries mean "no sample"."""

    time_s: list[float]
    distance_m: list[float]
    latitude: list[float | None] | None = None
    longitude: list[float | None] | None = None
    altitude_m: list[float | None] | None = None
    heart_rate: list[float | None] | None = None
    speed_mps: list[float | None] | None = None
    cadence_spm: list[float | None] | None = None
    power_w: list[float | None] | None = None
    grade_pct: list[float | None] | None = None
    gap_speed_mps: list[float | None] | None = None
    stride_m: list[float | None] | None = None
    moving: list[bool]


# "skipped": a valid file with nothing to import (e.g. a cycling FIT, a
# wellness file from a Garmin export).
UploadStatus = Literal["created", "duplicate", "skipped", "error"]


class UploadResult(SQLModel):
    filename: str
    status: UploadStatus
    activity_id: uuid.UUID | None = None
    message: str | None = None


class UploadResponse(SQLModel):
    results: list[UploadResult]
    # The new runs moved the estimated thresholds enough that zones, load and
    # workout types of the existing history are stale: call /recompute once
    # the whole batch is in (batching avoids a recompute per file).
    thresholds_changed: bool = False


class RecomputeResult(SQLModel):
    updated: int


# ---------------------------------------------------------------------------
# Goals
# ---------------------------------------------------------------------------

GoalType = Literal["distance", "duration", "activities", "elevation", "race_time"]
GoalPeriod = Literal["week", "month", "year", "custom"]


class GoalBase(SQLModel):
    title: str = Field(min_length=1, max_length=255)
    goal_type: str = Field(max_length=32)
    period: str = Field(max_length=16)
    # distance/elevation: meters, duration/race_time: seconds, activities: count
    target_value: float = Field(gt=0)
    race_distance_m: float | None = Field(default=None, gt=0)
    start_date: date | None = None
    end_date: date | None = None
    is_active: bool = True


class Goal(GoalBase, table=True):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    created_at: datetime | None = Field(default_factory=get_datetime_utc)


class GoalCreate(SQLModel):
    title: str = Field(min_length=1, max_length=255)
    goal_type: GoalType
    period: GoalPeriod
    target_value: float = Field(gt=0)
    race_distance_m: float | None = Field(default=None, gt=0)
    start_date: date | None = None
    end_date: date | None = None
    is_active: bool = True

    @model_validator(mode="after")
    def _check_consistency(self) -> GoalCreate:
        if self.goal_type == "race_time" and not self.race_distance_m:
            raise ValueError("race_distance_m is required for race_time goals")
        if self.period == "custom" and not (self.start_date and self.end_date):
            raise ValueError("start_date and end_date are required for custom goals")
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValueError("end_date must be after start_date")
        return self


class GoalUpdate(SQLModel):
    title: str | None = Field(default=None, min_length=1, max_length=255)
    target_value: float | None = Field(default=None, gt=0)
    race_distance_m: float | None = Field(default=None, gt=0)
    start_date: date | None = None
    end_date: date | None = None
    is_active: bool | None = None


class GoalProgressPoint(SQLModel):
    date: date
    value: float


GoalStatus = Literal["achieved", "on_track", "behind", "at_risk", "no_data"]


class GoalProgress(SQLModel):
    period_start: date
    period_end: date
    current_value: float | None
    target_value: float
    expected_value: float | None = None
    projected_value: float | None = None
    pct: float
    status: GoalStatus
    days_left: int
    history: list[GoalProgressPoint]


class GoalPublic(GoalBase):
    id: uuid.UUID
    created_at: datetime | None = None
    progress: GoalProgress


class GoalsPublic(SQLModel):
    data: list[GoalPublic]
    count: int


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------


class PeriodTotals(SQLModel):
    distance_m: float = 0
    moving_time_s: float = 0
    count: int = 0
    elevation_gain_m: float = 0
    training_load: float = 0


class FitnessState(SQLModel):
    ctl: float
    atl: float
    tsb: float
    acwr: float | None = None
    ramp_rate: float | None = None
    monotony: float | None = None


class Overview(SQLModel):
    this_week: PeriodTotals
    last_week: PeriodTotals
    this_month: PeriodTotals
    this_year: PeriodTotals
    all_time: PeriodTotals
    fitness: FitnessState
    vo2max: float | None = None
    vo2max_delta_30d: float | None = None
    vdot: float | None = None
    thresholds: EffectiveThresholds
    insights: list[Insight]
    first_activity_date: date | None = None
    last_activity_id: uuid.UUID | None = None


class TrendBucket(SQLModel):
    start: date
    distance_m: float
    moving_time_s: float
    count: int
    elevation_gain_m: float
    training_load: float
    avg_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    avg_hr: float | None = None
    avg_cadence_spm: float | None = None
    avg_stride_m: float | None = None
    avg_power_w: float | None = None
    efficiency_factor: float | None = None
    decoupling_pct: float | None = None
    vo2max: float | None = None
    longest_m: float = 0
    hr_zones_s: list[float]
    distance_by_type: dict[str, float]


class Trends(SQLModel):
    bucket: Literal["week", "month"]
    buckets: list[TrendBucket]


class FitnessDay(SQLModel):
    date: date
    load: float
    distance_m: float
    moving_time_s: float
    count: int
    ctl: float
    atl: float
    tsb: float
    acwr: float | None = None


class FitnessSeries(SQLModel):
    days: list[FitnessDay]


class RecordEntry(SQLModel):
    value: float
    activity_id: uuid.UUID
    date: date
    start_s: float | None = None


class BestEffortRecord(SQLModel):
    distance_m: float
    label: str
    all_time: RecordEntry | None = None
    last_365: RecordEntry | None = None
    last_90: RecordEntry | None = None
    history: list[RecordEntry]


class CurvePoint(SQLModel):
    duration_s: int
    value: float
    activity_id: uuid.UUID
    date: date


class MeanMaxCurves(SQLModel):
    all_time: list[CurvePoint]
    last_365: list[CurvePoint]
    last_90: list[CurvePoint]


class RacePrediction(SQLModel):
    distance_m: float
    label: str
    vdot_time_s: float | None = None
    riegel_time_s: float | None = None
    vo2max_time_s: float | None = None


class TrainingPace(SQLModel):
    name: str
    description: str
    min_speed_mps: float
    max_speed_mps: float


class Records(SQLModel):
    best_efforts: list[BestEffortRecord]
    power_curve: MeanMaxCurves
    speed_curve: MeanMaxCurves
    vdot: float | None = None
    vdot_source: RecordEntry | None = None
    vdot_effort_distance_m: float | None = None
    vdot_effort_time_s: float | None = None
    vo2max_estimate: float | None = None
    predictions: list[RacePrediction]
    training_paces: list[TrainingPace]


class ActivityPoint(SQLModel):
    id: uuid.UUID
    name: str
    start_time: datetime
    workout_type: str
    distance_m: float
    moving_time_s: float
    avg_speed_mps: float | None = None
    gap_speed_mps: float | None = None
    avg_hr: float | None = None
    avg_cadence_spm: float | None = None
    avg_power_w: float | None = None
    efficiency_factor: float | None = None
    decoupling_pct: float | None = None
    vo2max_estimate: float | None = None
    training_load: float | None = None


class ActivityPoints(SQLModel):
    data: list[ActivityPoint]


# ---------------------------------------------------------------------------
# AI coach
# ---------------------------------------------------------------------------

CoachMessageStatus = Literal["ok", "truncated", "refused", "error"]


class CoachThread(SQLModel, table=True):
    __tablename__ = "coach_thread"
    __table_args__ = (Index("ix_coach_thread_owner_updated", "user_id", "updated_at"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    # Debrief threads are anchored to a run; kept if the run is deleted.
    activity_id: uuid.UUID | None = Field(
        default=None, foreign_key="activity.id", ondelete="SET NULL"
    )
    title: str = Field(max_length=200)
    created_at: datetime = Field(default_factory=get_datetime_utc)
    updated_at: datetime = Field(default_factory=get_datetime_utc)
    # Set while a reply is streaming: one turn at a time per thread.
    busy_since: datetime | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0


class CoachMessage(SQLModel, table=True):
    """One step of a coach thread (athlete message, model reply, tool results).

    ``api_content`` holds the Chat Completions messages exactly as sent to /
    received from the model (tool calls and results included) and is replayed
    verbatim, so the history stays append-only. Rows with
    ``api_content = None`` are display-only (failed or refused turns).
    """

    __tablename__ = "coach_message"
    __table_args__ = (Index("ix_coach_message_thread_seq", "thread_id", "seq"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    thread_id: uuid.UUID = Field(
        foreign_key="coach_thread.id", nullable=False, ondelete="CASCADE"
    )
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    seq: int
    role: str = Field(max_length=16)  # "user" | "assistant" | "tool"
    visible: bool = False
    text: str | None = None
    # none_as_null: Python None must be SQL NULL (not JSON 'null') so that
    # "api_content IS NULL" selects the display-only rows.
    tools_used: list[str] | None = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True))
    )
    api_content: list[dict[str, Any]] | None = Field(
        default=None, sa_column=Column(JSONB(none_as_null=True))
    )
    status: str = Field(default="ok", max_length=16)
    model: str | None = Field(default=None, max_length=64)
    created_at: datetime = Field(default_factory=get_datetime_utc)


class CoachThreadCreate(SQLModel):
    activity_id: uuid.UUID | None = None
    title: str | None = Field(default=None, max_length=200)


class CoachThreadPublic(SQLModel):
    id: uuid.UUID
    title: str
    activity_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CoachThreadsPublic(SQLModel):
    data: list[CoachThreadPublic]
    count: int


class CoachMessagePublic(SQLModel):
    id: uuid.UUID
    role: str
    text: str
    status: CoachMessageStatus
    tools_used: list[str] = []
    model: str | None = None
    created_at: datetime


class CoachThreadDetail(CoachThreadPublic):
    messages: list[CoachMessagePublic]


class CoachMessageIn(SQLModel):
    content: str = Field(min_length=1, max_length=4000)


class CoachStatus(SQLModel):
    enabled: bool
    provider: str | None = None
    model: str | None = None
    daily_limit: int
    used_today: int


# ---------------------------------------------------------------------------
# Training plans (AI-generated, tied to a race goal, reviewed weekly)
# ---------------------------------------------------------------------------

PlanPhase = Literal["base", "build", "peak", "taper", "race", "recovery"]
PlanWorkoutType = Literal["easy", "recovery", "long", "tempo", "intervals", "race"]
PlanStatus = Literal["active", "archived"]
PlanRevisionKind = Literal["initial", "review", "regenerate"]
PlanRevisionStatus = Literal["active", "proposed", "superseded", "rejected"]
PlanWorkoutStatus = Literal["done", "missed", "today", "upcoming"]


PlanStepKind = Literal["warmup", "run", "recovery", "cooldown"]


class PlanStep(SQLModel):
    """One step of a structured workout; no distance or duration: lap button."""

    kind: PlanStepKind
    distance_km: float | None = None
    duration_min: float | None = None
    target_pace: str | None = None
    target_hr: str | None = None


class PlanStepBlock(SQLModel):
    """Steps run once (reps = 1) or repeated, e.g. 5 x (1 km fast, 2 min easy)."""

    reps: int = 1
    steps: list[PlanStep] = []


class PlanWorkout(SQLModel):
    date: date
    type: PlanWorkoutType
    title: str
    description: str = ""
    distance_km: float | None = None
    duration_min: float | None = None
    target_pace: str | None = None
    target_hr: str | None = None
    key: bool = False
    # Structure of quality sessions, for the Garmin export; empty: one step
    steps: list[PlanStepBlock] = []


class PlanWeek(SQLModel):
    index: int
    start_date: date
    phase: PlanPhase
    focus: str = ""
    planned_km: float = 0
    workouts: list[PlanWorkout] = []


# How hard the plan builds: the athlete's choice (see app.plans.rules)
PlanAmbition = Literal["steady", "balanced", "ambitious"]
# A plan can be shared with a running partner (another user, possibly in
# another tenant) who accepted an invitation: see app.plans.pair
PlanRole = Literal["owner", "partner"]
PlanPartnerStatus = Literal["invited", "active"]


class TrainingPlan(SQLModel, table=True):
    __tablename__ = "training_plan"
    __table_args__ = (Index("ix_training_plan_owner_status", "user_id", "status"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    # Every plan serves one race goal; deleting the goal deletes the plan.
    goal_id: uuid.UUID = Field(
        foreign_key="goal.id", nullable=False, ondelete="CASCADE", index=True
    )
    title: str = Field(max_length=200)
    status: str = Field(default="active", max_length=16)
    race_name: str = Field(max_length=255)
    race_distance_m: float
    race_date: date
    target_time_s: float | None = None
    start_date: date
    days_per_week: int
    run_days: list[int] = Field(sa_column=Column(JSONB, nullable=False))
    long_run_day: int | None = None
    ambition: str = Field(default="balanced", max_length=16)
    notes: str | None = Field(default=None, max_length=1000)
    language: str = Field(default="en", max_length=16)
    summary: str = ""
    # Running partner: invited, then active once they accept (from that day
    # the plan is built for the weaker of the two)
    partner_user_id: uuid.UUID | None = Field(
        default=None, foreign_key="user.id", ondelete="SET NULL", index=True
    )
    partner_status: str | None = Field(default=None, max_length=16)
    partner_since: date | None = None
    # The partner sees the plan's history from this revision (the rebuild
    # made when they joined); what came before was written for the owner
    partner_first_revision: int | None = None
    # Monday of the last week a weekly review was generated for
    last_review_week: date | None = None
    created_at: datetime = Field(default_factory=get_datetime_utc)
    updated_at: datetime = Field(default_factory=get_datetime_utc)


class PlanRevision(SQLModel, table=True):
    """One version of a plan's calendar: the active one, or a proposal."""

    __tablename__ = "plan_revision"
    __table_args__ = (Index("ix_plan_revision_plan_number", "plan_id", "number"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    plan_id: uuid.UUID = Field(
        foreign_key="training_plan.id", nullable=False, ondelete="CASCADE"
    )
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE", index=True
    )
    number: int
    kind: str = Field(max_length=16)
    status: str = Field(max_length=16)
    # Initial / regenerated plan: the approach. Weekly review: the assessment.
    summary: str = ""
    changes: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    warnings: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    weeks: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    review_week_start: date | None = None
    athlete_note: str | None = Field(default=None, max_length=1000)
    # Shared plans: who accepted the proposal (user ids; it applies when
    # every member has), the settings a rebuild applies with it, and the
    # partner whose paces the workouts were written for
    approvals: list[str] = Field(default_factory=list, sa_column=Column(JSONB))
    settings: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB))
    pace_user_id: uuid.UUID | None = Field(
        default=None, foreign_key="user.id", ondelete="SET NULL"
    )
    model: str | None = Field(default=None, max_length=64)
    input_tokens: int = 0
    output_tokens: int = 0
    created_at: datetime = Field(default_factory=get_datetime_utc)


class PlanJob(SQLModel, table=True):
    """A plan generation or review request: per-user lock, quota and usage."""

    __tablename__ = "plan_job"
    __table_args__ = (Index("ix_plan_job_owner_created", "user_id", "created_at"),)

    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID = Field(
        foreign_key="tenant.id", nullable=False, ondelete="CASCADE", index=True
    )
    user_id: uuid.UUID = Field(
        foreign_key="user.id", nullable=False, ondelete="CASCADE"
    )
    plan_id: uuid.UUID | None = Field(
        default=None, foreign_key="training_plan.id", ondelete="SET NULL"
    )
    kind: str = Field(max_length=16)  # create | review | regenerate
    status: str = Field(default="running", max_length=16)  # running | done | error
    stage: str | None = Field(default=None, max_length=32)
    weeks_done: int = 0
    weeks_total: int = 0
    error: str | None = Field(default=None, max_length=500)
    model: str | None = Field(default=None, max_length=64)
    input_tokens: int = 0
    output_tokens: int = 0
    created_at: datetime = Field(default_factory=get_datetime_utc)
    finished_at: datetime | None = None


class RaceIn(SQLModel):
    name: str = Field(min_length=1, max_length=200)
    distance_m: float = Field(ge=1000, le=100_000)
    date: date
    target_time_s: float = Field(gt=0)


class PlanCreate(SQLModel):
    """Either an existing race goal (``goal_id``) or a new race (``race``)."""

    goal_id: uuid.UUID | None = None
    race: RaceIn | None = None
    run_days: list[int] = Field(min_length=2, max_length=7)
    long_run_day: int | None = Field(default=None, ge=0, le=6)
    ambition: PlanAmbition = "balanced"
    notes: str | None = Field(default=None, max_length=1000)
    language: str = Field(default="en", max_length=16)

    @model_validator(mode="after")
    def _check(self) -> PlanCreate:
        if (self.goal_id is None) == (self.race is None):
            raise ValueError("Give either goal_id or race")
        if any(d < 0 or d > 6 for d in self.run_days):
            raise ValueError("run_days are weekdays 0 (Monday) to 6 (Sunday)")
        if len(set(self.run_days)) != len(self.run_days):
            raise ValueError("run_days must not repeat")
        if self.long_run_day is not None and self.long_run_day not in self.run_days:
            raise ValueError("long_run_day must be one of run_days")
        return self


class PlanRegenerateIn(SQLModel):
    run_days: list[int] | None = Field(default=None, min_length=2, max_length=7)
    long_run_day: int | None = Field(default=None, ge=0, le=6)
    ambition: PlanAmbition | None = None
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> PlanRegenerateIn:
        if self.run_days is not None:
            if any(d < 0 or d > 6 for d in self.run_days):
                raise ValueError("run_days are weekdays 0 (Monday) to 6 (Sunday)")
            if len(set(self.run_days)) != len(self.run_days):
                raise ValueError("run_days must not repeat")
        return self


class PlanReviewIn(SQLModel):
    note: str | None = Field(default=None, max_length=1000)


class PlanUpdate(SQLModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: PlanStatus | None = None


class PlanActivityRef(SQLModel):
    id: uuid.UUID
    name: str
    workout_type: str | None = None
    distance_m: float
    moving_time_s: float


class PlanWorkoutView(PlanWorkout):
    status: PlanWorkoutStatus
    activities: list[PlanActivityRef] = []
    # Shared plans: whether the partner ran that day (not what they ran)
    partner_status: PlanWorkoutStatus | None = None


class PlanWeekView(SQLModel):
    index: int
    start_date: date
    end_date: date
    phase: PlanPhase
    focus: str
    planned_km: float
    actual_km: float
    is_current: bool
    workouts: list[PlanWorkoutView]
    # Runs in this week on days without a planned workout
    extra_activities: list[PlanActivityRef] = []


class PlanChange(SQLModel):
    date: date
    kind: Literal["added", "removed", "changed"]
    before: PlanWorkout | None = None
    after: PlanWorkout | None = None


class PlanRevisionPublic(SQLModel):
    id: uuid.UUID
    number: int
    kind: PlanRevisionKind
    status: PlanRevisionStatus
    summary: str
    changes: list[str]
    warnings: list[str]
    review_week_start: date | None = None
    athlete_note: str | None = None
    model: str | None = None
    created_at: datetime


class PlanProposal(PlanRevisionPublic):
    diff: list[PlanChange]
    # Shared plans: both partners accept before it applies
    approved_by_me: bool = False
    approved_by_partner: bool = False
    waiting_for: str | None = None


class PlanCompliance(SQLModel):
    planned_sessions: int
    done_sessions: int
    planned_km: float
    actual_km: float


class PlanSummary(SQLModel):
    id: uuid.UUID
    title: str
    status: PlanStatus
    goal_id: uuid.UUID
    race_name: str
    race_distance_m: float
    race_date: date
    target_time_s: float | None = None
    start_date: date
    created_at: datetime
    role: PlanRole = "owner"


class PlansPublic(SQLModel):
    data: list[PlanSummary]
    count: int


class PlanPartnerPublic(SQLModel):
    """The other person on a shared plan, as the viewer sees them."""

    name: str
    status: PlanPartnerStatus
    role: PlanRole  # the other person's role: the owner, or the partner
    done_sessions: int = 0
    planned_sessions: int = 0


class PlanPartnerIn(SQLModel):
    email: EmailStr = Field(max_length=255)


class PlanInvitation(SQLModel):
    plan_id: uuid.UUID
    title: str
    owner_name: str
    race_name: str
    race_distance_m: float
    race_date: date
    run_days: list[int]
    long_run_day: int | None = None
    ambition: PlanAmbition


class PlanInvitationsPublic(SQLModel):
    data: list[PlanInvitation]
    count: int


class PlanDetail(PlanSummary):
    days_per_week: int
    run_days: list[int]
    long_run_day: int | None = None
    ambition: PlanAmbition = "balanced"
    notes: str | None = None
    language: str
    summary: str
    weeks: list[PlanWeekView]
    active_revision: PlanRevisionPublic
    proposal: PlanProposal | None = None
    history: list[PlanRevisionPublic]
    compliance: PlanCompliance
    review_due_week: date | None = None
    predicted_time_s: float | None = None
    partner: PlanPartnerPublic | None = None
    # Shared plans: tempo and interval paces scaled to the viewer's fitness
    # (their predicted race time against the partner the paces were set for)
    pace_factor: float | None = None


PlanJobKind = Literal["create", "review", "regenerate"]
PlanJobState = Literal["running", "done", "error"]


class PlanJobPublic(SQLModel):
    id: uuid.UUID
    kind: PlanJobKind
    status: PlanJobState
    stage: str | None = None
    weeks_done: int = 0
    weeks_total: int = 0
    plan_id: uuid.UUID | None = None
    error: str | None = None
    created_at: datetime


class PlanStatusPublic(SQLModel):
    enabled: bool
    provider: str | None = None
    model: str | None = None
    daily_limit: int
    used_today: int
    running_job: PlanJobPublic | None = None


# ---------------------------------------------------------------------------
# Generic / auth
# ---------------------------------------------------------------------------


# Generic message
class Message(SQLModel):
    message: str


class PublicConfig(SQLModel):
    open_registration: bool


# JSON payload containing access token
class Token(SQLModel):
    access_token: str
    token_type: str = "bearer"


# Contents of JWT token
class TokenPayload(SQLModel):
    sub: str | None = None


class NewPassword(SQLModel):
    token: str
    new_password: str = Field(min_length=8, max_length=128)
