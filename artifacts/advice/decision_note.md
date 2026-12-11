# Lời khuyên theo nhóm người + khung giờ an toàn ngày mai (plan v3, appendix ideas 7 and 8)

**Result in one line.** On test (07–12/2016), the 21:00 bulletin finds about **twice as many truly safe 3-hour slots** for tomorrow as the simple "keep the 21:00 level" rule. Its safe slots are about **as reliable as that rule's**: the difference is within ±3 points and every CI contains 0. It pays for this by **missing more unsafe slots** (recall 3.5–9 points lower, significant for every group). It is clearly better than "same hour today" for the sensitive groups. The recall floors set on validation (90% / 95%) **hold up to +18 h but not at +21 and +24 h**. All H3 numbers carry the sentinel upper-bound caveat (end of this note).

**Built on:** the H3 per-horizon predictions `artifacts/classification_v3/horizons/predictions/h03…h24.parquet` (+sentinel run, smoothed strip). No model was retrained or changed. `FROZEN_THRESHOLDS` and `src/quality/constants.py` were not touched.
**Code:** `src/advice/constants.py` (rules, fixed before any number), `src/advice/core.py`, `src/advice/pipeline.py`, `src/advice/figures.py`, `scripts/run_advice.py --stage {thresholds,test,windows,export,all}` (about 40 s in total). Tests: `tests/unit/test_advice.py`, `tests/unit/test_advice_artifacts.py`.

## Rules (written in `src/advice/constants.py` before any cut-off or score was computed)

**Level bands (H3, `LEVEL_EDGES`).** Xanh < 35, Vàng 35–75, Cam 75–115, Đỏ ≥ 115 µg/m³. These equal the PM2.5 24-hour IAQI breakpoints of HJ 633-2012 (AQI 50 / 100 / 150). So Cam = level III "轻度污染" and Đỏ = level IV and above. As in H3, they are applied to single hours.

| Group | "Không an toàn" when | Cut-off rule (validation, per horizon) | Why |
|---|---|---|---|
| Người khỏe mạnh | level 3 (Đỏ, ≥ 115) | maximum F1 (ties → larger cut) | HJ 633 asks the general public to reduce outdoor activity from level IV |
| Trẻ em | level ≥ 2 (Cam/Đỏ, ≥ 75) | largest cut with recall ≥ 0.90 | HJ 633 level III: children reduce long, intense outdoor exercise |
| Người cao tuổi | level ≥ 2 | largest cut with recall ≥ 0.90 | same sensitive group in HJ 633 |
| Người bị hen | level ≥ 2 | largest cut with recall ≥ 0.95 | respiratory patients; a miss is costlier, so more false alarms are accepted |

- **Score.** P(unsafe) is the sum of the **smoothed** level probabilities (`ps_level_k`) from the band up. The smoothed variant was chosen because `/bao-truoc` shows the smoothed strip (`model_lock.json` `strip.display_variant`).
- **Call.** A slot or hour is unsafe when P(unsafe) ≥ cut. Cut grid: 0.01 … 0.99. If no cut reaches the recall target, the smallest cut is used and flagged (this never happened).
- **Asthma band.** It stays at ≥ 75, not ≥ 35. HJ 633 level II asks only "very few hypersensitive people" to reduce outdoor activity, so that caution went into the Vàng advice text and the stricter recall target.
- **Children and elderly are the same definition.** They share the band and the target, so their cut-offs and scores are identical; only the advice text differs. This is stated on the web.
- **Decision time: 21:00 every evening.** From that origin, H3's +3 … +24 h land on 00:00, 03:00, …, 21:00 of the next day. The 8 slots [00–03) … [21–24) therefore cover exactly "ngày mai" without crossing midnight, and evening is when people plan the next day. Only data up to 21:00 is used (H3 is causal).
- **Slot truth (primary).** The model forecasts the first hour of each slot, but a person outside meets all three hours. A slot is truly unsafe if **any** observed hour in it is in the band. It is truly safe if at least 2 of its 3 hours are observed and none is in the band; otherwise it is unknown and left out. The secondary truth reads the target hour only.
- **Merged windows.** Consecutive safe slots form a window. A slot without a forecast breaks a window.
- **Baselines.** Each uses the same group rule and its own PM2.5 cut chosen on validation (5 … 300 µg/m³, step 5):
  - **giữ mức lúc 21:00** (persistence): PM2.5 at t ≥ cut;
  - **giống cùng giờ hôm nay**: PM2.5 at t+h−24 h ≥ cut. This is always ≤ t, and identical to persistence at +24 h.
- **Bootstrap.** H3's convention: 5-day blocks of the origin day over all stations, 1,000 resamples, seed 42, percentile 95% CI. The model–baseline comparisons are paired on the rows where every method has a call.
- **Default day on the web.** Fixed rule that reads outcomes only: the median date among days with all 8 slots where the true outcome differs between healthy and sensitive in at least one slot, and the sensitive groups have at least one truly safe slot.

