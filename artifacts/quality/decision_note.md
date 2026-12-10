# H1 — Station quality monitor: virtual station, four detectors, substitution

**Decision:** `MONITOR_FROZEN`. The causal monitor runs with the thresholds frozen in `src/quality/constants.py::FROZEN_THRESHOLDS` (k_drop 12, k_up 12, STUCK 4 h, CUSUM h 500, frozen causal flag not OR-ed). On injected test faults it catches 53 % of falls to 3 µg/m³ (95–100 % when the fall exceeds 100 µg/m³) and 84 % of stuck readings, 3 % of ×3–5 jumps and essentially none of the drifts. Substituting the flagged hours wins back 43 % of the alert F1 the old model loses on the touched rows (0.869 → 0.896, clean 0.932), and costs 0.0003 F1 on clean test. DRIFT works as a "relation to the neighbours changed" signal, not as a fault detector, and it has a long hangover; it stays in the frozen monitor because the rule picked it, and its hours are reported separately. Published PM2.5 is never overwritten; `pm25_used` sits next to it. The old alert lock is unchanged.  
**Source:** `artifacts/quality/quality_report.json` (sections `flags`, `selection_on_val`, `evaluation`)  
**Rule:** `src/quality/constants.py` (`THRESHOLD_RULE`, `BUDGET_SHARE`, grids, `FROZEN_THRESHOLDS`, injection plan), code in `src/quality/`.  
**Command:** `python scripts/run_quality_monitor.py --stage fit` then `--stage all` (flag, inject, evaluate). `--stage load` is a stub for the warehouse step (plan §3.5).

Order of work: the virtual station and the thresholds were chosen on validation (2016-01..06). The chosen values were written into `constants.py` before any test-period number was computed; `flag`, `inject` and `evaluate` refuse to run without them. Injected faults, the test half-year and 2016-12-20 were not used to choose anything. Labels in every downstream table are the original `y_alert`: faults corrupt model inputs only.

## The case that motivated it: Wanshouxigong, 2016-12-20 (illustration only)

`case_20161220.csv`, `figures/case_20161220.png`. Not used to choose anything.

| Hour | Reading | Virtual station | z | Other 11 stations | Causal flag | Offline flag | DWH `data_quality_status` |
|---|---:|---:|---:|---|---|---|---|
| 14:00 | 461 | 460 | 0.0 | 256–646 | — | — | OK |
| **15:00** | **3** | **461** | **−26.0** | **320–628** | **SPIKE_DROP** | **SPIKE_DROP** | **OK** |
| 16:00 | 170 | 459 | −5.4 | 204–634 | — | — | OK |
| 17:00 | 398 | 398 | 0.0 | 237–580 | — | — | OK |

The warehouse status was read read-only from `dwh.fact_air_quality_hourly`: all twelve stations are `OK` at 15:00. The value 3 is in the UCI file (see `artifacts/forecasting/spatial_quality/decision_note.md`). The monitor marks 15:00 and nothing else that day; 16:00 (170 against a virtual 459) stays under k = 12.

Old locked model at the Wanshouxigong origins: 14:00 p = 0.999 with label 0 (the label hour is the 3), 15:00 p = 0.585 on the raw 3. With the flagged 15:00 replaced by the virtual 461 the 15:00 origin gives p = 0.979 and the 16:00 origin 0.956 instead of 0.988 (`old_model_proba_substituted`). The 14:00 origin keeps its p = 0.999 and its label 0: substitution changes inputs, not labels; the clean-label table below handles that row.

## Virtual station (plan §3.1)

Inputs for station s at hour t: log1p PM2.5 of the eleven OTHER stations at t and t−1, their median at t, the weather recorded at s at t (temperature, pressure, dew point, rain, wind speed, wind direction as sin/cos), hour and month. Station s's own PM2.5 is never a column of its design matrix (unit test `test_quality_virtual_station.py`: setting s to 3 / 2,000 leaves its estimate unchanged for all four methods, and does move some other station's). Everything is at t or earlier.

Picked on validation by pooled MAE of log1p(PM2.5), 51,343 station-hours (`virtual_station_comparison.csv`):

