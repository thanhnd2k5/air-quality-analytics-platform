# H4a — Independent witness: US Embassy monitor (UCI #394)

**Decision:** diagnostic, run on H1's flags (`provisional = false`). The independent monitor backs H1's short-fault alarms and does not back DRIFT:

- **SPIKE_DROP:** 27 of 27 station-hours side with the virtual station. All 27 are readings of 3 µg/m³, and the embassy read 22–337 µg/m³ at those hours.
- **SPIKE_UP:** 15 of 16 side with the virtual station.
- **STUCK:** 29 of 39 decided hours side with the virtual station, which is at background level (26.5 expected).
- **DRIFT:** 1,218 of 2,091 decided hours (58%), against 1,164 expected (56%), with 82% of DRIFT hours undecided. That is the background rate: the embassy does not confirm DRIFT as a station fault.

Two more results:
- The #394 station columns are the same feed as #501, with hour labels one hour earlier. Only `PM_US Post` is independent.
- The earlier provisional run on the old spatial flags is kept in section 5.

**This period (2013-03..2015-12) is entirely train.** This is a check of the flags against real data, not a test score.

**Which virtual station:** on train years H1's fitted HistGB virtual station is in-sample, so its estimate partly memorises the very readings being judged. The headline uses H1's leave-one-train-year-out virtual (`artifacts/quality/train_oof_virtual_cache.parquet`). The flags are recomputed from it with H1's own detectors and frozen thresholds, the same construction as H1's `flags_summary_train_oof.csv`. The recomputed counts match that file for both stations, for example causal DRIFT 7,556 h at Dongsi and 4,395 h at Nongzhanguan, STUCK 40 / 4, SPIKE_DROP 16 / 11. As a check that H1's code is called correctly, the same call with the fitted virtual reproduces `flags.parquet` exactly for the two stations (9,691 rows; `h1_call_check` in the summary). The as-shipped files (in-sample) are scored too, in section 4.

**Source:** `witness_summary.json` + `witness_votes.csv` (H1, out-of-fold, headline); `witness_summary_h1_insample.json` + `witness_votes_h1_insample.csv`; `witness_summary_provisional.json` + `witness_votes_provisional.csv`; `alignment.csv`. All are in `artifacts/quality/witness/`.
**Code:** `src/quality/witness.py` (rule constants at the top), `scripts/download_uci_394.py`. H1 code is imported read-only.
**Data:** UCI #394 "PM2.5 Data of Five Chinese Cities" (DOI 10.24432/C52K58, CC BY 4.0), `BeijingPM20100101_20151231.csv` (3,173,618 bytes, SHA-256 in `data/external/uci394/manifest.json`). Columns confirmed by opening the file: `PM_Dongsi, PM_Dongsihuan, PM_Nongzhanguan, PM_US Post` (with a space). `cbwd`, `Iws`, `Iprec` and the other weather columns are not used.

## 1. Time alignment: #394 against #501, train overlap 2013-03-01..2015-12-31

Lag = #394 value at label t + lag compared with #501 at t.

| Station | #394 column | Lag (h) | n | Identical | Within 1 µg/m³ | r | r of hourly Δlog |
|---|---|---:|---:|---:|---:|---:|---:|
| Dongsi | PM_Dongsi | −2 | 23,949 | 8.0% | 17.5% | 0.970 | 0.05 |
| Dongsi | PM_Dongsi | **−1** | **24,063** | **97.2%** | **99.95%** | **1.0000** | **0.999** |
| Dongsi | PM_Dongsi | 0 | 23,951 | 8.1% | 17.7% | 0.970 | 0.05 |
| Nongzhanguan | PM_Nongzhanguan | −2 | 23,781 | 7.0% | 16.3% | 0.967 | −0.02 |
| Nongzhanguan | PM_Nongzhanguan | **−1** | **23,942** | **97.0%** | **99.93%** | **1.0000** | **0.999** |
| Nongzhanguan | PM_Nongzhanguan | 0 | 23,787 | 7.1% | 16.5% | 0.967 | −0.02 |
| Dongsi | PM_US Post | **−1** | 24,199 | 3.8% | 11.4% | 0.955 | **0.43** |
| Dongsi | PM_US Post | 0 | 24,199 | 3.0% | 9.4% | 0.933 | 0.19 |
| Nongzhanguan | PM_US Post | **−1** | 24,111 | 4.3% | 12.5% | 0.968 | **0.47** |
| Nongzhanguan | PM_US Post | 0 | 24,111 | 3.3% | 9.8% | 0.938 | 0.14 |

