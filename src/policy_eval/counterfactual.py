"""5x5 What-If Policy Counterfactual Matrix (Emission Year A x Weather Year B, 2013-2017)."""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from src.policy_eval.constants import (
    FEATURES_M2,
    MODERATE_PM25_THRESHOLD,
    POLLUTANT_LABELS,
    SEVERE_PM25_THRESHOLD,
    YEARS_5Y,
    assert_no_leakage,
)


def compute_whatif_matrix(
    base: pd.DataFrame,
    target_col: str,
    model: HistGradientBoostingRegressor,
) -> pd.DataFrame:
    """Evaluate all 25 pairs (emission_year in 2013..2017) x (weather_year in 2013..2017).

    Takes actual hourly meteorological conditions of weather_year, shifts only `date_unix`
    to match the same calendar position in emission_year (keeping day_of_year, weekday, hour,
    station_key, and full weather vector intact). Computes both direct model counterfactual mean
    and residual-calibrated exceedance hours (PM2.5 >= 115 and >= 75 ug/m3).
    """
    assert_no_leakage(FEATURES_M2)
    label = POLLUTANT_LABELS[target_col]
    sub_all = base[base[target_col].notna()].copy()

    # Use common calendar day range across all 5 years? Keep full available hours per weather_year
    # (note 2013 starts Jan 17; shifting date_unix by exact year offset keeps exact calendar phase).
    year_day_anchor = {yr: (pd.Timestamp(f"{yr}-01-01") - pd.Timestamp("2013-01-01")).days for yr in YEARS_5Y}

    rows: list[dict] = []
    for w_yr in YEARS_5Y:
        w_df = sub_all[sub_all["year"] == w_yr].reset_index(drop=True)
        X_base = w_df[list(FEATURES_M2)].to_numpy(dtype=np.float32)
        obs = w_df[target_col].to_numpy(dtype=float)
        pred_actual = np.clip(model.predict(X_base), 0.0, None)
        st_keys = w_df["station_key"].to_numpy(dtype=int)
        st_names = w_df["station_name"].to_numpy()
        districts = w_df["district"].to_numpy()

        # Precompute per-station masks
        st_masks = {sk: (st_keys == sk) for sk in range(1, 13)}
        st_meta = {
            int(r.station_key): (str(r.station_name), str(r.district))
            for r in w_df[["station_key", "station_name", "district"]].drop_duplicates().itertuples(index=False)
        }

        for e_yr in YEARS_5Y:
            if e_yr == w_yr:
                pred_cf = pred_actual.copy()
            else:
                shift_days = year_day_anchor[e_yr] - year_day_anchor[w_yr]
                X_cf = X_base.copy()
                # date_unix is column 0 of FEATURES_M2; clamp inside [16, 1825]
                X_cf[:, 0] = np.clip(X_base[:, 0] + shift_days, 16.0, 1825.0)
                pred_cf = np.clip(model.predict(X_cf), 0.0, None)

            delta_em = pred_cf - pred_actual
            # Calibrated counterfactual preserves exact unobserved extreme weather residual of weather_year
            cf_calibrated = np.clip(obs + delta_em, 0.0, None)

            # City-level aggregate (station_key = 0)
            obs_ge_115 = int((obs >= SEVERE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
            cf_ge_115 = int((cf_calibrated >= SEVERE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
            obs_ge_75 = int((obs >= MODERATE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
            cf_ge_75 = int((cf_calibrated >= MODERATE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0

            rows.append(
                {
                    "pollutant": label,
                    "scope": "city",
                    "station_key": 0,
                    "station_name": "ALL_STATIONS",
                    "district": "Beijing",
                    "emission_year": int(e_yr),
                    "weather_year": int(w_yr),
                    "n_hours": int(len(w_df)),
                    "observed_mean": float(obs.mean()),
                    "model_actual_mean": float(pred_actual.mean()),
                    "counterfactual_mean": float(cf_calibrated.mean()),
                    "model_counterfactual_mean": float(pred_cf.mean()),
                    "delta_vs_actual": float(cf_calibrated.mean() - obs.mean()),
                    "delta_pct_vs_actual": float((cf_calibrated.mean() - obs.mean()) / obs.mean() * 100.0) if obs.mean() > 0 else 0.0,
                    "observed_hours_ge_115": obs_ge_115,
                    "counterfactual_hours_ge_115": cf_ge_115,
                    "delta_hours_ge_115": int(cf_ge_115 - obs_ge_115),
                    "observed_hours_ge_75": obs_ge_75,
                    "counterfactual_hours_ge_75": cf_ge_75,
                    "delta_hours_ge_75": int(cf_ge_75 - obs_ge_75),
                }
            )

            # Per-station rows
            for sk, mask in st_masks.items():
                if not mask.any():
                    continue
                sname, dist = st_meta[sk]
                obs_s = obs[mask]
                pred_a_s = pred_actual[mask]
                pred_c_s = pred_cf[mask]
                cf_s = cf_calibrated[mask]
                o115 = int((obs_s >= SEVERE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
                c115 = int((cf_s >= SEVERE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
                o75 = int((obs_s >= MODERATE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
                c75 = int((cf_s >= MODERATE_PM25_THRESHOLD).sum()) if label == "PM2.5" else 0
                rows.append(
                    {
                        "pollutant": label,
                        "scope": "station",
                        "station_key": int(sk),
                        "station_name": sname,
                        "district": dist,
                        "emission_year": int(e_yr),
                        "weather_year": int(w_yr),
                        "n_hours": int(mask.sum()),
                        "observed_mean": float(obs_s.mean()),
                        "model_actual_mean": float(pred_a_s.mean()),
                        "counterfactual_mean": float(cf_s.mean()),
                        "model_counterfactual_mean": float(pred_c_s.mean()),
                        "delta_vs_actual": float(cf_s.mean() - obs_s.mean()),
                        "delta_pct_vs_actual": float((cf_s.mean() - obs_s.mean()) / obs_s.mean() * 100.0) if obs_s.mean() > 0 else 0.0,
                        "observed_hours_ge_115": o115,
                        "counterfactual_hours_ge_115": c115,
                        "delta_hours_ge_115": int(c115 - o115),
                        "observed_hours_ge_75": o75,
                        "counterfactual_hours_ge_75": c75,
                        "delta_hours_ge_75": int(c75 - o75),
                    }
                )

    return pd.DataFrame(rows)
