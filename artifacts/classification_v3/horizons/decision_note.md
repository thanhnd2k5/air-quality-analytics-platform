# H3: four-level alert for the next day (+3 … +24 h), now with the sentinel group (upper bound)

## Feature set: +"Trạm gác ngoài Bắc Kinh" (H3a), chosen on validation

**Rule** (`src/classification/multi_horizon.py` → `FEATURE_SET_RULE`, written before the +sentinel run): one set for all 8 horizons; +sentinel only if the mean validation macro-F1 of the raw chosen model is higher (6 decimals, tie → base). Validation means: base 0.5072, +sentinel 0.5792 → **sentinel**. This folder now holds the +sentinel run; the base run is in `artifacts/classification_v3/horizons_base/` (models in `models/pm25_alert_v3_horizons_base/`).

**Run notes.** The +sentinel run was trained with `--skip-perfect-prog` (the first attempt was killed by low memory during the perfect-prog fit), so `metrics.csv` here has no four-level perfect-prog rows; they remain in `horizons_base/`. The training script scores test at the end of the run, as for the base run; that test reading happened before `decide`, but the rule and the code were fixed before the run and `decide` reads validation only. With sentinels, validation picked HistGB at every horizon (base used logistic regression at 15–24 h).

### Validation, raw chosen model (point values; the choice)

| h | model base → +sentinel | macro-F1 base | +sentinel | Δ | Δ kappa | Δ F1 Đỏ | Δ acc. giờ đổi mức |
|---|---|---|---|---|---|---|---|
| 3 | HistGB → HistGB | 0.711 | 0.723 | +0.012 | +0.016 | +0.012 | +0.050 |
| 6 | HistGB → HistGB | 0.607 | 0.646 | +0.038 | +0.064 | +0.044 | +0.112 |
| 9 | HistGB → HistGB | 0.539 | 0.613 | +0.074 | +0.126 | +0.078 | +0.152 |
| 12 | HistGB → HistGB | 0.492 | 0.573 | +0.082 | +0.162 | +0.075 | +0.160 |
| 15 | LR → HistGB | 0.458 | 0.560 | +0.102 | +0.207 | +0.098 | +0.237 |
| 18 | LR → HistGB | 0.437 | 0.537 | +0.100 | +0.231 | +0.109 | +0.230 |
| 21 | LR → HistGB | 0.414 | 0.507 | +0.094 | +0.252 | +0.116 | +0.229 |
| 24 | LR → HistGB | 0.400 | 0.475 | +0.075 | +0.242 | +0.116 | +0.201 |

### Test (2016 H2, read once), raw model, +sentinel − base, day-block bootstrap 95% CI

| h | macro-F1 | kappa (qw) | F1 Đỏ | acc. giờ đổi mức |
|---|---|---|---|---|
| 3 | +0.008 [+0.002, +0.013] | +0.010 [+0.006, +0.014] | +0.007 [+0.001, +0.015] | +0.037 [+0.022, +0.053] |
| 6 | +0.025 [+0.015, +0.036] | +0.049 [+0.033, +0.064] | +0.033 [+0.022, +0.046] | +0.093 [+0.068, +0.117] |
| 9 | +0.048 [+0.033, +0.062] | +0.089 [+0.062, +0.118] | +0.041 [+0.024, +0.059] | +0.129 [+0.094, +0.164] |
| 12 | +0.068 [+0.046, +0.090] | +0.136 [+0.103, +0.173] | +0.065 [+0.041, +0.092] | +0.158 [+0.117, +0.196] |
| 15 | +0.107 [+0.086, +0.129] | +0.190 [+0.151, +0.234] | +0.084 [+0.053, +0.110] | +0.212 [+0.172, +0.255] |
| 18 | +0.107 [+0.081, +0.133] | +0.191 [+0.140, +0.247] | +0.091 [+0.057, +0.121] | +0.209 [+0.167, +0.254] |
| 21 | +0.131 [+0.102, +0.161] | +0.207 [+0.150, +0.268] | +0.091 [+0.051, +0.126] | +0.211 [+0.169, +0.252] |
| 24 | +0.127 [+0.098, +0.158] | +0.219 [+0.155, +0.284] | +0.091 [+0.044, +0.134] | +0.185 [+0.143, +0.223] |