| Candidate | Val MAE log1p | Val MAE µg/m³ | Train MAE log1p |
|---|---:|---:|---:|
| (a) IDW of 3 nearest | 0.2437 | 10.90 | 0.2302 |
| (b) median of 3 nearest | 0.2548 | 11.57 | 0.2429 |
| **(c) HistGB, one per station (picked)** | **0.2281** | **10.28** | 0.1529 (in-sample) |
| (d) MLP 64-32, one per station | 0.2555 | 12.11 | 0.1912 |

HistGB is best at 11 of 12 stations (Wanshouxigong: IDW 0.211 vs HistGB 0.217). The MLP (the algorithm from outside the course) loses to plain IDW on validation; it is kept in the table as a loss. Hyper-parameters of (c) and (d) were fixed a priori, not searched.

z = (log1p(obs) − log1p(virtual)) / scale, scale = 1.4826 × MAD of the residual per station × season on train, from leave-one-train-year-out residuals (in-sample residuals would shrink it). The 48 scales run from 0.137 to 0.318 log units (median 0.210).

## Thresholds (plan §3.2), chosen on clean validation

Budget: about one alarm episode per station-month on validation (72 station-months), split before any detector count as SPIKE_DROP 0.25, SPIKE_UP 0.25, STUCK 0.20, DRIFT 0.30. An episode is a run of consecutive flagged hours. Each detector takes the most sensitive value of a pre-declared grid that stays within its share (`threshold_grid_val.csv`). Real faults inside validation count against the budget.

Secondary parameters fixed a priori, with the reason in `constants.py`: spike needs |obs − virtual| ≥ 20 µg/m³ (below that a reading cannot cross 115 from under 95, and log residuals at clean-air levels are noise); STUCK = every reading of the run within 1 µg/m³ while the median of the other stations moves ≥ 20 µg/m³; CUSUM reference k_c = 0.5 (textbook one-SD shift), z clipped to ±4 before it enters the CUSUM, statistic capped at 1.5 h_c; soft PM2.5 > PM10 needs a 10 µg/m³ margin.

| Detector | Grid | Picked | Val episodes (share) | Val hours | Next more sensitive value |
|---|---|---:|---:|---:|---|
| SPIKE_DROP | k 3 … 15 | **k = 12** | 13 (18) | 14 | k 10: 25 episodes |
| SPIKE_UP | k 3 … 15 | **k = 12** | 7 (18) | 7 | k 10: 20 episodes |
| STUCK | L 3 … 48 h | **L = 4 h** | 14 (14.4) | 15 | L 3: 52 episodes |
| DRIFT (hourly CUSUM) | h 5 … 500 | **h = 500** | 16 (21.6) | 1,352 | h 300: 30 episodes |
| Union | | | **50 (0.69 / station-month)** | 1,388 of 51,343 | |

What k = 12 means: with a median scale of 0.21, a spike flag needs the reading to sit about 12× off the virtual station. A ×3–5 jump (log 1.1–1.6) gives z of about 5–8 and is below the cut by construction. A fall to 3 µg/m³ is flagged once the virtual level is above roughly 50 µg/m³ (about 20–180 µg/m³ across station-seasons). Real residuals are heavy-tailed: on validation the 0.1 % and 99.9 % quantiles of z are −9.6 and +8.5, so a budget of a few spike episodes per half-year lands in that far tail.

**The frozen causal spatiotemporal flag is not OR-ed in.** Plan §3.2 asks for SPIKE_DROP OR `suspect_spatiotemporal_causal`. That flag alone raises 71 episodes on validation (0.99 per station-month, 73 hours), against a SPIKE_DROP share of 18; OR-ed with z it is 75 even at k = 15. Most of those validation hours are real clean-air fronts reaching the northern stations first (Changping 16, Dingling 17 of the 73). The pre-declared rule (`OR_FROZEN_CAUSAL_IF_WITHIN_SHARE`) therefore keeps it as a reported column (`frozen_st_causal_hours` in `flags_summary.csv`), not an alarm. The offline mode still OR-s the offline flag (4 validation hours).

