"""Four-level PM2.5 alert for the whole next day, every 3 hours (+3 … +24; plan v3 §5, H3).

Label: the PM2.5 class at t+h — Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 —
plus the binary ≥ 115 alert of the old t+1 model. These cut-offs were written
for 24-hour means; here they are applied to a single hour.

Inputs in the ``causal`` mode are read at the origin t or earlier:
FEATURE_COLS_V2, the three-nearest-neighbour block, the upwind block and the
wind direction at t. ``perfect_prog`` adds the observed weather at t+h with
noise. It is an "if the forecast were this good" reference ("giả định"), never
the main number.

Every choice below (decision rule, probability cut, model, baseline, gap rule)
is read on validation only and is fixed here before the test split is scored.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

from src.classification.constants import ALERT_THRESHOLD, TARGET_PM25_COL
from src.classification.label_window import PUBLISHED_SPLIT_ENDS, rows_inside_split
from src.classification.target import add_alert_target
from src.forecasting.constants import FEATURE_COLS_V2, SEASON_TO_CODE, TEST_START
from src.forecasting.models import HISTGB_CAT_COLS
from src.forecasting.spatial_calendar import SPATIAL_FEATURES, add_spatial_features
from src.forecasting.upwind import UPWIND_FEATURES, add_upwind_features
from src.regional.features import add_regional_features, regional_feature_columns

# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------
LEVEL_EDGES = (35.0, 75.0, ALERT_THRESHOLD)  # Xanh | Vàng | Cam | Đỏ
LEVEL_NAMES_VI = ("Xanh", "Vàng", "Cam", "Đỏ")
N_LEVELS = len(LEVEL_NAMES_VI)
RED_LEVEL = N_LEVELS - 1
LEVEL_COL = "y_level"
ALERT_COL = "y_alert"

MAIN_HORIZONS = (3, 6, 9, 12, 15, 18, 21, 24)
CURVE_HORIZONS = (1, 3, 6, 9, 12, 15, 18, 21, 24, 48, 72)
# The four-level perfect_prog reference ("giả định") is kept at the two horizons it
# was first run at; the binary horizon curve carries it at every curve horizon.
PERFECT_PROG_LEVEL_HORIZONS = (12, 24)
MODEL_VERSION = "v3_horizons"

MODE_CAUSAL = "causal"
MODE_PERFECT_PROG = "perfect_prog"
MODE_LABEL_VI = {
    MODE_CAUSAL: "nhân quả: chỉ dữ liệu đến giờ t",
    MODE_PERFECT_PROG: "giả định: thời tiết thật tại t+h cộng nhiễu",
}
# Forecast-weather mode (B) needs archived forecasts (plan H4b); not built.
MODE_SKIPPED = {"forecast_weather": "skipped: no archived weather forecast for 2013–2016 in this repo"}

# ---------------------------------------------------------------------------
# Features
# ---------------------------------------------------------------------------
WIND_DIR_FEATURES = ("wind_dir_sin", "wind_dir_cos")
CAUSAL_FEATURES: tuple[str, ...] = (
    *FEATURE_COLS_V2,
    *SPATIAL_FEATURES,
    *UPWIND_FEATURES,
    *WIND_DIR_FEATURES,
)
# H3a ablation (plan §5–6): the same causal set plus the sentinel group
# "Trạm gác ngoài Bắc Kinh" (src/regional), read at the origin hour t only.
# Both rings were kept on val (artifacts/regional/decision_note.md, KEEP_FAR) and
# the strong-north-wind threshold was chosen on val there (2.0 m/s); it is passed
# explicitly so a later change of the module default cannot move it.
FEATURE_SET_BASE = "base"
FEATURE_SET_SENTINEL = "sentinel"
FEATURE_SETS = (FEATURE_SET_BASE, FEATURE_SET_SENTINEL)
FEATURE_SET_LABEL_VI = {
    FEATURE_SET_BASE: "không trạm gác",
    FEATURE_SET_SENTINEL: "có trạm gác",
}
SENTINEL_RINGS: tuple[str, ...] = ("near", "far")
SENTINEL_NORTH_WIND_THRESHOLD_M_S = 2.0
SENTINEL_FEATURES: tuple[str, ...] = regional_feature_columns(SENTINEL_RINGS)
CAUSAL_SENTINEL_FEATURES: tuple[str, ...] = (*CAUSAL_FEATURES, *SENTINEL_FEATURES)
# Product rule, fixed before the +sentinel set touched test: the web uses +sentinel
# at every horizon iff the mean over MAIN_HORIZONS of the validation macro-F1 of the
# per-horizon chosen raw causal model is higher with the sentinels than without
# (both rounded to 6 d.p.); tie → base. One set for all eight horizons, so the
# strip, its smoothing and its explanations come from one feature set.
FEATURE_SET_RULE = (
    "product uses +sentinel at all MAIN_HORIZONS iff mean val macro-F1 (chosen raw causal model per horizon) "
    "over MAIN_HORIZONS is higher with sentinels than without (6 d.p.); tie → base"
)
# Curve modes: causal without / with the sentinel group, and the perfect_prog reference.
MODE_CAUSAL_SENTINEL = "causal_sentinel"
MODE_LABEL_VI[MODE_CAUSAL_SENTINEL] = "nhân quả + trạm gác ngoài Bắc Kinh: chỉ dữ liệu đến giờ t"
FUTURE_WEATHER_FEATURES: tuple[str, ...] = (
    "fut_temperature_c",
    "fut_relative_humidity_pct",
    "fut_wind_speed_m_s",
    "fut_wind_dir_sin",
    "fut_wind_dir_cos",
    "fut_wind_speed_mean",
    "fut_rain_sum_mm",
)
PERFECT_PROG_FEATURES: tuple[str, ...] = (*CAUSAL_FEATURES, *FUTURE_WEATHER_FEATURES)

# Noise on the true weather at t+h, fixed before any perfect_prog fit. Sizes are
# typical day-1 errors of a global model for 2 m temperature (≈1.5 °C), 2 m RH
# (≈10 points), 10 m wind speed (≈1 m/s) and direction (≈30°); rain totals get
# a ×exp(N(0, 0.5)) factor. The same noise is used at every horizon, so longer
# horizons are flattered. Train is fitted on the true weather (perfect-prog
# convention); validation and test inputs carry the noise.
PERFECT_PROG_NOISE = {
    "temperature_c_sd": 1.5,
    "relative_humidity_pct_sd": 10.0,
    "wind_speed_m_s_sd": 1.0,
    "wind_dir_deg_sd": 30.0,
    "rain_log_sd": 0.5,
    "noisy_splits": ("val", "test"),
    "seed": 20160701,
}

WIND_DIR_TO_DEG = {
    name: 22.5 * i
    for i, name in enumerate(
        ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
    )
}

# Concentrations get log1p before scaling in the logistic regression.
_LOG_PREFIXES = ("pm25_lag_", "pm25_roll_mean_", "pm10_ug_m3", "co_ug_m3", "no2_ug_m3", "neighbor_pm25_")
_LOG_EXACT = ("pm25_ug_m3", "upwind_pm25", "upwind_pm25_lag1")

# ---------------------------------------------------------------------------
# Models and selection rules (validation only)
# ---------------------------------------------------------------------------
RANDOM_STATE = 42
# Same hyper-parameters as the locked t+1 alert model and the regression lock.
HISTGB_PARAMS = {
    "max_depth": 8,
    "max_iter": 200,
    "learning_rate": 0.08,
    "min_samples_leaf": 40,
    "l2_regularization": 0.1,
}
LOGREG_PARAMS = {"C": 1.0, "max_iter": 1000}
MODEL_NAMES = ("hist_gradient_boosting", "logistic_regression")

# Level decision: argmax of p_k / prior_k**alpha, prior = train class shares.
# alpha = 0 is plain argmax. Picked per model on validation macro-F1.
DECISION_ALPHA_GRID = (0.0, 0.5, 1.0)
# Model rule: highest validation macro-F1, then quadratic kappa, then this order.
MODEL_SELECTION_RULE = "max val macro_f1, tie → max val kappa_qw, tie → MODEL_NAMES order"
# Horizon curve (binary ≥ 115): HistGB and logistic regression per h, best val F1 wins.
CURVE_MODEL_RULE = "max val F1 of the binary alert (cut tuned on val), tie → MODEL_NAMES order"
# Binary alert: p(Đỏ) ≥ cut; cut with the best validation F1, ties → closest to 0.5.
PROBA_CUT_GRID = tuple(round(0.05 * i, 2) for i in range(1, 19))  # 0.05 … 0.90
# Baseline scores for the binary alert get their own validation cut.
PM_CUT_GRID = tuple(float(v) for v in range(35, 255, 5))  # 35 … 250 µg/m³

LEVEL_BASELINES = ("persistence", "recent_mean_24h", "climatology", "seasonal_hour_mean")
BINARY_BASELINES = LEVEL_BASELINES
BASELINE_LABEL_VI = {
    "persistence": "Giữ nguyên mức hiện tại",
    "recent_mean_24h": "Mức của trung bình 24 giờ qua",
    "climatology": "Khí hậu (lớp hay gặp: trạm × tháng × giờ)",
    "seasonal_hour_mean": "Trung bình cùng giờ cùng mùa",
}
MODEL_LABEL_VI = {
    "hist_gradient_boosting": "HistGB đa lớp",
    "logistic_regression": "Hồi quy logistic đa lớp",
}

CALIBRATION_BINS = tuple(round(0.1 * i, 1) for i in range(11))

# Paired block bootstrap on test: non-overlapping 5-day blocks over all stations.
BOOTSTRAP_BLOCK_DAYS = 5
BOOTSTRAP_REPS = 1000
BOOTSTRAP_SEED = 42
# Horizon curve: the model still "beats" the best baseline at h only when the
# 95% lower bound of the test F1 gap is above 0. The first h that fails ends it.
GAP_END_RULE = "first horizon whose paired block-bootstrap 95% lower bound of (model F1 − best baseline F1) on test is ≤ 0"
GAP_END_SENTENCE_VI = "muốn xa hơn cần dự báo thời tiết"

# Strip smoothing (plan §5, "dải màu không nhảy lung tung"): for one station and one
# origin t, the level probabilities at h are averaged with those at the neighbouring
# horizons of MAIN_HORIZONS (h − 3 and h + 3 when present), then the horizon's own
# decision rule (argmax of p_k / prior_k**alpha, alpha chosen on val for the raw model)
# is applied. Every input is a probability computed from the same row (features ≤ t).
SMOOTHING_RULE = (
    "web shows the smoothed strip iff its mean validation macro-F1 over MAIN_HORIZONS is higher "
    "than the raw strip's (both rounded to 6 d.p.); tie → raw"
)
STRIP_VARIANTS = ("raw", "smoothed")


# ---------------------------------------------------------------------------
# Labels and frames
# ---------------------------------------------------------------------------
def pm25_level(values) -> np.ndarray:
    """0 Xanh (<35), 1 Vàng (35–<75), 2 Cam (75–<115), 3 Đỏ (≥115). NaN → -1."""
    arr = np.asarray(values, dtype=float)
    out = np.digitize(arr, LEVEL_EDGES, right=False).astype(int)
    out[~np.isfinite(arr)] = -1
    return out


def season_code_of_month(month) -> np.ndarray:
    m = np.asarray(month, dtype=int)
    names = np.where(np.isin(m, (12, 1, 2)), "winter", np.where(np.isin(m, (3, 4, 5)), "spring", np.where(np.isin(m, (6, 7, 8)), "summer", "autumn")))
    return np.vectorize(SEASON_TO_CODE.get)(names).astype(int)


def add_wind_direction_features(df: pd.DataFrame, wind: pd.DataFrame) -> pd.DataFrame:
    """sin/cos of the direction the wind comes from at t (wind_panel azimuth)."""
    wx = wind.loc[:, ["station_name", "event_time_local", "azimuth_deg"]].copy()
    wx["event_time_local"] = pd.to_datetime(wx["event_time_local"])
    wx = wx.drop_duplicates(["station_name", "event_time_local"], keep="last")
    out = df.merge(wx, on=["station_name", "event_time_local"], how="left")
    rad = np.radians(out["azimuth_deg"].to_numpy(dtype=float))
    out["wind_dir_sin"] = np.sin(rad)
    out["wind_dir_cos"] = np.cos(rad)
    return out.drop(columns=["azimuth_deg"])


BASE_META_COLS = (
    "station_key",
    "station_name",
    "event_time_local",
    "target_time_local",
    "split",
    "season",
    "y_pm25_tplus1",
)


def load_base_frame(
    matrix_path: Path,
    station_map_path: Path,
    stations_path: Path,
    wind_path: Path,
) -> pd.DataFrame:
    """Feature matrix v2 + neighbour, upwind and wind-direction features, all ≤ t.

    Same loading as scripts/ablation_upwind_offline.py::_load_frame.
    """
    df = pd.read_parquet(matrix_path)
    df["event_time_local"] = pd.to_datetime(df["event_time_local"])
    df["target_time_local"] = pd.to_datetime(df["target_time_local"])
    df["station_key"] = df["station_key"].astype(int)
    names = pd.read_csv(station_map_path)[["station_key", "station_name"]]
    names["station_key"] = names["station_key"].astype(int)
    df = df.merge(names, on="station_key", how="left")
    if df["station_name"].isna().any():
        raise KeyError("station_key missing from cluster assignment")
    stations = pd.read_csv(stations_path)
    wind = pd.read_parquet(wind_path)
    wind["event_time_local"] = pd.to_datetime(wind["event_time_local"])
    df, _ = add_spatial_features(df, stations)
    df = add_upwind_features(df, stations, wind)
    df = add_wind_direction_features(df, wind)
    keep = list(dict.fromkeys([*BASE_META_COLS, *CAUSAL_FEATURES]))
    df = df.loc[:, keep].copy()
    df["season_code"] = df["season_code"].astype(int)
    df["split"] = df["split"].astype(str)
    return df.sort_values(["station_key", "event_time_local"]).reset_index(drop=True)


DEFAULT_INPUTS = {
    "matrix": "artifacts/forecasting/feature_matrix_v2.parquet",
    "station_map": "data/clustering/station_cluster_assignment.csv",
    "stations": "data/raw/reference/stations.csv",
    "wind": "artifacts/forecasting/upwind_poc/wind_panel.parquet",
    "raw_uci": "data/raw/uci",
    "regional": "data/external/regional/regional_weather.parquet",
}


def add_sentinel_features(
    base: pd.DataFrame,
    regional: pd.DataFrame,
    beijing: pd.DataFrame | None,
) -> pd.DataFrame:
    """Join the H3a group on the origin hour t (``event_time_local``), never on t+h.

    Values come from sentinel hours ≤ t (src/regional/features.py). Row order and
    count are kept. Stored as float32 to halve memory (the trees bin anyway).
    """
    out, group = add_regional_features(
        base,
        regional,
        beijing=beijing,
        rings=SENTINEL_RINGS,
        north_wind_threshold_m_s=SENTINEL_NORTH_WIND_THRESHOLD_M_S,
    )
    if tuple(group.columns) != SENTINEL_FEATURES:
        raise RuntimeError("sentinel columns differ from SENTINEL_FEATURES")
    out[list(group.columns)] = out[list(group.columns)].astype(np.float32)
    return out


def load_base_frame_from_root(root: Path, feature_set: str = FEATURE_SET_BASE) -> pd.DataFrame:
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"feature_set must be one of {FEATURE_SETS}")
    root = Path(root)
    base = load_base_frame(
        root / DEFAULT_INPUTS["matrix"],
        root / DEFAULT_INPUTS["station_map"],
        root / DEFAULT_INPUTS["stations"],
        root / DEFAULT_INPUTS["wind"],
    )
    if feature_set == FEATURE_SET_SENTINEL:
        from src.regional.features import load_beijing_reference, load_regional_weather

        base = add_sentinel_features(
            base,
            load_regional_weather(root / DEFAULT_INPUTS["regional"]),
            load_beijing_reference(root / DEFAULT_INPUTS["raw_uci"]),
        )
    return base


def causal_features(feature_set: str) -> tuple[str, ...]:
    return CAUSAL_SENTINEL_FEATURES if feature_set == FEATURE_SET_SENTINEL else CAUSAL_FEATURES


def choose_feature_set(val_macro_f1: Mapping[str, Mapping[int, float]]) -> str:
    """FEATURE_SET_RULE over {"base": {h: val macro-F1}, "sentinel": {h: …}} (same horizons)."""
    hs_b, hs_s = set(val_macro_f1[FEATURE_SET_BASE]), set(val_macro_f1[FEATURE_SET_SENTINEL])
    if hs_b != hs_s:
        raise ValueError(f"both sets need the same horizons, got {sorted(hs_b)} vs {sorted(hs_s)}")
    base = round(float(np.mean(list(val_macro_f1[FEATURE_SET_BASE].values()))), 6)
    sent = round(float(np.mean(list(val_macro_f1[FEATURE_SET_SENTINEL].values()))), 6)
    return FEATURE_SET_SENTINEL if sent > base else FEATURE_SET_BASE


def build_horizon_frame(base: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Labels at t+h (observed_pm25_lookup), purged so the label stays in its split."""
    df = add_alert_target(base, horizon=horizon)
    keep = rows_inside_split(
        df["event_time_local"],
        df["split"],
        PUBLISHED_SPLIT_ENDS,
        label_hours=horizon,
        deadline=df["target_time_local"],
    )
    df = df.loc[keep.to_numpy()].reset_index(drop=True)
    df[LEVEL_COL] = pm25_level(df[TARGET_PM25_COL])
    tt = pd.to_datetime(df["target_time_local"])
    df["target_month"] = tt.dt.month.astype(int)
    df["target_hour"] = tt.dt.hour.astype(int)
    df["target_season_code"] = season_code_of_month(df["target_month"])
    return df