All other variants (the shown strip) are in `sentinel_ablation/bootstrap_test_sentinel_minus_base.csv`; model − persistence for both runs in `sentinel_ablation/bootstrap_test_vs_persistence.csv`.

### Test, macro-F1 of the deployed model − persistence (95% CI)

| h | base run | +sentinel run |
|---|---|---|
| 3 | +0.039 [+0.029, +0.049] | +0.046 [+0.035, +0.058] |
| 6 | +0.052 [+0.035, +0.072] | +0.077 [+0.060, +0.096] |
| 9 | +0.064 [+0.047, +0.086] | +0.112 [+0.091, +0.136] |
| 12 | +0.058 [+0.036, +0.084] | +0.126 [+0.101, +0.156] |
| 15 | +0.036 [+0.014, +0.061] | +0.143 [+0.118, +0.174] |
| 18 | +0.034 [+0.009, +0.061] | +0.141 [+0.110, +0.176] |
| 21 | +0.017 [-0.007, +0.040] | +0.147 [+0.116, +0.181] |
| 24 | +0.025 [+0.001, +0.049] | +0.152 [+0.121, +0.185] |

### How much of the gain would survive in real time (validation, h = 24, diagnostic only)

ERA5 at hour t is fitted with observations from an assimilation window that can close up to ~12 h after t; a real-time analysis is a few hours old. `scripts/check_h3_sentinel_lag.py` refits the 24-h HistGB (decision alpha 0.5) with the sentinel and Beijing-reference series read k hours earlier. k = −24 reads the future and shows what real leakage looks like. Not used for the decision.

| sentinel data read | macro-F1 | kappa (qw) | share of the k = 0 gain |
|---|---|---|---|
| no sentinel group | 0.365 | 0.278 | — |
| 0 h earlier | 0.475 | 0.576 | 100% |
| 3 h earlier | 0.448 | 0.515 | 76% |
| 6 h earlier | 0.421 | 0.451 | 51% |
| 12 h earlier | 0.381 | 0.344 | 15% |
| 24 h earlier | 0.364 | 0.272 | -1% |
| 48 h earlier | 0.372 | 0.278 | 6% |
| 24 h later (future, control) | 0.565 | 0.733 | 182% |

**Reading.** The join is correct (the future control scores far higher, and the unit tests check that no value after t is read). But the gain fades quickly with the age of the sentinel data: it is about half at 6 h and nearly gone at 12 h, when every ERA5 value comes from a window closed by t. Part of that fade is real (recent weather matters more), part is reanalysis look-ahead; the two cannot be separated with these data. Report the +sentinel numbers as an **upper bound** for a real-time system, and the 3–6 h rows as a more realistic range. The web strip uses the +sentinel models under the pre-written rule, with this caveat in "Cách đọc". The "no sentinel group" row here is a HistGB refit, so it differs from the base run's 24-h model (logistic regression).

**Horizon curve.** `horizon_curve.csv` still holds the base lines ("(A) không trạm gác" and the perfect-prog line). The run that adds "(A) có trạm gác" (`python scripts/run_horizon_curve.py --max-h 72 --modes causal_sentinel --keep-other-modes`) was killed by low memory after h = 1 and has not been rerun.

---

*Everything below describes the base run (now in `horizons_base/`), kept as written.*

# H3 — Four-level alert for the whole next day (+3 … +24 h, every 3 h): ahead of persistence up to about 18 h, then a narrow win

**Decision:** publish `v3_horizons` as a new, separate model with one direct model per horizon h ∈ {3, 6, 9, 12, 15, 18, 21, 24}. HistGB was chosen on validation at 3–12 h and logistic regression at 15–24 h. On test, using causal inputs only, the chosen model beats persistence on macro-F1 at every horizon except 21 h. There, the 95% interval of the gain contains 0 (+0.017, −0.007 … 0.040). The gain in Đỏ F1 is significant at every horizon. The gain in quadratic kappa is not significant at 15–24 h. The web shows the **smoothed** strip: level probabilities are averaged with the neighbouring horizons, chosen by validation macro-F1 (mean 0.511 smoothed against 0.507 raw). On the binary horizon curve, the fixed stop rule ends at **18 h**. At 21, 24 and 48 h the lower bound is above 0 again, so the edge is not sharp.

