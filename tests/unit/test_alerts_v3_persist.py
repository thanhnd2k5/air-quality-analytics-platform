"""persist_v3: frame building, p_alert from P(switch), schema. No database, no artifacts."""

from __future__ import annotations

import csv
import io
import re

import numpy as np
import pandas as pd
import pytest

from src.classification.multi_horizon import pm25_level as mh_pm25_level
from src.classification.persist_v3 import (
    EXPLAIN_COLUMNS,
    EXPLAIN_DDL,
    GRAIN,
    MODEL_FLIP,
    MODEL_HORIZONS,
    MODEL_V1,
    PREDICTION_COLUMNS,
    PREDICTION_DDL,
    build_explanation_frame,
    build_horizon_frame,
    build_one_hour_frames,
    check_grain,
    flip_alert_cut,
    flip_decision,
    p_alert_from_switch,
    pm25_level,
)

TAU_UP, TAU_DOWN = 0.5, 0.6


def _flip_frame() -> pd.DataFrame:
    """Four origins of one station: two below 115, two at or above."""
    t0 = pd.Timestamp("2016-07-01 00:00")
    pm = np.array([20.0, 110.0, 115.0, 300.0])
    s_t = (pm >= 115).astype("int8")
    p_switch = np.array([0.10, 0.70, 0.65, 0.05])
    pred = flip_decision(p_switch, s_t, TAU_UP, TAU_DOWN)
    return pd.DataFrame(
        {
            "station_key": np.int32(3),
            "event_time_local": [t0 + pd.Timedelta(hours=i) for i in range(4)],
            "target_time_local": [t0 + pd.Timedelta(hours=i + 1) for i in range(4)],
            "split": "test",
            "pm25_ug_m3": pm,
            "s_t": s_t,
            "y_alert": np.array([0, 1, 0, 1], dtype="int8"),
            "pred": pred.astype("int8"),
            "p_switch": p_switch,
            "pred_old": np.array([0, 0, 1, 1], dtype="int8"),
            "proba_old": np.array([0.01, 0.40, 0.80, 0.99]),
            "model_version": "v3_flip",
            "horizon_h": np.int8(1),
        }
    )


def _targets(df: pd.DataFrame, drop_last: bool = False) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "station_key": df["station_key"].astype("int64"),
            "event_time_local": df["event_time_local"],
            "y_pm25_target": [30.0, 120.0, 80.0, 200.0],
        }
    )
    return out.iloc[:-1] if drop_last else out


def _one_hour(**kw) -> pd.DataFrame:
    flip = _flip_frame()
    return build_one_hour_frames(
        flip,
        kw.pop("targets", _targets(flip)),
        tau_up=TAU_UP,
        tau_down=TAU_DOWN,
        flip_family="hist_gradient_boosting",
        v1_cutoff=0.5,
        **kw,
    )


# --------------------------------------------------------------------------
# p_alert from P(switch)
# --------------------------------------------------------------------------
def test_p_alert_is_p_switch_below_and_complement_above():
    p = np.array([0.2, 0.2, 0.9, 0.9])
    s = np.array([0, 1, 0, 1])
    np.testing.assert_allclose(p_alert_from_switch(p, s), [0.2, 0.8, 0.9, 0.1])


def test_p_alert_rejects_bad_state_or_shape():
    with pytest.raises(ValueError):
        p_alert_from_switch([0.1, 0.2], [0, 2])
    with pytest.raises(ValueError):
        p_alert_from_switch([0.1, 0.2], [0])


def test_flip_decision_and_cut_agree_on_p_alert():
    rng = np.random.default_rng(0)
    p = rng.uniform(0, 1, 2_000)
    s = rng.integers(0, 2, 2_000)
    pred = flip_decision(p, s, TAU_UP, TAU_DOWN)
    pa = p_alert_from_switch(p, s)
    cut = flip_alert_cut(s, TAU_UP, TAU_DOWN)
    # Below 115: alert when p_alert ≥ τ_up. At/above: keep the alert while p_alert > 1 − τ_down.
    expected = np.where(s == 0, pa >= cut, pa > cut).astype(int)
    np.testing.assert_array_equal(pred, expected)
    np.testing.assert_allclose(np.unique(cut), sorted({TAU_UP, 1 - TAU_DOWN}))


def test_pm25_level_matches_multi_horizon():
    v = [0, 34.9, 35, 74.99, 75, 114.9, 115, 500, np.nan]
    np.testing.assert_array_equal(pm25_level(v), mh_pm25_level(v))
    np.testing.assert_array_equal(pm25_level(v), [0, 0, 1, 1, 2, 2, 3, 3, -1])


