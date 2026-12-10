# H3a — Trạm gác ngoài Bắc Kinh (sentinel weather), val-only ablation

**Decision:** keep the group for H2/H3/H3b. Near ring: `KEEP` (it helps at every horizon on val). Far ring: `KEEP_FAR` under the rule below.  
**Source:** `ablation_report.json`, `ablation_by_horizon.csv`, `ablation_deltas.csv`, `north_wind_threshold.csv`, `coverage_by_point.csv`, `coverage_beijing_reference.json`, `fetch_meta.json` (all in `artifacts/regional/`).  
**Scope:** fit on train (≤ 2015-12-31), score on val (2016 H1). **Test (2016 H2) was not used in any fit, threshold or metric.** The test numbers come later, inside H2/H3/H3b, with this group switched on or off.

## What was fetched

Open-Meteo archive, one call per point, 2013-03-01 → 2017-02-28, `Asia/Shanghai`, variables `pressure_msl, temperature_2m, dew_point_2m, relative_humidity_2m, wind_speed_10m, wind_direction_10m, precipitation, boundary_layer_height`. Only coordinates, dates and variable names were sent. Raw responses are cached in `data/external/regional/raw/` (gitignored), so a rerun makes no request. One call returned HTTP 502 once and succeeded on retry.

| Vòng | Điểm | km | Hướng (°) | Giờ có / giờ cần | Tỉ lệ thiếu (mọi biến) |
|---|---|---:|---:|---:|---:|
| near | Zhangjiakou (zjk) | 161 | 307 | 35 064 / 35 064 | 0 |
| near | Baoding (bd) | 140 | 216 | 35 064 / 35 064 | 0 |
| near | Tianjin (tj) | 110 | 141 | 35 064 / 35 064 | 0 |
| near (optional) | Chengde (cd) | 176 | 48 | 35 064 / 35 064 | 0 |
| far | Hohhot (hh) | 408 | 286 | 35 064 / 35 064 | 0 |
| far | Erenhot (eh) | 555 | 320 | 35 064 / 35 064 | 0 |
| far (optional) | Shijiazhuang (sjz) | 264 | 219 | 35 064 / 35 064 | 0 |
| control (not in group) | Beijing centre (bjc) | 0 | – | 35 064 / 35 064 | 0 |

Beijing reference for the "NW − Beijing" differences: the UCI station weather the feature matrix already uses (PRES, TEMP), hourly mean over the stations present. Missing at 8 of 33 648 hours (0.024%) in 2013-03 → 2016-12; those hours stay NaN.

## Features (`src/regional/features.py`, origin hour t, reads ≤ t only)

Per point (18 columns): value at t of pressure, temperature, dew point, RH, wind speed, wind u, wind v, precipitation, BLH; change over 3/6/12 h of pressure, temperature, dew point. Per ring (3 columns): NW pressure − Beijing, NW temperature − Beijing, strong-north-wind flag at the NW point (near: Zhangjiakou, far: Erenhot). Near ring 75 columns, far ring 57.

No fill: a missing sentinel hour stays NaN, a change is NaN when either end is missing, the flag is NaN when speed or direction is missing. The join key is the naive local hour; tz-aware input is converted to Asia/Shanghai first. The unit tests (`tests/unit/test_regional_features.py`) check all four properties and that the values at t do not change when data after t is changed.

**North-wind threshold, chosen on val** (rule fixed in `src/regional/constants.py`): among the 628 val city-hours with city-mean PM2.5 ≥ 115, the flag at Zhangjiakou that best separates "city mean < 115 at t+12" (largest Youden J). Chosen: **2.0 m/s** (J = 0.30; 3 m/s gives 0.16). 2.0 is the lowest grid value, so the flag is close to "wind from the north sector at all". The grid was not extended after the result was seen.

## Ablation (val, average precision; label PM2.5(t+h) ≥ 115 per station, label inside split)

Light HistGB (`ABLATION_HISTGB_PARAMS`), same rows for every config. Base = `FEATURE_COLS_V2` (45 columns). Control `bjc` = the same 18 ERA5 columns at the Beijing centre. It is there to separate "weather from outside the city" from "weather variables the base does not have" (pressure, wind direction and BLH are not in the base).