**Question:** at origin t, which class will PM2.5 at t+h fall into? Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 µg/m³. The binary alert ≥ 115 is kept for comparison with the old model.  
**Rules:** `src/classification/multi_horizon.py` holds labels, features, models, baselines, selection, bootstrap, the strip smoothing (`smooth_horizon_probas`, `SMOOTHING_RULE`) and "giờ đổi mức" (`change_hour_scores`). `src/classification/explain.py` holds groups, swaps and sentences. Every grid and choice rule was a constant there before test was scored.  
**Scores:** `metrics.csv` (now with `acc_change` / `acc_stay` / `share_change`), `strip_smoothing.csv`, `confusion_4x4.csv`, `calibration_red.csv`, `bootstrap_test.csv` (mode `causal` = raw model, `causal_smoothed` = smoothed strip, `perfect_prog`), `horizon_curve.csv`, `horizon_curve_summary.json`. Choices: `model_lock.json` (`strip.display_variant`). Models: `models/pm25_alert_v3_horizons/h3` … `h24`.  
**Per-horizon files** (each under 6 MB): `predictions/h03.parquet` … `h24.parquet` hold val + test, the raw and smoothed level, and the probabilities. `explanations_test/h03.parquet` … `h24.parquet` hold float32 values rounded to 4 decimals. They replace `predictions_v3_horizons.parquet` and `explanations_test.parquet`.  
**Commands:** `python scripts/run_classification_v3.py --horizons 3 6 9 12 15 18 21 24` took 1,808 s on a shared machine with `OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=6`. `python scripts/run_horizon_curve.py --max-h 72` took 399 s.

The old t+1 lock, its predictions, metrics and model files were not touched.

## Did 12 h and 24 h reproduce?

Nothing in the rules changed at 12 h and 24 h. The rerun gives the same choices: model, α, alert cut, best baseline and persistence cut.

- **12 h:** reproduced exactly. Predictions, confusion matrices, bootstrap rows and explanations are identical.
- **24 h:** the chosen logistic regression differs by 1 prediction out of 91,036. The largest probability change is 5 × 10⁻⁵. Test macro-F1 is 0.397004 against 0.397017 before, and the bootstrap bounds move by less than 3 × 10⁻⁵.
- **Other logistic-regression rows** (unchosen or perfect_prog) differ by at most 5 × 10⁻⁴.

The cause is that the rerun used one BLAS thread. The first attempt stalled under CPU contention from other jobs. L-BFGS is sensitive to floating-point summation order. Every figure quoted below is from this run.

Bootstrap rows are now written **versus persistence at every horizon**. A second row versus the validation-best baseline is added only when that baseline is not persistence. Persistence was the validation-best four-level baseline at all eight horizons, so the earlier rows keep their meaning.

## Population and inputs

Each row is one station × origin hour from `feature_matrix_v2.parquet`. The label is the observed PM2.5 at t+h, read with `observed_pm25_lookup`. An origin is dropped when its label hour falls outside its own split (`rows_inside_split`).

| h | Train | Val | Test |
|---|---:|---:|---:|
| 3 | 272,121 | 46,127 | 47,960 |
| 6 | 269,288 | 45,311 | 47,423 |
| 9 | 267,969 | 45,036 | 47,139 |
| 12 | 268,078 | 45,098 | 47,081 |
| 15 | 266,479 | 44,677 | 46,722 |
| 18 | 266,419 | 44,754 | 46,677 |
| 21 | 266,097 | 44,672 | 46,547 |
| 24 | 265,844 | 44,596 | 46,440 |

**Causal mode (main numbers).** Inputs are FEATURE_COLS_V2, the four nearest-neighbour features, the five upwind features, and the sin/cos of the wind direction at t: 56 columns. Nothing after t is read.

**Perfect-prog mode ("giả định").** At 12 h and 24 h only (`PERFECT_PROG_LEVEL_HORIZONS`), as before. It adds the observed weather at t+h with fixed noise. The binary horizon curve carries it at every curve horizon.

**Forecast-weather mode (B): skipped.** See `artifacts/weather_forecast/decision_note.md`.

## What was chosen on validation

The rules are unchanged:

- **Class decision:** argmax of p_k / prior_k^α, with α ∈ {0, 0.5, 1}.
- **Alert cut:** p(Đỏ) ≥ cut, chosen on validation F1.
- **Model:** highest validation macro-F1, then kappa.
- **Baselines:** each baseline has its own validation cut.

