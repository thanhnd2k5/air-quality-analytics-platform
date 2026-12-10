"""Group explanations: every feature in one group, coherent PM swaps, Vietnamese sentences."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.classification import explain as ex
from src.classification import multi_horizon as mh


@pytest.mark.parametrize("cols", [mh.CAUSAL_FEATURES, mh.PERFECT_PROG_FEATURES])
def test_every_feature_is_in_exactly_one_group(cols):
    groups = ex.feature_groups(cols)
    flat = [c for g in groups.values() for c in g]
    assert sorted(flat) == sorted(cols)
    assert len(flat) == len(set(flat))
    assert set(ex.EXPLAINED_GROUPS) | {ex.GROUP_STATION} == set(groups)
    for g in ex.EXPLAINED_GROUPS:
        assert groups[g], f"group {g} is empty"


def test_station_and_neighbour_pm_share_one_group():
    for c in ("pm25_ug_m3", "neighbor_pm25_mean", "spatial_gradient", "upwind_pm25"):
        assert ex.group_of(c) == ex.GROUP_PM_NOW
    assert ex.GROUP_NAME_VI[ex.GROUP_PM_NOW] == "Mức bụi hiện tại (trạm + xung quanh)"
    assert ex.group_of("station_key") == ex.GROUP_STATION
    assert ex.group_of("fut_wind_speed_m_s") == ex.GROUP_WEATHER


def test_unknown_feature_raises():
    with pytest.raises(KeyError):
        ex.group_of("mystery_column")


def _row(**kw) -> dict:
    base = {
        "station_key": 1,
        "cluster_id": 0,
        "hour": 5,
        "month": 12,
        "day_of_week": 2,
        "season_code": 0,
        "pm25_ug_m3": 100.0,
        "pm25_lag_1": 50.0,
        "pm25_lag_24": 20.0,
        "pm25_delta_1": 50.0,
        "neighbor_pm25_mean": 80.0,
        "neighbor_pm25_lag1": 40.0,
        "spatial_gradient": 20.0,
        "upwind_pm25": 90.0,
        "upwind_pm25_lag1": 60.0,
        "upwind_minus_local": -10.0,
        "temperature_c": -3.0,
        "wind_speed_m_s": 1.0,
        "pm10_ug_m3": 150.0,
    }
    base.update(kw)
    return base


def _frames():
    x = pd.DataFrame([_row()])
    bg = pd.DataFrame(
        [
            _row(
                pm25_ug_m3=20.0,
                pm25_lag_1=20.0,
                pm25_lag_24=40.0,
                pm25_delta_1=0.0,
                neighbor_pm25_mean=25.0,
                neighbor_pm25_lag1=25.0,
                spatial_gradient=-5.0,
                upwind_pm25=np.nan,
                upwind_pm25_lag1=30.0,
                upwind_minus_local=np.nan,
                temperature_c=5.0,
                wind_speed_m_s=4.0,
                hour=17,
                pm10_ug_m3=30.0,
            )
        ]
    )
    return x, bg, ex.feature_groups(list(x.columns))


def test_weather_swap_touches_only_weather():
    x, bg, groups = _frames()
    out = ex.swap_group(x, bg, ex.GROUP_WEATHER, groups)
    assert out.loc[0, "wind_speed_m_s"] == 4.0 and out.loc[0, "temperature_c"] == 5.0
    unchanged = [c for c in x.columns if c not in groups[ex.GROUP_WEATHER]]
    pd.testing.assert_frame_equal(out[unchanged], x[unchanged])


def test_level_swap_takes_background_level_and_keeps_own_shape():
    x, bg, groups = _frames()
    out = ex.swap_group(x, bg, ex.GROUP_PM_NOW, groups)
    assert out.loc[0, "pm25_ug_m3"] == 20.0
    expected_lag1 = np.expm1(np.log1p(20.0) + np.log1p(50.0) - np.log1p(100.0))
    assert out.loc[0, "pm25_lag_1"] == pytest.approx(expected_lag1)
    assert out.loc[0, "pm25_delta_1"] == pytest.approx(20.0 - expected_lag1)
    assert out.loc[0, "spatial_gradient"] == pytest.approx(20.0 - 25.0)
    # background upwind missing → upwind lag copied from the background row
    assert np.isnan(out.loc[0, "upwind_pm25"])
    assert out.loc[0, "upwind_pm25_lag1"] == 30.0
    assert out.loc[0, "temperature_c"] == -3.0  # other groups untouched


def test_trend_swap_keeps_own_level_and_takes_background_shape():
    x, bg, groups = _frames()
    out = ex.swap_group(x, bg, ex.GROUP_TREND, groups)
    assert out.loc[0, "pm25_ug_m3"] == 100.0
    assert out.loc[0, "pm25_lag_1"] == pytest.approx(100.0)  # background was flat
    assert out.loc[0, "pm25_lag_24"] == pytest.approx(np.expm1(np.log1p(100.0) + np.log1p(40.0) - np.log1p(20.0)))
    assert out.loc[0, "pm25_delta_1"] == pytest.approx(0.0)
    assert out.loc[0, "neighbor_pm25_lag1"] == pytest.approx(80.0)


def test_contributions_land_on_the_group_the_model_uses():
    x, bg, groups = _frames()
    bgs = pd.concat([bg] * 3, ignore_index=True)

    def predict(frame: pd.DataFrame) -> np.ndarray:
        p_red = np.clip(0.9 - 0.2 * (frame["wind_speed_m_s"].to_numpy() - 1.0), 0, 1)
        out = np.zeros((len(frame), 4))
        out[:, 3] = p_red
        out[:, 0] = 1 - p_red
        return out

    base, swapped = ex.group_contributions(predict, x, bgs, groups)
    assert base[0, 3] == pytest.approx(0.9)
    assert swapped[ex.GROUP_WEATHER][0, 3] == pytest.approx(0.3)
    for g in (ex.GROUP_PM_NOW, ex.GROUP_TREND, ex.GROUP_OTHER, ex.GROUP_CALENDAR):
        assert swapped[g][0, 3] == pytest.approx(0.9)
    rows = ex.explanation_rows(
        pd.DataFrame(
            {
                "station_key": [1],
                "station_name": ["A"],
                "event_time_local": [pd.Timestamp("2016-12-01 05:00")],
                "target_time_local": [pd.Timestamp("2016-12-02 05:00")],
            }
        ),
        base,
        swapped,
        horizon=24,
        model_version="v3_horizons",
        pred_level=np.array([3]),
    )
    assert len(rows) == len(ex.EXPLAINED_GROUPS)
    top = rows.sort_values("rank").iloc[0]
    assert top["group_code"] == ex.GROUP_WEATHER
    assert top["contribution_pp"] == pytest.approx(60.0)
    assert "giảm 60.0 điểm %" in top["sentence_vi"]
    assert sorted(rows["rank"]) == list(range(1, len(ex.EXPLAINED_GROUPS) + 1))


def test_sentences():
    s = ex.sentence_vi(ex.GROUP_WEATHER, 12.34, "p_red")
    assert s == "Nếu gió, nhiệt độ và độ ẩm lúc đó như trung bình mùa thì khả năng báo Đỏ giảm 12.3 điểm %."
    assert "tăng 4.0" in ex.sentence_vi(ex.GROUP_WEATHER, -4.0, "p_ge_cam")
    assert "từ Cam trở lên" in ex.sentence_vi(ex.GROUP_WEATHER, -4.0, "p_ge_cam")
    assert "gần như không đổi" in ex.sentence_vi(ex.GROUP_CALENDAR, 0.1, "p_red")


def test_background_is_same_station_same_season_and_reproducible():
    train = pd.DataFrame(
        {
            "station_key": np.repeat([1, 2], 200),
            "season_code": np.tile(np.repeat([0, 1], 100), 2),
            "v": np.arange(400),
        }
    )
    a = ex.sample_background(train, 2, 1, k=50)
    b = ex.sample_background(train, 2, 1, k=50)
    assert len(a) == 50 and a["v"].tolist() == b["v"].tolist()
    assert set(a["station_key"]) == {2} and set(a["season_code"]) == {1}


def test_cap_keeps_red_first_then_most_likely_cam():
    pred = np.array([3, 2, 2, 1, 3, 2])
    p_ge = np.array([0.9, 0.5, 0.8, 0.1, 0.95, 0.7])
    assert ex.select_rows_to_explain(pred, p_ge).tolist() == [0, 1, 2, 4, 5]
    assert ex.select_rows_to_explain(pred, p_ge, cap=3).tolist() == [0, 2, 4]


# ---------------------------------------------------------------------------
# H3a sentinel group ("Trạm gác ngoài Bắc Kinh")
# ---------------------------------------------------------------------------
def test_sentinel_columns_form_their_own_group_only_when_present():
    groups = ex.feature_groups(mh.CAUSAL_SENTINEL_FEATURES)
    assert sorted(groups[ex.GROUP_SENTINEL]) == sorted(mh.SENTINEL_FEATURES)
    assert ex.explained_groups(groups) == ex.EXPLAINED_GROUPS_SENTINEL
    assert ex.GROUP_NAME_VI[ex.GROUP_SENTINEL] == "Trạm gác ngoài Bắc Kinh"
    base = ex.feature_groups(mh.CAUSAL_FEATURES)
    assert ex.GROUP_SENTINEL not in base and ex.explained_groups(base) == ex.EXPLAINED_GROUPS


def test_every_sentinel_column_belongs_to_one_point():
    per_point = ex.sentinel_point_columns(mh.SENTINEL_FEATURES)
    flat = [c for v in per_point.values() for c in v]
    assert sorted(flat) == sorted(mh.SENTINEL_FEATURES) and len(flat) == len(set(flat))
    # ring-level "north-west" columns go to that ring's north-west point
    assert "rg_near_nw_north_wind_strong" in per_point["zjk"]
    assert "rg_far_nw_pressure_minus_bj" in per_point["eh"]


def test_wind_phrase_uses_the_direction_the_wind_comes_from():
    from src.regional.features import wind_uv

    u, v = wind_uv([6.0], [0.0])  # from the north
    assert ex.wind_phrase_vi(6.0, float(u[0]), float(v[0])) == "gió bắc 6 m/s"
    u, v = wind_uv([3.0], [225.0])
    assert ex.wind_phrase_vi(3.0, float(u[0]), float(v[0])) == "gió tây nam 3 m/s"
    assert ex.wind_phrase_vi(float("nan"), 0.0, 0.0) == ""


def test_summary_names_the_leading_sentinel_point_only_when_the_group_is_on_top():
    base = np.array([[0.1, 0.1, 0.1, 0.7], [0.1, 0.1, 0.1, 0.7]])
    swapped = {g: base.copy() for g in ex.EXPLAINED_GROUPS_SENTINEL}
    swapped[ex.GROUP_SENTINEL] = np.array([[0.1, 0.1, 0.4, 0.4], [0.1, 0.1, 0.1, 0.7]])
    meta = pd.DataFrame(
        {
            "station_key": [1, 1],
            "station_name": ["A", "A"],
            "event_time_local": [pd.Timestamp("2016-12-01 05:00"), pd.Timestamp("2016-12-01 06:00")],
            "target_time_local": [pd.Timestamp("2016-12-02 05:00"), pd.Timestamp("2016-12-02 06:00")],
        }
    )
    lead = ["Rõ nhất ở Trương Gia Khẩu, lúc đó gió bắc 6 m/s: riêng điểm này góp +20.0 điểm %.", ""]
    rows = ex.explanation_rows(meta, base, swapped, horizon=24, model_version="v3_horizons", pred_level=np.array([3, 3]), sentinel_lead=lead)
    first = rows[rows["event_time_local"] == meta["event_time_local"][0]].sort_values("rank")
    assert first.iloc[0]["group_code"] == ex.GROUP_SENTINEL
    assert "trạm gác ngoài Bắc Kinh (+30.0 điểm %)" in first.iloc[0]["summary_vi"]
    assert "Trương Gia Khẩu" in first.iloc[0]["summary_vi"] and "Trương Gia Khẩu" in first.iloc[0]["sentence_vi"]
    second = rows[rows["event_time_local"] == meta["event_time_local"][1]]
    assert not second["summary_vi"].str.contains("Trương Gia Khẩu").any()


def test_sentinel_leads_pick_the_point_with_the_largest_own_swap():
    cols = list(mh.SENTINEL_FEATURES)
    x = pd.DataFrame([np.ones(len(cols))], columns=cols)
    bg = pd.DataFrame(np.zeros((3, len(cols))), columns=cols)

    def predict(frame):
        # p(Đỏ) rises with Bảo Định's pressure only.
        p = 0.2 + 0.5 * frame["rg_bd_pressure_msl"].to_numpy(dtype=float)
        return np.column_stack([1 - p, np.zeros_like(p), np.zeros_like(p), p])

    groups = ex.feature_groups(cols)
    base_p, swapped = ex.group_contributions(predict, x, bg, groups, explained=[ex.GROUP_SENTINEL])
    leads, info = ex.sentinel_leads(predict, x, bg, groups, base_p, swapped, np.array([3]))
    assert info == {"top_sentinel": 1, "named": 1}
    assert leads[0].startswith("Rõ nhất ở Bảo Định") and "+50.0 điểm %" in leads[0]
