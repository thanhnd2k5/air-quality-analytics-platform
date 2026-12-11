# Người gác dữ liệu, step A: multi-pollutant Isolation Forest next to H1

**Verdict: NOT BETTER. It does not go on the web.** Adding the forest to the frozen H1 monitor catches 7 more of the 720 designed faults (35.4 % → 36.4 %, +1.0 point, 95 % CI +0.3 to +1.8). For that, clean-test false alarms rise from 0.46 to 0.81 episodes per station-month (+0.35, CI +0.19 to +0.51). On ×3–5 jumps, the question this step was for, it adds **nothing real**. The union catches 11 of 300 against H1's 10. That one extra jump moved the reading by 10 µg/m³, and the clean series already had a forest alarm at that hour, so it was a chance hit. Material jumps: 10 of 287 either way. On its own the forest catches fewer faults than H1 for every designed type. It also fails the city-wide ×3 acceptance check: 3 station-hours were flagged on Tết eve.

**Source:** `isolation/recall_by_fault_type.csv`, `isolation/false_alarms.csv`, `isolation/threshold_val.json`, `isolation/summary.json`, `isolation/injection_episodes_if.csv`, `figures/recall_by_fault_type.png`
**Rule and code:** `src/quality/multi_pollutant.py` (constants block, `THRESHOLD_RULE`, `IF_FROZEN_THRESHOLDS`), `scripts/run_multi_pollutant.py`
**Command:** `python scripts/run_multi_pollutant.py --stage fit`; copy the thresholds into `IF_FROZEN_THRESHOLDS`; then `--stage test` (runs once; `--stage figure` only redraws from the CSV).
**Tests:** `tests/unit/test_quality_multi_pollutant.py`

## Rule (fixed before any validation or test number)

**Features.** For each station × hour with a PM2.5 reading, 15 features, all from hours ≤ t:
- log1p of PM2.5, PM10, CO, NO2, SO2 and O3 at t;
- z of PM2.5 against the H1 virtual station. The virtual station reads only the other stations at t and t−1 and the weather at t. Train rows use the leave-one-train-year-out virtual values (`train_oof_virtual_cache.parquet`, 100 % of train rows), so train z is not shrunk;
- the log ratios PM2.5/PM10 and PM2.5/CO;
- the 1-hour change in log1p of each pollutant.

The unit test `test_features_never_read_after_t` overwrites every input after t and checks that the features up to t do not change.

**Missing values.**
- PM2.5 missing at t: the hour is not scored and cannot alarm. This is the same as H1.
- Another pollutant missing at t: use its last reading at that station from the previous 3 hours. If there is none, use the station's train median of log1p.
- 1-hour change: 0 unless the pollutant was observed at both t and t−1.
- z missing: 0 in the features, and the gate fails, so that hour cannot alarm.

Share of scored hours with a missing input (test): CO 1.2 %, NO2 0.9 %, SO2 0.5 %, O3 2.2 %, PM10 0 %, z 0 %. On train, CO was missing for 4.8 %.

**Model.** One pooled `IsolationForest` with 300 trees, `max_samples` 256, all features, `random_state` 42. It was fit on 292,150 train station-hours (2013-03 to 2015-12). Hyper-parameters were not searched. The anomaly score is −`score_samples`.

**Gate (primary detector).** An alarm also needs |z| ≥ 3. The reason: a sensor fault is local, so a reading that agrees with its neighbours is not a broken sensor. The value comes from the fault design, not from data: the smallest designed jump (×3) at the widest station-season scale (0.318) gives z = 3.45. The forest without the gate is reported as a sensitivity row (`isolation_forest_ungated`), with its own threshold.

**Threshold.** Chosen on clean validation (2016-01..06, 72 station-months):
- Scan the hours from the highest score down and stop before the score that would push alarm episodes above 0.25 per station-month (18).
- An episode is a run of consecutive alarm hours at one station, the same definition as H1's `count_episodes`.
- The threshold is the midpoint between the last score kept and the first score refused, rounded to 6 decimals.

| Variant | Threshold | Val episodes | Val hours | Candidates (|z| ≥ 3) | Train episodes per station-month (OOF z) |
|---|---:|---:|---:|---:|---:|
| **gated (primary)** | **0.614452** | 18 (0.25) | 18 | 3,555 of 51,343 | 0.58 |
| ungated | 0.629047 | 18 (0.25) | 18 | 51,343 | 0.40 |

**Order of work.**
1. Both values were written into `IF_FROZEN_THRESHOLDS` before any test hour was scored.
2. `--stage test` refuses to run if the constant is None or differs from `threshold_val.json`. It also refuses if the constant differs from a recomputation of the validation selection with the saved forest. That check passed, and both recomputed values matched.
3. Test was then scored once.

The injection plan was regenerated with `src/quality/inject.py` (seed 1422, 20 replicates). It was checked equal to `injection_log.csv`: 760 faults with the same ids, columns, windows, parameters and noise seeds. H1's numbers are its own `injection_episodes.csv` (causal mode), so the comparison is exact: same faults, same "detected" definition (at least one alarm hour inside the fault window). H1's clean-test false-alarm episodes were recounted from `virtual_series.parquet`: 33, the same as `false_alarms_clean_test.csv`.