| h | Val macro-F1 HistGB / LR | Chosen | α | Alert cut | Best baseline (val macro-F1) | Persistence cut (binary) |
|---|---|---|---:|---:|---|---:|
| 3 | 0.711 / 0.701 | HistGB | 1.0 | 0.45 | persistence 0.678 | 105 |
| 6 | 0.607 / 0.588 | HistGB | 1.0 | 0.4 | persistence 0.562 | 100 |
| 9 | 0.539 / 0.530 | HistGB | 1.0 | 0.35 | persistence 0.505 | 90 |
| 12 | 0.492 / 0.487 | HistGB | 1.0 | 0.45 | persistence 0.461 | 90 |
| 15 | 0.448 / 0.458 | LR | 1.0 | 0.4 | persistence 0.426 | 80 |
| 18 | 0.419 / 0.437 | LR | 1.0 | 0.4 | persistence 0.401 | 80 |
| 21 | 0.389 / 0.414 | LR | 0.5 | 0.35 | persistence 0.385 | 75 |
| 24 | 0.365 / 0.400 | LR | 0.5 | 0.35 | persistence 0.372 | 65 |

From 15 h on, the rule took LR. On test, the unchosen HistGB scores higher at 15–24 h: macro-F1 0.504 / 0.471 / 0.446 / 0.431 against LR's 0.480 / 0.454 / 0.411 / 0.397. At 3–12 h the unchosen LR scores lower. This is reported but not used. Validation (2016 H1) is cleaner than train and test, and that shift probably drives the switch to LR.

## Test, causal mode, raw per-horizon model

Paired day-block bootstrap: 5-day blocks over all stations, 37 blocks, 1,000 resamples. Each Δ is the model minus persistence.

| h | Model | Macro-F1 model / pers. | Δ macro-F1 (95% CI) | Kappa model / pers. | Δ kappa (95% CI) | F1 Đỏ model / pers. | Δ F1 Đỏ (95% CI) | Δ alert F1 (95% CI) |
|---|---|---|---|---|---|---|---|---|
| 3 | HistGB | 0.741 / 0.703 | +0.039 (0.029 … 0.049) | 0.876 / 0.854 | +0.022 (0.015 … 0.030) | 0.837 / 0.806 | +0.030 (0.019 … 0.044) | +0.031 (0.022 … 0.041) |
| 6 | HistGB | 0.636 / 0.584 | +0.052 (0.035 … 0.072) | 0.774 / 0.739 | +0.035 (0.020 … 0.050) | 0.747 / 0.702 | +0.046 (0.025 … 0.069) | +0.043 (0.028 … 0.060) |
| 9 | HistGB | 0.580 / 0.516 | +0.064 (0.047 … 0.086) | 0.691 / 0.649 | +0.041 (0.022 … 0.063) | 0.704 / 0.636 | +0.068 (0.041 … 0.101) | +0.050 (0.032 … 0.070) |
| 12 | HistGB | 0.536 / 0.478 | +0.058 (0.036 … 0.084) | 0.619 / 0.580 | +0.039 (0.009 … 0.070) | 0.661 / 0.593 | +0.068 (0.030 … 0.111) | +0.048 (0.019 … 0.077) |
| 15 | LR | 0.480 / 0.444 | +0.036 (0.014 … 0.061) | 0.540 / 0.518 | +0.022 (−0.007 … 0.055) | 0.621 / 0.555 | +0.066 (0.024 … 0.114) | +0.037 (0.006 … 0.071) |
| 18 | LR | 0.454 / 0.419 | +0.034 (0.009 … 0.061) | 0.495 / 0.468 | +0.027 (−0.004 … 0.063) | 0.601 / 0.528 | +0.073 (0.031 … 0.118) | +0.029 (−0.005 … 0.065) |
| 21 | LR | 0.411 / 0.394 | +0.017 (−0.007 … 0.040) | 0.447 / 0.421 | +0.025 (−0.009 … 0.061) | 0.588 / 0.507 | +0.081 (0.038 … 0.126) | +0.044 (0.014 … 0.079) |
| 24 | LR | 0.397 / 0.372 | +0.025 (0.001 … 0.049) | 0.410 / 0.369 | +0.041 (−0.003 … 0.083) | 0.577 / 0.475 | +0.102 (0.051 … 0.156) | +0.051 (0.016 … 0.091) |