**DRIFT at budget is weak, and it was explored on validation only.** The hourly CUSUM needs h = 500 to fit 16 episodes. Two alternatives were tried on validation after that result, before any test number (`drift_variants_val.csv`): the same CUSUM on z minus its trailing 28-day median (lag 14 days), and a CUSUM on daily means of z standardised by the train out-of-fold spread. None fits the budget at a usable alarm share: the re-centred hourly version needs h = 500 (3 episodes, 263 hours); the daily versions flag 8–56 % of validation hours at every h on the grid. Day-scale disagreement with the virtual station is large and persistent (daily mean z has a train SD of about 0.55 and day-to-day autocorrelation 0.3–0.5), so a 20–50 % drift is inside ordinary variation. The pre-declared hourly CUSUM was kept.

## Injected faults on test 2016 H2 (plan §3.4.1–2)

Plan in `constants.py` / `src/quality/inject.py`, written before any test number: 20 replicates, seed `(1422, r)`, 38 faults per replicate (DROP 15, SPIKE 15, STUCK 5, DRIFT 1, NOISE 2), 760 faults in all (`injection_log.csv`). A replicate corrupts on average 485.6 of the 51,808 observed test station-hours (0.94 %). Each replicate is scored on its own; tables pool the 20.

**Hourly confusion matrix** (`hourly_confusion.csv`; positive = an injected hour with a reading; summed over 20 replicates):

| Mode | TP | FN | FP | TN | Precision | Recall | False-positive rate |
|---|---:|---:|---:|---:|---:|---:|---:|
| causal | 2,096 | 7,616 | 1,972 | 1,024,476 | 0.515 | 0.216 | 0.19 % |
| offline | 2,743 | 6,969 | 8,121 | 1,018,327 | 0.252 | 0.282 | 0.79 % |

Most false positives are the monitor's alarms on the real test data, repeated in every replicate (100 causal hours per replicate, see below). 53 causal hours in total are collateral alarms at stations without a fault, caused by a broken neighbour feeding their virtual estimate.

**Episode recall per fault type, causal** (`injection_results.csv`, `injection_episodes.csv`). Detected = at least one alarm hour inside the fault window. Material = the fault moved the reading by at least 20 µg/m³ at some hour. Chance = share of the same windows where the clean series already has an alarm.

| Fault | Episodes | Detected | Recall | Material recall | Chance | Delay median / mean / p90 (h) |
|---|---:|---:|---:|---:|---:|---|
| Fall to 3 µg/m³, 1–3 h | 300 | 158 | **52.7 %** | 69.8 % (225) | 0.7 % | 0 / 0.04 / 0 |
| ×3–5 jump, 1–3 h | 300 | 10 | **3.3 %** | 3.5 % (287) | 0.3 % | 0 / 0.3 / 1 |
| Stuck, 6–48 h | 100 | 84 | **84.0 %** | 95.3 % (85) | 4.0 % | 5 / 7.1 / 14.7 |
| Drift ±20–50 %, 3–14 days | 20 | 3 | **15 %** | 11.8 % (17) | 15 % | 59 / 51 / 82 |
| All designed types | 720 | 255 | 35.4 % | 40.7 % (614) | 1.4 % | 0 / 3.0 / 8 |
| Noise ×3, 1–3 days (unseen) | 40 | 0 | **0 %** | 0 % (39) | 0 % | — |

- Falls to 3 are caught when the true level was high: by the size of the change, recall is 2.6 % (≤ 20 µg/m³, 76 faults), 40 % (20–50), 67 % (50–100), 95 % (100–200) and 100 % (> 200, 25 faults). 153 of the 158 were caught in the fault's first hour, 5 in its second or third.
- Stuck runs: 33 % at 6–8 h (6), 81 % at 9–12 h (16), 68 % at 13–24 h (22), 96 % at 25–48 h (56). 12 of the 16 missed runs changed the reading by less than 20 µg/m³ (the city was flat).
- Drift: no drift was first caught by DRIFT. The three hits are STUCK alarms that the clean series already has in the same windows (chance rate also 15 %), and only 7 of the 4,020 drifted hours carry any alarm. In effect the monitor does not detect 20–50 % drifts.
- ×3–5 jumps are below k = 12 by construction (see Thresholds); 8 of the 10 hits are SPIKE_UP.
- Unseen noise: no causal hit. In offline mode 22 of 40 are found (median 20.5 h after the start), all through the frozen offline spatiotemporal flag, which marks isolated dips.

