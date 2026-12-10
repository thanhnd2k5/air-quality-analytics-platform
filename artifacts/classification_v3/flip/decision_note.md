# State-switch model (v3_flip), four variants: two-model form without zone kept; gain is on onsets only

**Decision:** `BETTER_ON_SWITCH_HOURS` under the rule written before the test run. Of the four variants the plan asks for (§4.2), validation picked **Phương án 1 without zone** (two HistGB models, τ_up 0.50, τ_down 0.60). That is the same model as the previous H2 run. The zone and the switch-weighted single model did not help on validation. On test (2016 H2), switch-hour accuracy is +2.9 points above the locked model [+0.7, +5.3]. All of that gain is upward switches (onsets): +8.8 [+5.5, +12.4]. Downward switches are −3.0 [−6.1, +0.1]. F1 does not move beyond noise, and there are 129 more false alarms. Present it as "catches more onsets at the cost of more false alarms", not as a better model overall. `v3_flip` stays a second t+1 model beside the locked one. It does not replace it.

**Question:** the published label, split and score are unchanged: `y_alert` = 1 when PM2.5(t+1) ≥ 115. `s_t = 1[PM2.5(t) ≥ 115]`. The forecast stays at s_t unless a learned P(switch) reaches its τ.  
**Rule:** `src/classification/flip.py`, constants block: `ZONE_RULE` / `FLIP_ZONE`, `VARIANTS`, `SWITCH_WEIGHT_GRID`, `VARIANT_RULE`, `TAU_RULE`, `TAU_GRID`, `TREE_DEPTH_RULE`, `LEVEL_RULE`, `VERDICT_RULE`  
**Scores:** `variants_val.csv`, `val_selection.json`, `zone.json`, `metrics.csv`, `flip_accuracy.csv`, `bootstrap_ci.json`, `importance_groups.csv`, `drop_group.csv`  
**Model:** `models/pm25_alert_v3_flip/flip_bundle.joblib`, `metadata.json` (`variant = p1_nozone`, `zone = null`, `switch_weight = null`)  
**Script:** `scripts/run_classification_flip.py`

## How often test was touched (read this first)

This is the **second** H2 run that scored test.

1. The first H2 run (one variant, Phương án 1 without zone, family chosen by validation F1) scored test once. Before it, a smoke model trained on 10% of train was also scored on test once. Both were disclosed in the earlier version of this note.
2. This run adds the zone, Phương án 2 and the selection by switch-hour accuracy that the updated plan asks for. The test numbers of the first run were known when these rules were written. The rules come from the plan, not from those numbers: zone coverage 95%, w ∈ {5, 10, 20}, switch-hour accuracy subject to F1 ≥ old − 0.005.

Validation picked the same model, so the test numbers below are identical to the first run's. Test does not confirm anything independently a second time. The smoke run for this round used `--val-only` on a 10% train sample in a scratch folder, so it did not read test. After that smoke run, and before the full run, `TAU_GRID` was extended from 0.05–0.95 to also include 0.97, 0.98 and 0.99. Switch-weighted P2 models push P(alert) up, and their F1-optimal τ was approaching the old top of the grid. In the full run, P2 with w = 20 chose 0.95, inside the new grid. 2016-12-20 was not used for any choice.

## Old model first

The script reruns the published procedure in-process before fitting anything new (`old_model_reproduction.json`): test F1 0.926969, onset 304/1,000, cut-off 0.50. The locked `models/pm25_alert/model.joblib` gives the same predictions as `artifacts/classification/predictions.parquet` (0 mismatches). Nothing under `artifacts/classification/` or `models/pm25_alert/` was written.

New fits use `rows_inside_split(label_hours=1)` (`purge_to_split`): 9 train rows and 12 validation rows drop, and test keeps 48,781. The old procedure refit on the same purged rows gives 0.925786 and 299/1,000.

## Near-threshold zone (chosen on train)