The other baselines are weaker at every horizon. Test macro-F1 of the 24 h mean falls from 0.490 at 3 h to 0.310 at 24 h. Climatology stays at 0.286–0.289, and the same-hour-same-season mean at 0.197–0.203.

F1 by class, model / persistence:

| h | Xanh | Vàng | Cam | Đỏ |
|---|---|---|---|---|
| 3 | 0.877 / 0.864 | 0.655 / 0.622 | 0.598 / 0.519 | 0.837 / 0.806 |
| 12 | 0.687 / 0.679 | 0.403 / 0.340 | 0.391 / 0.299 | 0.661 / 0.593 |
| 18 | 0.581 / 0.602 | 0.291 / 0.293 | 0.341 / 0.253 | 0.601 / 0.528 |
| 24 | 0.558 / 0.536 | 0.267 / 0.269 | 0.186 / 0.208 | 0.577 / 0.475 |

The two middle classes are where every rule is weak. From 18 h on, the LR model is no better than persistence on Vàng. At 24 h it is worse on Cam. The late gain sits mostly in Đỏ.

## "Giờ đổi mức" (level at t+h ≠ level at t), test

| h | Share of hours that change level | Model right on change hours | Persistence | Model right on other hours | Persistence |
|---|---:|---:|---:|---:|---:|
| 3 | 26.3% | 34.7% | 0.0% | 91.4% | 100.0% |
| 6 | 37.5% | 33.0% | 0.0% | 86.4% | 100.0% |
| 9 | 44.3% | 33.0% | 0.0% | 82.7% | 100.0% |
| 12 | 48.4% | 32.1% | 0.0% | 78.7% | 100.0% |
| 15 | 51.9% | 27.7% | 0.0% | 76.0% | 100.0% |
| 18 | 54.5% | 27.1% | 0.0% | 73.7% | 100.0% |
| 21 | 57.1% | 26.2% | 0.0% | 75.1% | 100.0% |
| 24 | 59.5% | 27.4% | 0.0% | 73.9% | 100.0% |

Persistence repeats the level at t, so it is wrong on every change hour and right on every other hour by construction. The model gets about a third of change hours right up to 12 h and about a quarter after that. It pays for this on the stable hours. The fair overall comparison is macro-F1 and kappa above, with their intervals.

## The 24-hour strip: raw vs smoothed (chosen on validation)

Smoothing: for one station and one origin t, the level probabilities at h are averaged with those at h − 3 and h + 3. At +3 and +24 only one neighbour is available. The horizon's own decision rule (its α and train prior) is then applied. Every input comes from the same row, read at t or earlier (`tests/unit/test_multi_horizon.py::test_smoothing_reads_only_its_own_row`). The choice rule (`SMOOTHING_RULE`) was fixed before test: smoothed if its mean validation macro-F1 over the 8 horizons is higher, with ties going to raw.

| h | Val macro-F1 raw / smoothed | Test macro-F1 raw / smoothed | Test kappa raw / smoothed | Test change-hour acc. raw / smoothed | Δ macro-F1 smoothed − pers. (95% CI) |
|---|---|---|---|---|---|
| 3 | 0.711 / 0.700 | 0.741 / 0.734 | 0.876 / 0.873 | 34.7% / 37.6% | +0.031 (0.020 … 0.042) |
| 6 | 0.607 / 0.611 | 0.636 / 0.640 | 0.774 / 0.775 | 33.0% / 29.0% | +0.056 (0.042 … 0.073) |
| 9 | 0.539 / 0.546 | 0.580 / 0.582 | 0.691 / 0.693 | 33.0% / 31.0% | +0.066 (0.047 … 0.088) |
| 12 | 0.492 / 0.506 | 0.536 / 0.540 | 0.619 / 0.625 | 32.1% / 29.8% | +0.062 (0.041 … 0.088) |
| 15 | 0.458 / 0.471 | 0.480 / 0.499 | 0.540 / 0.563 | 27.7% / 27.8% | +0.055 (0.033 … 0.082) |
| 18 | 0.437 / 0.439 | 0.454 / 0.453 | 0.495 / 0.494 | 27.1% / 26.6% | +0.034 (0.009 … 0.062) |
| 21 | 0.414 / 0.414 | 0.411 / 0.409 | 0.447 / 0.445 | 26.2% / 26.0% | +0.015 (−0.009 … 0.038) |
| 24 | 0.400 / 0.402 | 0.397 / 0.397 | 0.410 / 0.411 | 27.4% / 26.3% | +0.025 (0.002 … 0.049) |