## Recall per fault type (test 2016 H2, 20 replicates pooled)

`isolation/recall_by_fault_type.csv`. Each delta is against H1. The 95 % CI comes from a day-block bootstrap with 1,000 resamples of the 184 test days; each resampled day carries every replicate's faults that start on it.

| Fault | n | H1 (old guardian) | Isolation Forest (gated) | Both (H1 or IF) | Both − H1 (CI) |
|---|---:|---:|---:|---:|---:|
| Fall to 3 µg/m³, 1–3 h | 300 | 52.7 % (158) | 14.7 % (44) | 54.7 % (164) | +2.0 pt (+0.3, +4.0) |
| **×3–5 jump, 1–3 h** | 300 | **3.3 % (10)** | **0.7 % (2)** | **3.7 % (11)** | **+0.3 pt (0.0, +1.0)** |
| Stuck, 6–48 h | 100 | 84 % (84) | 6 % (6) | 84 % (84) | 0 |
| Drift ±20–50 %, 3–14 d | 20 | 15 % (3) | 0 % | 15 % (3) | 0 |
| All designed | 720 | 35.4 % (255) | 7.2 % (52) | 36.4 % (262) | +1.0 pt (+0.3, +1.8) |
| Noise ×3 (unseen) | 40 | 0 % | 2.5 % (1) | 2.5 % (1) | +2.5 pt (0.0, +8.3) |

On its own the forest is far below H1 for every designed type. Against H1: DROP −38 pt (CI −45, −31), SPIKE −2.7 pt (−4.6, −1.0), STUCK −78 pt (−86, −69), all designed −28 pt (−33, −24).

Material faults only (the fault moved the reading by ≥ 20 µg/m³ at some hour):
- forest: 50 of 614 (8.1 %);
- union: 255 of 614 (41.5 %), against H1's 250 (40.7 %);
- jumps: 1 of 287 for the forest, 10 of 287 for the union, the same as H1.

The union adds 7 designed faults: 6 falls to 3 µg/m³ and 1 jump. The falls changed the reading by 15, 21, 44, 45, 84 and 148 µg/m³. The jump is r08-f019 at Dingling: a ×3.06 jump that changed the reading by only 10 µg/m³, in a window where the clean forest already alarms. The union also catches one NOISE episode. The forest's chance-hit rate (clean series already alarming inside the fault window) is 0.3 % over designed faults.

The ungated forest is worse still: 24 of 720 designed faults (3.3 %), 0 of 300 jumps, and the union with H1 catches 257.

**Why the jumps stay hidden.** A ×3–5 jump at one station moves PM2.5, z, both ratios and the PM2.5 change together. The other five pollutants stay as they were, which is the multi-pollutant signal the forest was meant to use. In Beijing, though, PM2.5/PM10 and PM2.5/CO already vary widely between hours, and a ×3 jump on an ordinary day lands inside the cloud of real hours. Under a budget of 18 validation episodes, the forest's top hours are almost all readings far *below* the neighbours: 27 of its 29 clean-test alarms have z < 0. At hour level the gated forest flagged 56 of 9,712 injected fault hours, against 578 alarm hours on non-faulty readings (precision 8.8 %). Most of those 578 are the 29 clean-test alarm hours, repeated in each of the 20 replicates.

## False alarms (clean data, alarm episodes per station-month)

`isolation/false_alarms.csv`. The test CI is the same day-block bootstrap.

| Detector | Val | Test | Test CI | Test − H1 (CI) | Test hours |
|---|---:|---:|---:|---:|---:|
| H1 (old guardian) | 0.69 (50) | 0.46 (33) | 0.29–0.64 | — | 100 |
| Isolation Forest, gated | 0.25 (18) | **0.40 (29)** | 0.24–0.60 | −0.06 (−0.29, +0.17) | 29 |
| Both | 0.90 (65) | **0.81 (58)** | 0.57–1.06 | **+0.35 (+0.19, +0.51)** | 125 |
| Isolation Forest, ungated | 0.25 (18) | 0.22 (16) | 0.11–0.36 | −0.24 | 16 |
| Both, ungated | 0.93 (67) | 0.64 (46) | 0.43–0.85 | +0.18 (+0.07, +0.31) | 113 |

- The gated forest ran over its own budget on test: 0.40 against the 0.25 picked on validation.
- Only 4 of its 29 test episodes overlap an H1 alarm, so almost all of its alarms are new.
- The union stays under the combined budget, which is about 1 for H1 plus 0.25 for the forest. But it adds about 25 alarm episodes per half-year in exchange for about 0.35 extra faults caught per half-year (7 over 20 replicates).
- Some of the 29 alarms may be real faults; they were not reviewed. Most are deep dips under the virtual station (z −3 to −26), the same kind of reading H1's SPIKE_DROP looks for at k = 12.

## City-wide ×3 (acceptance check): FAILS for the gated forest