# ---------------------------------------------------------------------------
# Perfect-prog weather (observed at t+h, noised on val/test)
# ---------------------------------------------------------------------------
def relative_humidity_pct(temp_c, dew_c) -> np.ndarray:
    """Magnus approximation, same constants as src/forecasting/cdc_serve.py."""
    t = np.asarray(temp_c, dtype=float)
    td = np.asarray(dew_c, dtype=float)
    a, b = 17.625, 243.04
    with np.errstate(over="ignore", invalid="ignore"):
        rh = 100.0 * np.exp((a * td) / (b + td) - (a * t) / (b + t))
    return np.clip(rh, 0.0, 100.0)


def load_hourly_weather(raw_dir: Path) -> pd.DataFrame:
    """Hourly station weather from the raw UCI PRSA files (every hour, NaN kept)."""
    frames = []
    for path in sorted(Path(raw_dir).glob("PRSA_Data_*_20130301-20170228.csv")):
        raw = pd.read_csv(path, usecols=["year", "month", "day", "hour", "TEMP", "DEWP", "RAIN", "wd", "WSPM", "station"])
        time = pd.to_datetime(raw[["year", "month", "day", "hour"]])
        frames.append(
            pd.DataFrame(
                {
                    "station_name": raw["station"].astype(str),
                    "time": time,
                    "temperature_c": raw["TEMP"].astype(float),
                    "relative_humidity_pct": relative_humidity_pct(raw["TEMP"], raw["DEWP"]),
                    "wind_speed_m_s": raw["WSPM"].astype(float),
                    "wind_dir_deg": raw["wd"].map(WIND_DIR_TO_DEG).astype(float),
                    "rain_mm": raw["RAIN"].astype(float),
                }
            )
        )
    if not frames:
        raise FileNotFoundError(f"No PRSA_Data_*.csv under {raw_dir}")
    return pd.concat(frames, ignore_index=True)