Mean validation macro-F1 was 0.5111 smoothed against 0.5072 raw, so **the web shows the smoothed strip**. On test the two are close at every horizon. Smoothed is lower at 3 h and higher at 15 h. Smoothing makes the strip calmer: the mean number of colour changes along the 8 cells falls from 1.27 to 0.82 on test, and the share of strips with 3 or more changes falls from 17.9% to 6.2%. It also gets slightly fewer change hours right at 6–12 h.

The binary alert (`pred_alert`, `p_alert`) is never smoothed. Explanations describe the raw per-horizon model. When a smoothed cell shows a different level from the raw model, the web says so (`pred_level_raw` in the mart).

## Perfect-prog reference ("giả định"), 12 h and 24 h

| h | Chosen | Macro-F1 | Kappa | F1 Đỏ | Brier Đỏ | Δ macro-F1 vs persistence | Δ kappa |
|---|---|---:|---:|---:|---:|---|---|
| 12 | HistGB | 0.571 | 0.727 | 0.681 | 0.104 | +0.093 (0.071 … 0.117) | +0.147 (0.104 … 0.196) |
| 24 | HistGB | 0.509 | 0.639 | 0.624 | 0.122 | +0.137 (0.107 … 0.170) | +0.270 (0.196 … 0.351) |

This is an upper reference only. It uses weather nobody had at t.

## Horizon limit (binary ≥ 115, test)

| h | Model | Model F1 | Best baseline | Baseline F1 | Gap (95% CI) | Perfect-prog F1 (giả định) |
|---|---|---:|---|---:|---|---:|
| 1 | HistGB | 0.928 | persistence ≥ 115 | 0.914 | +0.014 (0.010 … 0.020) | 0.930 |
| 3 | HistGB | 0.839 | persistence ≥ 105 | 0.809 | +0.030 (0.021 … 0.039) | 0.845 |
| 6 | HistGB | 0.748 | persistence ≥ 100 | 0.704 | +0.044 (0.028 … 0.062) | 0.758 |
| 9 | LR | 0.691 | persistence ≥ 90 | 0.646 | +0.045 (0.030 … 0.063) | 0.723 |
| 12 | LR | 0.648 | persistence ≥ 90 | 0.609 | +0.039 (0.018 … 0.062) | 0.684 |
| 15 | LR | 0.616 | persistence ≥ 80 | 0.578 | +0.038 (0.009 … 0.071) | 0.646 |
| 18 | LR | 0.587 | persistence ≥ 80 | 0.558 | +0.029 (−0.004 … 0.063) | 0.624 |
| 21 | LR | 0.586 | persistence ≥ 75 | 0.544 | +0.042 (0.012 … 0.076) | 0.630 |
| 24 | LR | 0.576 | persistence ≥ 65 | 0.525 | +0.050 (0.015 … 0.090) | 0.626 |
| 48 | HistGB | 0.486 | climatology rate ≥ 0.30 | 0.428 | +0.058 (0.017 … 0.092) | 0.626 |
| 72 | HistGB | 0.469 | climatology rate ≥ 0.30 | 0.424 | +0.046 (−0.007 … 0.096) | 0.618 |

The 1, 3, 6, 12, 24, 48 and 72 h rows are identical to the earlier run. The 9, 15, 18 and 21 h rows are new.

`GAP_END_RULE` is unchanged: the gap ends at the first horizon whose 95% lower bound is ≤ 0. With the finer grid, that is now **18 h** (lower bound −0.004), not 72 h. At 21, 24 and 48 h the lower bound is above 0 again. With 11 separate intervals, one touching 0 is not surprising. The honest reading is that the gain is small (about 3–6 F1 points) and stays roughly flat from 9 h to 48 h, rather than stopping at a sharp edge. The figure and the web keep the rule's marker at 18 h with "muốn xa hơn cần dự báo thời tiết", and the web adds that 21, 24 and 48 h are positive again. The perfect-prog line (giả định) stays about 3–20 points above the causal line, and the gap widens with horizon. Most of the missing skill is weather.

## Per-hour explanations