All lags −3..+3 are in `alignment.csv`.

- At lag −1 the #394 station value equals the #501 value for 97% of hours. Of the rest, almost all differ by exactly 1 µg/m³: 2.7% (Dongsi) and 2.9% (Nongzhanguan) of hours. Only 13 and 16 hours differ by more. The ±1 differences sit almost entirely in 2015: 7.8% / 8.3% of 2015 hours, 0.04% in 2013, 0 in 2014. That pattern looks like a change in rounding in one of the two releases.
- So #394's Dongsi and Nongzhanguan are the same measurements as #501, not a second instrument. The two releases label the same hour one hour apart. Anyone joining them on the printed timestamp is off by one hour.
- US Post lines up with #501 at the same −1 h. The level correlation barely separates the lags (0.955 vs 0.933), but the correlation of hourly changes does (0.43 vs 0.19 at Dongsi). Inside #394, US Post and the station columns line up at lag 0. `load_uci394_beijing` therefore adds 1 h to every #394 label.

## 2. Witness rule (fixed before any flag was scored)

- **Normal gap**, per station × season, from train hours without an alarm:
  - `gap_ref = median(log1p(US) − log1p(station))`;
  - `scale = 1.4826·MAD` (floor 0.05).
  - The embassy is compared only through this relative gap, because it reads at a different level from the city network.
  - In the headline run the reference has 725–5,013 hours per cell, since DRIFT removes many Dongsi hours (`normal_gap` in the summary).
- **Scores:**
  - `z_station = (log1p(US) − log1p(observed) − gap_ref)/scale`;
  - `z_virtual` is the same with the virtual value;
  - `separation = |log1p(observed) − log1p(virtual)|/scale`.
- **Vote:**
  - `virtual` if |z_virtual| < |z_station|, otherwise `station`;
  - `undecided` if separation < 2 (the witness cannot separate the two);
  - strict vote: the embassy is within 2 scales of one side only (`neither` = far from both, `both` = close to both).
- **Background:** the same vote on every train hour of the two stations without an alarm. It is binned by direction (station below / above virtual) × separation (2, 3, 4, 6, 8, 12, ∞).
  - "Expected" is the sum of the background shares in each flag's bin, over the flags whose bin has background hours.
  - An independent site leans toward the neighbour mean whenever one station deviates, flagged or not, so a raw share has to be read against this.

## 3. Results on H1's flags, out-of-fold virtual (headline)

One vote per station-hour and detector. Causal and offline are identical for SPIKE_DROP and SPIKE_UP. Offline adds back-filled STUCK and DRIFT hours.

| Detector | Mode | Station-hours | Decided | Virtual | Station | Undecided | **Share virtual** | Strict: virtual / station / neither / both | Matched flags: observed vs expected |
|---|---|---:|---:|---:|---:|---:|---:|---|---|
| SPIKE_DROP | both | 27 | 27 | 27 | 0 | 0 | **100% (27/27)** | 25 / 0 / 2 / 0 | 27/27 vs 26.5 (bins hold only 27 background hours) |
| SPIKE_UP | both | 16 | 16 | 15 | 1 | 0 | **94% (15/16)** | 5 / 0 / 11 / 0 | 6/7 vs 5.2; 9 flags in a bin with no background hour |
| STUCK | causal | 44 | 39 | 29 | 10 | 5 | **74% (29/39)** | 25 / 4 / 2 / 8 | 29/39 vs 26.5 (68%) |
| STUCK | offline | 63 | 50 | 36 | 14 | 13 | **72% (36/50)** | 28 / 7 / 5 / 10 | 36/50 vs 34.9 (70%) |
| Spike + stuck, union | causal | 87 | 82 | 71 | 11 | 5 | **87% (71/82)** | 55 / 4 / 15 / 8 | 62/73 vs 58.3 (80%) |
| Spike + stuck, union | offline | 105 | 92 | 77 | 15 | 13 | **84% (77/92)** | 58 / 7 / 17 / 10 | 68/83 vs 65.8 (79%) |
| DRIFT | causal | 11,951 | 2,091 | 1,218 | 873 | 9,671 | **58%** | 841 / 605 / 242 / 403 | 1,218/2,091 vs 1,163.6 (56%) |
| DRIFT | offline | 24,668 | 4,378 | 2,495 | 1,883 | 19,983 | **57%** | 1,685 / 1,280 / 540 / 873 | 2,489/4,372 vs 2,419.0 (55%) |
| PM25_GT_PM10 (soft) | both | 2,910 | 277 | 147 | 130 | 2,613 | 53% | 108 / 87 / 27 / 55 | 146/276 vs 131.5 (48%) |
| Background (no alarm) | — | 25,015 | 2,801 | 1,615 | 1,186 | — | 58% | — | — |