Offline mode adds little on designed faults (36.9 % of episodes) and back-fills STUCK and DRIFT, which raises its hourly recall for STUCK from 67 % to 90 %.

**False alarms on the clean test half-year** (`false_alarms_clean_test.csv`): causal **33 alarm episodes = 0.46 per station-month** (validation 0.69, budget about 1), 100 alarm hours of 51,808. By detector: SPIKE_DROP 9, SPIKE_UP 2, STUCK 20, DRIFT 3 (55 hours, the Dongsi tail in July); these sum to 34 because two runs touch and count once in the union. Offline: 37 episodes, 405 hours. These are real-data alarms; some are real faults.

## Effect on the t+1 alert (plan §3.4.3)

Labels are the original clean `y_alert` in every row; only the inputs are corrupted or substituted. Onsets are counted on the clean reading at t and the clean label (the published 1,000). (B) and (C) replace each causal alarm hour by the virtual value, then rebuild every PM2.5 lag, rolling mean, delta and episode streak (`recompute_pm25_features`, which reproduces all 12 PM2.5 columns of the stored matrix on all 372,499 rows with 0 mismatches). (C) uses the H2 bundle `models/pm25_alert_v3_flip/flip_bundle.joblib` (sha256 in `quality_report.json`); its neighbour and upwind features are rebuilt with `add_flip_features` from the corrupted or substituted rows. On clean input this path gives H2's own test numbers (F1 0.927769, 392 onsets).

`downstream_alert_impact.csv` (20 replicates, mean and range):

| Input | Old locked model: F1, all test | Onsets / 1,000 | H2 flip model: F1, all test | Onsets / 1,000 |
|---|---:|---:|---:|---:|
| Clean test, raw | 0.926969 | 304 | 0.927769 | 392 |
| Clean test, substituted | 0.926700 | 303 | 0.927632 | 394 |
| Injected, corrupted (A) | 0.9252 (0.9237–0.9265) | 305.4 | 0.9259 (0.9243–0.9271) | 392.1 |
| Injected, substituted (B / **C**) | 0.9257 (0.9246–0.9264) | 305.0 | **0.9266** (0.9255–0.9274) | 396.0 |

About 1,324 of 48,781 test origins per replicate have any PM2.5 input changed by the injection, so the whole-test F1 moves by 0.002 at most. On those rows (pooled over 20 replicates, n = 26,489 origins, 517 onsets):

| Model, input | F1 | Precision | Recall | False alarms per replicate | Misses per replicate |
|---|---:|---:|---:|---:|---:|
| Old, clean input | 0.932 | 0.931 | 0.933 | 22.5 | 21.5 |
| (A) old, corrupted | **0.869** | 0.858 | 0.879 | 46.8 | 39.1 |
| (B) old, substituted | **0.896** | 0.881 | 0.911 | 39.7 | 28.6 |
| H2, clean input | 0.932 | 0.918 | 0.946 | 27.4 | 17.5 |
| H2, corrupted | 0.870 | 0.850 | 0.892 | 51.0 | 35.0 |
| (C) H2, substituted | **0.896** | 0.866 | 0.928 | 46.3 | 23.1 |

Substitution wins back 43 % of the F1 the old model loses on the touched rows (0.869 → 0.896 of 0.932), and 42 % for H2. The rest is the faults the monitor does not catch (jumps, drift, short stuck runs). Onset "detections" on these rows go up under corruption (old model 154 → 182 of 517), because injected jumps push alerts up everywhere; false alarms double at the same time. Onset counts are therefore not a robustness measure here; F1 and false alarms are.

On clean test, substitution costs the old model 0.0003 F1 and one onset: it replaces 100 real hours, 55 of them the Dongsi DRIFT tail.

### Switch hours (tỉ lệ đúng ở giờ đổi chiều)