| h | base | +bjc (control) | +near | +far | +near+far | +bjc+near+far |
|---:|---:|---:|---:|---:|---:|---:|
| 6 | 0.714 | 0.774 | 0.805 | 0.779 | 0.806 | 0.807 |
| 12 | 0.524 | 0.604 | 0.671 | 0.709 | 0.712 | 0.711 |
| 24 | 0.326 | 0.348 | 0.455 | 0.571 | 0.558 | 0.567 |

Val positive rate ≈ 15–16%. Gains with 95% paired day-block bootstrap intervals (1 000 resamples, day = block):

| h | near vs base | near+far vs near (far-ring rule) | bjc vs base | bjc+near+far vs bjc |
|---:|---|---|---|---|
| 6 | +0.091 [0.056, 0.141] | +0.001 [−0.007, 0.009] | +0.060 [0.033, 0.097] | +0.033 [0.013, 0.058] |
| 12 | +0.147 [0.089, 0.200] | +0.041 [0.019, 0.068] | +0.081 [0.033, 0.120] | +0.107 [0.060, 0.161] |
| 24 | +0.129 [0.074, 0.184] | +0.103 [0.043, 0.166] | +0.021 [−0.035, 0.073] | +0.219 [0.143, 0.298] |

Other metrics (ROC-AUC, Brier, F1 at 0.5, accuracy and AP on hours where the state changes) are in `ablation_by_horizon.csv`. They move in the same direction.

**Reading.**
- Richer weather at Beijing itself (control) explains part of the gain at 6 h and 12 h and almost none at 24 h.
- Over and above that control, the sentinels add +0.03 / +0.11 / +0.22 AP at 6 / 12 / 24 h. The farther the horizon, the more the gain comes from outside the city. That matches the reason for H3a.
- At 24 h the far ring alone (0.571) scores above near+far (0.558). This was not part of the rule and does not change the decision. Recheck it when the group is wired into H3.

## Rule (fixed in code before the run)

Far ring kept only if, on val, base+near+far beats base+near in AP at every h ≥ 12 and the 95% CI is above zero at one or more of those horizons. Result: +0.041 at 12 h and +0.103 at 24 h, both CIs above zero → `KEEP_FAR`.

## Limits

- **Reanalysis, not a real-time feed.** Open-Meteo history is ERA5 reanalysis. ERA5 assimilates observations in 12-hour windows, so the value at hour t is partly informed by observations taken a few hours after t inside the same window. A real-time system would only have the analysis or forecast available at t. Treat these gains as an upper bound on an operational version. The Beijing-centre control has the same property, so the "beyond the control" column is less exposed, but not free of it.
- **Source mismatch in the differences.** The base matrix's Beijing weather is UCI station observation (TEMP, PRES, station pressure), not ERA5. So "NW − Beijing" mixes ERA5 sea-level pressure with observed station pressure. The constant offset does not matter to a tree; the temperature-dependent part is small. The plan's phrase "same kind of source as the Beijing weather" holds only for the PBL/fill data the repo fetched from Open-Meteo, not for the matrix's TEMP/PRES.
- The north-wind threshold and the ablation both use val, a small optimism on val for the configs with the flag. It is one parameter out of 75–195.
- F1 is at a fixed 0.5 cut-off, not tuned. AP is the primary metric.
- Val is one half-year (2016 H1) with one winter season. The CIs come from day blocks within it.
- Points are ERA5 grid cells (≈ 0.25°); `fetch_meta.json` has the cell centres returned.

## Round 2: the group inside H2 (t+1 flip) and H3b (episode end)

Script `scripts/run_sentinel_downstream.py`; full table `ablation_downstream.csv`; decisions in `artifacts/classification_v3/flip/sentinel_ablation/val_decision.json` and `artifacts/classification_v3/episode_end/sentinel_ablation/val_decision.json`. Both rings and the 2.0 m/s north-wind threshold as decided above. Each rule was written in code before its +sentinel model was scored on validation. H3 (multi-horizon) is not in this round.

**H2, t+1 flip model (p1_nozone, 57 → 189 columns): KEEP_BASE.** Rule `flip.SENTINEL_ADOPT_RULE`: F1 guard as in VARIANT_RULE, higher validation switch-hour accuracy, and the day-block CI of the gain above 0. Validation 2016 H1, Δ = +sentinel − base with 95% paired day-block CI:

| Metric | base (deployed v3_flip) | +sentinel | Δ |
|---|---:|---:|---:|
| Switch-hour accuracy, all (%) | 31.1 | 25.9 | -5.2 [-7.6, -2.8] pts |
| … up (%) | 33.4 | 33.2 | -0.2 [-3.2, +2.8] pts |
| … down (%) | 28.8 | 18.5 | -10.2 [-13.5, -6.9] pts |
| F1 | 0.9047 | 0.9023 | -0.0024 [-0.0064, +0.0012] |
| False alarms | 799 | 871 | +72 [+27, +116] |
| τ_up / τ_down | 0.50 / 0.60 | 0.50 / 0.75 | |
| Switch AP up / down (no CI) | 0.463 / 0.575 | 0.476 / 0.541 | |

The F1 guard holds (old locked validation F1 0.8976), but switch-hour accuracy falls, almost all on the down side. The threshold-free AP moves the same way on the down side and slightly up on the up side, so this is not only a τ effect. Test was **not** read for +sentinel; the deployed v3_flip, its bundle and `predictions_v3_flip.parquet` are unchanged; H2 has still touched test twice. In the +sentinel model the group takes 11.8% of the switch-F1 permutation importance (validation), mostly at the expense of neighbours/upwind (21.5%) and weather (4.7%) — it is used, it just does not help at one hour (`flip/sentinel_ablation/importance_groups_val.csv`).

**H3b, episode end (HistGB, + 42 north-west columns: Zhangjiakou, Erenhot, NW − Beijing, north-wind flag): ADOPT_SENTINEL.** Rule `episode_end.SENTINEL_ADOPT_RULE`: the station-episode CI of Δ mean IPCW Brier (6/12/24 h) entirely below 0 on validation. 95% episode-bootstrap CI:

| Split | Level | Brier mean base → +sentinel, Δ | C-index Δ | Median abs. error (h) Δ |
|---|---|---|---|---|
| val | station (626 ep.) | 0.1177 → 0.0812, -0.0365 [-0.0438, -0.0300] | +0.014 [+0.004, +0.025] | -1.0 [-1.0, -1.0] |
| val | city-wide (50 ep.) | 0.1359 → 0.0978, -0.0381 [-0.0636, -0.0161] | +0.025 [-0.004, +0.055] | -2.0 [-3.0, +0.0] |
| test (once) | station (802 ep.) | 0.1333 → 0.1192, -0.0142 [-0.0221, -0.0069] | +0.003 [-0.007, +0.013] | +0.0 [-1.0, +0.0] |
| test (once) | city-wide (65 ep.) | 0.1546 → 0.1338, -0.0209 [-0.0443, +0.0068] | +0.021 [-0.004, +0.048] | -1.0 [-2.0, +0.0] |

Against Kaplan–Meier on test, +sentinel Δ mean Brier is -0.0731 [-0.0818, -0.0641] (station) and -0.0692 [-0.0967, -0.0394] (city-wide): verdict MODEL_BETTER under the round-1 rule. The test gain over the round-1 model is well below the validation gain, and on city-wide episodes its interval includes 0. The deployed episode-end model is now the +sentinel one (see `artifacts/classification_v3/episode_end/decision_note.md`).

Importance (validation, grouped permutation on mean Brier): with the group, the north-west sentinels lead with 45.3%, then neighbours/upwind 25.9% (was 37.7%), level 17.6%, station wind 3.2% (was 13.4%).

Look-ahead sensitivity (validation only, not used for the decision): the same +sentinel fit with sentinel and Beijing series read k hours earlier. Val station mean Brier, base 0.1177; +sentinel at t 0.0812; 1 h earlier 0.0819; 3 h earlier 0.0812; 6 h earlier 0.0863; 12 h earlier 0.0983.
Read 12 h earlier, every ERA5 value used at t comes from an analysis window that closed by t, and 53% of the validation gain remains. So the gain is not only reanalysis look-ahead, but the part above that is not available in real time.

**Caveat (both tasks).** Sentinel weather is ERA5 reanalysis (Open-Meteo archive). ERA5 assimilates observations in 12-hour windows, so the value at hour t is partly informed by observations a few hours after t. Any gain is an upper bound for a real-time system, which would only have the analysis or forecast available at t. Time stamps (`time_alignment_check.json`): the hourly change of ERA5 temperature at the Beijing centre correlates with the UCI station mean 0.763 when ERA5 is taken 1 h later, 0.766 at the same hour, 0.637 1 h earlier: the ERA5 stamp may lead by up to about half an hour. Episode end is the task most exposed: it ends when a front arrives.