By station (causal, spike + stuck): Dongsi 53/63, Nongzhanguan 18/19. DRIFT has 189 causal hours without an embassy reading, which are not counted as decided.

How to read it, detector by detector:

- **SPIKE_DROP: confirmed.** All 27 hours are readings of 3 µg/m³ with the virtual value at 28–283 µg/m³ (separation 10–24 scales). The embassy read 22–337 µg/m³. It is within 2 scales of the virtual value at 25 hours, and below the virtual but nowhere near 3 at the other 2 (Nongzhanguan 2013-03-19 06:00: virtual 28, embassy 22; 2015-11-11 16:00: virtual 129, embassy 84). The matched-background expectation (26.5) cannot separate flag from background here: H1's alarms took almost every hour that extreme, and only 27 background hours are left in those bins. The direct evidence is the strict vote, 25/25.
- **SPIKE_UP: the embassy did not see the station's level.** 15 of 16 hours side with the virtual station. At 10 of the 16, however, the embassy also read more than 2 scales above the virtual value (for example Nongzhanguan 2014-05-05 01:00: station 687, virtual 32, embassy 82). Something local and real probably happened at those hours, at a much smaller size than the station recorded. Strict vote: 5 virtual, 11 neither.
- **STUCK: not confirmed, not refuted.** 74% siding with the virtual station is the background rate in the same bins (68%). 38 of the 40 Dongsi hours are one run pinned at 3 µg/m³ in clean air (2014-10-11 22:00 .. 10-13 11:00), with the virtual value at 4–11 and the embassy at 3–13. At those levels a log comparison of 3 vs 6 is noisy, and the run does little harm to an alert at 115.
- **DRIFT: not confirmed as a station fault.** Its vote share equals the background (58% vs 56%), and 82% of its hours are undecided because the station and the virtual station differ by under 2 scales. A direct check of the gaps during DRIFT hours (`drift_gap_shift` in the summary; medians in log units, net of the normal station–embassy gap):

| Station, year | Causal DRIFT hours | Station − virtual | Embassy − station | Embassy − virtual | Same year, no-alarm hours: the three gaps |
|---|---:|---:|---:|---:|---|
| Dongsi 2013 | 494 | +0.19 | +0.16 | +0.35 | 0.00 / 0.00 / +0.02 (4,970 h) |
| Dongsi 2014 | 3,190 | −0.13 | +0.19 | +0.07 | −0.05 / +0.07 / +0.03 (1,976 h) |
| Dongsi 2015 | 3,732 | +0.08 | −0.07 | +0.03 | +0.06 / −0.07 / +0.01 (2,179 h) |
| Nongzhanguan 2013 | 1,416 | +0.11 | +0.03 | +0.15 | −0.04 / +0.04 / 0.00 (4,994 h) |
| Nongzhanguan 2014 | 892 | +0.20 | 0.00 | +0.20 | −0.02 / +0.02 / +0.01 (6,549 h) |
| Nongzhanguan 2015 | 2,038 | −0.01 | −0.07 | −0.07 | −0.01 / −0.10 / −0.12 (3,236 h) |

  - **Station agrees with the embassy (3 station-years).** At Nongzhanguan 2013–2014 and Dongsi 2013 the station reads above its virtual value during DRIFT hours, while the embassy–station gap stays near normal (+0.03, 0.00) or is positive (+0.16 at Dongsi 2013). On those hours the station agrees with the embassy, and it is the virtual estimate (the neighbours) that reads low.
  - **Year-level shift (2 station-years).** In Dongsi 2015 and Nongzhanguan 2015 the embassy–station gap during DRIFT hours (−0.07) is the same as in that year's no-alarm hours (−0.07, −0.10). That is a shift across the whole year, not something specific to the alarm hours.
  - **Station-side shift (1 station-year).** Only Dongsi 2014 looks like a change on the station's side: the station reads 0.13 below its virtual value, and the embassy also sees it lower than usual (+0.19 against +0.07 in no-alarm hours that year).
  - This matches H1's own reading. A DRIFT alarm means "this station no longer tracks its neighbours as before", not a confirmed instrument fault.
- **PM25_GT_PM10** is a soft PM2.5-vs-PM10 consistency flag. The witness compares PM2.5 only, so its 53% (background 48%) says little.

## 4. Same flags, H1 files as shipped (virtual in-sample on train) — for comparison only

