"""Flip model: state, routing, τ choice, causal features, groups. No database, no Dec 2016 rows."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyClassifier

from src.classification.flip import (
    FAMILIES,
    FLIP_EXTRA_FEATURES,
    FLIP_FEATURE_COLS,
    FLIP_ZONE,
    GAP_FEATURE,
    ZONE_COVERAGE,
    ComplementModel,
    add_flip_features,
    build_bundle,
    choose_family,
    choose_level_cut,
    choose_taus,
    choose_variant,
    choose_zone,
    combine,
    fit_side,
    flip_feature_cols,
    in_zone,
    load_flip_bundle,
    predict_flip,
    purge_to_split,
    save_flip_bundle,
    state_now,
    switch_breakdown,
    switch_label,
    switch_proba,
    switch_weights,
    verdict,
    zone_table,
)
from src.classification.importance import (
    FEATURE_GROUPS,
    GROUP_ORDER,
    group_columns,
    grouped_permutation_importance,
    importance_shares,
)
from src.forecasting.constants import FEATURE_COLS_V2


# --------------------------------------------------------------------------
# state and routing
# --------------------------------------------------------------------------
def test_state_is_inclusive_at_115():
    assert state_now([114.9, 115.0, 300.0, 0.0]).tolist() == [0, 1, 1, 0]


def test_state_rejects_missing_pm25():
    with pytest.raises(ValueError):
        state_now([10.0, np.nan])


def test_switch_label_marks_other_side_only():
    assert switch_label([0, 0, 1, 1], [0, 1, 1, 0]).tolist() == [0, 1, 0, 1]


def test_combine_keeps_state_below_tau_and_flips_at_tau():
    s = np.array([0, 0, 1, 1])
    p = np.array([0.29, 0.30, 0.59, 0.60])
    # τ_up = 0.30, τ_down = 0.60: the second and fourth rows reach their τ.
    assert combine(s, p, 0.30, 0.60).tolist() == [0, 1, 1, 0]


def test_choose_taus_picks_separating_cut_per_side():
    s = np.array([0] * 6 + [1] * 6)
    y = np.array([0, 0, 0, 0, 1, 1] + [1, 1, 1, 1, 0, 0])
    # Up side: switches have p 0.8/0.9, others ≤ 0.2. Down side: switches 0.7/0.75, others ≤ 0.3.
    p = np.array([0.1, 0.2, 0.1, 0.15, 0.8, 0.9] + [0.1, 0.3, 0.2, 0.25, 0.7, 0.75])
    out = choose_taus(s, y, p)
    assert out["f1"] == pytest.approx(1.0)
    pred = combine(s, p, out["tau_up"], out["tau_down"])
    assert (pred == y).all()
    # Ties at F1 = 1 go to the τ closest to 0.5 on both sides.
    assert out["tau_up"] == pytest.approx(0.5)
    assert out["tau_down"] == pytest.approx(0.5)


def test_switch_breakdown_counts_up_down_and_false_flips():
    s = np.array([0, 0, 0, 1, 1, 1])
    y = np.array([1, 1, 0, 0, 0, 1])
    pred = np.array([1, 0, 1, 0, 1, 0])
    out = switch_breakdown(s, y, pred)
    assert (out["switch_up_n"], out["switch_up_correct"]) == (2, 1)
    assert (out["switch_down_n"], out["switch_down_correct"]) == (2, 1)
    assert out["false_up_flips"] == 1  # row 3: called up, stayed clean
    assert out["false_down_flips"] == 1  # row 6: called down, stayed high
    # switch calls: rows 1, 3, 4, 6; true switches: rows 1, 2, 4, 5; hits: rows 1, 4.
    assert out["switch_f1"] == pytest.approx(2 * 2 / (4 + 4))


def test_persistence_scores_zero_on_switch_hours():
    s = np.array([0, 1, 0, 1])
    y = np.array([1, 0, 0, 1])
    out = switch_breakdown(s, y, s)
    assert out["switch_all_accuracy"] == 0.0
    assert out["stay_accuracy"] == 1.0


def test_level_cut_prefers_cut_closest_to_115_on_ties():
    pm = np.array([50.0, 200.0])
    y = np.array([0, 1])
    out = choose_level_cut(pm, y, grid=(100, 112, 115, 130))
    assert out["cut"] == 115.0


def test_family_rule_highest_val_f1_then_declared_order():
    assert choose_family({"histgb": 0.90, "logreg": 0.91, "tree": 0.80}) == "logreg"
    assert choose_family({"histgb": 0.9, "logreg": 0.9, "tree": 0.9}) == FAMILIES[0]


def test_verdict_rule():
    assert verdict((0.001, 0.01), (0.05, 0.10)) == "BETTER_BOTH"
    assert verdict((-0.004, 0.003), (0.05, 0.10)) == "BETTER_ON_SWITCH_HOURS"
    assert verdict((-0.004, 0.003), (-0.01, 0.10)) == "NO_CLEAR_GAIN"
    assert verdict((-0.02, -0.006), (0.05, 0.10)) == "WORSE"
    assert verdict((0.0, 0.01), (-0.10, -0.01)) == "WORSE"


# --------------------------------------------------------------------------
# features
# --------------------------------------------------------------------------
def _panel(hours: int = 12) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    stations = pd.DataFrame(
        {
            "station_name": ["A", "B", "C", "D"],
            "latitude": [40.0, 40.1, 39.9, 40.0],
            "longitude": [116.0, 116.0, 116.0, 116.2],
        }
    )
    rng = np.random.default_rng(0)
    t0 = pd.Timestamp("2015-06-01 00:00:00")
    rows, wind_rows = [], []
    for key, name in enumerate(stations["station_name"], start=1):
        values = 60 + 30 * rng.random(hours + 7)
        for h in range(hours):
            i = h + 6
            when = t0 + pd.Timedelta(hours=h)
            rows.append(
                {
                    "station_key": key,
                    "station_name": name,
                    "event_time_local": when,
                    "target_time_local": when + pd.Timedelta(hours=1),
                    "pm25_ug_m3": values[i],
                    "pm25_lag_1": values[i - 1],
                    "pm25_lag_3": values[i - 3],
                    "pm25_lag_6": values[i - 6],
                    "pm25_delta_1": values[i] - values[i - 1],
                    "wind_speed_m_s": 3.0,
                    "y_pm25_tplus1": values[i + 1],
                }
            )
            wind_rows.append({"station_name": name, "event_time_local": when, "azimuth_deg": 0.0})
    return pd.DataFrame(rows), stations, pd.DataFrame(wind_rows)


def test_add_flip_features_adds_every_extra_column_and_keeps_row_order():
    df, stations, wind = _panel()
    out = add_flip_features(df, stations, wind)
    assert len(out) == len(df)
    for col in FLIP_EXTRA_FEATURES:
        assert col in out.columns
    assert (out["station_key"].to_numpy() == df["station_key"].to_numpy()).all()
    assert (out["event_time_local"].to_numpy() == df["event_time_local"].to_numpy()).all()
    np.testing.assert_allclose(out[GAP_FEATURE], 115.0 - df["pm25_ug_m3"])
    np.testing.assert_allclose(out["pm25_delta_3"], df["pm25_ug_m3"] - df["pm25_lag_3"])
    np.testing.assert_allclose(out["pm25_delta_6"], df["pm25_ug_m3"] - df["pm25_lag_6"])
    np.testing.assert_allclose(out["pm25_delta_1"], df["pm25_ug_m3"] - df["pm25_lag_1"])


def test_substituted_pm25_flows_into_gap_and_momentum():
    df, stations, wind = _panel()
    df.loc[0, "pm25_ug_m3"] = 3.0  # e.g. a value replaced by the quality monitor
    out = add_flip_features(df, stations, wind)
    assert out.loc[0, GAP_FEATURE] == pytest.approx(112.0)
    assert out.loc[0, "pm25_delta_1"] == pytest.approx(3.0 - df.loc[0, "pm25_lag_1"])


def test_features_at_t_do_not_read_hour_t_plus_1():
    df, stations, wind = _panel()
    base = add_flip_features(df, stations, wind)
    cut = pd.Timestamp("2015-06-01 05:00:00")
    changed = df.copy()
    later = changed["event_time_local"] > cut
    changed.loc[later, "pm25_ug_m3"] = 999.0
    changed.loc[changed["event_time_local"] >= cut, "y_pm25_tplus1"] = 999.0
    after = add_flip_features(changed, stations, wind)
    early = (base["event_time_local"] <= cut).to_numpy()
    for col in FLIP_EXTRA_FEATURES:
        np.testing.assert_allclose(
            base.loc[early, col].to_numpy(dtype=float),
            after.loc[early, col].to_numpy(dtype=float),
            equal_nan=True,
            err_msg=col,
        )


def test_station_name_is_added_from_the_station_map_when_missing():
    df, stations, wind = _panel(hours=8)
    mapping = df[["station_key", "station_name"]].drop_duplicates()
    out = add_flip_features(df.drop(columns=["station_name"]), stations, wind, station_map=mapping)
    assert (out["station_name"].to_numpy() == df["station_name"].to_numpy()).all()


def test_unknown_station_key_raises():
    df, stations, wind = _panel(hours=8)
    mapping = pd.DataFrame({"station_key": [1], "station_name": ["A"]})
    with pytest.raises(KeyError):
        add_flip_features(df.drop(columns=["station_name"]), stations, wind, station_map=mapping)


# --------------------------------------------------------------------------
# bundle interface
# --------------------------------------------------------------------------
def _constant(p: float):
    model = DummyClassifier(strategy="prior")
    x = np.zeros((10, 1))
    y = np.array([1] * int(round(10 * p)) + [0] * (10 - int(round(10 * p))))
    return model.fit(x, y)


def test_predict_flip_routes_rows_by_state(tmp_path):
    df, stations, wind = _panel(hours=8)
    df = add_flip_features(df, stations, wind)
    df.loc[:, "pm25_ug_m3"] = [50.0, 150.0] * (len(df) // 2)
    cols = ["pm25_ug_m3"]
    bundle = build_bundle(
        family="dummy",
        up_model=_constant(0.2),  # P(switch up) = 0.2
        down_model=_constant(0.7),  # P(switch down) = 0.7
        tau_up=0.5,
        tau_down=0.5,
        feature_cols=cols,
    )
    path = save_flip_bundle(bundle, tmp_path / "flip_bundle.joblib")
    loaded = load_flip_bundle(path)
    pred, p = predict_flip(loaded, df)
    state = (df["pm25_ug_m3"] >= 115).to_numpy().astype(int)
    np.testing.assert_allclose(p, np.where(state == 0, 0.2, 0.7))
    # Up rows stay 0 (0.2 < 0.5). Down rows flip to 0 (0.7 ≥ 0.5).
    assert pred.tolist() == [0] * len(df)
    assert pred.dtype.kind == "i"


def test_predict_flip_needs_flip_features():
    df, _, _ = _panel(hours=4)
    bundle = build_bundle(family="dummy", up_model=_constant(0.2), down_model=_constant(0.2), tau_up=0.5, tau_down=0.5)
    with pytest.raises(KeyError):
        predict_flip(bundle, df)


# --------------------------------------------------------------------------
# importance groups
# --------------------------------------------------------------------------
def test_every_model_feature_has_exactly_one_group():
    # Six groups for the base inputs; the H3a sentinel group is a seventh, kept out of GROUP_ORDER.
    assert set(FEATURE_GROUPS.values()) == set(GROUP_ORDER) | {"Trạm gác ngoài Bắc Kinh"}
    assert len(GROUP_ORDER) == 6
    for cols in (FEATURE_COLS_V2, FLIP_FEATURE_COLS):
        groups = group_columns(cols)
        flat = [c for members in groups.values() for c in members]
        assert sorted(flat) == sorted(cols)
        assert len(flat) == len(set(flat))
    assert set(FEATURE_GROUPS) == set(flip_feature_cols("sentinel"))


def test_group_names_match_the_plan():
    assert GROUP_ORDER == (
        "Mức bụi tại trạm",
        "Đà tăng giảm",
        "Trạm lân cận + đầu gió",
        "Thời tiết",
        "Chất ô nhiễm khác",
        "Lịch",
    )


def test_unmapped_column_raises():
    with pytest.raises(KeyError):
        group_columns(["pm25_ug_m3", "boundary_layer_height"])


def test_grouped_permutation_finds_the_only_useful_group():
    rng = np.random.default_rng(1)
    n = 2000
    x = pd.DataFrame({"a1": rng.normal(size=n), "a2": rng.normal(size=n), "b": rng.normal(size=n)})
    y = (x["a1"] + x["a2"] > 0).astype(int).to_numpy()

    def score(xp):
        return float(((xp["a1"] + xp["a2"] > 0).astype(int).to_numpy() == y).mean())

    out = grouped_permutation_importance(score, x, {"A": ["a1", "a2"], "B": ["b"]}, n_repeats=3, seed=0)
    drops = out.set_index("group")["drop_mean"]
    assert drops["A"] > 0.3
    assert drops["B"] == pytest.approx(0.0)
    shares = importance_shares(drops)
    assert shares["A"] == pytest.approx(1.0)


def test_permutation_inside_strata_keeps_rows_in_their_stratum():
    x = pd.DataFrame({"v": np.arange(10, dtype=float)})
    strata = np.array([0] * 5 + [1] * 5)
    seen = []

    def score(xp):
        seen.append(xp["v"].to_numpy().copy())
        return 0.0

    grouped_permutation_importance(score, x, {"G": ["v"]}, n_repeats=2, seed=3, strata=strata)
    for values in seen[1:]:
        assert set(values[:5]) == set(range(5))
        assert set(values[5:]) == set(range(5, 10))


# --------------------------------------------------------------------------
# near-threshold zone, variants, weights (plan §4.2 update)
# --------------------------------------------------------------------------
def _zone_rows(seed: int = 0, n: int = 4000):
    rng = np.random.default_rng(seed)
    pm = rng.uniform(0, 400, size=n)
    # switch more likely near 115
    p_sw = np.exp(-np.abs(pm - 115) / 25)
    sw = rng.random(n) < p_sw
    s = (pm >= 115).astype(int)
    y = np.where(sw, 1 - s, s)
    split = np.array(["train"] * (n // 2) + ["val"] * (n // 4) + ["test"] * (n - n // 2 - n // 4))
    return pm, y, split


def test_zone_is_chosen_on_train_rows_only():
    pm, y, split = _zone_rows()
    base = choose_zone(pm, y, split)
    pm2, y2 = pm.copy(), y.copy()
    other = split != "train"
    pm2[other] = 110.0  # every val/test row right under the threshold ...
    y2[other] = 1  # ... and switching up
    assert choose_zone(pm2, y2, split) == base


def test_zone_is_the_narrowest_bound_with_the_coverage():
    pm, y, split = _zone_rows(seed=3)
    z = choose_zone(pm, y, split)
    tr = split == "train"
    s = state_now(pm[tr])
    up = pm[tr][(s == 0) & (y[tr] == 1)]
    dn = pm[tr][(s == 1) & (y[tr] == 0)]
    assert np.mean(up >= z["low"]) >= ZONE_COVERAGE
    assert np.mean(up >= z["low"] + 5) < ZONE_COVERAGE
    assert np.mean(dn < z["high"]) >= ZONE_COVERAGE
    assert np.mean(dn < z["high"] - 5) < ZONE_COVERAGE
    table = zone_table(pm[tr], y[tr], [("up", z["low"], 115.0), ("down", 115.0, z["high"])])
    assert table["share_of_side_switches"].min() >= ZONE_COVERAGE


def test_pre_registered_zone_brackets_the_threshold():
    lo, hi = FLIP_ZONE
    assert lo < 115.0 <= hi
    assert in_zone([lo - 0.1, lo, 114.9, 115.0, hi - 0.1, hi], FLIP_ZONE).tolist() == [False, True, True, True, True, False]
    assert in_zone([1.0, 900.0], None).all()


def test_predictions_outside_the_zone_equal_persistence():
    df, stations, wind = _panel(hours=8)
    df = add_flip_features(df, stations, wind)
    values = [10.0, 70.0, 110.0, 120.0, 190.0, 400.0]
    df = df.iloc[: len(values)].copy()
    df["pm25_ug_m3"] = values
    # Both sides would always call a switch inside the zone.
    bundle = build_bundle(family="dummy", up_model=_constant(0.9), down_model=_constant(0.9), tau_up=0.5,
                          tau_down=0.5, feature_cols=["pm25_ug_m3"], variant="p1_zone", zone=(65.0, 195.0))
    pred, p = predict_flip(bundle, df)
    state = state_now(values)
    inside = in_zone(values, (65.0, 195.0))
    assert (pred[~inside] == state[~inside]).all()
    assert (p[~inside] == 0.0).all()
    assert (pred[inside] == 1 - state[inside]).all()


def test_switch_proba_scores_only_active_rows():
    x = pd.DataFrame({"a": np.zeros(4)})
    s = np.array([0, 0, 1, 1])
    p = switch_proba(_constant(0.3), _constant(0.6), x, s, active=np.array([True, False, True, False]))
    np.testing.assert_allclose(p, [0.3, 0.0, 0.6, 0.0])


class _Spy:
    """Records what fit received; predict_proba takes no weight."""

    classes_ = np.array([0, 1])

    def __init__(self):
        self.fit_weight = None

    def fit(self, x, y, sample_weight=None):
        self.fit_weight = None if sample_weight is None else np.asarray(sample_weight)
        return self

    def predict_proba(self, x):
        return np.tile([0.4, 0.6], (len(x), 1))


def test_switch_weight_is_w_on_switch_hours_only():
    w = switch_weights(y_alert=[0, 1, 1, 0], state=[0, 0, 1, 1], w=10)
    assert w.tolist() == [1.0, 10.0, 1.0, 10.0]


def test_weight_reaches_fit_and_never_prediction(monkeypatch):
    import src.classification.flip as flip

    spy = _Spy()
    monkeypatch.setattr(flip, "make_estimator", lambda *a, **k: spy)
    x = pd.DataFrame({"a": np.arange(4.0)})
    weight = switch_weights([0, 1, 1, 0], [0, 0, 1, 1], 5)
    est, _ = fit_side("histgb", x, np.array([0, 1, 1, 0]), sample_weight=weight)
    np.testing.assert_array_equal(est.fit_weight, weight)
    est, _ = fit_side("histgb", x, np.array([0, 1, 1, 0]))
    assert est.fit_weight is None
    # The bundle carries the weight only as a record; prediction is the same with or without it.
    df = pd.DataFrame({"pm25_ug_m3": [50.0, 150.0]})
    b1 = build_bundle(family="d", up_model=spy, down_model=ComplementModel(spy), tau_up=0.5, tau_down=0.5,
                      feature_cols=["pm25_ug_m3"], variant="p2", switch_weight=20)
    b0 = dict(b1, switch_weight=None)
    for b in (b0, b1):
        pred, p = predict_flip(b, df)
        np.testing.assert_allclose(p, [0.6, 0.4])  # up: P(alert); down: 1 − P(alert)
        assert pred.tolist() == [1, 1]


def test_logistic_pipeline_gets_the_weight_on_its_classifier():
    rng = np.random.default_rng(0)
    x = pd.DataFrame({c: rng.normal(size=200) for c in ("a", "b")})
    y = (x["a"] > 0).astype(int).to_numpy()
    w = np.where(y == 1, 20.0, 1.0)
    p_w = fit_side("logreg", x, y, sample_weight=w)[0].predict_proba(x)[:, 1].mean()
    p_0 = fit_side("logreg", x, y)[0].predict_proba(x)[:, 1].mean()
    assert p_w > p_0


def test_complement_model_flips_the_probability():
    m = ComplementModel(_constant(0.7))
    np.testing.assert_allclose(m.predict_proba(np.zeros((3, 1)))[:, 1], [0.3, 0.3, 0.3])


def test_labels_stay_inside_the_split():
    t = pd.to_datetime(["2015-12-31 22:00", "2015-12-31 23:00", "2016-06-30 23:00", "2016-07-01 00:00"])
    frame = pd.DataFrame(
        {
            "event_time_local": t,
            "target_time_local": t + pd.Timedelta(hours=1),
            "split": ["train", "train", "val", "test"],
        }
    )
    # The last train hour's label (2016-01-01 00:00) is in val; the last val hour's label is in test.
    assert purge_to_split(frame).tolist() == [True, False, False, True]


def test_variant_rule_switch_accuracy_under_the_f1_condition():
    cands = [
        {"variant": "p1_nozone", "w": None, "val_f1": 0.905, "val_switch_accuracy": 0.31},
        {"variant": "p1_zone", "w": None, "val_f1": 0.890, "val_switch_accuracy": 0.40},  # F1 too low
        {"variant": "p2", "w": 10.0, "val_f1": 0.896, "val_switch_accuracy": 0.33},
        {"variant": "p2", "w": 5.0, "val_f1": 0.899, "val_switch_accuracy": 0.33},
    ]
    best = choose_variant(cands, old_val_f1=0.8976)
    assert (best["variant"], best["w"]) == ("p2", 5.0)  # tie on accuracy → higher F1
    with pytest.raises(ValueError):
        choose_variant(cands[1:2], old_val_f1=0.8976)


def test_sentinel_feature_set_adds_the_h3a_group():
    assert flip_feature_cols("base") == FLIP_FEATURE_COLS
    sentinel = flip_feature_cols("sentinel")
    assert sentinel[: len(FLIP_FEATURE_COLS)] == FLIP_FEATURE_COLS
    assert all(c.startswith("rg_") for c in sentinel[len(FLIP_FEATURE_COLS):])
    with pytest.raises(ValueError):
        flip_feature_cols("other")