The method is unchanged (K = 50 same-station, same-season train rows; Mức bụi hiện tại merged with the neighbours; float32, 4 decimals). Explanations were computed for every test hour where the raw model predicts Cam or Đỏ. The cap of 40,000 per horizon was never reached.

| h | Explained hours | Cam | Đỏ | "Mức bụi hiện tại" top group | Median contribution of "Mức bụi hiện tại" (points) |
|---|---:|---:|---:|---:|---:|
| 3 | 21,144 | 9,764 | 11,380 | 92.4% | +47.2 |
| 6 | 22,295 | 10,147 | 12,148 | 86.9% | +36.3 |
| 9 | 23,377 | 10,460 | 12,917 | 79.6% | +29.4 |
| 12 | 23,602 | 10,059 | 13,543 | 76.0% | +25.5 |
| 15 | 23,564 | 9,519 | 14,045 | 77.1% | +19.6 |
| 18 | 23,772 | 9,159 | 14,613 | 74.3% | +16.6 |
| 21 | 19,802 | 4,026 | 15,776 | 79.8% | +17.7 |
| 24 | 19,019 | 3,388 | 15,631 | 78.9% | +16.5 |

"Thời tiết" is the top group for 2.3% of explained hours at 3 h, rising to 13.2% at 24 h.

**Artefact of the LR horizons.** At 15–24 h, "Chất ô nhiễm khác" is negative in 82–88% of explained hours, against 6–30% at 3–12 h. As noted before for 24 h, swapping PM10 and CO for typical values while PM2.5 stays high is an unusual input for the logistic model. The sentence describes the model, not the atmosphere.

**Example figure** (`figures/explain_example.png`). The fixed rule picks the 24 h Đỏ hour whose p(Đỏ) is closest to the median. It is now Nongzhanguan, origin 28/11/2016 22:00, p(Đỏ) = 45%: "Nếu gió, nhiệt độ và độ ẩm lúc đó như trung bình mùa thì khả năng báo Đỏ giảm 10.8 điểm %." The earlier example (Tiantan, 16/09/2016) changed because the 24 h probabilities moved by up to 5 × 10⁻⁵ (see reproduction above), which reorders the hours nearest the median.

## Warehouse, API, web

- **Load:** `scripts/load_alerts_v3.py` writes 8 horizons × val + test into `staging.pm25_alert_v3_predictions_raw`, which has a new column `pred_level_raw`. It writes 882,875 explanation rows (176,575 hours).
- **dbt:** `dbt run/test --select tag:v3_alerts` passes. Accepted horizons are 3–24. The explanation-match test compares against `pred_level_raw`.
- **Check:** `scripts/check_mart_alerts_v3.py` returns ok. The raw model is checked against `confusion_4x4.csv` / `metrics.csv`, and the shown strip against `strip_smoothing.csv`.
- **API:**
  - `/api/alerts/v3/{summary,timeline,explain}` accept h = 1 and 3–24 in steps of 3. `delta_ci` reads the `causal_smoothed` rows for the shown strip, and the `causal` row for alert F1.
  - New endpoint `/api/alerts/v3/next24?station=&origin=`: 8 cells for one station and one origin.
  - New endpoint `/api/alerts/v3/horizons`: model vs persistence and change-hour accuracy at every horizon, for one chart.
- **Default origin on the web:** among test origins with all 8 cells whose *actual* level changes at least once over the next day, the median by time. Predictions are not read (`dashboard/api/app/v3_strip.py`).

## Limits

- The Xanh/Vàng/Cam/Đỏ cut-offs are written for 24-hour means. Here they are applied to a single hour. These are not official AQI categories.
- The binary F1 at +3 and +6 h already existed in v1. The new part is the four-level strip for the whole day.
- Validation (2016 H1) is cleaner than train and test. The switch to LR at 15–24 h and α = 1 may reflect that shift. HistGB was better on test at 15–24 h and was not used.
- Smoothing was chosen by a small validation margin (0.004 mean macro-F1). On test it is about neutral, and it makes the strip calmer.
- The HistGB hyper-parameters are the t+1 lock's and were not tuned per horizon.
- Explanations are not additive. They depend on the 50-row background, and they describe the raw per-horizon model.
- Five-day blocks reduce the effect of multi-day episodes on the intervals, but do not remove it. Each horizon has its own interval, so there is no correction for looking at 8 (or 11) of them.