def future_weather_table(weather: pd.DataFrame, horizon: int) -> pd.DataFrame:
    """Per (station_name, origin time t): weather at t+h plus window stats over t+1..t+h."""
    rows = []
    for station, sub in weather.groupby("station_name", sort=False):
        sub = sub.drop_duplicates("time").set_index("time").sort_index()
        grid = pd.date_range(sub.index.min(), sub.index.max(), freq="h")
        sub = sub.reindex(grid)
        # Window ending at t+h covers t+1..t+h.
        mean_ws = sub["wind_speed_m_s"].rolling(horizon, min_periods=1).mean()
        rain_sum = sub["rain_mm"].rolling(horizon, min_periods=1).sum()
        at = pd.DataFrame(
            {
                "station_name": station,
                "event_time_local": grid - pd.Timedelta(hours=horizon),
                "fut_temperature_c": sub["temperature_c"].to_numpy(),
                "fut_relative_humidity_pct": sub["relative_humidity_pct"].to_numpy(),
                "fut_wind_speed_m_s": sub["wind_speed_m_s"].to_numpy(),
                "fut_wind_dir_deg": sub["wind_dir_deg"].to_numpy(),
                "fut_wind_speed_mean": mean_ws.to_numpy(),
                "fut_rain_sum_mm": rain_sum.to_numpy(),
            }
        )
        rows.append(at)
    return pd.concat(rows, ignore_index=True)