`choose_zone` uses the 276,371 purged train rows only, with candidate bounds 115 ± 5k. L is the largest bound whose [L, 115) holds ≥ 95% of train up-switches. U is the smallest bound whose [115, U) holds ≥ 95% of train down-switches. Result: **L = 65, U = 195**. These values were written into `FLIP_ZONE` before any zoned model was scored on validation or test. The script re-derives them on train and stops if they differ (`zone.json`: `matches_constant: true`).

Recount of the plan's reference table on train (`zone.json` → `train_table`):

| Band | Share of same-side hours | Share of that side's switches | Switch rate inside |
|---|---:|---:|---:|
| up [60, 115) | 32.3% | 96.7% | 9.1% |
| up [75, 115) | 21.6% | 93.0% | 13.1% |
| **up [65, 115)** (chosen) | 28.6% | 95.8% | 10.2% |
| down [115, 175) | 53.4% | 91.5% | 15.2% |
| down [115, 200) | 65.7% | 95.5% | 12.9% |
| **down [115, 195)** (chosen) | 63.6% | 95.0% | 13.3% |

The plan's quick counts reproduce. The only difference is up [75, 115): 93.0% here against 93.1% in the plan.

## Validation: four variants (HistGB, settings of the locked model)

τ_up and τ_down come from the joint grid on overall F1 for every variant and every w (`tau_grid_val.csv`). `VARIANT_RULE` keeps the variants whose validation F1 is at least the old locked model's 0.897577 − 0.005. Among those it takes the highest validation switch-hour accuracy. w is chosen the same way inside P2 and P2-zone. Validation has 1,675 switch hours (844 up, 831 down).

| Variant | w | τ_up | τ_down | Val F1 | Switch acc. (all) | Up | Down | False alarms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **P1, no zone** (chosen) | — | 0.50 | 0.60 | 0.904664 | **0.3110** | 0.3341 | 0.2876 | 799 |
| P1, zone [65, 195) | — | 0.55 | 0.60 | 0.904714 | 0.2782 | 0.2891 | 0.2671 | 757 |
| P2 | 5 | 0.80 | 0.85 | 0.903478 | 0.2961 | 0.3246 | 0.2671 | 797 |
| P2 | 10 | 0.90 | 0.90 | 0.903382 | 0.2842 | 0.2607 | 0.3081 | 693 |
| P2 | 20 | 0.95 | 0.95 | 0.902915 | 0.2299 | 0.2097 | 0.2503 | 708 |
| P2, zone | 5 | 0.80 | 0.85 | 0.904589 | 0.2967 | 0.3448 | 0.2479 | 816 |
| P2, zone | 10 | 0.90 | 0.90 | 0.904663 | 0.2782 | 0.2773 | 0.2792 | 730 |
| P2, zone | 20 | 0.95 | 0.95 | 0.903519 | 0.2269 | 0.2121 | 0.2419 | 715 |
| Old locked HistGB | — | — | — | 0.897577 | 0.2884 | 0.2713 | 0.3057 | 755 |
| Old procedure, purged refit | — | — | — | 0.897965 | 0.2979 | 0.2855 | 0.3105 | 751 |

All eight candidates meet the F1 condition. The best inside each variant are P1 0.3110, P1-zone 0.2782, P2 (w = 5) 0.2961 and P2-zone (w = 5) 0.2967, so P1 without zone wins.

What the table says:

- **The zone did not help here.** On validation, 84 of the 1,675 switch hours (5.0%) fall outside [65, 195): 45 up and 39 down. The zone gives those up as certain misses. Inside the zone, P1-zone's up accuracy is lower too, even though its training set has 10% positives instead of 3%. Taking the easy rows out did not make the up model find better signals.
- **Up-weighting switch hours mostly moves the operating point.** The F1-optimal τ climbs with w (0.80 → 0.95) and undoes most of the weighting. Threshold-free average precision of the switch side barely moves: up 0.463 (P1) against 0.470–0.479 (P2), down 0.575 against 0.559–0.568 (`metrics.csv`). The accuracy differences between variants are therefore mostly about where τ lands, not about better ranking.
- **Reference families** for the chosen variant are validation only. They were not scored on test. Logistic regression: F1 0.903846, switch accuracy 0.295 (up 0.386, down 0.202). Decision tree: 0.897687 and 0.204.

