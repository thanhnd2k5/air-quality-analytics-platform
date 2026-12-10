"""H3b episode-end: causal features, censoring, labels inside the split, monotone probabilities."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from threadpoolctl import threadpool_limits

import src.classification.episode_end as ee
from src.classification.label_window import PUBLISHED_SPLIT_ENDS, rows_inside_split

STATIONS = pd.DataFrame(
    {
        "station_name": ["A", "B", "C", "D"],
        "latitude": [39.90, 39.95, 40.00, 39.85],
        "longitude": [116.30, 116.40, 116.35, 116.45],
    }
)


def _panel(start: str, hours: int, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    frames = []
    for key, name in enumerate(STATIONS["station_name"], start=1):
        n = hours
        frames.append(
            pd.DataFrame(
                {
                    "station_key": key,
                    "station_name": name,
                    "event_time_local": pd.date_range(start, periods=n, freq="h"),
                    "pm25_ug_m3": rng.uniform(20, 300, n),
                    "pm25_observed": rng.uniform(20, 300, n),
                    "substituted": False,
                    "temperature_c": rng.normal(5, 3, n),
                    "relative_humidity_pct": rng.uniform(20, 90, n),
                    "wind_speed_m_s": rng.uniform(0, 5, n),
                    "azimuth_deg": rng.choice(np.arange(16) * 22.5, n),
                    "rain_mm": rng.exponential(0.1, n),
                }
            )
        )
    return pd.concat(frames, ignore_index=True)


def _station(values, start="2015-01-01 00:00:00", key=1) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "station_key": key,
            "event_time_local": pd.date_range(start, periods=len(values), freq="h"),
            "pm25_ug_m3": np.asarray(values, dtype=float),
        }
    )


# --------------------------------------------------------------------------
# Features read only ≤ t
# --------------------------------------------------------------------------
def test_features_never_read_after_t():
    panel = _panel("2015-01-01", 72)
    cut = pd.Timestamp("2015-01-02 12:00")
    base = ee.build_features(panel, STATIONS)
    changed = panel.copy()
    later = changed["event_time_local"] > cut
    rng = np.random.default_rng(1)
    for col in ("pm25_ug_m3", "temperature_c", "relative_humidity_pct", "wind_speed_m_s", "rain_mm"):
        changed.loc[later, col] = rng.uniform(0, 500, int(later.sum()))
    changed.loc[later, "azimuth_deg"] = 180.0
    after = ee.build_features(changed, STATIONS)
    key = ["station_key", "event_time_local"]
    a = base.loc[base["event_time_local"] <= cut].sort_values(key).reset_index(drop=True)
    b = after.loc[after["event_time_local"] <= cut].sort_values(key).reset_index(drop=True)
    cols = [c for c in ee.FEATURE_COLS if c != "hours_so_far"] + ["run_hours"]
    pd.testing.assert_frame_equal(a[cols], b[cols], check_dtype=False)


def test_run_hours_and_peak_follow_the_current_run_only():
    panel = _panel("2015-01-01", 10)
    one = panel["station_key"] == 1
    panel.loc[one, "pm25_ug_m3"] = [10, 200, 300, 250, np.nan, 150, 160, 10, 120, 130]
    out = ee.add_station_history_features(panel)
    s = out.loc[out["station_key"] == 1]
    assert s["run_hours"].tolist() == [0, 1, 2, 3, 0, 1, 2, 0, 1, 2]
    assert s["peak_so_far"].iloc[3] == 300 and s["peak_so_far"].iloc[6] == 160


# --------------------------------------------------------------------------
# Rows, censoring, split
# --------------------------------------------------------------------------
def _episodes(values, start="2015-01-01 00:00:00"):
    return ee.station_episodes(_station(values, start))


def test_rows_start_at_third_hour_and_target_counts_to_first_clean_hour():
    eps = _episodes([10, 200, 200, 200, 200, 200, 50, 10])
    rows = ee.episode_rows(eps)
    assert rows["hours_so_far"].tolist() == [3, 4, 5]
    assert rows["event"].tolist() == [1, 1, 1]
    assert rows["remaining_h"].tolist() == [3, 2, 1]
    assert (pd.to_datetime(rows["label_deadline"]) == pd.Timestamp("2015-01-01 06:00")).all()


def test_episode_cut_by_missing_hour_is_censored_not_dropped():
    eps = _episodes([10, 200, 200, 200, 200, np.nan, 10])
    assert not bool(eps["ended_observed"].iloc[0])
    rows = ee.episode_rows(eps)
    assert len(rows) == 2
    assert rows["event"].tolist() == [0, 0]
    assert rows["censor_reason"].tolist() == ["missing", "missing"]
    assert rows["remaining_h"].isna().all()
    # Known still ≥ 115 for 1 hour after the first row, 0 after the second.
    assert rows["time_h"].tolist() == [1, 0]
    y = ee.horizon_label(rows["event"], rows["time_h"], 1)
    assert y[0] == 0.0 and np.isnan(y[1])
    assert np.isnan(ee.horizon_label(rows["event"], rows["time_h"], 6)).all()


def test_no_error_on_the_unobserved_part_of_censored_rows():
    rows = pd.DataFrame(
        {
            "episode_id": ["a", "a", "b", "b"],
            "event": [1, 1, 0, 0],
            "time_h": [2, 1, 3, 2],
            "remaining_h": [2.0, 1.0, np.nan, np.nan],
        }
    )
    knots = np.tile(np.linspace(0.2, 0.9, len(ee.HORIZONS)), (4, 1))
    g = np.ones(ee.MAX_HORIZON + 2)
    good = {"p_knots": knots, "pred_median_h": np.array([2, 1, 1, 1])}
    wild = {"p_knots": knots, "pred_median_h": np.array([2, 1, 999, 999])}
    a = ee.point_scores(rows, good, g, "episode_id")
    b = ee.point_scores(rows, wild, g, "episode_id")
    assert a["median_abs_error_h"] == b["median_abs_error_h"] == 0.0
    assert a["within_3h"] == b["within_3h"] == 1.0
    # Censored before h: zero Brier term (IPCW weight 0); censored after h: scored as "not ended".
    terms = ee.brier_terms(np.full(4, 0.7), rows["event"], rows["time_h"], 6, g)
    assert terms[2] == 0.0 and terms[3] == 0.0
    terms1 = ee.brier_terms(np.full(4, 0.7), rows["event"], rows["time_h"], 1, g)
    assert terms1[2] == pytest.approx(0.49)


def test_labels_stay_inside_the_split():
    # Episode runs from 2015-12-31 20:00 into 2016 (train → val boundary at 2015-12-31 23:00).
    values = [10] * 20 + [200] * 10 + [10]
    eps = _episodes(values, start="2015-12-31 00:00:00")
    rows = ee.episode_rows(eps)
    train = rows.loc[rows["split"] == "train"]
    val = rows.loc[rows["split"] == "val"]
    assert len(train) and len(val)
    assert (train["event"] == 0).all() and (train["censor_reason"] == "split_end").all()
    assert (pd.to_datetime(train["label_deadline"]) <= pd.Timestamp(PUBLISHED_SPLIT_ENDS["train"])).all()
    assert train["time_h"].tolist() == [1, 0]
    assert (val["event"] == 1).all()
    ok = rows_inside_split(rows["event_time_local"], rows["split"].astype(str), PUBLISHED_SPLIT_ENDS, label_hours=1,
                           deadline=rows["label_deadline"])
    assert ok.all()


def test_city_episode_needs_six_stations_for_three_hours():
    frames = []
    for k in range(1, 8):
        high = 200 if k <= 6 else 10
        frames.append(_station([10, high, high, high, 10], key=k))
    panel = pd.concat(frames, ignore_index=True)
    city = ee.city_episodes(panel)
    assert len(city) == 1 and int(city["duration_hours"].iloc[0]) == 3
    panel.loc[(panel["station_key"] == 6) & (panel["pm25_ug_m3"] == 200), "pm25_ug_m3"] = 10
    assert ee.city_episodes(panel).empty


# --------------------------------------------------------------------------
# Probabilities and quantiles
# --------------------------------------------------------------------------
def test_monotone_and_quantiles_ordered():
    raw = np.array([[0.3, 0.2, 0.5, 0.4, 0.7, 0.6, 0.9], [0.0, 0.0, 0.0, 0.1, 0.1, 0.2, 0.3]])
    m = ee.monotone(raw)
    assert (np.diff(m, axis=1) >= 0).all()
    hourly = ee.interpolate_cdf(m)
    assert (np.diff(hourly, axis=1) >= -1e-12).all()
    s = ee.summarize_cdf(hourly)
    assert (s["pred_lo_h"] <= s["pred_median_h"]).all() and (s["pred_median_h"] <= s["pred_hi_h"]).all()
    assert bool(s["pred_median_beyond"][1]) and s["pred_median_h"][1] == ee.MAX_HORIZON
    # Knots are reproduced exactly by the interpolation.
    np.testing.assert_allclose(ee.knots_from_hourly(hourly), m)


def test_fitted_model_probabilities_never_decrease_with_horizon(monkeypatch):
    monkeypatch.setitem(ee.HISTGB_PARAMS, "max_iter", 10)
    rng = np.random.default_rng(0)
    n = 600
    df = pd.DataFrame({c: rng.normal(size=n) for c in ee.FEATURE_COLS})
    df["station_key"] = rng.integers(1, 4, n)
    df["event"] = rng.integers(0, 2, n)
    df["time_h"] = rng.integers(1, 60, n)
    with threadpool_limits(1):
        models = ee.fit_horizon_models(df, np.ones(ee.MAX_HORIZON + 2))
        p = ee.predict_cdf(models, df)
    assert p.shape == (n, len(ee.HORIZONS))
    assert (np.diff(p, axis=1) >= 0).all()


def test_kaplan_meier_curve_and_conditional_cdf():
    s = ee.km_curve([3, 4, 4, 5], [True, True, False, True], 6)
    np.testing.assert_allclose(s[:6], [1, 1, 1, 0.75, 0.5, 0.0])
    curves = {"all": s, "winter": s}
    p = ee.km_cdf(curves, ["winter"], [4], [1, 2])
    # Survived 4 h: S(3) = 0.75; P(end within 1) = 1 − S(4)/S(3) = 1/3; within 2 = 1 − S(5)/S(3) = 1.
    np.testing.assert_allclose(p, [[1 / 3, 1.0]])


def test_concordance_perfect_and_reversed():
    t = np.array([1, 2, 3, 4])
    e = np.array([1, 1, 1, 0])
    codes = np.arange(4)
    w = np.ones(4)
    num, den = ee.concordance_unit_sums(t, e, -t.astype(float), w, codes, 4)
    assert num.sum() / den.sum() == 1.0
    num, den = ee.concordance_unit_sums(t, e, t.astype(float), w, codes, 4)
    assert num.sum() / den.sum() == 0.0


def test_reason_text_is_plain_vietnamese():
    assert "gió" in ee.reason_vi(ee.GROUP_WIND, -2.3)
    assert "rút ngắn" in ee.reason_vi(ee.GROUP_WIND, -2.3)
    assert "kéo dài thêm" in ee.reason_vi(ee.GROUP_LEVEL, 4.0)
    assert "ảnh hưởng nhỏ" in ee.reason_vi(ee.GROUP_CALENDAR, 0.1)


def test_every_feature_has_one_group():
    flat = [c for cols in ee.FEATURE_GROUPS.values() for c in cols]
    assert len(flat) == len(set(flat)) == len(ee.FEATURE_COLS)


def test_staging_frame_keeps_short_runs_without_model_columns():
    from src.classification.persist_episode_end import COLUMNS, build_frame

    base = {
        "station_key": 1, "split": "test", "pm25_ug_m3": 200.0, "pm25_observed": 200.0, "substituted": False,
        "model_version": ee.MODEL_VERSION, "main_model": "histgb",
    }
    ep = {**base, "event_time_local": pd.Timestamp("2016-08-01 03:00"), "in_episode": True, "hours_so_far": 3,
          "episode_id": "01_2016080101", "episode_start": pd.Timestamp("2016-08-01 01:00"), "city_episode_id": None,
          "event": 0, "time_h": 4, "remaining_h": np.nan, "censor_reason": "missing",
          **{f"p_end_{h}h": 0.5 for h in ee.HORIZONS}, "pred_median_h": 5, "pred_lo_h": 2, "pred_hi_h": 9,
          "pred_median_beyond": False, "pred_hi_beyond": False, "pred_mean_h": 6.0, "km_median_h": 7,
          "km_median_beyond": False, "reason_group": "wind", "reason_group_vi": "Gió", "reason_vi": "gió",
          "reason_contribution_h": -1.0}
    short = {**base, "event_time_local": pd.Timestamp("2016-08-01 01:00"), "in_episode": False, "hours_so_far": 1}
    out = build_frame(pd.DataFrame([ep, short]))
    assert tuple(out.columns) == COLUMNS
    first = out.iloc[0]
    assert not bool(first["in_episode"]) and pd.isna(first["pred_median_h"]) and pd.isna(first["end_observed"])
    second = out.iloc[1]
    assert bool(second["end_observed"]) is False and second["known_ongoing_h"] == 4 and pd.isna(second["actual_remaining_h"])