def add_perfect_prog_weather(
    df: pd.DataFrame,
    weather: pd.DataFrame,
    horizon: int,
    *,
    noise: Mapping[str, Any] = PERFECT_PROG_NOISE,
) -> pd.DataFrame:
    """Join true weather at t+h; add the fixed noise on the noisy splits only."""
    fut = future_weather_table(weather, horizon)
    out = df.merge(fut, on=["station_name", "event_time_local"], how="left")
    rng = np.random.default_rng([int(noise["seed"]), int(horizon)])
    noisy = out["split"].isin(noise["noisy_splits"]).to_numpy()
    n = int(noisy.sum())
    if n:
        def _add(col: str, sd: float, lo: float | None = None, hi: float | None = None) -> None:
            vals = out.loc[noisy, col].to_numpy(dtype=float) + rng.normal(0.0, sd, n)
            if lo is not None or hi is not None:
                vals = np.clip(vals, lo, hi)
            out.loc[noisy, col] = vals

        _add("fut_temperature_c", noise["temperature_c_sd"])
        _add("fut_relative_humidity_pct", noise["relative_humidity_pct_sd"], 0.0, 100.0)
        _add("fut_wind_speed_m_s", noise["wind_speed_m_s_sd"], 0.0, None)
        _add("fut_wind_speed_mean", noise["wind_speed_m_s_sd"], 0.0, None)
        _add("fut_wind_dir_deg", noise["wind_dir_deg_sd"])
        out.loc[noisy, "fut_rain_sum_mm"] = out.loc[noisy, "fut_rain_sum_mm"].to_numpy(dtype=float) * np.exp(
            rng.normal(0.0, noise["rain_log_sd"], n)
        )
    rad = np.radians(out["fut_wind_dir_deg"].to_numpy(dtype=float))
    out["fut_wind_dir_sin"] = np.sin(rad)
    out["fut_wind_dir_cos"] = np.cos(rad)
    return out.drop(columns=["fut_wind_dir_deg"])


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
def model_matrix(df: pd.DataFrame, feature_cols: Sequence[str]) -> pd.DataFrame:
    missing = [c for c in feature_cols if c not in df.columns]
    if missing:
        raise KeyError(f"Missing feature columns: {missing}")
    x = df.loc[:, list(feature_cols)].copy()
    for c in HISTGB_CAT_COLS:
        if c in x.columns:
            x[c] = x[c].astype(int)
    return x