The level-rule baseline (alert when PM2.5(t) ≥ c) again picks c = 115 on validation, so at t+1 it equals persistence.

## Test, 2016 H2 (48,781 rows, 1,999 switch hours: 1,000 up, 999 down)

Scored once, for the chosen variant and the baselines only.

| Model | **Switch acc.** | **Up** | **Down** | F1 | False alarms | Onsets / 1,000 | Stay hours |
|---|---:|---:|---:|---:|---:|---:|---:|
| Persistence (= level rule) | 0.0% | 0.0% | 0.0% | 0.914173 | 999 | 0 | 100% |
| Old locked HistGB | 29.7% | 30.4% | 29.0% | 0.926969 | 865 | 304 | 99.36% |
| Old procedure, purged refit | 28.8% | 29.9% | 27.7% | 0.925786 | 889 | 299 | 99.34% |
| **v3_flip (P1, no zone)** | **32.6%** | **39.2%** | 26.0% | 0.927769 | 994 | 392 | 99.24% |

Of v3_flip's 994 false alarms, 255 are upward switch calls that did not happen (old model 156). It also called 101 downward switches that did not happen (old 142). Average precision of P(switch) on test: up 0.546 against 0.519 for the old model, down 0.553 against 0.518. These AP values are not bootstrapped. So the down-side loss comes from the operating point that overall F1 picked, not from worse ranking.

**Switches outside the zone on test** (`bootstrap_ci.json` → `switches_outside_zone`, `zone.json` → `test_switches`). 76 of 1,999 switch hours (3.8%) have PM2.5(t) outside [65, 195): 33 up and 43 down. A zoned model would miss all of them. The chosen model does not use the zone and gets 4 of them right; the old model gets 6.

## Day-block bootstrap (`bootstrap_ci.json`)

A day is one block: all station-hours whose origin falls on that calendar day. 1,000 resamples of the 183 test days (2016-09-07 has no rows), seed 42, 95% percentile interval, paired. Switch-hour columns are in percentage points.

| v3_flip minus … | **Δ switch acc.** | **Δ up** | **Δ down** | ΔF1 | Δ false alarms | Δ onsets |
|---|---:|---:|---:|---:|---:|---:|
| Old locked HistGB | **+2.9 [+0.7, +5.3]** | +8.8 [+5.5, +12.4] | −3.0 [−6.1, +0.1] | +0.0008 [−0.0018, +0.0036] | +129 [+78, +184] | +88 [+53, +128] |
| Persistence | +32.6 [+30.0, +35.2] | +39.2 [+35.5, +43.1] | +26.0 [+22.3, +29.8] | +0.0136 [+0.0095, +0.0184] | −5 [−83, +71] | +392 [+318, +470] |
| Old procedure, purged refit | +3.8 [+1.6, +6.0] | +9.3 [+6.1, +12.9] | −1.7 [−4.8, +1.1] | +0.0020 [−0.0007, +0.0046] | +105 [+57, +158] | +93 [+58, +134] |

The verdict rule asks for a switch-hour interval above 0 and a ΔF1 lower bound no worse than −0.005. +0.7 points and −0.0018 meet it, so the verdict is `BETTER_ON_SWITCH_HOURS`. It is not `BETTER_BOTH`, because ΔF1 is not separable from 0.

**Read the verdict narrowly.** The switch-hour interval clears 0 because of the up side alone. The down side is worse at the point estimate, and its interval only just reaches 0. The extra false alarms are clearly real. The honest sentence is: on switch hours, H2 catches about 9 more of every 100 onsets, catches about 3 fewer of every 100 alert endings, and raises about 15% more false alarms. Do not present H2 as better at downward switches, and do not present it as a better model overall.

