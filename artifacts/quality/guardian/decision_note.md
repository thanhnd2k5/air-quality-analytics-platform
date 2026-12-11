# Người gác dữ liệu (Data Guardian) on top of H1 — steps B, C, D

**Decision:** `GUARDIAN_DEMO_READY`. The guardian adds a level, a fixed-template notification and a demo on top of the frozen H1 monitor; it changes nothing in H1 (`FROZEN_THRESHOLDS` read only, `src/quality/constants.py` untouched). Of 1,818 causal alarm hours in 2013–2016, **41 are Nghiêm trọng** (the old model's 0.5 alert decision flips when the hour is replaced by the virtual station), **24 Đáng chú ý** (|Δp| ≥ 0.2) and **1,753 Theo dõi**. The 2016-12-20 15:00 Wanshouxigong case reproduces exactly: **p 0.585 on the raw 3 → 0.979 on the substituted 461**, and it lands in **Đáng chú ý, not Nghiêm trọng**: 0.585 is already above 0.5, so the decision does not flip. 260 alarm episodes give **277 notifications** (260 first messages + 17 "Nâng mức"). In the seeded simulation on 18–21/12/2016 the guardian catches the 8-hour stuck value (3 h after it starts) and the fall to 3 (in its first hour) and **misses the ×4 jump** (z 9.7 < k 12, by construction of the frozen threshold).  
**Source:** `artifacts/quality/guardian/guardian_report.json` (sections `severity`, `notify`, `simulate`), `severity.parquet`, `severity_counts.csv`, `notifications.parquet`, `simulation_*.parquet`.  
**Code:** `src/quality/severity.py` (B), `src/quality/guardian.py` (C), `src/quality/guardian_send.py` (sender), `src/quality/guardian_sim.py` (D.2), `src/quality/guardian_figures.py`; tests `tests/unit/test_quality_severity.py`, `tests/unit/test_quality_guardian.py`.  
**Command:** `python scripts/run_guardian.py` (= `--stage all`: severity, notify, simulate, figures; about 1 min). Needs H1's `flags.parquet`, `virtual_series.parquet` and `models/quality/virtual_station.joblib`.

## A. Isolation Forest (đa chất)

**Kết luận: không đưa lên web.** Trên test (nửa cuối 2016, 760 lỗi tiêm theo kế hoạch H1), gộp IF với người gác cũ:

- bắt lỗi nhảy ×3–5: 3,3 % → 3,7 % (+0,3 điểm, CI 0,0 … +1,0), tức là gần như không thêm gì;
- mọi lỗi thiết kế: 35,4 % → 36,4 % (+1,0 điểm, CI +0,3 … +1,8);
- báo nhầm trên dữ liệu sạch: 0,46 → 0,81 đợt / trạm / tháng (+0,35, CI +0,19 … +0,51);
- trượt bài kiểm tra "cả thành phố ×3" (3 trạm-giờ bị gắn cờ đêm giao thừa 2016-02-08), vì trạm ảo không ngoại suy được trên mức đã thấy khi học.

Ngưỡng chọn trên val (ngân sách 0,25 đợt / trạm / tháng), khóa trong `IF_FROZEN_THRESHOLDS` trước khi chạy test một lần. Chi tiết, bảng đầy đủ và các biến thể: `isolation_forest.md`; số liệu: `isolation/`.

## B. Flag severity

**Rule (fixed by the brief, not tuned; nothing was chosen on test):** for each causal alarm station-hour, the old locked t+1 model (`models/pm25_alert/model.joblib`, cut-off 0.5) is scored at that origin twice: on the stored matrix row (raw) and with every PM2.5 feature rebuilt from `pm25_used` (each causal alarm hour replaced by the virtual station; `recompute_pm25_features`, the same path as `pipeline.case_with_substituted_model`). Nghiêm trọng = the 0.5 decision flips; Đáng chú ý = |p_sub − p_raw| ≥ 0.2; Theo dõi = the rest. The two lines (0.5, 0.2) are the brief's; no level threshold was searched, so there was nothing to choose on validation.

Scope: causal alarm hours 2013-03-01 … 2016-12-31 (1,818). The 47 alarm hours in 2017-01/02 are left out (the brief asks for 2013–2016 and the matrix ends 2016-12-31). **201 of the 1,818 hours have no matrix origin row** (the locked matrix drops hours with missing inputs) and cannot be scored; they are Theo dõi and their notification says "không chấm được".

| Level | Hours | of which scored |
|---|---:|---:|
| Nghiêm trọng | 41 | 41 |
| Đáng chú ý | 24 | 24 |
| Theo dõi | 1,753 | 1,552 |

Flips: 18 raise the decision to "alert" after substitution, 23 lower it. By year (Nghiêm trọng / Đáng chú ý / Theo dõi): 2013 7 / 4 / 186, 2014 4 / 2 / 79, 2015 4 / 2 / 42, 2016 26 / 16 / 1,446. By station:

| Station | Nghiêm trọng | Đáng chú ý | Theo dõi |
|---|---:|---:|---:|
| Aotizhongxin | 1 | 0 | 27 |
| Changping | 3 | 1 | 41 |
| Dingling | 1 | 3 | 52 |
| Dongsi | 23 | 9 | 1,115 |
| Guanyuan | 0 | 1 | 12 |
| Gucheng | 1 | 1 | 22 |
| Huairou | 2 | 0 | 78 |
| Nongzhanguan | 2 | 3 | 14 |
| Shunyi | 0 | 0 | 19 |
| Tiantan | 3 | 5 | 326 |
| Wanliu | 3 | 0 | 16 |
| Wanshouxigong | 2 | 1 | 31 |

By detector (N / Đ / T): DRIFT 22 / 13 / 1,370; SPIKE_DROP 10 / 6 / 96; SPIKE_UP 5 / 1 / 15; STUCK 4 / 4 / 269; mixed 0 / 0 / 3.

Reading, including the uncomfortable parts:
- **The case is Đáng chú ý.** Substitution moves p from 0.585 to 0.979 but both are alerts, so the rule does not call it critical. The default `--min-severity Nghiêm trọng` of the sender therefore does not send the case; the demo uses `--min-severity "Đáng chú ý"`.
- **Most Nghiêm trọng hours are DRIFT hours (22 of 41), mostly the Dongsi spring/summer 2016 tail** that H1 already called a "relation to the neighbours changed" signal with a long hangover. There the reading and the virtual station are close (e.g. 113 vs 117) and the flip comes from substituting the whole run, which changes the lags. These are not "the sensor is broken" moments; the level measures model sensitivity, not fault certainty.
- Level is computed at the flagged hour's own origin only. Substitution also changes the next 24 origins through the lags; that effect is not in the level.
- The level uses the clean label nowhere; it says how much the decision depends on the hour, not whether the decision was right.

## C. Notifications

One notification per causal alarm episode (run of consecutive alarm hours at a station), issued at the episode's first hour, from a fixed Vietnamese template (no language model). Fields: station, hour, reading, virtual station, min–max of the other 11 stations at that hour, detector(s), level, p raw → p substituted, action. Action by level (fixed): Nghiêm trọng → "Tạm dùng số ước lượng"; Đáng chú ý → "Kiểm tra máy"; Theo dõi → "Theo dõi thêm". When a later hour of the same episode reaches a higher level, a "Nâng mức" follow-up is issued at that hour (only on a rise, so at most two per episode).

260 episodes → 277 notifications: 260 first messages (Nghiêm trọng 16, Đáng chú ý 9, Theo dõi 235) and 17 Nâng mức. By level of all 277: 26 / 16 / 235. Example (the case):

> Wanshouxigong, 15:00 20/12/2016: số đo 3 µg/m³, trạm ảo ước 461 µg/m³ (11 trạm khác: 320–628). Lý do: Tụt bất thường. Cảnh báo giờ tới: 58,5% với số đo, 97,9% khi dùng số ước lượng. Mức: Đáng chú ý. Việc nên làm: Kiểm tra máy.

The case is the only notification in 18–21/12/2016 on real data.

### Sending (off by default)

`scripts/run_guardian.py --send` sends the selected notifications; `--dry-run` prints them; without either nothing leaves the machine. Selection: `--min-severity` (default Nghiêm trọng), `--start` / `--end` (issue hour, inclusive), `--scenario real|simulation`, `--limit` (default 20). The demo needs no network: `--dry-run --min-severity "Đáng chú ý" --start "2016-12-20 00:00" --end "2016-12-20 23:00"` prints exactly the case. Simulation messages are prefixed "[Mô phỏng: lỗi được tiêm có chủ đích]".

Environment variables (read from the environment only; never in a file in the repo; a channel is on only when all its required variables are set):

| Variable | Channel | Required | Meaning |
|---|---|---|---|
| `GUARDIAN_SMTP_HOST` | e-mail | yes | SMTP server |
| `GUARDIAN_SMTP_PORT` | e-mail | no (587) | 587 = STARTTLS, 465 = SSL |
| `GUARDIAN_SMTP_USER` | e-mail | yes | login |
| `GUARDIAN_SMTP_PASSWORD` | e-mail | yes | password / app password |
| `GUARDIAN_MAIL_TO` | e-mail | yes | recipients, comma-separated |
| `GUARDIAN_MAIL_FROM` | e-mail | no (= user) | sender address |
| `GUARDIAN_TELEGRAM_TOKEN` | Telegram | yes | bot token |
| `GUARDIAN_TELEGRAM_CHAT_ID` | Telegram | yes | chat id |

Unit tests build messages and parse env with a fake transport; nothing is sent in tests. A real send was not tried in this session (no credentials, and the demo must not depend on the network).

## D. Simulation ("Kịch bản mô phỏng") and web demo

Plan, fixed in `src/quality/guardian_sim.py` before the detectors ran on it: seed `SIM_SEED = 1422`; window 18–21/12/2016; three faults at three different stations drawn by the seed (Wanshouxigong excluded so the real case stays as it is), starts uniform in 18/12 06:00 … 21/12 12:00, every fault hour observed: one STUCK 8 h (frozen at its first reading), one DROP to 3 µg/m³ for 2 h, one SPIKE ×4 for 2 h (`inject.apply_faults`). The H1 code runs unchanged: full clean scoring (`score_panel`), injected panel re-scored over the window with `base`/`rows` as in H1's evaluate stage (virtual stations re-predicted from the injected neighbours), `detect` with FROZEN_THRESHOLDS, substitution, then B and C. Check: the clean rerun reproduces `flags.parquet` in the window exactly (1 alarm station-hour, the case).

| Fault | Station | Hours | Reading → injected (first hour) | Virtual | Result |
|---|---|---|---|---:|---|
| Đứng số 8 giờ | Dingling | 20/12 04:00–11:00 | 108 → 108 (held) | 285 | **Caught at 07:00** (STUCK, 3 h delay), 5 alarm hours; first message Theo dõi, Nâng mức to Đáng chú ý at 08:00 and Nghiêm trọng at 09:00 (p 0.494 → 0.997) |
| Tụt về 3 | Shunyi | 21/12 08:00–09:00 | 291 → 3 | 325 | **Caught at 08:00** (SPIKE_DROP, z −14.2), Theo dõi (p 0.897 → 0.999, alert either way) |
| Nhảy ×4 | Guanyuan | 18/12 23:00 – 19/12 00:00 | 271 → 1,084 | 248 | **Missed**: max z 9.7 < k 12 |

No collateral alarm at other stations; 8 alarm station-hours in the window (7 injected + the real case), 5 notifications. One replicate of three faults is a demo, not a measurement: the recall numbers stay those of H1 (`injection_results.csv`, 20 replicates).

Web (all numbers from `/api/quality/guardian/*`, which reads `notifications.json` and `window_20161218_21.json` written by the script):
- `/phat-lai`: hour-by-hour clock (the replay's 6-hour alert batches are shown as "lô gần nhất"), a "Người gác" panel showing each notification from the hour it is issued, a PM2.5 vs virtual chart with the value used, and the "Kịch bản mô phỏng" switch (`?mophong=1`). At 20/12 15:00 the Wanshouxigong card shows 3 struck through → 461, and "Giờ tới vượt 115?: Cảnh báo (58,5% → 97,9%)".
- `/nguoi-gac` (sidebar "Người gác dữ liệu"): the same components on the real window, with play/slider. The old sketch on simulated numbers and `guardianSketchData.ts` are removed; `/phac-thao-nguoi-gac` redirects here.
- `/may-do-hong`: table of all 277 notifications, filter by level.
- Anything simulated carries "Mô phỏng: lỗi được tiêm có chủ đích".

API: `GET /api/quality/guardian/notifications?scenario=&start=&end=&station=&severity=&exact=&limit=`, `GET /api/quality/guardian/window?scenario=real|simulation`.

## Slide figures (`figures/`)

- `case_20161220_guardian.png` — Wanshouxigong 20/12/2016 06:00–24:00: reading, virtual station, other 11 stations' range, flagged hour, value used, and the guardian's notification.
- `severity_counts.png` — flagged hours per level 2013–2016, and the two upper levels by year.
- `h1_recall_by_fault.png` — H1 causal episode recall by injected fault type (from `injection_results.csv`), without the Isolation Forest column (that belongs to step A).

## Not done / limits

- No real e-mail or Telegram send was tested (no credentials; tests use a fake transport).
- The level ignores the 24 later origins that a substitution also changes.
- 201 flagged hours have no model row and are levelled Theo dõi by default.
