"""External audit tables joining weather-normalized trends against EDGAR HTAP v3 & MEIC."""

from __future__ import annotations

import pandas as pd

from src.policy_eval.constants import N_FOLDS
from src.policy_eval.normalize import PollutantRunResult, aggregate_with_fold_ci


def build_monthly_trends(
    results: list[PollutantRunResult],
    edgar_station: pd.DataFrame,
    meic_monthly: pd.DataFrame,
) -> pd.DataFrame:
    """Monthly (2013-01..2017-12) Observed vs Weather-Normalized + EDGAR + MEIC (city + 12 stations)."""
    # Deduplicate EDGAR on unique 0.1-deg grid cells for city-level totals
    ed_city = (
        edgar_station.drop_duplicates(subset=["grid_lat", "grid_lon", "year", "month"])
        .groupby(["year", "month"], as_index=False)[
            ["edgar_energy_ton", "edgar_industry_ton", "edgar_residential_ton", "edgar_traffic_ton", "edgar_key_total_ton"]
        ]
        .sum()
    )

    frames: list[pd.DataFrame] = []
    for res in results:
        df = res.hourly_norm
        # City-level (station_key = 0)
        city = aggregate_with_fold_ci(df, ["year", "month"])
        city.insert(0, "pollutant", res.pollutant)
        city.insert(1, "scope", "city")
        city.insert(2, "station_key", 0)
        city.insert(3, "station_name", "ALL_STATIONS")
        city.insert(4, "district", "Beijing")
        city = city.merge(ed_city, on=["year", "month"], how="left").merge(meic_monthly, on=["year", "month"], how="left")
        frames.append(city)

        # Station-level (1..12)
        st = aggregate_with_fold_ci(df, ["station_key", "station_name", "district", "year", "month"])
        st.insert(0, "pollutant", res.pollutant)
        st.insert(1, "scope", "station")
        st = st.merge(
            edgar_station.drop(columns=["grid_lat", "grid_lon"]),
            on=["station_name", "year", "month"],
            how="left",
        ).merge(meic_monthly, on=["year", "month"], how="left")
        frames.append(st)

    out = pd.concat(frames, ignore_index=True)
    out = out.sort_values(["pollutant", "scope", "station_key", "year", "month"]).reset_index(drop=True)
    return out


def build_annual_audit(
    results: list[PollutantRunResult],
    edgar_station: pd.DataFrame,
    meic_monthly: pd.DataFrame,
) -> pd.DataFrame:
    """Annual (2013..2017) city-level policy audit with 2013=100 index + EDGAR & MEIC indices."""
    ed_city_yr = (
        edgar_station.drop_duplicates(subset=["grid_lat", "grid_lon", "year", "month"])
        .groupby("year", as_index=False)[
            ["edgar_energy_ton", "edgar_industry_ton", "edgar_residential_ton", "edgar_traffic_ton", "edgar_key_total_ton"]
        ]
        .sum()
        .sort_values("year")
    )
    for col in ("edgar_energy_ton", "edgar_industry_ton", "edgar_residential_ton", "edgar_traffic_ton", "edgar_key_total_ton"):
        base_val = float(ed_city_yr.iloc[0][col])
        ed_city_yr[col.replace("_ton", "_index")] = ed_city_yr[col] / base_val * 100.0

    meic_yr = (
        meic_monthly.groupby("year", as_index=False)[
            ["meic_industry", "meic_heating", "meic_power", "meic_residential", "meic_transportation", "meic_emission"]
        ]
        .sum()
        .sort_values("year")
    )
    meic_yr["meic_emission_index"] = meic_yr["meic_emission"] / float(meic_yr.iloc[0]["meic_emission"]) * 100.0

    frames: list[pd.DataFrame] = []
    for res in results:
        ann = aggregate_with_fold_ci(res.hourly_norm, ["year"]).sort_values("year")
        ann.insert(0, "pollutant", res.pollutant)
        base_obs = float(ann.iloc[0]["observed"])
        base_norm = float(ann.iloc[0]["norm_seasonal"])
        ann["obs_index_2013"] = ann["observed"] / base_obs * 100.0
        ann["norm_index_2013"] = ann["norm_seasonal"] / base_norm * 100.0
        ann["obs_pct_vs_2013"] = ann["obs_index_2013"] - 100.0
        ann["norm_pct_vs_2013"] = ann["norm_index_2013"] - 100.0
        ann = ann.merge(ed_city_yr, on="year", how="left").merge(
            meic_yr[["year", "meic_emission", "meic_emission_index"]], on="year", how="left"
        )
        frames.append(ann)

    return pd.concat(frames, ignore_index=True)


