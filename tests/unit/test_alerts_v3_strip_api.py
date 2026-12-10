"""dashboard/api/app/v3_strip.py: horizons, default origin rule, next24 cells, per-horizon counts.

Loaded from its file path: no FastAPI, no database.
"""

from __future__ import annotations

import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from src.classification.multi_horizon import MAIN_HORIZONS
from src.classification.persist_v3 import HORIZONS_BY_MODEL, MODEL_HORIZONS

_PATH = Path(__file__).resolve().parents[2] / "dashboard" / "api" / "app" / "v3_strip.py"
_spec = importlib.util.spec_from_file_location("v3_strip", _PATH)
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)


def test_api_horizons_match_the_models():
    assert vs.STRIP_HORIZONS == MAIN_HORIZONS == HORIZONS_BY_MODEL[MODEL_HORIZONS]
    assert vs.V3_HORIZONS == (1, 3, 6, 9, 12, 15, 18, 21, 24)
    assert vs.horizons_text() == "1, 3, 6, 9, 12, 15, 18, 21, 24"


def test_display_variant_and_bootstrap_mode():
    assert vs.display_variant({}) == "raw"
    assert vs.display_variant({"strip": {"display_variant": "smoothed"}}) == "smoothed"
    assert vs.display_variant({"strip": {"display_variant": "nonsense"}}) == "raw"
    assert vs.bootstrap_mode("raw", "macro_f1") == "causal"
    assert vs.bootstrap_mode("smoothed", "macro_f1") == "causal_smoothed"
    assert vs.bootstrap_mode("smoothed", "alert_f1") == "causal"  # the binary alert is never smoothed


def test_default_origin_is_the_lower_median_by_time():
    t0 = datetime(2016, 10, 1, 0)
    times = [t0 + timedelta(hours=h) for h in (9, 1, 5, 3)]
    assert vs.default_origin(times) == t0 + timedelta(hours=3)
    assert vs.default_origin([t0]) == t0
    assert vs.default_origin([]) is None


def _row(h: int, **kw):
    t0 = datetime(2016, 10, 1, 8)
    base = {
        "horizon_h": h,
        "target_time_local": t0 + timedelta(hours=h),
        "pred_level": 2,
        "pred_level_raw": 2,
        "y_level": 1,
        "y_pm25_target": 60.0,
        "p_level_0": 0.1,
        "p_level_1": 0.2,
        "p_level_2": 0.6,
        "p_level_3": 0.1,
        "has_explanation": True,
    }
    return {**base, **kw}


def test_strip_cells_shape_and_missing_horizons():
    cells = vs.strip_cells([_row(24), _row(3, has_explanation=False)])
    assert [c["horizon_h"] for c in cells] == list(vs.STRIP_HORIZONS)
    assert cells[0]["available"] and not cells[0]["has_explanation"]
    assert cells[0]["p_level"] == [0.1, 0.2, 0.6, 0.1]
    assert cells[-1]["available"] and cells[-1]["has_explanation"]
    assert [c["available"] for c in cells[1:-1]] == [False] * 6
    assert set(cells[1]) == {"horizon_h", "available"}


def test_per_horizon_counts_change_hours():
    rows = [
        # horizon, actual, model, persistence (= level at t), count
        {"horizon_h": 3, "y_level": 1, "pred_level": 1, "persistence_level": 1, "n": 6},  # stay, both right
        {"horizon_h": 3, "y_level": 2, "pred_level": 2, "persistence_level": 1, "n": 3},  # change, model right
        {"horizon_h": 3, "y_level": 2, "pred_level": 1, "persistence_level": 1, "n": 1},  # change, both wrong
        {"horizon_h": 6, "y_level": 0, "pred_level": None, "persistence_level": 0, "n": 5},  # ignored
    ]
    d = vs.per_horizon_counts(rows)
    assert set(d) == {3}
    h3 = d[3]
    assert h3["n"] == 10 and h3["n_change"] == 4
    assert h3["share_change"] == pytest.approx(0.4)
    assert h3["acc_change_model"] == pytest.approx(0.75)
    assert h3["acc_change_persistence"] == 0.0
    assert h3["acc_stay_model"] == 1.0 and h3["acc_stay_persistence"] == 1.0
    assert h3["cm_model"][2][2] == 3 and h3["cm_persistence"][2][1] == 4


def test_curve_modes_match_the_training_script_and_the_product_line_follows_the_lock():
    from src.classification import multi_horizon as mh

    assert vs.CURVE_MODE_BASE == mh.MODE_CAUSAL
    assert vs.CURVE_MODE_SENTINEL == mh.MODE_CAUSAL_SENTINEL
    assert vs.CURVE_MODE_ASSUMED == mh.MODE_PERFECT_PROG
    assert "giả định" in vs.CURVE_LINE_LABEL_VI[vs.CURVE_MODE_ASSUMED].lower()
    both = ("causal", "causal_sentinel", "perfect_prog")
    assert vs.product_curve_mode({"feature_set": "sentinel"}, both) == "causal_sentinel"
    assert vs.product_curve_mode({"feature_set": "sentinel"}, ("causal",)) == "causal"
    assert vs.product_curve_mode({}, both) == "causal"


def test_gap_end_is_computed_per_line():
    pts = [
        {"mode": "causal", "horizon_h": 3, "gap_positive": True},
        {"mode": "causal", "horizon_h": 18, "gap_positive": False},
        {"mode": "causal_sentinel", "horizon_h": 3, "gap_positive": True},
        {"mode": "causal_sentinel", "horizon_h": 18, "gap_positive": True},
    ]
    assert vs.gap_end(pts, "causal") == 18
    assert vs.gap_end(pts, "causal_sentinel") is None