def _log_columns(feature_cols: Sequence[str]) -> list[str]:
    out = []
    for c in feature_cols:
        if c.endswith("_missing"):
            continue
        if c in _LOG_EXACT or c.startswith(_LOG_PREFIXES):
            out.append(c)
    return out


def _log1p_nonneg(a):
    return np.log1p(np.clip(a, 0.0, None))


def make_histgb(feature_cols: Sequence[str]) -> HistGradientBoostingClassifier:
    cat_idx = [list(feature_cols).index(c) for c in HISTGB_CAT_COLS if c in feature_cols]
    return HistGradientBoostingClassifier(
        **HISTGB_PARAMS,
        random_state=RANDOM_STATE,
        categorical_features=cat_idx,
    )


def make_logreg(feature_cols: Sequence[str]) -> Pipeline:
    cats = [c for c in HISTGB_CAT_COLS if c in feature_cols]
    logs = _log_columns(feature_cols)
    nums = [c for c in feature_cols if c not in cats and c not in logs]
    pre = ColumnTransformer(
        [
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), cats),
            (
                "log",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                        ("log1p", FunctionTransformer(_log1p_nonneg, feature_names_out="one-to-one")),
                        ("scale", StandardScaler()),
                    ]
                ),
                logs,
            ),
            (
                "num",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="median", add_indicator=True)),
                        ("scale", StandardScaler()),
                    ]
                ),
                nums,
            ),
        ]
    )
    return Pipeline([("pre", pre), ("clf", LogisticRegression(**LOGREG_PARAMS))])


def fit_model(name: str, x_train: pd.DataFrame, y_train: np.ndarray):
    cols = list(x_train.columns)
    if name == "hist_gradient_boosting":
        est = make_histgb(cols)
    elif name == "logistic_regression":
        est = make_logreg(cols)
    else:
        raise ValueError(name)
    return est.fit(x_train, y_train)


def full_proba(estimator, x: pd.DataFrame, n_classes: int = N_LEVELS) -> np.ndarray:
    """predict_proba with one column per class 0..n_classes−1 even if train lacked one."""
    raw = estimator.predict_proba(x)
    classes = list(getattr(estimator, "classes_", range(raw.shape[1])))
    out = np.zeros((len(x), n_classes), dtype=float)
    for j, c in enumerate(classes):
        out[:, int(c)] = raw[:, j]
    return out


def class_prior(y: np.ndarray, n_classes: int = N_LEVELS) -> np.ndarray:
    counts = np.bincount(np.asarray(y, dtype=int), minlength=n_classes).astype(float)
    counts = np.maximum(counts, 1.0)
    return counts / counts.sum()


def decide_level(proba: np.ndarray, prior: np.ndarray, alpha: float) -> np.ndarray:
    """argmax of p_k / prior_k**alpha (alpha=0 → plain argmax)."""
    return np.argmax(proba / np.power(prior, alpha)[None, :], axis=1).astype(int)


# ---------------------------------------------------------------------------
# Metrics (computed from confusion matrices so the bootstrap can reuse them)
# ---------------------------------------------------------------------------
def confusion(y_true, y_pred, n_classes: int = N_LEVELS) -> np.ndarray:
    yt = np.asarray(y_true, dtype=int)
    yp = np.asarray(y_pred, dtype=int)
    cm = np.zeros((n_classes, n_classes), dtype=np.int64)
    np.add.at(cm, (yt, yp), 1)
    return cm


def per_class_f1(cm: np.ndarray) -> np.ndarray:
    cm = np.asarray(cm, dtype=float)
    tp = np.diag(cm)
    denom = cm.sum(axis=0) + cm.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        f1 = np.where(denom > 0, 2.0 * tp / denom, 0.0)
    return f1


def macro_f1_from_cm(cm: np.ndarray) -> float:
    return float(per_class_f1(cm).mean())


def quadratic_kappa_from_cm(cm: np.ndarray) -> float:
    cm = np.asarray(cm, dtype=float)
    k = cm.shape[0]
    n = cm.sum()
    if n == 0:
        return float("nan")
    idx = np.arange(k)
    w = (idx[:, None] - idx[None, :]) ** 2 / (k - 1) ** 2
    expected = np.outer(cm.sum(axis=1), cm.sum(axis=0)) / n
    denom = (w * expected).sum()
    if denom == 0:
        return float("nan")
    return float(1.0 - (w * cm).sum() / denom)


def binary_counts(y_true, y_pred) -> tuple[int, int, int]:
    yt = np.asarray(y_true, dtype=int)
    yp = np.asarray(y_pred, dtype=int)
    return int(((yt == 1) & (yp == 1)).sum()), int(((yt == 0) & (yp == 1)).sum()), int(((yt == 1) & (yp == 0)).sum())


def f1_from_counts(tp: float, fp: float, fn: float) -> float:
    denom = 2 * tp + fp + fn
    return float(2 * tp / denom) if denom > 0 else 0.0