## Validation choice (2016 H1, `val_cutoffs.csv`)

| h | 3 | 6 | 9 | 12 | 15 | 18 | 21 | 24 |
|---|---|---|---|---|---|---|---|---|
| Người khỏe mạnh: cut (max F1) | 0.42 | 0.37 | 0.44 | 0.34 | 0.41 | 0.50 | 0.42 | 0.37 |
| … val recall | 0.802 | 0.773 | 0.689 | 0.739 | 0.671 | 0.569 | 0.620 | 0.649 |
| Trẻ em = Người cao tuổi: cut | 0.34 | 0.28 | 0.29 | 0.29 | 0.27 | 0.26 | 0.27 | 0.25 |
| … val recall | 0.904 | 0.901 | 0.902 | 0.902 | 0.904 | 0.902 | 0.904 | 0.904 |
| Người bị hen: cut | 0.18 | 0.16 | 0.17 | 0.17 | 0.16 | 0.15 | 0.16 | 0.15 |
| … val recall | 0.952 | 0.951 | 0.954 | 0.954 | 0.954 | 0.954 | 0.953 | 0.951 |
| Persistence cut, µg/m³ (healthy / sensitive / asthma) | 105/60/45 | 100/45/30 | 90/35/25 | 90/30/20 | 80/25/15 | 80/20/10 | 75/15/10 | 65/15/10 |
| "Same hour today" cut, µg/m³ | 65/15/10 at every horizon | | | | | | | |

The recall target was reached at every horizon. The baselines must drop to very low PM2.5 cuts at long horizons to keep recall (e.g. 15 µg/m³ for the sensitive groups at +21 h), which means they call almost every slot unsafe.

## Test, every origin hour (scored once; `test_metrics.csv`, figure `figures/tradeoff_by_group.png`)

Model, 95% CI. "False alarm" = share of truly safe hours called unsafe.

| Group | h | Recall | Precision | False-alarm rate | False-alarm hours | Missed unsafe hours |
|---|---|---|---|---|---|---|
| Người khỏe mạnh | 3 | 86.7% [81.7, 90.3] | 80.5% [75.3, 85.2] | 6.6% [4.7, 8.8] | 2,400 | 1,520 |
| | 12 | 78.6% [70.8, 84.2] | 66.1% [57.5, 73.9] | 12.6% [9.1, 16.7] | 4,528 | 2,401 |
| | 18 | 63.2% [51.1, 72.2] | 75.6% [67.7, 82.4] | 6.5% [4.1, 9.3] | 2,290 | 4,126 |
| | 24 | 68.9% [57.4, 77.3] | 67.0% [57.7, 74.3] | 10.8% [7.3, 14.9] | 3,796 | 3,475 |
| | all 8 | 74.2% [65.4, 80.5] | 72.1% [64.8, 78.6] | 9.0% [6.3, 12.1] | 25,799 | 23,195 |
| Trẻ em = Người cao tuổi | 3 | 94.3% [92.5, 95.9] | 80.6% [76.5, 84.8] | 15.1% [11.3, 19.7] | 4,349 | 1,088 |
| | 12 | 91.8% [88.9, 94.4] | 70.0% [64.2, 75.6] | 26.4% [19.8, 33.7] | 7,439 | 1,541 |
| | 18 | 90.3% [86.5, 93.4] | 66.1% [59.7, 72.1] | 31.4% [24.4, 39.4] | 8,735 | 1,833 |
| | **21** | **87.8% [83.1, 91.5]** | 65.3% [58.0, 71.4] | 31.7% [25.0, 39.2] | 8,792 | 2,300 |
| | **24** | **87.3% [82.7, 91.2]** | 63.5% [56.1, 69.7] | 34.1% [27.0, 41.3] | 9,427 | 2,387 |
| | all 8 | 91.4% [88.5, 93.8] | 69.7% [63.9, 75.1] | 26.8% [20.7, 33.4] | 60,217 | 12,997 |
| Người bị hen | 3 | 98.0% [97.3, 98.7] | 72.2% [67.2, 77.3] | 25.1% [19.5, 31.8] | 7,232 | 380 |
| | 12 | 95.9% [93.7, 97.7] | 63.5% [57.5, 69.2] | 37.0% [29.4, 45.2] | 10,418 | 768 |
| | 18 | 95.2% [92.7, 97.1] | 60.0% [53.3, 66.2] | 43.1% [35.2, 51.6] | 11,969 | 907 |
| | **21** | **93.6% [90.9, 95.7]** | 59.5% [52.3, 65.8] | 43.2% [35.2, 51.8] | 11,976 | 1,212 |
| | **24** | **93.1% [90.0, 95.5]** | 58.3% [50.9, 64.7] | 45.3% [37.6, 53.4] | 12,509 | 1,306 |
| | all 8 | 95.8% [93.9, 97.2] | 63.3% [57.3, 68.9] | 37.4% [30.4, 45.2] | 84,124 | 6,399 |

