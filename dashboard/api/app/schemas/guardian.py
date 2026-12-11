"""Người gác dữ liệu: notifications and the 18-21/12/2016 window (read from artifacts/quality/guardian)."""

from pydantic import BaseModel


class GuardianNotification(BaseModel):
    notification_id: str
    scenario: str
    kind: str  # new | escalation
    issued_at: str
    station_key: int
    station_name: str
    episode_id: str
    episode_start: str
    episode_end: str
    episode_hours: int
    observed_pm25: float | None = None
    virtual_pm25: float | None = None
    pm25_used: float | None = None
    others_min_pm25: float | None = None
    others_max_pm25: float | None = None
    detectors: str
    detectors_vi: str
    severity: str
    severity_rank: int
    p_raw: float | None = None
    p_sub: float | None = None
    delta_p: float | None = None
    has_model_row: bool
    action: str
    title: str
    message: str
    fault_id: str = ""


class GuardianNotificationList(BaseModel):
    scenario: str
    total: int
    counts: dict[str, int]  # by severity, before the severity filter
    returned: int
    notifications: list[GuardianNotification]


class GuardianScenarioSeries(BaseModel):
    observed: list[float | None]
    virtual: list[float | None]
    used: list[float | None]
    alarm: list[bool]
    detectors: list[str]
    p_raw: list[float | None]
    p_sub: list[float | None]
    severity: list[str | None]
    injected: list[bool] | None = None


class GuardianStation(BaseModel):
    station_key: int
    station_name: str
    series: GuardianScenarioSeries


class GuardianFault(BaseModel):
    fault_id: str
    fault_type: str
    fault_vi: str
    station_key: int
    station_name: str
    start: str
    end: str
    n_hours: int
    param: float | None = None
    detected: bool
    delay_hours: float | None = None
    first_detectors: str | None = None
    hours_flagged: int | None = None
    first_alarm_at: str | None = None
    notified_at: str | None = None
    notified_severity: str | None = None
    clean_pm25_first_hour: float | None = None
    injected_pm25_first_hour: float | None = None
    virtual_first_hour: float | None = None
    z_first_hour: float | None = None
    max_abs_z_in_fault: float | None = None
    outcome_vi: str


class GuardianWindow(BaseModel):
    scenario: str
    simulated: bool
    label: str | None = None
    window_start: str
    window_end: str
    hours: list[str]
    stations: list[GuardianStation]
    notifications: list[GuardianNotification]
    faults: list[GuardianFault]