Same definitions as H2 (`src/classification/flip.py::switch_breakdown`, imported, not copied): the state at t is the **clean** PM2.5(t) ≥ 115, so the set of switch hours is the same for every input; a switch-up hour has state 0 and `y_alert` 1, a switch-down hour state 1 and `y_alert` 0; accuracy = share of those hours where the prediction equals `y_alert`. Columns `switch_{up,down,all}_{n,correct,accuracy}` in `downstream_by_replicate.csv` and `clean_label_sensitivity.csv`; `switch_*_accuracy_{mean,min,max}`, `switch_*_n_mean` and `pooled_switch_*` in `downstream_alert_impact.csv`. With these definitions a switch-up hour is exactly an onset, so switch-up accuracy on all test equals onsets / 1,000 in the table above; switch-down is the new number.

All test (48,781 origins; 1,000 switch-up and 999 switch-down hours), 20 replicates, mean (range):

| Input | Old: switch-up | Old: switch-down | H2: switch-up | H2: switch-down |
|---|---:|---:|---:|---:|
| Clean test, raw | 0.304 | 0.290 (290/999) | 0.392 | 0.260 (260/999) |
| Clean test, substituted | 0.303 | 0.291 (291/999) | 0.394 | 0.259 (259/999) |
| Injected, corrupted (A) | 0.305 (0.299–0.309) | 0.291 (0.289–0.294) | 0.392 (0.386–0.399) | 0.262 (0.258–0.267) |
| Injected, substituted (B / C) | 0.305 (0.301–0.308) | 0.292 (0.290–0.294) | 0.396 (0.390–0.401) | 0.260 (0.256–0.265) |

Rows with any PM2.5 input changed by the injection, pooled over 20 replicates (517 switch-up, 546 switch-down hours, i.e. about 26 + 27 per replicate):

| Model, input | Switch-up correct | Switch-down correct | All switch hours |
|---|---:|---:|---:|
| Old, clean input | 154 (0.298) | 174 (0.319) | 0.309 |
| (A) old, corrupted | 182 (0.352) | 192 (0.352) | 0.352 |
| (B) old, substituted | 195 (0.377) | 188 (0.344) | 0.360 |
| H2, clean input | 215 (0.416) | 147 (0.269) | 0.341 |
| H2, corrupted | 229 (0.443) | 175 (0.321) | 0.380 |
| (C) H2, substituted | 247 (0.478) | 164 (0.300) | 0.387 |

Reading: on the touched rows, corrupted input scores **higher** on switch hours than clean input, for both models. Injected jumps push alerts up and falls push them down, so a fault turns many predictions over at random; some land on real switch hours, while the same faults roughly double false alarms and misses on the hours that stay (F1 0.932 → 0.869 above). Switch-hour accuracy is therefore not a robustness measure under injected faults, for the same reason as onset counts; F1 and false alarms are. Substitution changes it by +13 / −4 hours (old) and +18 / −11 hours (H2) out of about 500 each, pooled over 20 replicates (under one hour per replicate), and on all test by at most 0.004. The monitor neither helps nor harms switch-hour accuracy in a way these data can show.

## Real data 2013–2016 (plan §3.4.4)

Two tables. `flags_summary.csv` counts the flags in `flags.parquet` (the fitted virtual station everywhere; on 2013–2015 it is in-sample, so z is shrunk there). `flags_summary_train_oof.csv` recounts with the leave-one-year-out virtual station on 2013–2015, same thresholds. Spikes and stuck runs, causal alarm episodes (2013–2015 out-of-fold; the 2016 spike and stuck counts are the same in both tables):

| Year | Observed hours | SPIKE_DROP | SPIKE_UP | STUCK | Per station-month | In-sample SPIKE_DROP / UP |
|---|---:|---:|---:|---:|---:|---|
| 2013 (Mar–Dec) | 86,897 | 77 | 7 | 58 | 1.18 | 36 / 2 |
| 2014 | 102,260 | 22 | 11 | 28 | 0.42 | 9 / 5 |
| 2015 | 102,993 | 37 | 15 | 21 | 0.51 | 17 / 3 |
| 2016 | 103,151 | 22 | 9 | 34 | 0.45 | 22 / 9 |