For the published claim, old minus persistence is ΔF1 +0.0128 [+0.0091, +0.0172] and Δ switch accuracy +29.7 points [+27.2, +32.3].

McNemar per station-hour is kept in `bootstrap_ci.json` for reference only. It treats neighbouring hours as independent, so its p-values are too small. Days are not fully independent either, because multi-day episodes cross midnight, so the intervals above may still be a little narrow.

## Importance (validation 2016 H1)

The six groups are fixed in `src/classification/importance.py`. Grouped permutation shuffles a whole group 5 times. For switch hours the shuffle stays inside rows with the same s_t. Shares are each group's drop in F1 divided by the sum of the positive drops.

- (a) Old model, all validation hours.
- (b) The new model on the rows it learns from. No zone was chosen, so these are all validation hours, split by side for up and down.
- The middle column measures the old model on (b)'s rows and with (b)'s metric, so (b) is compared like with like.

| Group | (a) Old, all hours (alert F1) | Old, switch hours (switch F1) | (b) v3_flip, switch hours | v3_flip up | v3_flip down |
|---|---:|---:|---:|---:|---:|
| Mức bụi tại trạm | **87.3%** | 40.4% | 35.4% | 41.0% | 25.5% |
| Đà tăng giảm | 0.8% | 13.6% | 10.1% | 6.7% | 15.1% |
| Trạm lân cận + đầu gió | — | — | **25.6%** | 22.5% | 29.3% |
| Thời tiết | 7.0% | 17.0% | 8.9% | 6.0% | 15.0% |
| Chất ô nhiễm khác | 4.1% | 22.5% | 16.8% | 20.6% | 9.0% |
| Lịch | 0.7% | 6.4% | 3.1% | 3.2% | 6.1% |

With average precision instead of F1, (a) puts 92.9% on the level group.

**Read this table through the middle column.** Measured on switch hours, the old model already puts only 40% on the level group. Most of the fall from 87% comes from asking about switch hours instead of all hours, not from the new model. What the new model changes: a quarter of its switch-hour importance is the neighbour and upwind group, which the old model does not have, and the level group falls another 5 points. Largest single columns for v3_flip (`importance_features.csv`): `pm25_ug_m3` 0.24, `neighbor_pm25_mean` 0.17, `pm10_ug_m3` 0.13, `upwind_pm25` 0.08. For the old model, `pm25_ug_m3` alone is 0.53.

**Drop-group refit, measured by switch-hour accuracy** (`drop_group.csv`, `figures/drop_group.png`). Each group is removed, the model is refit on train, and τ (or the cut-off) is chosen again on validation. Positive = worse after removal.

| Group removed | v3_flip Δ switch acc. | up / down | v3_flip Δ AP up / down | v3_flip Δ val F1 | Old procedure Δ switch acc. | Old Δ val F1 |
|---|---:|---:|---:|---:|---:|---:|
| Mức bụi tại trạm | +0.2 pts | −4.7 / +5.2 | +1.0 / +1.5 | 0.0013 | −10.4 | **0.0685** |
| Đà tăng giảm | **+6.5** | +4.4 / +8.7 | +0.3 / +2.9 | 0.0016 | +0.5 | 0.0000 |
| Trạm lân cận + đầu gió | **+4.9** | +7.8 / +1.9 | **+5.1 / +10.5** | **0.0077** | — | — |
| Thời tiết | +2.9 | −2.6 / +8.4 | +0.2 / +4.1 | 0.0020 | +3.6 | 0.0012 |
| Chất ô nhiễm khác | −0.2 | −1.8 / +1.4 | +0.8 / +0.8 | 0.0011 | +1.3 | 0.0012 |
| Lịch | +1.8 | +4.3 / −0.7 | −2.6 / +0.8 | 0.0002 | +0.2 | 0.0016 |

Switch-hour accuracy moves with the re-chosen τ, so the threshold-free AP columns are the steadier reading.

