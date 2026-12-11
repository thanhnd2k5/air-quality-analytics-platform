from datetime import date, datetime

from pydantic import BaseModel


class ConfusionMatrix(BaseModel):
    tp: int
    fp: int
    fn: int
    tn: int
    accuracy: float | None
    precision: float | None
    recall: float | None
    f1: float | None
    onsets: int
    onsets_detected: int


class StationAlertMetrics(BaseModel):
    station_key: int
    station_name: str
    positives: int
    f1_model: float | None
    f1_persistence: float | None
    recall_model: float | None
    recall_persistence: float | None


class AlertSummary(BaseModel):
    split: str
    model_version: str | None
    alert_threshold: float | None
    probability_cutoff: float | None
    n: int
    model: ConfusionMatrix
    persistence: ConfusionMatrix
    stations: list[StationAlertMetrics]


class AlertMeta(BaseModel):
    data_min: date
    data_max: date
    default_from: date
    default_to: date


class AlertPoint(BaseModel):
    target_time: datetime
    actual_pm25: float | None
    predicted_proba: float | None
    actual_alert: int
    predicted_alert: int
    persistence_alert: int
    outcome: str


class AlertTimeline(BaseModel):
    station_key: int
    date_from: date
    date_to: date
    probability_cutoff: float | None
    alert_threshold: float | None
    series: list[AlertPoint]


# ---------------------------------------------------------------------------
# v3 alerts (H2 state-switch model at 1 h, H3 four-level alerts at 12 / 24 h)
# ---------------------------------------------------------------------------
class SwitchAccuracy(BaseModel):
    n: int
    correct: int
    accuracy: float | None


class SwitchBreakdown(BaseModel):
    """Hours where the side of 115 at t+h differs from the side at t (up = onset), or not."""

    up: SwitchAccuracy
    down: SwitchAccuracy
    all: SwitchAccuracy
    stay: SwitchAccuracy


class LevelScores(BaseModel):
    """Four-level scores; confusion rows = actual level, columns = predicted (0 Xanh … 3 Đỏ)."""

    level_names: list[str]
    confusion: list[list[int]]
    accuracy: float | None
    macro_f1: float | None
    kappa_qw: float | None
    f1_per_level: list[float]
    f1_red: float | None
    precision_red: float | None
    recall_red: float | None
    brier_red: float | None


class AlertV3Side(BaseModel):
    """One forecaster on the selected horizon: the model or the persistence baseline."""

    label: str
    binary: ConfusionMatrix
    switch: SwitchBreakdown
    levels: LevelScores | None


class AlertV3DeltaCI(BaseModel):
    """Day-block bootstrap of (model − comparison) on the test split, read from the H2/H3 artifacts."""

    versus: str
    delta: float
    ci_lo: float
    ci_hi: float


class AlertV3Summary(BaseModel):
    horizon_h: int
    model_version: str
    model_family: str | None
    model_label: str
    split: str
    n: int
    alert_threshold: float
    alert_cut: float | None
    tau_up: float | None
    tau_down: float | None
    persistence_cut: float | None
    model: AlertV3Side
    persistence: AlertV3Side
    stations: list[StationAlertMetrics]
    notes: list[str]
    # Metric name → 95% CI of the gain; empty when no bootstrap artifact covers this model/horizon/split.
    delta_ci: dict[str, AlertV3DeltaCI] = {}


class AlertV3Point(BaseModel):
    origin_time: datetime
    target_time: datetime
    pm25_at_origin: float | None
    pm25_target: float | None
    current_level: int
    y_level: int | None
    pred_level: int | None
    p_level: list[float] | None
    p_alert: float | None
    alert_cut: float | None
    y_alert: int
    pred_alert: int
    outcome: str
    persistence_alert: int
    persistence_outcome: str
    switch_direction: str
    has_explanation: bool


class AlertV3Timeline(BaseModel):
    station_key: int
    station_name: str | None
    horizon_h: int
    model_version: str
    model_label: str
    date_from: date
    date_to: date
    data_min: date
    data_max: date
    alert_threshold: float
    persistence_cut: float | None
    explained_hours: int
    series: list[AlertV3Point]


class AlertV3ExplainGroup(BaseModel):
    group_code: str
    group_vi: str
    rank: int
    contribution_pp: float
    p_target_if_typical: float
    sentence_vi: str