# --------------------------------------------------------------------------
# 1 h frames (v1_locked + v3_flip)
# --------------------------------------------------------------------------
def test_one_hour_frames_schema_and_versions():
    out = _one_hour()
    assert tuple(out.columns) == PREDICTION_COLUMNS
    assert len(out) == 8
    assert out["model_version"].value_counts().to_dict() == {MODEL_V1: 4, MODEL_FLIP: 4}
    assert out["horizon_h"].eq(1).all()
    check_grain(out)
    # 1 h rows have no level forecast, but keep the observed level of PM2.5(t+1) and s_t.
    assert out["pred_level"].isna().all()
    assert out[[f"p_level_{k}" for k in range(4)]].isna().all().all()
    assert out["y_level"].tolist() == [0, 3, 2, 3] * 2
    assert out["s_t"].tolist() == [0, 0, 1, 1] * 2
    assert out["persistence_cut"].eq(115.0).all()


def test_v1_rows_copy_locked_outputs():
    out = _one_hour()
    v1 = out[out["model_version"] == MODEL_V1]
    flip = _flip_frame()
    np.testing.assert_array_equal(v1["pred_alert"], flip["pred_old"])
    np.testing.assert_allclose(v1["p_alert"], flip["proba_old"])
    assert v1["alert_cut"].eq(0.5).all()
    assert v1["p_switch"].isna().all()


def test_flip_rows_derive_p_alert_and_keep_p_switch():
    out = _one_hour()
    fl = out[out["model_version"] == MODEL_FLIP].reset_index(drop=True)
    flip = _flip_frame()
    np.testing.assert_allclose(fl["p_switch"], flip["p_switch"])
    np.testing.assert_allclose(fl["p_alert"], [0.10, 0.70, 0.35, 0.95])
    np.testing.assert_array_equal(fl["pred_alert"], flip["pred"])
    np.testing.assert_allclose(fl["alert_cut"], [0.5, 0.5, 0.4, 0.4])


def test_missing_target_gives_null_level():
    flip = _flip_frame()
    out = _one_hour(targets=_targets(flip, drop_last=True))
    last = out[out["event_time_local"] == flip["event_time_local"].iloc[-1]]
    assert last["y_pm25_target"].isna().all()
    assert last["y_level"].isna().all()
    out_none = _one_hour(targets=None)
    assert out_none["y_level"].isna().all()


def test_one_hour_rejects_inconsistent_state_or_tau():
    flip = _flip_frame()
    bad_state = flip.copy()
    bad_state.loc[0, "s_t"] = 1
    with pytest.raises(ValueError, match="s_t"):
        build_one_hour_frames(bad_state, None, tau_up=TAU_UP, tau_down=TAU_DOWN, flip_family="x", v1_cutoff=0.5)
    with pytest.raises(ValueError, match="τ"):
        build_one_hour_frames(flip, None, tau_up=0.05, tau_down=TAU_DOWN, flip_family="x", v1_cutoff=0.5)
    with pytest.raises(ValueError, match="miss"):
        build_one_hour_frames(flip.drop(columns=["p_switch"]), None, tau_up=TAU_UP, tau_down=TAU_DOWN, flip_family="x", v1_cutoff=0.5)


# --------------------------------------------------------------------------
# 12 / 24 h frame (v3_horizons)
# --------------------------------------------------------------------------
def _horizon_frame() -> pd.DataFrame:
    t0 = pd.Timestamp("2016-07-01 00:00")
    p = np.array([[0.7, 0.1, 0.1, 0.1], [0.1, 0.1, 0.2, 0.6]], dtype="float32")
    return pd.DataFrame(
        {
            "station_key": [1, 1],
            "event_time_local": [t0, t0],
            "target_time_local": [t0 + pd.Timedelta(hours=12), t0 + pd.Timedelta(hours=24)],
            "split": ["test", "test"],
            "horizon_h": [12, 24],
            "model_version": "v3_horizons",
            "pm25_ug_m3": [20.0, 150.0],
            "y_pm25_target": [10.0, 130.0],
            "y_level": [0, 3],
            "pred_level": [0, 3],
            **{f"p_level_{k}": p[:, k] for k in range(4)},
            "y_alert": [0, 1],
            "pred_alert": [0, 1],
            "p_red": p[:, 3],
        }
    )


def test_horizon_frame_maps_cuts_and_family():
    out = build_horizon_frame(
        _horizon_frame(),
        model_family={12: "hist_gradient_boosting", 24: "logistic_regression"},
        alert_cut={12: 0.45, 24: 0.35},
        persistence_cut={12: 90.0, 24: 65.0},
    )
    assert tuple(out.columns) == PREDICTION_COLUMNS
    assert out["model_version"].eq(MODEL_HORIZONS).all()
    assert out["model_family"].tolist() == ["hist_gradient_boosting", "logistic_regression"]
    assert out["alert_cut"].tolist() == [0.45, 0.35]
    assert out["persistence_cut"].tolist() == [90.0, 65.0]
    np.testing.assert_allclose(out["p_alert"], out["p_level_3"])
    assert out["s_t"].isna().all() and out["p_switch"].isna().all()
    assert out["pred_level"].tolist() == [0, 3]


