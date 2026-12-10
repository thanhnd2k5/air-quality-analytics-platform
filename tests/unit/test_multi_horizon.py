"""Four-level alerts at +3 … +24 h: labels stay in split, causal features, metrics, selection rules, strip smoothing."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.metrics import cohen_kappa_score, f1_score

from src.classification import multi_horizon as mh
from src.forecasting.constants import FEATURE_COLS_V2


def _hourly_base(start: str, hours: int, station: int = 1, name: str = "A") -> pd.DataFrame:
    t = pd.date_range(start, periods=hours, freq="h")
    pm = np.arange(hours, dtype=float)
    split = np.where(t <= pd.Timestamp("2015-12-31 23:00:00"), "train", np.where(t <= pd.Timestamp("2016-06-30 23:00:00"), "val", "test"))
    return pd.DataFrame(
        {
            "station_key": station,
            "station_name": name,
            "event_time_local": t,
            "target_time_local": t + pd.Timedelta(hours=1),
            "pm25_ug_m3": pm,
            "y_pm25_tplus1": pm + 1.0,
            "split": split,
        }
    )


def test_levels_follow_the_four_cut_offs():
    vals = [0, 34.9, 35, 74.9, 75, 114.9, 115, 500, np.nan]
    assert mh.pm25_level(vals).tolist() == [0, 0, 1, 1, 2, 2, 3, 3, -1]
    assert mh.LEVEL_EDGES[-1] == 115.0


def test_horizon_label_is_pm_at_t_plus_h_and_stays_inside_its_split():
    base = _hourly_base("2015-12-30 00:00:00", 96)
    out = mh.build_horizon_frame(base, 12)
    # label = observed PM2.5 at t+12 (here pm = hours since start)
    start = pd.Timestamp("2015-12-30 00:00:00")
    hours_from_start = (out["event_time_local"] - start).dt.total_seconds() / 3600
    assert np.allclose(out["y_pm25_target"], hours_from_start + 12)
    # no train origin reads a 2016 label
    train = out[out["split"] == "train"]
    assert train["target_time_local"].max() <= pd.Timestamp("2015-12-31 23:00:00")
    assert train["event_time_local"].max() == pd.Timestamp("2015-12-31 11:00:00")
    assert set(out["y_level"].unique()) <= {0, 1, 2}
    assert {"target_month", "target_hour", "target_season_code"} <= set(out.columns)


def test_causal_features_never_include_future_weather():
    assert not [c for c in mh.CAUSAL_FEATURES if c.startswith("fut_")]
    assert set(FEATURE_COLS_V2) <= set(mh.CAUSAL_FEATURES)
    assert len(set(mh.CAUSAL_FEATURES)) == len(mh.CAUSAL_FEATURES)
    assert set(mh.PERFECT_PROG_FEATURES) - set(mh.CAUSAL_FEATURES) == set(mh.FUTURE_WEATHER_FEATURES)


def test_perfect_prog_reads_weather_at_t_plus_h_and_noises_only_val_test():
    t = pd.date_range("2015-12-31 00:00:00", periods=72, freq="h")
    weather = pd.DataFrame(
        {
            "station_name": "A",
            "time": t,
            "temperature_c": np.arange(72, dtype=float),
            "relative_humidity_pct": 50.0,
            "wind_speed_m_s": 2.0,
            "wind_dir_deg": 90.0,
            "rain_mm": 1.0,
        }
    )
    df = pd.DataFrame({"station_name": "A", "event_time_local": t[:48], "split": ["train"] * 24 + ["val"] * 24})
    out = mh.add_perfect_prog_weather(df, weather, 6)
    train = out[out["split"] == "train"]
    assert np.allclose(train["fut_temperature_c"], np.arange(24) + 6)
    assert np.allclose(train["fut_rain_sum_mm"], 6.0)
    assert np.allclose(train["fut_wind_dir_sin"], 1.0)
    val = out[out["split"] == "val"]
    assert not np.allclose(val["fut_temperature_c"], np.arange(24, 48) + 6)
    again = mh.add_perfect_prog_weather(df, weather, 6)
    assert np.allclose(again["fut_temperature_c"], out["fut_temperature_c"])  # fixed seed


def test_confusion_metrics_match_sklearn():
    rng = np.random.default_rng(0)
    y = rng.integers(0, 4, 500)
    p = np.where(rng.random(500) < 0.6, y, rng.integers(0, 4, 500))
    m = mh.level_metrics(y, p, p_red=(p == 3).astype(float), pred_alert=(p == 3).astype(int))
    assert m["macro_f1"] == pytest.approx(f1_score(y, p, average="macro", labels=[0, 1, 2, 3]))
    assert m["kappa_qw"] == pytest.approx(cohen_kappa_score(y, p, weights="quadratic", labels=[0, 1, 2, 3]))
    assert m["f1_red"] == pytest.approx(f1_score(y == 3, p == 3))
    assert m["alert_f1"] == pytest.approx(m["f1_red"])
    assert m["brier_red"] == pytest.approx(np.mean(((p == 3).astype(float) - (y == 3).astype(float)) ** 2))


def test_decision_alpha_zero_is_argmax_and_alpha_one_favours_rare_classes():
    proba = np.array([[0.5, 0.1, 0.1, 0.3]])
    prior = np.array([0.7, 0.1, 0.1, 0.1])
    assert mh.decide_level(proba, prior, 0.0).tolist() == [0]
    assert mh.decide_level(proba, prior, 1.0).tolist() == [3]


def test_tune_cut_picks_best_f1():
    y = np.array([0, 0, 1, 1, 1])
    s = np.array([0.1, 0.3, 0.35, 0.8, 0.9])
    cut, f1 = mh.tune_cut(y, s, (0.2, 0.33, 0.5, 0.85))
    assert cut == 0.33 and f1 == pytest.approx(1.0)


def test_model_and_baseline_choice_rules():
    scores = {
        "hist_gradient_boosting": {"macro_f1": 0.5, "kappa_qw": 0.6},
        "logistic_regression": {"macro_f1": 0.5, "kappa_qw": 0.7},
    }
    assert mh.choose_model(scores) == "logistic_regression"
    scores["logistic_regression"]["kappa_qw"] = 0.6
    assert mh.choose_model(scores) == "hist_gradient_boosting"
    assert mh.choose_best({"climatology": 0.4, "persistence": 0.4}, mh.LEVEL_BASELINES) == "persistence"


def test_baselines_use_train_labels_only():
    t = pd.date_range("2015-12-01 00:00:00", periods=24 * 10, freq="h")
    n = len(t)
    df = pd.DataFrame(
        {
            "station_key": 1,
            "event_time_local": t,
            "split": np.where(np.arange(n) < n // 2, "train", "val"),
            "pm25_ug_m3": np.full(n, 120.0),
            "pm25_roll_mean_24": np.full(n, 50.0),
            "y_pm25_target": np.full(n, 10.0),
            "target_month": 12,
            "target_hour": t.hour,
            "target_season_code": 0,
        }
    )
    df["y_level"] = mh.pm25_level(df["y_pm25_target"])
    out_a = mh.baseline_outputs(df)
    df.loc[df["split"] == "val", "y_pm25_target"] = 300.0
    df["y_level"] = mh.pm25_level(df["y_pm25_target"])
    out_b = mh.baseline_outputs(df)
    assert np.array_equal(out_a["climatology"].pred_level, out_b["climatology"].pred_level)
    assert np.array_equal(out_a["seasonal_hour_mean"].pred_level, out_b["seasonal_hour_mean"].pred_level)
    assert set(out_a["persistence"].pred_level) == {3}
    assert set(out_a["recent_mean_24h"].pred_level) == {1}
    assert set(out_a["climatology"].pred_level) == {0}


def test_climatology_falls_back_to_station_mode_for_unseen_cells():
    df = pd.DataFrame(
        {
            "station_key": [1, 1, 1, 1],
            "split": ["train", "train", "train", "val"],
            "pm25_ug_m3": [10.0, 10.0, 10.0, 10.0],
            "pm25_roll_mean_24": [10.0, 10.0, 10.0, 10.0],
            "y_pm25_target": [80.0, 90.0, 20.0, 10.0],
            "target_month": [1, 1, 1, 7],  # July never seen in train
            "target_hour": [0, 0, 1, 0],
            "target_season_code": [0, 0, 0, 2],
        }
    )
    df["y_level"] = mh.pm25_level(df["y_pm25_target"])
    out = mh.baseline_outputs(df)
    assert out["climatology"].pred_level.tolist() == [2, 2, 0, 2]
    assert out["climatology"].params["missing_cells"] == 1
    assert np.isfinite(out["seasonal_hour_mean"].alert_score).all()


def test_bootstrap_identical_predictions_give_zero_gap():
    times = pd.date_range("2016-07-01", periods=24 * 30, freq="h")
    blocks = mh.block_ids(times)
    assert blocks.max() == 5  # 30 days / 5-day blocks
    rng = np.random.default_rng(1)
    y = rng.integers(0, 2, len(times))
    pred = rng.integers(0, 2, len(times))
    res = mh.bootstrap_f1_gap(blocks, y, pred, pred, reps=50)
    assert res["gap"] == 0 and res["ci_lo"] == 0 and res["ci_hi"] == 0
    lvl = mh.bootstrap_level_deltas(blocks, y * 3, pred * 3, pred * 3, reps=50)
    assert lvl["macro_f1"]["delta"] == 0


def test_gap_end_is_first_horizon_without_a_positive_lower_bound():
    curve = pd.DataFrame({"horizon_h": [1, 3, 6, 12], "gap_ci_lo": [0.02, 0.01, -0.01, 0.03]})
    assert mh.gap_end_horizon(curve) == 6
    assert mh.gap_end_horizon(curve.assign(gap_ci_lo=0.1)) is None


def test_reliability_table_counts_every_row():
    p = np.array([0.05, 0.15, 0.95, 1.0, 0.5])
    y = np.array([0, 0, 1, 1, 0])
    tab = mh.reliability_table(y, p)
    assert tab["n"].sum() == 5
    assert tab.loc[tab["bin_lo"] == 0.9, "n"].item() == 2


def test_full_proba_fills_missing_classes():
    class Fake:
        classes_ = np.array([0, 3])

        def predict_proba(self, x):
            return np.tile([0.4, 0.6], (len(x), 1))

    out = mh.full_proba(Fake(), pd.DataFrame({"a": [1, 2]}))
    assert out.shape == (2, 4)
    assert np.allclose(out[:, 3], 0.6) and np.allclose(out[:, 1], 0.0)


# ---------------------------------------------------------------------------
# Whole-day strip: +3 … +24 every 3 h
# ---------------------------------------------------------------------------
def test_horizon_lists_cover_the_next_day_every_three_hours():
    assert mh.MAIN_HORIZONS == (3, 6, 9, 12, 15, 18, 21, 24)
    assert set(mh.MAIN_HORIZONS) <= set(mh.CURVE_HORIZONS)
    assert {1, 48, 72} <= set(mh.CURVE_HORIZONS)
    assert list(mh.CURVE_HORIZONS) == sorted(mh.CURVE_HORIZONS)
    assert set(mh.PERFECT_PROG_LEVEL_HORIZONS) <= set(mh.MAIN_HORIZONS)


@pytest.mark.parametrize("horizon", mh.MAIN_HORIZONS)
def test_every_strip_horizon_keeps_its_label_inside_the_split(horizon):
    # Origins straddle both published split ends (train→val and val→test).
    base = pd.concat(
        [_hourly_base("2015-12-30 00:00:00", 96), _hourly_base("2016-06-29 00:00:00", 96)],
        ignore_index=True,
    )
    out = mh.build_horizon_frame(base, horizon)
    assert (out["target_time_local"] - out["event_time_local"]).eq(pd.Timedelta(hours=horizon)).all()
    ends = {"train": pd.Timestamp("2015-12-31 23:00:00"), "val": pd.Timestamp("2016-06-30 23:00:00")}
    for split, end in ends.items():
        sub = out[out["split"] == split]
        assert sub["target_time_local"].max() <= end
        assert sub["event_time_local"].max() == end - pd.Timedelta(hours=horizon)


def _strip_probas(n: int = 5, seed: int = 0) -> dict[int, np.ndarray]:
    rng = np.random.default_rng(seed)
    out = {}
    for h in mh.MAIN_HORIZONS:
        p = rng.random((n, mh.N_LEVELS))
        out[h] = p / p.sum(axis=1, keepdims=True)
    return out


def test_smoothing_averages_each_horizon_with_its_neighbours():
    probas = _strip_probas()
    sm = mh.smooth_horizon_probas(probas)
    assert sorted(sm) == list(mh.MAIN_HORIZONS)
    np.testing.assert_allclose(sm[3], (probas[3] + probas[6]) / 2)
    np.testing.assert_allclose(sm[12], (probas[9] + probas[12] + probas[15]) / 3)
    np.testing.assert_allclose(sm[24], (probas[21] + probas[24]) / 2)
    for h in mh.MAIN_HORIZONS:
        np.testing.assert_allclose(sm[h].sum(axis=1), 1.0)


def test_smoothing_reads_only_its_own_row():
    """Row i (one station, one origin t) never sees another row: no later origin, no other station."""
    probas = _strip_probas(n=6)
    before = mh.smooth_horizon_probas(probas)
    changed = {h: p.copy() for h, p in probas.items()}
    for h in changed:
        changed[h][[0, 1, 3, 4, 5]] = np.array([1.0, 0.0, 0.0, 0.0])  # every row except row 2
    after = mh.smooth_horizon_probas(changed)
    for h in mh.MAIN_HORIZONS:
        np.testing.assert_allclose(after[h][2], before[h][2])


def test_smoothing_rejects_misaligned_rows():
    probas = _strip_probas()
    probas[9] = probas[9][:-1]
    with pytest.raises(ValueError, match="same rows"):
        mh.smooth_horizon_probas(probas)


def test_strip_variant_rule_prefers_raw_on_ties():
    raw = {h: 0.5 for h in mh.MAIN_HORIZONS}
    assert mh.choose_strip_variant({"raw": raw, "smoothed": dict(raw)}) == "raw"
    better = {h: 0.5 + 1e-3 for h in mh.MAIN_HORIZONS}
    assert mh.choose_strip_variant({"raw": raw, "smoothed": better}) == "smoothed"
    worse = {h: 0.5 - 1e-3 for h in mh.MAIN_HORIZONS}
    assert mh.choose_strip_variant({"raw": raw, "smoothed": worse}) == "raw"


def test_change_hours_score_persistence_zero_by_construction():
    y = np.array([0, 1, 2, 3, 3, 0])
    current = np.array([0, 0, 2, 2, 3, 1])  # change hours: rows 1, 3, 5
    pers = mh.change_hour_scores(y, current, current)
    assert pers["n_change"] == 3 and pers["share_change"] == 0.5
    assert pers["acc_change"] == 0.0 and pers["acc_stay"] == 1.0
    model = mh.change_hour_scores(y, np.array([0, 1, 2, 2, 3, 0]), current)
    assert model["acc_change"] == pytest.approx(2 / 3)
    assert model["acc_stay"] == 1.0


def test_strip_switches_counts_colour_changes():
    levels = np.array([[0, 0, 0, 0], [0, 1, 0, 1], [0, 1, 2, 3]])
    assert mh.strip_switches(levels).tolist() == [0, 3, 3]


# ---------------------------------------------------------------------------
# H3a sentinel group inside the H3 pipeline
# ---------------------------------------------------------------------------
def _sentinel_inputs(hours: pd.DatetimeIndex, seed: int = 0) -> tuple[pd.DataFrame, pd.DataFrame]:
    from src.regional.constants import SENTINEL_POINTS
    from src.regional.features import BJ_PRESSURE, BJ_TEMPERATURE

    rng = np.random.default_rng(seed)
    n = len(hours)
    parts = [
        pd.DataFrame(
            {
                "point_code": p.code,
                "event_time_local": hours,
                "pressure_msl": 1020 + i + rng.normal(0, 2, n),
                "temperature_2m": rng.normal(0, 5, n),
                "dew_point_2m": rng.normal(-10, 5, n),
                "relative_humidity_2m": rng.uniform(10, 90, n),
                "wind_speed_10m": rng.uniform(0, 10, n),
                "wind_direction_10m": rng.uniform(0, 360, n),
                "precipitation": rng.uniform(0, 1, n),
                "boundary_layer_height": rng.uniform(100, 2000, n),
            }
        )
        for i, p in enumerate(SENTINEL_POINTS)
    ]
    beijing = pd.DataFrame({"event_time_local": hours, BJ_PRESSURE: rng.normal(1015, 3, n), BJ_TEMPERATURE: rng.normal(0, 5, n)})
    return pd.concat(parts, ignore_index=True), beijing


def test_sentinel_join_in_the_h3_pipeline_never_reads_after_t():
    """The +sentinel H3 frame at origin t must not change when sentinel (or Beijing)
    weather after t changes, even when its label hour t+h lies after that point."""
    base = pd.concat([_hourly_base("2016-06-29 00:00", 120, 1, "A"), _hourly_base("2016-06-29 00:00", 120, 2, "B")], ignore_index=True)
    hours = pd.date_range("2016-06-20 00:00", "2016-07-06 00:00", freq="h")
    regional, beijing = _sentinel_inputs(hours)
    cut = pd.Timestamp("2016-07-01 12:00")

    def frame(reg, bj, h):
        return mh.build_horizon_frame(mh.add_sentinel_features(base, reg, bj), h)

    reg2, bj2 = regional.copy(), beijing.copy()
    late_r, late_b = reg2["event_time_local"] > cut, bj2["event_time_local"] > cut
    num = [c for c in reg2.columns if c not in ("point_code", "event_time_local")]
    reg2.loc[late_r, num] = reg2.loc[late_r, num].to_numpy() * 3.0 + 50.0
    bj2.loc[late_b, bj2.columns[1:]] = bj2.loc[late_b, bj2.columns[1:]].to_numpy() + 40.0

    cols = list(mh.SENTINEL_FEATURES)
    for h in (3, 24):
        a, b = frame(regional, beijing, h), frame(reg2, bj2, h)
        assert list(a["event_time_local"]) == list(b["event_time_local"])
        early = (a["event_time_local"] <= cut).to_numpy()
        assert early.any() and (a.loc[early, "target_time_local"] > cut).any()  # labels after the cut
        pd.testing.assert_frame_equal(a.loc[early, cols].reset_index(drop=True), b.loc[early, cols].reset_index(drop=True))
        late = (a["event_time_local"] > cut).to_numpy()
        assert not a.loc[late, cols].equals(b.loc[late, cols])  # the perturbation is visible after t


def test_sentinel_features_are_keyed_on_the_origin_hour():
    base = _hourly_base("2016-06-29 00:00", 48)
    hours = pd.date_range("2016-06-20 00:00", "2016-07-03 00:00", freq="h")
    regional, beijing = _sentinel_inputs(hours, seed=3)
    df = mh.add_sentinel_features(base, regional, beijing)
    assert len(df) == len(base) and list(df["event_time_local"]) == list(base["event_time_local"])
    assert tuple(c for c in df.columns if c.startswith("rg_")) == mh.SENTINEL_FEATURES
    zjk = regional[regional["point_code"] == "zjk"].set_index("event_time_local")["pressure_msl"]
    expect = zjk.reindex(df["event_time_local"]).to_numpy(dtype=np.float32)
    np.testing.assert_array_equal(df["rg_zjk_pressure_msl"].to_numpy(), expect)
    assert df[list(mh.SENTINEL_FEATURES)].dtypes.eq(np.float32).all()


def test_sentinel_feature_set_extends_the_causal_set_without_future_columns():
    base_cols, sent_cols = mh.causal_features(mh.FEATURE_SET_BASE), mh.causal_features(mh.FEATURE_SET_SENTINEL)
    assert base_cols == mh.CAUSAL_FEATURES
    assert sent_cols[: len(base_cols)] == base_cols
    assert set(sent_cols) - set(base_cols) == set(mh.SENTINEL_FEATURES)
    assert all(c.startswith("rg_") for c in mh.SENTINEL_FEATURES)
    assert not any(c.startswith("fut_") for c in sent_cols)
    assert mh.SENTINEL_RINGS == ("near", "far") and mh.SENTINEL_NORTH_WIND_THRESHOLD_M_S == 2.0


def test_feature_set_rule_needs_a_higher_mean_and_the_same_horizons():
    base = {3: 0.70, 6: 0.60}
    assert mh.choose_feature_set({"base": base, "sentinel": {3: 0.69, 6: 0.62}}) == "sentinel"
    assert mh.choose_feature_set({"base": base, "sentinel": {3: 0.70, 6: 0.60}}) == "base"  # tie → base
    assert mh.choose_feature_set({"base": base, "sentinel": {3: 0.71, 6: 0.58}}) == "base"
    with pytest.raises(ValueError):
        mh.choose_feature_set({"base": base, "sentinel": {3: 0.9}})


def test_change_hour_bootstrap_is_zero_for_identical_predictions_and_signed():
    rng = np.random.default_rng(1)
    n = 600
    y = rng.integers(0, 4, n)
    cur = np.where(rng.random(n) < 0.5, y, (y + 1) % 4)
    blocks = np.repeat(np.arange(12), n // 12)
    same = mh.bootstrap_change_acc_delta(blocks, y, cur, y, y, reps=50)
    assert same["delta"] == 0 and same["ci_lo"] == 0 and same["ci_hi"] == 0
    better = mh.bootstrap_change_acc_delta(blocks, y, cur, y, cur, reps=50)
    assert better["delta"] == pytest.approx(1.0) and better["ci_lo"] > 0
