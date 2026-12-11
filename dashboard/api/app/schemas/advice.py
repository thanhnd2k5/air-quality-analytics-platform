"""Lời khuyên theo nhóm người + khung giờ an toàn ngày mai (read from artifacts/advice)."""

from pydantic import BaseModel


class CI(BaseModel):
    point: float | None = None
    ci: list[float | None]


class AdviceLevel(BaseModel):
    level: int
    name_vi: str
    range: str
    hj633: str


class AdviceValRow(BaseModel):
    horizon_h: int
    cut: float
    recall: float
    precision: float | None = None
    false_alarm_rate: float


class AdviceTestRow(BaseModel):
    horizon_h: str  # "3" … "24", or "all" (8 horizons pooled)
    cut: float | None = None
    target_reached_val: bool | None = None
    recall: CI | None = None
    precision: CI | None = None
    false_alarm_rate: CI | None = None
    false_alarms: CI | None = None
    missed_unsafe: CI | None = None
    n_rows: int


class AdviceMerged(BaseModel):
    share_windows_fully_safe: float | None = None
    n_windows: int
    mean_safe_hours_called_per_day: float | None = None


class AdviceWindowEval(BaseModel):
    methods: dict[str, dict[str, CI | None]]
    pairs: dict[str, dict[str, CI | None]]
    share_truly_safe: CI | None = None
    n_slots: int
    merged: dict[str, AdviceMerged]


class AdviceGroup(BaseModel):
    key: str
    label_vi: str
    unsafe_min_level: int
    band_vi: str
    rule: str
    rule_vi: str
    recall_target: float | None = None
    why_vi: str
    advice_vi: list[str]
    val: list[AdviceValRow]
    test: list[AdviceTestRow]
    windows: dict[str, AdviceWindowEval]  # "slot" (primary) | "target_hour"


class AdviceBaseline(BaseModel):
    key: str
    label_vi: str
    rule_vi: str


class AdviceSource(BaseModel):
    key: str
    label: str
    note: str


class AdviceStationRef(BaseModel):
    station_key: int
    station_name: str


class AdviceGroups(BaseModel):
    generated_at_utc: str
    model_version: str
    score_variant: str
    decision_hour: int
    slot_hours: int
    horizons: list[int]
    primary_truth: str
    levels: list[AdviceLevel]
    baselines: list[AdviceBaseline]
    bootstrap: dict[str, float | int]
    test_period: dict[str, str]
    stations: list[AdviceStationRef]
    groups: list[AdviceGroup]
    sources: list[AdviceSource]
    disclaimer_vi: str
    safe_meaning_vi: str
    caveats_vi: list[str]


class AdviceSlot(BaseModel):
    h: int
    start_hour: int
    available: bool
    pred_level: int | None = None
    p_levels: list[float] | None = None
    obs_max_level: int | None = None
    obs_max_pm25: float | None = None
    obs_n_hours: int | None = None


class AdviceGroupDay(BaseModel):
    p_unsafe: list[float | None]
    unsafe: list[bool | None]
    truth_unsafe: list[bool | None]
    advice_level: list[int | None]
    windows: list[list[int]]
    truth_windows: list[list[int]]


class AdviceSafeHours(BaseModel):
    station_key: int
    station_name: str
    decision_hour: int
    date: str
    issued_at: str
    pm25_at_issue: float | None = None
    is_default: bool
    default_rule_vi: str
    first_date: str
    last_date: str
    slots: list[AdviceSlot]
    groups: dict[str, AdviceGroupDay]