def test_horizon_frame_rejects_unknown_horizon():
    with pytest.raises(ValueError, match="horizons"):
        build_horizon_frame(_horizon_frame(), model_family={12: "x"}, alert_cut={12: 0.4}, persistence_cut={12: 90.0})


# --------------------------------------------------------------------------
# explanations, grain, schema
# --------------------------------------------------------------------------
def _explanations() -> pd.DataFrame:
    row = {
        "station_key": 1,
        "station_name": "Aotizhongxin",
        "event_time_local": pd.Timestamp("2016-12-01 20:00"),
        "target_time_local": pd.Timestamp("2016-12-02 08:00"),
        "horizon_h": 12,
        "model_version": "v3_horizons",
        "pred_level": 2,
        "pred_level_vi": "Cam",
        "p_red": 0.09,
        "p_ge_cam": 0.35,
        "target": "p_ge_cam",
        "p_target": 0.35,
        "group_code": "weather",
        "group_vi": "Thời tiết",
        "rank": 1,
        "contribution_pp": 12.3,
        "p_target_if_typical": 0.23,
        "contribution_red_pp": 3.5,
        "contribution_ge_cam_pp": 12.3,
        "sentence_vi": "Nếu gió, nhiệt độ và độ ẩm lúc đó như trung bình mùa thì khả năng báo từ Cam trở lên giảm 12.3 điểm %.",
        "summary_vi": "Mô hình báo mức Cam cho 12 giờ tới.",
    }
    return pd.DataFrame([row, {**row, "group_code": "pm_now", "rank": 2}])


def test_explanation_frame_renames_rank_and_orders_columns():
    out = build_explanation_frame(_explanations())
    assert tuple(out.columns) == EXPLAIN_COLUMNS
    assert out["group_rank"].tolist() == [1, 2]
    with pytest.raises(ValueError, match="miss"):
        build_explanation_frame(_explanations().drop(columns=["sentence_vi"]))


def test_check_grain_flags_duplicates():
    out = _one_hour()
    with pytest.raises(ValueError, match="duplicate"):
        check_grain(pd.concat([out, out.iloc[:1]]))
    assert GRAIN == ("station_key", "event_time_local", "horizon_h", "model_version")


@pytest.mark.parametrize(("ddl", "columns"), [(PREDICTION_DDL, PREDICTION_COLUMNS), (EXPLAIN_DDL, EXPLAIN_COLUMNS)])
def test_ddl_columns_match_copy_order(ddl, columns):
    names = re.findall(r"^\s+([a-z_0-9]+) (?:integer|timestamp|text|smallint|double precision)", ddl, flags=re.M)
    assert tuple(names) == columns


def test_csv_for_copy_writes_null_ints_empty_and_ints_plain():
    """COPY into smallint fails on '1.0'; NULL must be an empty field."""
    out = _one_hour(targets=None)
    buf = io.StringIO()
    out.to_csv(buf, index=False, header=False, na_rep="", quoting=csv.QUOTE_MINIMAL)
    rows = list(csv.reader(io.StringIO(buf.getvalue())))
    idx = {c: i for i, c in enumerate(PREDICTION_COLUMNS)}
    for r in rows:
        assert r[idx["pred_level"]] == ""
        assert r[idx["y_level"]] == ""
        assert r[idx["s_t"]] in {"0", "1"}
        assert r[idx["y_alert"]] in {"0", "1"}
        assert r[idx["horizon_h"]] == "1"


def test_horizon_frame_shows_smoothed_strip_and_keeps_raw_level():
    df = _horizon_frame()
    ps = np.array([[0.2, 0.5, 0.2, 0.1], [0.1, 0.2, 0.5, 0.2]], dtype="float32")
    df["pred_level_smooth"] = [1, 2]
    for k in range(4):
        df[f"ps_level_{k}"] = ps[:, k]
    kw = {
        "model_family": {12: "hist_gradient_boosting", 24: "logistic_regression"},
        "alert_cut": {12: 0.45, 24: 0.35},
        "persistence_cut": {12: 90.0, 24: 65.0},
    }
    shown = build_horizon_frame(df, display="smoothed", **kw)
    assert shown["pred_level"].tolist() == [1, 2]
    assert shown["pred_level_raw"].tolist() == [0, 3]
    np.testing.assert_allclose(shown["p_level_2"], ps[:, 2], rtol=1e-6)
    np.testing.assert_allclose(shown["p_alert"], df["p_red"], rtol=1e-6)  # the binary alert stays raw
    raw = build_horizon_frame(df, **kw)
    assert raw["pred_level"].tolist() == raw["pred_level_raw"].tolist() == [0, 3]
    with pytest.raises(ValueError, match="display"):
        build_horizon_frame(df, display="blend", **kw)


def test_one_hour_rows_have_no_raw_level():
    out = _one_hour()
    assert out["pred_level_raw"].isna().all()