2013 has two to three times the rate of later years (Changping 25 episodes, Wanshouxigong 21, Dingling 18, Huairou 18; `figures/flags_by_station_year.png`). STUCK does not use the virtual station and is also highest in 2013 (58, then 28, 21, 34).

DRIFT is not in that table on purpose. With the fitted virtual station it is silent on 2013–2015 (in-sample) and fires on 1,407 hours in 2016, almost all Dongsi (1,091, the hangover above) and Tiantan (316). With the out-of-fold virtual station it fires on 8,064 / 9,833 / 7,716 station-hours in 2013 / 2014 / 2015 (7.5–9.6 % of observed hours), concentrated at a few stations (Wanliu 2013: 4,788 h; Aotizhongxin 2014: 4,648 h; Dongsi 2014 and 2015: 3,256 and 3,786 h; Nongzhanguan 920–2,047 h each year). The CUSUM then enters 2016 already raised and 2016 DRIFT hours become 7,297 instead of 1,407 (Wanliu 5,153 instead of 0), with the same 2016 virtual station and the same z: DRIFT output depends on the state it starts from. So a station's relation to the rest of the network moves from year to year by more than the CUSUM tolerates. These data cannot say whether that is an instrument change or a real local change. A DRIFT flag should be read as "this station no longer tracks its neighbours as it did in 2013–2015", not as a confirmed fault.

Soft flag PM2.5 > PM10 + 10 µg/m³: 10,503 hours in 2013, 4,392 in 2014, 72 in 2015, 16 in 2016. Something in how PM10 was measured or reported changed between 2014 and 2015. Display only.

The frozen causal spatiotemporal flag (reported, not an alarm): 222 / 223 / 198 / 171 hours per year.

## Clean labels (plan §3.4.6)

`clean_label_sensitivity.csv`. Offline alarms mark 370 of the 48,781 test label hours; dropping those origins:

| Model | All test: F1, onsets | Without flagged label hours: F1, onsets |
|---|---|---|
| Old locked | 0.926969, 304 / 1,000 | 0.927778, 300 / 985 |
| H2 flip | 0.927769, 392 / 1,000 | 0.928649, 388 / 985 |

Both models gain about 0.0008–0.0009, and the gap between them does not change. The test label window has 404 offline-flagged station-hours (370 of them are label hours of a test origin): 291 DRIFT, all at Dongsi (the July tail), 96 STUCK, 17 SPIKE_DROP or SPIKE_UP (2 of the DRIFT hours are also SPIKE_DROP). The 2016-12-20 14:00 origin (label hour = the 3) is one of the dropped rows.

## Blind review (plan §3.4.5): exported, labels pending

`python scripts/export_blind_review.py` wrote `blind_review/cases.csv`: 100 shuffled cases (seed 20161220), one small chart each with the station's PM2.5 and PM10 and the other eleven stations, 24 h either side, and no virtual station, z or flag on it. 50 are flagged (one hour per randomly drawn causal alarm episode, 2013–2016: STUCK 23, SPIKE_DROP 17, DRIFT 5, SPIKE_UP 4, DRIFT + SPIKE_DROP 1). 50 are unflagged near-misses: the largest |z| below the cut (|z| 10.1–12.0) with the same 20 µg/m³ gap, one per station-day, at least 24 h from any flag. The answer key is kept apart in `blind_review_key/answer_key.csv`; raters only get the `blind_review/` folder and must not open the key. Two people fill `label_rater1` and `label_rater2` (1 = broken, 0 = not) independently, then `python scripts/export_blind_review.py --score` writes `blind_review_key/scores.json` (Cohen's kappa, flag precision per rater and on agreed cases, near-misses called broken). **No kappa or precision exists yet.**

## Limits and what did not work