`witness_summary_h1_insample.json`. On train years the fitted HistGB has seen the readings it is judged against:

- **SPIKE_DROP:** 21 hours instead of 27: the in-sample virtual value is pulled down toward the readings of 3, so fewer hours reach k = 12. The relative vote is 21/21 for the virtual station. The strict vote is only 7 virtual and 14 neither: with the virtual value pulled down, the embassy is far from both.
- **STUCK:** 41 of 44 causal hours are undecided, because the in-sample virtual value sits on the stuck value.
- **SPIKE_UP:** 4/4.
- **DRIFT:** never fires on train years with the in-sample virtual.
- **Background:** 74% virtual, 83–100% in the station-below bins. It mostly measures where the in-sample model fails.

These numbers are not a fair witness test; the out-of-fold run in section 3 is the one to quote.

## 5. Provisional run (before H1): existing spatial flags, IDW virtual — kept for comparison

`witness_summary_provisional.json`, `witness_votes_provisional.csv`. Flags: `suspect_spatiotemporal` (offline) and `suspect_spatiotemporal_causal`; virtual = IDW of the 3 nearest stations at t.

| Flag (mode) | Station-hours | Decided | Sides with virtual | Share virtual | Strict share virtual | Expected from background |
|---|---:|---:|---:|---:|---:|---:|
| `suspect_spatiotemporal` (offline) | 4 | 4 | 4 | 100% (4/4) | 4/4 | 3.25 (81%) |
| `suspect_spatiotemporal_causal` | 33 | 33 | 18 | 55% (18/33) | 14/27 | 25.8 (78%) |
| Background: no flag | 49,695 | 5,812 | 3,612 | 62% | 63% | — |

All 10 causal hours at the floor (3 µg/m³; separation ≥ 12) side with the virtual station; they include the 4 offline flags. Among the moderate causal hours (separation 2–8) only 8 of 23 do, against about 17.6 expected. There the embassy also read low (for example Dongsi 2014-11-11 05:00: station 23, virtual 71, embassy 28), so those causal flags look like real local lows. H1's SPIKE_DROP at k = 12 keeps the floor collapses and leaves out these moderate drops: the 27 H1 SPIKE_DROP hours are all floor readings. Several unflagged floor runs from the provisional background, for example Dongsi 2013-03-26 17–19 h and Nongzhanguan 2013-06-13 13–15 h, are SPIKE_DROP alarms in H1's out-of-fold run.

## 6. Limits

- Train period only: US Post in #394 ends 2015-12-31. Nothing here touches validation or test, and it is not a test metric.
- Small n for the short faults: 27 SPIKE_DROP, 16 SPIKE_UP and 44 STUCK station-hours, at 2 stations. Most STUCK hours are one episode.
- The background bins at the extremes are nearly empty once H1's alarms are removed, so "expected" cannot test SPIKE_DROP or SPIKE_UP. The strict vote and the raw readings carry that evidence.
- One witness site. It is about 2 km from Nongzhanguan and about 5 km from Dongsi (embassy at roughly 39.95 N, 116.47 E). Real local gradients over that distance exist, and the embassy instrument can fail too.
- Out-of-fold means leave-one-train-year-out. The 2013 virtual estimate comes from models fit on 2014–2015, and so on. The DRIFT CUSUM starts from this out-of-fold state, as in H1's `flags_summary_train_oof.csv`.
- The vote rule and bins were set before any flag was scored. The detector-by-detector reading above and the DRIFT gap check were made after looking at the votes, and are descriptive.

## Rerun

```
python scripts/download_uci_394.py
python -m src.quality.witness --flags artifacts/quality/flags.parquet --train-oof artifacts/quality/train_oof_virtual_cache.parquet   # headline -> witness_*.{csv,json}
python -m src.quality.witness --flags artifacts/quality/flags.parquet --virtual artifacts/quality/virtual_series.parquet             # in-sample -> *_h1_insample
python -m src.quality.witness                                                                                                          # provisional -> *_provisional
```

| Item | Status |
|---|---|
| #394 station columns as a second source | not independent: same feed as #501, labels −1 h |
| US Post as witness | used, labels shifted +1 h |
| H1 SPIKE_DROP | confirmed by the witness: 27/27, strict 25/25 |
| H1 SPIKE_UP | station level not seen by the witness: 15/16 (10 of 16 show a smaller real rise) |
| H1 STUCK | at background level: 29/39 vs 26.5 expected |
| H1 DRIFT | not confirmed as a station fault: 58% vs 56% background, 82% undecided |