- **Neighbour + upwind group:** costs the flip model the most on AP (−5.1 / −10.5 points) and on F1.
- **Level group:** removing it barely hurts the flip model, because s_t still routes each row and `spatial_gradient` / `upwind_minus_local` carry the own level back in. For the old procedure, removing the level group raises switch accuracy (+10.4 points) only because it gives up the easy hours: F1 falls 0.0685.
- **Momentum group:** its +6.5 points is mostly a τ shift (0.55 / 0.70); its AP loss is small.

## 2016-12-20, Wanshouxigong (illustration only, unchanged model)

At 15:00 the reading is 3 µg/m³, so the station sits on the clean side, and the next hour is ≥ 115. v3_flip gives P(switch up) 0.246 < 0.50 and misses the hour. The old model gives P(alert) 0.585 and catches it. Built on persistence, the flip model trusts the current reading more, so one broken reading moves its state directly. That is why the bundle's caller substitutes PM2.5(t) when the quality monitor (H1) flags the hour.

## Limits

- The gain is onsets only, bought with false alarms. The operating point comes from overall F1 on validation. A rule aimed at switch accuracy directly was not tried, because the plan fixes τ by F1.
- The second test reading is not independent confirmation (see the top section).
- The zone and switch weighting were each tried in one form: the 95% train coverage zone and w ∈ {5, 10, 20}. Their validation losses are small (0.3 points between P1 and the best P2), so another split could order them differently.
- **Sentinel features (H3a), round 2: tried, not adopted (`KEEP_BASE`).** The chosen variant (p1_nozone, same τ grid and TAU_RULE) was refit with the 132 sentinel columns (both rings, north-wind flag 2.0 m/s) and compared with the base on validation only (`sentinel_ablation/val_decision.json`, `metrics_val.csv`, `importance_groups_val.csv`; rule `flip.SENTINEL_ADOPT_RULE`, written before scoring). The base refit reproduced this model exactly. Validation, Δ = +sentinel − base, 95% paired day-block CI: switch-hour accuracy 31.1% → 25.9%, −5.2 pts [−7.6, −2.8] (up −0.2 [−3.2, +2.8], down −10.2 [−13.5, −6.9]); F1 0.9047 → 0.9023, −0.0024 [−0.0064, +0.0012]; false alarms +72 [+27, +116]; τ_down moved 0.60 → 0.75. Switch AP: up 0.463 → 0.476, down 0.575 → 0.541. Test was not read for +sentinel, so H2 has still touched test twice. The model, `flip_bundle.joblib` and `predictions_v3_flip.parquet` are unchanged. In the +sentinel model the group takes 11.8% of the switch-F1 permutation importance, mostly from neighbours/upwind and weather; it is used but does not help at one hour. Caveat: the sentinel weather is ERA5 reanalysis (12-hour assimilation window), so any gain would have been an upper bound for real time. `--feature-set sentinel` now works in `scripts/run_classification_flip.py` but refuses to write the deployed folders without `--deploy-sentinel`.
- The neighbour panel is built from the matrix rows. A neighbour has a row at t only if its own t+1 target exists. What leaks is whether a value is available, not the value itself. This is the same construction as the M2 ablation.
- HistGB settings are the published ones, not tuned. Validation 2016 H1 was already used for earlier decisions. Test 2016 H2 is one half-year, 183 day blocks.

## What this does not change

The locked t+1 model, `model_lock.json`, `predictions.parquet`, `metrics.csv` and `FEATURE_COLS_V2` were not written. `predictions_v3_flip.parquet` keeps all earlier columns and dtypes (372,478 purged rows, `model_version = 'v3_flip'`, `horizon_h = 1`, the locked model's `pred_old` / `proba_old`) and adds one column at the end: `in_zone` (int8) = 1 when PM2.5(t) ∈ [65, 195), whether or not the model uses the zone. With a zoned bundle, `p_switch` would be 0 outside the zone, so `pred = s_t` still follows the τ rule.