def brier(y_true, proba) -> float:
    y = np.asarray(y_true, dtype=float)
    p = np.asarray(proba, dtype=float)
    return float(np.mean((p - y) ** 2)) if len(y) else float("nan")


def level_metrics(
    y_level,
    pred_level,
    *,
    p_red=None,
    pred_alert=None,
) -> dict[str, Any]:
    """Macro-F1, quadratic kappa, per-class F1, Đỏ precision/recall/F1, Brier for Đỏ, binary alert F1."""
    yl = np.asarray(y_level, dtype=int)
    pl = np.asarray(pred_level, dtype=int)
    cm = confusion(yl, pl)
    f1s = per_class_f1(cm)
    tp = cm[RED_LEVEL, RED_LEVEL]
    pred_red = cm[:, RED_LEVEL].sum()
    true_red = cm[RED_LEVEL, :].sum()
    out: dict[str, Any] = {
        "n": int(len(yl)),
        "share_red": float((yl == RED_LEVEL).mean()) if len(yl) else float("nan"),
        "accuracy": float(np.trace(cm) / cm.sum()) if cm.sum() else float("nan"),
        "macro_f1": float(f1s.mean()),
        "kappa_qw": quadratic_kappa_from_cm(cm),
        **{f"f1_level_{k}": float(f1s[k]) for k in range(N_LEVELS)},
        "precision_red": float(tp / pred_red) if pred_red else 0.0,
        "recall_red": float(tp / true_red) if true_red else 0.0,
        "f1_red": float(f1s[RED_LEVEL]),
        "brier_red": brier(yl == RED_LEVEL, p_red) if p_red is not None else float("nan"),
    }
    y_alert = (yl == RED_LEVEL).astype(int)
    if pred_alert is not None:
        a_tp, a_fp, a_fn = binary_counts(y_alert, pred_alert)
        out["alert_precision"] = float(a_tp / (a_tp + a_fp)) if (a_tp + a_fp) else 0.0
        out["alert_recall"] = float(a_tp / (a_tp + a_fn)) if (a_tp + a_fn) else 0.0
        out["alert_f1"] = f1_from_counts(a_tp, a_fp, a_fn)
    return out


def tune_cut(y_true, score, grid: Sequence[float]) -> tuple[float, float]:
    """Cut with the best F1 of ``score >= cut``. Ties → the cut nearest the grid centre."""
    y = np.asarray(y_true, dtype=int)
    s = np.asarray(score, dtype=float)
    centre = float(np.median(grid))
    best_key: tuple[float, float] | None = None
    best = (float("nan"), float("nan"))
    for cut in grid:
        pred = np.where(np.isfinite(s), s >= cut, False).astype(int)
        f1 = f1_from_counts(*binary_counts(y, pred))
        key = (round(f1, 6), -abs(float(cut) - centre))
        if best_key is None or key > best_key:
            best_key, best = key, (float(cut), f1)
    return best