All eight horizons are in `test_metrics.csv`, and on the web under "Theo tầm báo". Each count is summed over 12 stations, the test origins and one horizon.

**The cost of protecting sensitive groups.** To keep recall at about 90–96%, the cut-off for children falls to 0.25–0.34 and for asthma to 0.15–0.18. The share of clean hours flagged rises from 9% (healthy) to 27% (children) and 37% (asthma), up to 45% at +24 h for asthma. A school that adopts the asthma setting accepts about 4 false alarms for every 6 true ones (precision 63%).

## Tomorrow's safe slots from the 21:00 bulletin (test, `safe_window_metrics.csv`, `safe_window_merged.csv`)

There are 2,053 station-days and 15,842 slots; 15,300–15,313 have a call from all three methods and a known slot truth. The bootstrap has 37 blocks. The primary truth is the worst hour in the slot.

| Group | Method | Reliability of "safe" (95% CI) | Safe slots found | Unsafe slots caught (recall) | Unsafe slots missed | Safe hours / day | Merged windows fully safe |
|---|---|---|---|---|---|---|---|
| Người khỏe mạnh (71.9% of slots truly safe) | **model** | 88.7% [85.5, 91.4] | 92.9% [89.5, 95.5] | 69.6% [59.0, 77.3] | 1,307 | 18.0 | 66% of 1,626 |
| | giữ mức lúc 21:00 | 89.9% [86.4, 93.0] | 75.0% [68.6, 81.0] | 78.5% [71.1, 84.5] | 923 | 14.3 | 70% of 1,220 |
| | giống cùng giờ hôm nay | 85.8% [80.8, 90.0] | 65.0% [58.0, 71.4] | 72.3% [66.0, 78.7] | 1,188 | 12.6 | 69% of 1,687 |
| Trẻ em = Người cao tuổi (54.6% truly safe) | **model** | 89.1% [85.1, 92.6] | 77.9% [71.4, 83.2] | 88.6% [84.8, 91.7] | 793 | 11.4 | 71% of 1,175 |
| | giữ mức lúc 21:00 | 91.3% [87.5, 94.5] | 43.1% [36.9, 49.1] | 95.1% [93.5, 96.6] | 343 | 6.1 | 79% of 836 |
| | giống cùng giờ hôm nay | 80.4% [71.7, 87.2] | 25.4% [19.0, 32.0] | 92.5% [89.7, 95.0] | 518 | 4.0 | 67% of 816 |
| Người bị hen (54.6% truly safe) | **model** | 93.3% [90.5, 95.8] | 67.1% [59.5, 74.0] | 94.2% [92.0, 96.2] | 403 | 9.4 | 81% of 1,034 |
| | giữ mức lúc 21:00 | 93.9% [90.6, 96.7] | 28.9% [23.8, 34.2] | 97.7% [96.8, 98.7] | 158 | 3.9 | 88% of 707 |
| | giống cùng giờ hôm nay | 83.2% [73.8, 90.1] | 14.1% [9.9, 18.8] | 96.6% [95.2, 97.8] | 239 | 2.2 | 76% of 628 |

Paired differences, model minus baseline, in points (95% CI):

| Group | vs | Reliability of "safe" | Safe slots found | Recall |
|---|---|---|---|---|
| Người khỏe mạnh | giữ mức lúc 21:00 | −1.3 [−3.4, +0.9] | +17.9 [+13.4, +22.7] | **−8.9 [−16.2, −3.2]** |
| | giống cùng giờ hôm nay | +2.9 [−0.3, +6.3] | +27.9 [+22.9, +33.8] | −2.8 [−12.5, +4.8] |
| Trẻ em = Người cao tuổi | giữ mức lúc 21:00 | −2.2 [−5.1, +0.7] | +34.8 [+30.5, +39.0] | **−6.5 [−10.1, −3.5]** |
| | giống cùng giờ hôm nay | +8.8 [+2.7, +16.0] | +52.5 [+46.7, +58.1] | −4.0 [−8.0, −0.0] |
| Người bị hen | giữ mức lúc 21:00 | −0.6 [−3.4, +2.2] | +38.3 [+32.8, +43.4] | **−3.5 [−5.7, −1.7]** |
| | giống cùng giờ hôm nay | +10.1 [+3.9, +18.2] | +53.0 [+47.0, +58.7] | −2.4 [−4.8, −0.2] |

With the target-hour truth (secondary) the picture is the same. One exception: for children and elderly, reliability is **significantly lower** than persistence (−2.4 [−4.6, −0.4] points).

