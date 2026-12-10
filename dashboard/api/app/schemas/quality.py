from datetime import datetime

from pydantic import BaseModel


class WarehouseCounts(BaseModel):
    fact_rows: int
    distinct_keys: int
    stations: int
    first_hour: datetime | None = None
    last_hour: datetime | None = None


class StatusCount(BaseModel):
    status: str
    rows: int


class SourceCount(BaseModel):
    source_system: str
    rows: int


class LoadBatch(BaseModel):
    dataset: str
    files: int
    rows: int
    last_loaded_at: datetime | None = None


class ColumnMissing(BaseModel):
    column: str
    label: str
    kind: str
    missing_at_source: int
    filled: int
    remaining: int
    treatment: str


class ReconcileSide(BaseModel):
    dataset: str
    source_rows: int | None = None
    target_rows: int | None = None
    stations: int | None = None


class Reconcile(BaseModel):
    ok: bool
    errors: list[str]
    datasets: list[ReconcileSide]


class PipelineStep(BaseModel):
    step: str
    status: str
    seconds: float | None = None
    error: str | None = None


class PipelineRun(BaseModel):
    ok: bool
    finished_at: datetime | None = None
    total_seconds: float | None = None
    scope: str
    steps: list[PipelineStep]


class DbtTests(BaseModel):
    passed: int
    errors: int
    total: int
    finished_at: datetime | None = None


class QualitySummary(BaseModel):
    warehouse: WarehouseCounts
    status_counts: list[StatusCount]
    sources: list[SourceCount]
    loads: list[LoadBatch]
    columns: list[ColumnMissing]
    # Read from artifacts/ (written by scripts/run_all.py); None when the file is absent.
    reconcile: Reconcile | None = None
    last_run: PipelineRun | None = None
    last_full_run: PipelineRun | None = None
    dbt_tests: DbtTests | None = None


# --- H1 station-quality monitor (plan v3 §3.6): /alarms, /alarms/summary, /virtual -----------


class AlarmReason(BaseModel):
    reason_code: str
    reason_name_vi: str
    reason_description_vi: str
    is_alarm: bool
    sort_order: int


class AlarmHour(BaseModel):
    """One flagged station-hour; an hour with two reasons lists both."""

    station_key: int
    station_name: str
    event_time_local: datetime
    mode: str
    reason_codes: list[str]
    reason_names: list[str]
    is_alarm: bool
    alarm_episode_id: str | None = None
    observed_pm25: float | None = None
    virtual_pm25: float | None = None
    z: float | None = None


class AlarmList(BaseModel):
    mode: str
    station_key: int | None = None
    start: datetime | None = None
    end: datetime | None = None
    reason_codes: list[str]
    include_soft: bool
    sort: str
    total: int
    rows: list[AlarmHour]


class AlarmTotals(BaseModel):
    alarm_rows: int
    alarm_station_hours: int
    alarm_episodes: int
    soft_station_hours: int
    stations_with_alarm: int


class ReasonCount(BaseModel):
    reason_code: str
    flag_hours: int
    episodes: int


class StationAlarmCount(BaseModel):
    station_key: int
    station_name: str
    alarm_station_hours: int
    alarm_episodes: int
    soft_station_hours: int


class MonthAlarmCount(BaseModel):
    """reason_code 'ALL' = union of the alarm reasons (distinct hours / episodes, soft flag excluded)."""

    station_key: int
    year: int
    month: int
    reason_code: str
    flag_hours: int
    episodes: int


class AlarmSummary(BaseModel):
    mode: str
    first_hour: datetime | None = None
    last_hour: datetime | None = None
    reasons: list[AlarmReason]
    totals: AlarmTotals
    by_reason: list[ReasonCount]
    by_station: list[StationAlarmCount]
    months: list[MonthAlarmCount]


class VirtualPoint(BaseModel):
    event_time_local: datetime
    observed_pm25: float | None = None
    virtual_pm25: float | None = None
    z: float | None = None
    pm25_used: float | None = None
    causal_alarm: bool
    causal_reasons: list[str]
    offline_alarm: bool
    offline_reasons: list[str]
    pm25_gt_pm10: bool
    data_quality_status: str | None = None


class OtherStationSeries(BaseModel):
    """Observed PM2.5 of another station, aligned with VirtualSeries.points (same hours)."""

    station_key: int
    station_name: str
    observed_pm25: list[float | None]


class VirtualSeries(BaseModel):
    station_key: int
    station_name: str
    start: datetime
    end: datetime
    max_hours: int
    truncated: bool
    causal_alarm_hours: int
    offline_alarm_hours: int
    points: list[VirtualPoint]
    others: list[OtherStationSeries]