def reliability_table(y_true, proba, bins: Sequence[float] = CALIBRATION_BINS) -> pd.DataFrame:
    y = np.asarray(y_true, dtype=float)
    p = np.asarray(proba, dtype=float)
    edges = np.asarray(bins, dtype=float)
    idx = np.clip(np.digitize(p, edges[1:-1], right=False), 0, len(edges) - 2)
    rows = []
    for b in range(len(edges) - 1):
        sel = idx == b
        rows.append(
            {
                "bin_lo": float(edges[b]),
                "bin_hi": float(edges[b + 1]),
                "n": int(sel.sum()),
                "mean_p": float(p[sel].mean()) if sel.any() else float("nan"),
                "observed_rate": float(y[sel].mean()) if sel.any() else float("nan"),
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Baselines (fitted on train labels only)
# ---------------------------------------------------------------------------
@dataclass
class BaselineOutput:
    name: str
    pred_level: np.ndarray
    p_red: np.ndarray | None  # a probability of Đỏ when the baseline has one
    alert_score: np.ndarray  # higher → more likely Đỏ; the binary cut is tuned on val
    score_kind: str  # "pm" (µg/m³) or "proba"
    params: dict[str, Any] = field(default_factory=dict)


def _lookup(df: pd.DataFrame, table: pd.Series, keys: Sequence[str]) -> np.ndarray:
    idx = pd.MultiIndex.from_frame(df.loc[:, list(keys)].astype(int))
    return np.array(table.reindex(idx).to_numpy(dtype=float), dtype=float, copy=True)


def baseline_outputs(df: pd.DataFrame) -> dict[str, BaselineOutput]:
    """Persistence, 24 h mean, climatology mode, same-hour-same-season mean.

    Climatology and the seasonal mean are keyed on the target hour (station ×
    month/season × hour of t+h), from train rows only.
    """
    train = df["split"].eq("train").to_numpy()
    out: dict[str, BaselineOutput] = {}

    pm_t = df["pm25_ug_m3"].to_numpy(dtype=float)
    out["persistence"] = BaselineOutput(
        "persistence", pm25_level(pm_t), (pm_t >= ALERT_THRESHOLD).astype(float), pm_t, "pm", {"rule": "level of PM2.5(t)"}
    )
    roll = df["pm25_roll_mean_24"].to_numpy(dtype=float)
    out["recent_mean_24h"] = BaselineOutput(
        "recent_mean_24h", pm25_level(roll), (roll >= ALERT_THRESHOLD).astype(float), roll, "pm", {"rule": "level of mean PM2.5 over t−23..t"}
    )

    tr = df.loc[train]
    keys_clim = ["station_key", "target_month", "target_hour"]
    counts = tr.groupby(keys_clim)[LEVEL_COL].value_counts().unstack(fill_value=0)
    counts = counts.reindex(columns=range(N_LEVELS), fill_value=0)
    # Mode; ties → the lower (cleaner) class.
    mode = counts.idxmax(axis=1)
    red_rate = counts[RED_LEVEL] / counts.sum(axis=1)
    station_mode = tr.groupby("station_key")[LEVEL_COL].agg(lambda s: int(s.value_counts().sort_index().idxmax()))
    clim_level = _lookup(df, mode, keys_clim)
    miss = ~np.isfinite(clim_level)
    if miss.any():
        clim_level[miss] = df.loc[miss, "station_key"].map(station_mode).to_numpy(dtype=float)
    clim_red = _lookup(df, red_rate, keys_clim).astype(float)
    clim_red = np.where(np.isfinite(clim_red), clim_red, float((tr[LEVEL_COL] == RED_LEVEL).mean()))
    out["climatology"] = BaselineOutput(
        "climatology",
        clim_level.astype(int),
        clim_red,
        clim_red,
        "proba",
        {"rule": "most frequent train class by station × month(t+h) × hour(t+h)", "missing_cells": int(miss.sum())},
    )

    keys_seas = ["station_key", "target_season_code", "target_hour"]
    mean_pm = tr.groupby(keys_seas)[TARGET_PM25_COL].mean()
    seas = _lookup(df, mean_pm, keys_seas).astype(float)
    seas = np.where(np.isfinite(seas), seas, float(tr[TARGET_PM25_COL].mean()))
    out["seasonal_hour_mean"] = BaselineOutput(
        "seasonal_hour_mean",
        pm25_level(seas),
        (seas >= ALERT_THRESHOLD).astype(float),
        seas,
        "pm",
        {"rule": "level of train mean PM2.5 by station × season(t+h) × hour(t+h)"},
    )
    return out


# ---------------------------------------------------------------------------
# Selection helpers
# ---------------------------------------------------------------------------
def choose_alpha(y_val, proba_val, prior) -> tuple[float, list[dict[str, float]]]:
    scores = []
    for a in DECISION_ALPHA_GRID:
        cm = confusion(y_val, decide_level(proba_val, prior, a))
        scores.append({"alpha": float(a), "macro_f1": macro_f1_from_cm(cm), "kappa_qw": quadratic_kappa_from_cm(cm)})
    best = max(scores, key=lambda r: (round(r["macro_f1"], 6), round(r["kappa_qw"], 6), -r["alpha"]))
    return float(best["alpha"]), scores


def choose_model(val_scores: Mapping[str, Mapping[str, float]]) -> str:
    """MODEL_SELECTION_RULE over {model_name: {macro_f1, kappa_qw}} (validation)."""
    order = {name: i for i, name in enumerate(MODEL_NAMES)}
    return max(
        val_scores,
        key=lambda m: (round(val_scores[m]["macro_f1"], 6), round(val_scores[m]["kappa_qw"], 6), -order.get(m, 99)),
    )


def choose_best(val_scores: Mapping[str, float], order: Sequence[str]) -> str:
    """Highest validation score; ties → earlier in ``order``."""
    rank = {name: i for i, name in enumerate(order)}
    return max(val_scores, key=lambda m: (round(val_scores[m], 6), -rank.get(m, 99)))


# ---------------------------------------------------------------------------
# Paired block bootstrap on test
# ---------------------------------------------------------------------------
def block_ids(times, *, start: str = TEST_START, block_days: int = BOOTSTRAP_BLOCK_DAYS) -> np.ndarray:
    ts = pd.to_datetime(pd.Series(times)).dt.normalize()
    days = (ts - pd.Timestamp(start).normalize()).dt.days.to_numpy()
    return (days // block_days).astype(int)


def _block_confusions(blocks: np.ndarray, y, pred, n_classes: int) -> np.ndarray:
    uniq, inv = np.unique(blocks, return_inverse=True)
    out = np.zeros((len(uniq), n_classes, n_classes), dtype=np.int64)
    np.add.at(out, (inv, np.asarray(y, dtype=int), np.asarray(pred, dtype=int)), 1)
    return out


def bootstrap_level_deltas(
    blocks: np.ndarray,
    y_level,
    pred_a,
    pred_b,
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, dict[str, float]]:
    """Paired block bootstrap of A − B for macro-F1, quadratic kappa and Đỏ F1."""
    ca = _block_confusions(blocks, y_level, pred_a, N_LEVELS)
    cb = _block_confusions(blocks, y_level, pred_b, N_LEVELS)
    rng = np.random.default_rng(seed)
    nb = ca.shape[0]
    deltas = {"macro_f1": [], "kappa_qw": [], "f1_red": []}
    for _ in range(reps):
        pick = rng.integers(0, nb, nb)
        ma, mb = ca[pick].sum(axis=0), cb[pick].sum(axis=0)
        deltas["macro_f1"].append(macro_f1_from_cm(ma) - macro_f1_from_cm(mb))
        deltas["kappa_qw"].append(quadratic_kappa_from_cm(ma) - quadratic_kappa_from_cm(mb))
        deltas["f1_red"].append(per_class_f1(ma)[RED_LEVEL] - per_class_f1(mb)[RED_LEVEL])
    full_a, full_b = ca.sum(axis=0), cb.sum(axis=0)
    point = {
        "macro_f1": macro_f1_from_cm(full_a) - macro_f1_from_cm(full_b),
        "kappa_qw": quadratic_kappa_from_cm(full_a) - quadratic_kappa_from_cm(full_b),
        "f1_red": per_class_f1(full_a)[RED_LEVEL] - per_class_f1(full_b)[RED_LEVEL],
    }
    return {
        k: {
            "delta": float(point[k]),
            "ci_lo": float(np.percentile(v, 2.5)),
            "ci_hi": float(np.percentile(v, 97.5)),
            "n_blocks": int(nb),
        }
        for k, v in deltas.items()
    }


def bootstrap_f1_gap(
    blocks: np.ndarray,
    y_true,
    pred_a,
    pred_b,
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, float]:
    """Paired block bootstrap of binary F1(A) − F1(B)."""
    ca = _block_confusions(blocks, y_true, pred_a, 2)
    cb = _block_confusions(blocks, y_true, pred_b, 2)
    rng = np.random.default_rng(seed)
    nb = ca.shape[0]

    def _f1(cm):
        return f1_from_counts(cm[1, 1], cm[0, 1], cm[1, 0])

    gaps = np.empty(reps)
    for r in range(reps):
        pick = rng.integers(0, nb, nb)
        gaps[r] = _f1(ca[pick].sum(axis=0)) - _f1(cb[pick].sum(axis=0))
    return {
        "gap": _f1(ca.sum(axis=0)) - _f1(cb.sum(axis=0)),
        "ci_lo": float(np.percentile(gaps, 2.5)),
        "ci_hi": float(np.percentile(gaps, 97.5)),
        "n_blocks": int(nb),
    }


def bootstrap_change_acc_delta(
    blocks: np.ndarray,
    y_level,
    current_level,
    pred_a,
    pred_b,
    *,
    reps: int = BOOTSTRAP_REPS,
    seed: int = BOOTSTRAP_SEED,
) -> dict[str, float]:
    """Paired block bootstrap of A − B for accuracy on "giờ đổi mức" (level(t+h) ≠ level(t))."""
    y = np.asarray(y_level, dtype=int)
    change = y != np.asarray(current_level, dtype=int)
    uniq, inv = np.unique(blocks, return_inverse=True)
    nb = len(uniq)
    n_ch = np.bincount(inv, weights=change.astype(float), minlength=nb)
    ok_a = np.bincount(inv, weights=(change & (np.asarray(pred_a, dtype=int) == y)).astype(float), minlength=nb)
    ok_b = np.bincount(inv, weights=(change & (np.asarray(pred_b, dtype=int) == y)).astype(float), minlength=nb)
    rng = np.random.default_rng(seed)
    out = np.empty(reps)
    for r in range(reps):
        pick = rng.integers(0, nb, nb)
        n = n_ch[pick].sum()
        out[r] = (ok_a[pick].sum() - ok_b[pick].sum()) / n if n else np.nan
    n_all = n_ch.sum()
    return {
        "delta": float((ok_a.sum() - ok_b.sum()) / n_all) if n_all else float("nan"),
        "ci_lo": float(np.nanpercentile(out, 2.5)),
        "ci_hi": float(np.nanpercentile(out, 97.5)),
        "n_blocks": int(nb),
    }


def gap_end_horizon(curve: pd.DataFrame, lo_col: str = "gap_ci_lo") -> int | None:
    """GAP_END_RULE on a curve sorted by horizon. None when the gap never ends."""
    for _, row in curve.sort_values("horizon_h").iterrows():
        if not (float(row[lo_col]) > 0.0):
            return int(row["horizon_h"])
    return None



# ---------------------------------------------------------------------------
# "Giờ đổi mức" and the 24-hour strip
# ---------------------------------------------------------------------------
def change_hour_scores(y_level, pred_level, current_level) -> dict[str, float]:
    """Accuracy on hours whose level at t+h differs from the level at t ("giờ đổi mức"),
    and on the other hours. Persistence predicts the level at t, so it scores 0 on
    change hours and 1 on the others by construction."""
    y = np.asarray(y_level, dtype=int)
    p = np.asarray(pred_level, dtype=int)
    cur = np.asarray(current_level, dtype=int)
    change = y != cur
    n_change, n_stay = int(change.sum()), int((~change).sum())
    return {
        "n_change": n_change,
        "share_change": float(change.mean()) if len(y) else float("nan"),
        "acc_change": float((p[change] == y[change]).mean()) if n_change else float("nan"),
        "acc_stay": float((p[~change] == y[~change]).mean()) if n_stay else float("nan"),
    }


def smooth_horizon_probas(probas: Mapping[int, np.ndarray]) -> dict[int, np.ndarray]:
    """Row-wise mean of the level probabilities at h and its neighbours in the sorted
    horizon list (one neighbour at the ends). Row i of every output reads row i of the
    inputs only: one station, one origin hour."""
    hs = sorted(int(h) for h in probas)
    arrays = {h: np.asarray(probas[h], dtype=float) for h in hs}
    shapes = {a.shape for a in arrays.values()}
    if len(shapes) != 1:
        raise ValueError(f"all horizons need the same rows × levels, got {sorted(shapes)}")
    out: dict[int, np.ndarray] = {}
    for i, h in enumerate(hs):
        nb = [hs[j] for j in (i - 1, i, i + 1) if 0 <= j < len(hs)]
        out[h] = np.mean(np.stack([arrays[k] for k in nb]), axis=0)
    return out


def choose_strip_variant(val_macro_f1: Mapping[str, Mapping[int, float]]) -> str:
    """SMOOTHING_RULE over {"raw": {h: val macro-F1}, "smoothed": {h: …}}."""
    raw = round(float(np.mean(list(val_macro_f1["raw"].values()))), 6)
    smooth = round(float(np.mean(list(val_macro_f1["smoothed"].values()))), 6)
    return "smoothed" if smooth > raw else "raw"


def strip_switches(levels: np.ndarray) -> np.ndarray:
    """Number of colour changes along each row of a (rows × horizons) level strip."""
    lv = np.asarray(levels)
    if lv.ndim != 2 or lv.shape[1] < 2:
        return np.zeros(len(lv), dtype=int)
    return (np.diff(lv, axis=1) != 0).sum(axis=1)
