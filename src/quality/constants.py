"""H1 constants: paths, virtual-station setup, detector rules, injection plan.

Order of work (binding, plan §1.4):
1. Everything in this file above the "FROZEN" block was written before any
   detector count was computed on validation.
2. ``scripts/run_quality_monitor.py --stage fit`` applies THRESHOLD_RULE on
   clean validation and writes artifacts/quality/threshold_selection.json.
3. The values it picked were copied into FROZEN_THRESHOLDS below BEFORE any
   test-period number (clean or injected) was computed. ``flag``, ``inject``
   and ``evaluate`` refuse to run while FROZEN_THRESHOLDS is None or differs
   from the selection file.
Injected faults, the test half-year and 2016-12-20 were not used to choose
anything in this file.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
UCI_DIR = ROOT / "data" / "raw" / "uci"
STATION_MAP = ROOT / "data" / "clustering" / "station_cluster_assignment.csv"
STATIONS_CSV = ROOT / "data" / "raw" / "reference" / "stations.csv"
MATRIX = ROOT / "artifacts" / "forecasting" / "feature_matrix_v2.parquet"
PREDICTIONS_OLD = ROOT / "artifacts" / "classification" / "predictions.parquet"
OLD_MODEL = ROOT / "models" / "pm25_alert" / "model.joblib"
WIND_PANEL = ROOT / "artifacts" / "forecasting" / "upwind_poc" / "wind_panel.parquet"
FLIP_BUNDLE = ROOT / "models" / "pm25_alert_v3_flip" / "flip_bundle.joblib"

OUT = ROOT / "artifacts" / "quality"
FIG = OUT / "figures"
BLIND = OUT / "blind_review"
MODEL_DIR = ROOT / "models" / "quality"
VIRTUAL_MODEL = MODEL_DIR / "virtual_station.joblib"
HOURLY_PANEL_CACHE = OUT / "hourly_panel_cache.parquet"
SCORED_CACHE = OUT / "scored_panel_cache.parquet"
SELECTION_JSON = OUT / "threshold_selection.json"

PANEL_START = "2013-03-01 00:00:00"
PANEL_END = "2017-02-28 23:00:00"

RANDOM_STATE = 42

# ---------------------------------------------------------------------------
# Virtual station (plan §3.1)
# ---------------------------------------------------------------------------
VIRTUAL_METHODS = ("idw3", "median3", "histgb", "mlp")
VIRTUAL_PICK_RULE = (
    "Lowest pooled validation MAE of log1p(PM2.5) over station-hours with an "
    "observed reading; ties go to the earlier (simpler) method in VIRTUAL_METHODS. "
    "Learned methods are fit on train only, one model per station."
)
# Fixed a priori, not searched: a moderate GBM and a small two-layer MLP.
HISTGB_PARAMS = {
    "loss": "squared_error",
    "learning_rate": 0.06,
    "max_iter": 300,
    "max_leaf_nodes": 31,
    "min_samples_leaf": 50,
    "l2_regularization": 1.0,
    "early_stopping": False,
    "random_state": RANDOM_STATE,
}
MLP_PARAMS = {
    "hidden_layer_sizes": (64, 32),
    "activation": "relu",
    "alpha": 1e-3,
    "batch_size": 256,
    "learning_rate_init": 1e-3,
    "max_iter": 200,
    "early_stopping": True,
    "validation_fraction": 0.1,
    "n_iter_no_change": 10,
    "random_state": RANDOM_STATE,
}
MAD_TO_SD = 1.4826  # scale = 1.4826 * MAD, a robust standard deviation
SCALE_FLOOR = 0.05  # log units; guards against a degenerate station-season MAD

# ---------------------------------------------------------------------------
# Detectors (plan §3.2)
# ---------------------------------------------------------------------------
ALARM_CODES = ("SPIKE_DROP", "SPIKE_UP", "STUCK", "DRIFT")
SOFT_CODES = ("PM25_GT_PM10",)

# Budget: on clean validation (2016-01..06, 12 stations x 6 months = 72
# station-months) each alarm detector may raise at most its share of
# ~1 alarm episode per station per month. An episode is a run of consecutive
# flagged hours at one station (gap 0). Real faults in validation count
# against the budget, so it is conservative.
BUDGET_EPISODES_PER_STATION_MONTH = 1.0
BUDGET_SHARE = {
    "SPIKE_DROP": 0.25,
    "SPIKE_UP": 0.25,
    "STUCK": 0.20,
    "DRIFT": 0.30,
}

# Pre-declared grids. The tuned parameter of each detector is the most
# sensitive grid value whose validation episodes stay within its share.
# If no value fits, the least sensitive value is taken and the overrun is
# reported (THRESHOLD_FALLBACK).
GRID_K_DROP = (3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0, 10.0, 12.0, 15.0)
GRID_K_UP = (3.0, 3.5, 4.0, 4.5, 5.0, 6.0, 7.0, 8.0, 10.0, 12.0, 15.0)
GRID_STUCK_L = (3, 4, 5, 6, 8, 10, 12, 16, 24, 36, 48)
GRID_CUSUM_H = (5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 60.0, 80.0, 100.0, 150.0, 200.0, 300.0, 500.0)
THRESHOLD_FALLBACK = "least_sensitive_grid_value"

# Secondary parameters, fixed a priori (not tuned on anything):
# - SPIKE_MIN_GAP_UG: a spike flag also needs |obs - virtual| >= 20 µg/m³.
#   Below that, log residuals at clean-air levels are noise, and a gap that
#   small cannot carry a reading across the 115 µg/m³ alert line from below 95.
SPIKE_MIN_GAP_UG = 20.0
# - STUCK_TOL_UG: plan §3.2, "same value" = every reading of the run within a
#   1 µg/m³ band.
STUCK_TOL_UG = 1.0
# - STUCK_OTHERS_RANGE_UG (X): the median of the other stations must move by at
#   least this much over the same run. Same 20 µg/m³ as the spike gap: a flat
#   reading is only suspicious when the city around it moved by more.
STUCK_OTHERS_RANGE_UG = 20.0
# - CUSUM_K (k_c) = 0.5: textbook reference value for detecting a sustained
#   shift of one robust SD (Page 1954; Montgomery, Statistical Quality Control).
CUSUM_K = 0.5
# - CUSUM_CLIP: z is clipped to ±4 before it enters the CUSUM (Huber-type), so a
#   single spike cannot by itself become a drift alarm.
CUSUM_CLIP = 4.0
# - CUSUM_CAP_FACTOR: the statistic is capped at 1.5 * h_c, so after a real
#   shift ends the alarm clears within about h_c / k_c hours.
CUSUM_CAP_FACTOR = 1.5
# - PM25_GT_PM10_MARGIN_UG: soft flag when PM2.5 exceeds PM10 by >= 10 µg/m³
#   (two different instruments; small inversions are routine). Display only.
PM25_GT_PM10_MARGIN_UG = 10.0

# Plan §3.2 asks for SPIKE_DROP OR suspect_spatiotemporal_causal in causal
# mode. Rule fixed with the budget: the frozen causal flag is OR-ed in only if
# on clean validation the OR-ed SPIKE_DROP still fits the SPIKE_DROP share at
# some grid value. Otherwise it stays a reported column (``st_causal``), not
# an alarm.
OR_FROZEN_CAUSAL_IF_WITHIN_SHARE = True

THRESHOLD_RULE = (
    "Clean validation 2016-01..06, causal mode. Budget ~1 alarm episode per "
    "station-month split as SPIKE_DROP 0.25, SPIKE_UP 0.25, STUCK 0.20, "
    "DRIFT 0.30 (x 72 station-months). For each detector take the most "
    "sensitive grid value whose validation episodes <= its share; if none fits, "
    "the least sensitive grid value. Secondary parameters fixed a priori."
)

# ---------------------------------------------------------------------------
# FROZEN thresholds: copied from threshold_selection.json after `--stage fit`
# and before any test-period number. None means: not frozen yet.
# ---------------------------------------------------------------------------
# Frozen 2026-12-10 from threshold_selection.json (validation counts, causal,
# 72 station-months): SPIKE_DROP k=12 -> 13 episodes (share 18);
# SPIKE_UP k=12 -> 7 (share 18); STUCK L=4 -> 14 (share 14.4);
# DRIFT h=500 -> 16 (share 21.6). The frozen causal spatiotemporal flag alone
# has 71 validation episodes, above the SPIKE_DROP share at every k, so it is
# not OR-ed in (kept as a reported column). Union: 50 episodes (0.69 per
# station-month), 1,388 alarm hours of 51,343 observed. No test-period number
# had been computed when these were written.
FROZEN_THRESHOLDS: dict | None = {
    "k_drop": 12.0,
    "k_up": 12.0,
    "stuck_hours": 4,
    "cusum_h": 500.0,
    "or_frozen_causal": False,
}

# ---------------------------------------------------------------------------
# Injection (plan §3.4.1) — test half-year only, seeded
# ---------------------------------------------------------------------------
INJECT_SEED = 1422
INJECT_REPLICATES = 20
INJECT_START = "2016-07-01 00:00:00"
INJECT_END = "2016-12-31 23:00:00"
# Per replicate. Expected faulty hours ~ 30 + 30 + 135 + 204 + 96 ≈ 495 of
# 52,992 test station-hours (~0.93%).
INJECT_COUNTS = {"DROP": 15, "SPIKE": 15, "STUCK": 5, "DRIFT": 1, "NOISE": 2}
INJECT_HOURS = {
    "DROP": (1, 3),
    "SPIKE": (1, 3),
    "STUCK": (6, 48),
    "DRIFT": (3 * 24, 14 * 24),
    "NOISE": (24, 72),
}
INJECT_DROP_VALUE = 3.0
INJECT_SPIKE_FACTOR = (3.0, 5.0)
INJECT_DRIFT_FRACTION = (0.20, 0.50)  # final relative offset, sign random
INJECT_NOISE_MULTIPLIER = 3.0  # x robust SD of the station's hour-to-hour log change on train
INJECT_BUFFER_HOURS = 24  # gap between two faults at the same station
FAULT_TYPES = tuple(INJECT_COUNTS)
DESIGNED_FAULTS = ("DROP", "SPIKE", "STUCK", "DRIFT")
UNSEEN_FAULTS = ("NOISE",)

EVAL_SPLIT_MONTHS = 6
N_STATIONS = 12