The check used 12 validation windows, 22:00–03:00 starting on the 7th and the 21st of each month from 2016-01 to 2016-06. The 7 February window is Tết eve. Inside each window PM2.5 and PM10 were multiplied by 3 at all 12 stations. The virtual station was re-predicted, and every hour in the window plus the hour after was scored with the frozen thresholds. The table counts only alarms that the clean data did not already have (`summary.json` → `city_wide_check_val_windows`).

| Case | Gated forest: new alarm station-hours (windows) | Ungated forest | H1 SPIKE_UP (k = 12) |
|---|---:|---:|---:|
| **All 12 stations, PM2.5 and PM10 ×3** | **3 (1 of 12)** | 4 (3 of 12) | 0 |
| All 12 stations, PM2.5 only ×3 | 8 (1 of 12) | 7 (2 of 12) | 0 |
| Control: one station (Guanyuan) ×3 | 3 (2 of 12) | 1 (1 of 12) | 1 |

- The 3 gated hours are all at Tết eve, 2016-02-08 01:00:
  - Dongsi: reading 1,983 against a virtual 615, z 5.6;
  - Guanyuan: 1,458 against 528, z 6.7;
  - Wanshouxigong: 2,478 against 554, z 8.2.
- The cause is the virtual station, not the forest's features. The HistGB virtual station cannot predict above the range it was trained on. With the city at 3 × 344 µg/m³ it stays near 530–615, so z rises at stations that agree with each other. In this check, 115 of the 987 station-hours reached |z| ≥ 3 and passed the gate.
- H1's k = 12 is far enough out that this never reaches an alarm.
- On the synthetic panel in the unit test (levels around 120, IDW virtual station) the gate works. The city-wide ×3 adds no gated alarm, even though the forest's score does cross the threshold there without the gate. One station ×3 is flagged.
- The control row repeats the jump result: one station at ×3 is flagged in 2 of 12 windows.

## Wanshouxigong, 2016-12-20 15:00 (report only, not used to choose anything)

`summary.json` → `case_20161220`

| Hour | PM2.5 | PM10 | Virtual | z | IF score | Gated IF | Ungated IF | H1 |
|---|---:|---:|---:|---:|---:|---|---|---|
| 14:00 | 461 | 461 | 460 | 0.0 | 0.461 | — | — | — |
| **15:00** | **3** | **89** | **461** | **−26.0** | **0.644** | **alarm** | **alarm** | **alarm** |
| 16:00 | 170 | 170 | 459 | −5.4 | 0.524 | — | — | — |
| 17:00 | 398 | 398 | 398 | 0.0 | 0.538 | — | — | — |

The forest flags 15:00. Its score ranks 5th of 51,808 test station-hours, above both thresholds. H1 already flags this hour. 16:00 ranks 817th and is not flagged by either.

## What this means

- **Better = more faults caught without blowing the false-alarm budget. This is not better.** The whole gain is 6 falls, 1 jump that was a chance hit, and 1 noise episode over 20 half-years of injected faults. It costs a 76 % rise in clean false alarms (33 → 58 episodes).
- The forest alone is worse than H1 everywhere it was designed to help.
- The city-wide check fails, which by itself rules out publishing.
- What would help with jumps is not a forest on these features. It would be a virtual station that can extrapolate (for example IDW or a log-linear term on top of HistGB) together with a k far below 12. That trades false alarms directly, and it would be a new H1 threshold decision on validation, not this detector.
- **Not on the web.** The Data Guardian pages and the notifications (steps B–D) should keep using the frozen H1 detectors only.

## Limits

- The injected faults are synthetic and touch PM2.5 only, so the other five pollutants stay clean. A real analyser fault that moves PM2.5 and PM10 together would look different. The forest could do better or worse on those; this test cannot tell.
- The forest was pooled over the 12 stations, with no station identity in the features. Per-station forests were not tried, because only one detector was pre-declared.
- The gate, `LOCF_HOURS`, the hyper-parameters and the feature list were fixed before validation. None was searched, and nothing was changed after the test numbers.
- The bootstrap resamples test days. It does not cover how the injection plan itself was drawn; the 20 replicates do that.

## Files

| File | Content |
|---|---|
| `isolation/threshold_val.json` | rule, parameters, validation selection for both variants, train alarm rates, missing-value shares |
| `isolation/iforest.joblib` | fitted forest, train fill values, feature names (0.8 MB) |
| `isolation/scores.parquet` | every station-hour 2013-03..2017-02: split, IF score, z, gated / ungated / H1 alarm (4.8 MB) |
| `isolation/recall_by_fault_type.csv` | recall, material recall, chance-hit rate, delay, delta against H1 with CI; 5 detectors × 6 groups |
| `isolation/false_alarms.csv` | val / test episodes, hours, test CI and delta against H1 |
| `isolation/injection_episodes_if.csv` | one row per injected fault: H1, forest, union, detected / delay / chance hit |
| `isolation/summary.json` | threshold guard, hourly counts, overlap with H1, city-wide check, 2016-12-20 case |
| `figures/recall_by_fault_type.png` | slide figure, drawn from the CSV |

Run time: fit 32 s, test 154 s (20 replicates), unit tests 9 s.