- **DRIFT hangover.** With h = 500 and the cap at 1.5 h = 750, a CUSUM that saturates needs about (750 − 500) / 0.5 = 500 hours of z near 0 to clear. Dongsi read 1.5–2.5 z above its virtual station for about a week from 2016-05-02 (around 40 against 24 µg/m³); its DRIFT alarm then stayed on from 2016-05-09 15:00 to 2016-07-14 09:00 (1,091 hours), although z was back near 0 after mid-May. Tiantan (whose virtual reads Dongsi) carried 318 DRIFT hours in May. This was visible in the validation count (1,352 DRIFT hours for 16 episodes) but the rule budgets episodes, not hours, and it was not changed after the test numbers existed. Consequence: substitution replaces a real Dongsi series with the virtual one for weeks, and 55 of the 100 clean-test alarm hours are this tail (July). A reset or a shorter cap would be the next thing to try, on a new validation window.
- **Moderate faults are below the budgeted cuts.** k = 12 is set by the heavy tail of real residuals. ×3–5 jumps and 20–50 % drifts are mostly missed; that is the price of about one alarm per station-month.
- **Train years use an in-sample virtual station.** The flag counts for 2013–2015 in `flags_summary.csv` come from HistGB models fit on those years, so z is shrunk and DRIFT never fires there; the CUSUM therefore enters 2016 (validation and test) at rest. Started from the out-of-fold 2015 state it would carry 7,297 instead of 1,407 DRIFT hours in 2016. `flags_summary_train_oof.csv` repeats the table with the leave-one-year-out virtual station on 2013–2015 (same thresholds). Compare years with that table, not the first one.
- **Substitution is per hour, as known at that hour.** A STUCK run is only substituted from its 4th hour on; earlier hours of the run keep the stuck value in later lags. A causal flag at t never uses data after t (unit test `test_causal_flags_ignore_future_changes`).
- **Neighbour contagion.** A broken station is an input of the other stations' virtual estimates, so one fault can shift their z; `hourly_confusion.csv` counts these as `collateral_alarm_hours`.
- **Injected faults are synthetic.** Shapes, sizes and rates are the plan's; real failures may differ (the 2016-12-20 hour is one real example, the blind review is the check on real data).
- **The frozen spatiotemporal causal flag is not an alarm here.** It is still in `flags_summary.csv`; plan §3.2's OR was not kept because it alone spends the whole validation budget.

## Files

| File | Content |
|---|---|
| `quality_report.json` | totals for warehouse tests (`flags.*`), the validation selection, evaluation headline numbers |
| `threshold_selection.json`, `threshold_grid_val.csv`, `drift_variants_val.csv` | validation selection and the grids behind it |
| `virtual_station_comparison.csv` | candidate MAE, pooled and per station |
| `flags.parquet` | one row per station × hour × mode × reason, 2013-03..2017-02: `observed_pm25`, `virtual_pm25`, `z`, `is_alarm`, `alarm_episode_id` |
| `virtual_series.parquet` | every station-hour: observed, virtual, z, alarm (causal / offline), `pm25_used` (float32) |
| `dim_alarm_reason.csv` | reason code, Vietnamese name and description, alarm or soft |
| `flags_summary.csv`, `flags_summary_train_oof.csv` | station × year counts (fitted virtual; train years out-of-fold) |
| `case_20161220.csv` | the case day, other 11 stations, old-model probability raw and substituted, DWH status |
| `injection_log.csv`, `injection_episodes.csv` | every injected fault and whether / when it was caught |
| `injection_results.csv`, `hourly_confusion.csv`, `hourly_confusion_by_replicate.csv`, `false_alarms_clean_test.csv` | detection tables |
| `downstream_alert_impact.csv`, `downstream_by_replicate.csv`, `clean_label_sensitivity.csv` | alert impact tables |
| `blind_review/` | for raters only: `cases.csv` (raters fill two columns), `figures/`, `huong_dan.txt` |
| `blind_review_key/` | `answer_key.csv` and, after `--score`, `scores.json` — keep away from raters |
| `figures/` | `case_20161220.png`, `flags_by_station_year.png`, `injection_recall.png`, `downstream_affected_f1.png` |
| `models/quality/virtual_station.joblib` | the 12 fitted HistGB virtual stations, neighbours and scales |
| `*_cache.parquet` | rebuildable caches (UCI panel, train out-of-fold virtual), not for commit |