def build_heating_season_audit(results: list[PollutantRunResult]) -> pd.DataFrame:
    """Heating seasons (Nov-Feb: 2013/14, 2014/15, 2015/16, 2016/17 + Nov-Dec 2017/18)."""
    frames: list[pd.DataFrame] = []
    valid_seasons = ("2013/14", "2014/15", "2015/16", "2016/17", "2017/18")
    for res in results:
        hs = res.hourly_norm[res.hourly_norm["heating_season"].isin(valid_seasons)]
        agg = aggregate_with_fold_ci(hs, ["heating_season"]).sort_values("heating_season")
        agg.insert(0, "pollutant", res.pollutant)
        base_obs = float(agg.iloc[0]["observed"])
        base_norm = float(agg.iloc[0]["norm_seasonal"])
        agg["obs_index"] = agg["observed"] / base_obs * 100.0
        agg["norm_index"] = agg["norm_seasonal"] / base_norm * 100.0
        frames.append(agg)
    return pd.concat(frames, ignore_index=True)


def build_station_audit(
    results: list[PollutantRunResult],
    edgar_station: pd.DataFrame,
) -> pd.DataFrame:
    """12-station policy audit comparing 2013 vs 2017 (Observed, Weather-Normalized, EDGAR)."""
    ed_yr = (
        edgar_station[edgar_station["year"].isin([2013, 2017])]
        .groupby(["station_name", "year"], as_index=False)[
            ["edgar_energy_ton", "edgar_industry_ton", "edgar_residential_ton", "edgar_traffic_ton", "edgar_key_total_ton"]
        ]
        .sum()
    )
    ed_piv = ed_yr.pivot(index="station_name", columns="year", values="edgar_key_total_ton").reset_index()
    ed_piv["edgar_pct_change_2013_2017"] = (ed_piv[2017] - ed_piv[2013]) / ed_piv[2013] * 100.0
    ed_piv = ed_piv.rename(columns={2013: "edgar_total_2013", 2017: "edgar_total_2017"})

    frames: list[pd.DataFrame] = []
    for res in results:
        sub = res.hourly_norm[res.hourly_norm["year"].isin([2013, 2017])]
        agg = aggregate_with_fold_ci(sub, ["station_key", "station_name", "district", "year"])
        piv = agg.pivot(
            index=["station_key", "station_name", "district"],
            columns="year",
            values=["observed", "norm_seasonal", "met_anomaly"],
        )
        piv.columns = [f"{col}_{yr}" for col, yr in piv.columns]
        piv = piv.reset_index()
        piv.insert(0, "pollutant", res.pollutant)
        piv["obs_pct_change_2013_2017"] = (piv["observed_2017"] - piv["observed_2013"]) / piv["observed_2013"] * 100.0
        piv["norm_pct_change_2013_2017"] = (
            (piv["norm_seasonal_2017"] - piv["norm_seasonal_2013"]) / piv["norm_seasonal_2013"] * 100.0
        )
        piv["met_bias_pct_points"] = piv["obs_pct_change_2013_2017"] - piv["norm_pct_change_2013_2017"]
        piv = piv.merge(ed_piv, on="station_name", how="left")
        frames.append(piv)

    return pd.concat(frames, ignore_index=True).sort_values(["pollutant", "station_key"]).reset_index(drop=True)