**Reading.**
- **The model does not beat persistence on reliability.** It ties within about ±3 points. Its value is that it finds 2–2.5 times as many safe hours per day at the same reliability: 11.4 against 6.1 h for children, 9.4 against 3.9 h for asthma.
- **The price is more missed unsafe slots.** 793 against 343 for children, 403 against 158 for asthma.
  - The baselines' coarse PM2.5 grid also left them above their recall targets on validation (e.g. asthma persistence 0.973 at +18 h). Their operating points are therefore more cautious than the model's, and the comparison is not at matched recall.
- **Base rates matter.** Calling every slot "safe" would be right 54.6% of the time for the sensitive groups and 71.9% for healthy people. The model's 89–93% reliability is a real gain over that, but not over persistence.

## Bad results, stated plainly

1. **No reliability gain over persistence.** For children and elderly it is significantly worse on the target-hour truth.
2. **Recall targets slip at long horizons.** Children: 87.8% and 87.3% at +21/+24 h, against 90% on validation. Asthma: 93.6% and 93.1%, against 95%. With the slot truth, overall recall is 88.6% for children (below 90%) and 94.2% for asthma (below 95%). Validation (2016 H1) is cleaner than test, as noted in H3.
3. **Người khỏe mạnh**: the F1 cut misses about 30% of unsafe slots (slot recall 69.6%) and 26% of Đỏ hours over all origins.
4. **Merged windows are less often fully clean than persistence's.** 71% against 79% for children, and 66% against 70% for healthy. The model calls longer windows, and one bad slot spoils a whole window.
5. **Same-hour-today baseline is degenerate.** On validation its cut fell to 65 / 15 / 10 µg/m³ at every horizon, which is nearly "always unsafe" for the sensitive groups. It is a weak reference, and beating it says little.

## Advice text and sources

Short Vietnamese text per group × level, in `ADVICE_VI`. The level shown is the slot's predicted level, kept consistent with the group's call (`advice_level`): unsafe → at least the group's band; safe → below it. On the web, the day's text is the one for the worst slot of tomorrow. Every place that shows advice also shows: "Thông tin chung dựa trên hướng dẫn công khai (HJ 633-2012, US EPA AirNow), không phải lời khuyên y tế."

- **HJ 633-2012 环境空气质量指数（AQI）技术规定（试行）, Table 2** (health effects and recommended measures per AQI level). Level III: children, the elderly and people with heart or respiratory disease reduce long, high-intensity outdoor exercise; healthy people may have mild irritation. Level IV: those groups avoid it, and the general public moderately reduces outdoor activity. Level V+: sensitive groups stay indoors. Level II: only very few hypersensitive people reduce outdoor activity.
  - HJ 633-2026 replaced it on 01/03/2026. The 2012 version is the one in force for the 2013–2017 data.
- **US EPA AirNow, "Air Quality Guide for Particle Pollution"**, for the asthma lines: follow your asthma action plan and keep quick-relief medicine handy; watch for coughing and shortness of breath. US AQI breakpoints differ from HJ 633's, so only the advice wording is used.
- **WHO global air quality guidelines (2021)**: 24-hour PM2.5 of 15 µg/m³. This is used only to say that "an toàn" here means "below the group's advisory band", not "clean air".

## Files for the API and web

- `groups.json` (about 50 KB): definitions, cut-offs, validation and test scores with CIs, window scores against the baselines, advice text, sources and caveats.
- `safe_hours/station_01.json … station_12.json`: 380–420 KB each. Per test day: 8 slots with level probabilities, P(unsafe) per group, call, merged windows, advice level, the true outcome and the default day.
- API: `GET /api/advice/groups` and `GET /api/advice/safe-hours?station=&date=`.
- Web: `/loi-khuyen`; a "Khung giờ an toàn ngày mai" card on `/bao-truoc`; a "Lời khuyên giờ này" line on `/phat-lai`.

## Caveats

- **Sentinel upper bound.** H3 uses the "Trạm gác ngoài Bắc Kinh" group: ERA5 reanalysis at t, partly informed by observations after t. Every number here is therefore an upper bound for a real-time bulletin. In H3's validation staleness check at 24 h, sentinel data 3 / 6 / 12 h old keep 76% / 51% / 15% of the gain (`classification_v3/horizons/sentinel_ablation/val_lag_sensitivity_h24.json`; the web reads it from there).
- The 35 / 75 / 115 bands are 24-hour breakpoints applied to single hours. They are not official AQI categories.
- Each slot is forecast from its first hour only; the slot truth reads all three hours.
- Five-day blocks reduce, but do not remove, the effect of multi-day episodes. There is no correction for looking at 8 horizons × 4 groups.
- The 21:00 bulletin uses the smoothed strip, chosen for H3 by a small validation margin.