class AlertV3Explanation(BaseModel):
    available: bool
    message: str | None
    station_key: int
    station_name: str | None
    origin_time: datetime
    target_time: datetime | None
    horizon_h: int
    model_version: str | None
    pm25_at_origin: float | None
    pm25_target: float | None
    y_level_vi: str | None
    pred_level: int | None
    pred_level_vi: str | None
    p_red: float | None
    p_ge_cam: float | None
    target: str | None
    target_label_vi: str | None
    p_target: float | None
    summary_vi: str | None
    groups: list[AlertV3ExplainGroup]


class HorizonCurvePoint(BaseModel):
    horizon_h: int
    # "causal" = (A) không trạm gác, "causal_sentinel" = (A) có trạm gác, "perfect_prog" = giả định.
    mode: str
    mode_label_vi: str
    line_label_vi: str
    assumed: bool
    model: str
    model_label_vi: str
    model_test_f1: float | None
    best_baseline: str
    best_baseline_label_vi: str
    best_baseline_cut: float | None
    best_baseline_test_f1: float | None
    gap: float | None
    gap_ci_lo: float | None
    gap_ci_hi: float | None
    gap_positive: bool


class HorizonCurveLine(BaseModel):
    """One line of the horizon curve (one input mode)."""

    mode: str
    label_vi: str
    assumed: bool
    # The line of the feature set the 24-hour strip uses (model_lock.json feature_set).
    product: bool
    gap_end_horizon: int | None


class AlertV3HorizonCurve(BaseModel):
    metric: str
    # Stop horizon of the product line (``product_mode``).
    gap_end_horizon: int | None
    gap_end_horizon_assumed: int | None
    gap_end_sentence_vi: str
    product_mode: str
    rule_vi: str
    horizons: list[int]
    lines: list[HorizonCurveLine]
    points: list[HorizonCurvePoint]
    notes: list[str]


class Next24Cell(BaseModel):
    """One cell of the whole-day strip: the forecast for origin t + horizon_h."""

    horizon_h: int
    available: bool
    target_time: datetime | None = None
    pred_level: int | None = None
    pred_level_vi: str | None = None
    # Raw per-horizon model level (the model the explanations describe); equals pred_level
    # unless the web shows the smoothed strip.
    pred_level_raw: int | None = None
    p_level: list[float] | None = None
    y_level: int | None = None
    y_level_vi: str | None = None
    pm25_target: float | None = None
    has_explanation: bool = False


class AlertV3Next24(BaseModel):
    station_key: int
    station_name: str | None
    origin_time: datetime
    origin_is_default: bool
    default_rule_vi: str
    split: str | None
    pm25_at_origin: float | None
    current_level: int | None
    current_level_vi: str | None
    # "raw" or "smoothed": the strip variant chosen on validation (model_lock.json).
    display_variant: str
    data_min: datetime
    data_max: datetime
    cells: list[Next24Cell]


class HorizonScore(BaseModel):
    """Test (or val) scores of the strip at one horizon, model vs persistence."""

    horizon_h: int
    model_family: str | None
    model_label: str
    n: int
    model: LevelScores
    persistence: LevelScores
    n_change: int
    share_change: float | None
    acc_change_model: float | None
    acc_change_persistence: float | None
    acc_stay_model: float | None
    acc_stay_persistence: float | None
    delta_ci: dict[str, AlertV3DeltaCI] = {}


class AlertV3Horizons(BaseModel):
    split: str
    display_variant: str
    smoothing_rule_vi: str
    # Mean validation macro-F1 over the 8 horizons of each strip variant (the choice).
    val_macro_f1_mean: dict[str, float] = {}
    # "base" or "sentinel" (+ "Trạm gác ngoài Bắc Kinh"): the feature set the strip uses,
    # chosen on validation; the two means behind that choice.
    feature_set: str = "base"
    feature_set_val_macro_f1_mean: dict[str, float] = {}
    # Validation staleness check at one horizon (sentinel_ablation/val_lag_sensitivity_h24.json):
    # hours the sentinel data are read early → share of the lag-0 macro-F1 gain that remains.
    sentinel_lag_horizon_h: int | None = None
    sentinel_lag_gain_share: dict[str, float] = {}
    horizons: list[HorizonScore]
