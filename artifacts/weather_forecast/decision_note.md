# H4b — Archived weather forecasts (GEFSv12 reforecast): DEFER

**Decision:** `DEFER`. The GEFSv12 reforecast has the right content and opens on this machine, but the volume needed for 2013-03..2016-12 is about 176 GB (all seven variables; 76 GB for temperature and 10 m wind alone), against a budget of about 5 GB and 1.5 hours. No bulk download was started. H3 mode (B) and the 72 h horizon line stay without archived forecast weather for now.

**Source:** S3 listing and `.idx` files of `s3://noaa-gefs-retrospective` (anonymous HTTPS, probed 2026-12-10); `Description_of_reforecast_data.pdf` in the same bucket; `artifacts/weather_forecast/volume_estimate.json` (written by `scripts/fetch_gefs_reforecast.py --estimate`).
**Rule (written before any bulk download):** proceed only if the total for 2013-03..2016-12 × needed variables × leads up to 72 h is **≤ ~5 GB** and the download **finishes in < ~1.5 h** at the throughput measured here. Otherwise `DEFER` with the numbers. The rule was not changed after the numbers were seen.

## What is in the bucket

- Path: `GEFSv12/reforecast/<yyyy>/<yyyymmdd>00/c00/Days:1-10/<var>_<yyyymmdd>00_c00.grib2` (+ `.grib2.idx`). One 00 UTC run per day (365/365/365/366 runs in 2013–2016, no other cycles). Members `c00, p01..p04`; `c00` is the control.
- 00 UTC = 08:00 Beijing time (UTC+8). A run issued at 00 UTC of day D may be used by an origin t only if 08:00 local of D plus the data latency ≤ t (the code assumes 6 h).
- One file per variable per run, holding all leads **3 h to 240 h every 3 h** (80 messages). There is **no lead 0** in the `Days:1-10` files. Grid: global 0.25° (721 × 1440), GRIB2.
- Variables (file name prefix → GRIB short name):

| Needed | File | GRIB | Note |
|---|---|---|---|
| 2 m temperature | `tmp_2m` | TMP 2 m | |
| Humidity | `spfh_2m` | SPFH 2 m | no `rh_2m`; RH must be derived from SPFH + T + surface pressure |
| 10 m wind u / v | `ugrd_hgt`, `vgrd_hgt` | UGRD/VGRD 10 m | the files interleave 10 m and 100 m messages |
| Precipitation | `apcp_sfc` | APCP | alternating 0–3 h and 0–6 h accumulations, must be differenced |
| Surface pressure | `pres_sfc` | PRES sfc | (`pres_msl` also exists) |
| PBL height | `pbl_hgt` | HPBL | present |

- `.idx` files exist for every GRIB file, so byte-range requests can fetch single messages (one variable, one lead). They **cannot** cut a region: every message is the full global field (0.25–1.3 MB each). This is what makes the volume large: about 99.99% of each downloaded message is outside Beijing.

## Volume and time

Message sizes from the 2013-03-01 run's `.idx` offsets. `--estimate` repeats this on four runs, one per season (2013-03-01, 2014-07-15, 2015-10-15, 2016-01-15): 121.7–129.1 MB per run, mean 125.6 MB, which gives 1,405 × 125.6 MB = **176.4 GB**, 18.8 h at 8 streams and 86 h at 1 stream (`volume_estimate.json`). The rows below come from the single March run and differ from the four-run mean by under 3%.

| Variable | Messages, leads 3–72 h | MB per run |
|---|---:|---:|
| tmp_2m | 24 | 15.2 |
| spfh_2m | 24 | 14.3 |
| ugrd 10 m | 24 | 20.0 |
| vgrd 10 m | 24 | 19.5 |
| apcp_sfc | 24 | 8.4 |
| pres_sfc | 24 | 17.8 |
| pbl_hgt | 24 | 30.6 |
| **All 7** | 168 | **125.8** |

Runs needed for origins 2013-03-01..2016-12-31 with a 72 h look-back: 1,405.

| Scope | Volume | Time at 2.6 MB/s (8 streams) | Time at 0.57 MB/s (1 stream) |
|---|---:|---:|---:|
| All 7 vars, 3-hourly, full period | 176.7 GB | ≈ 19 h | ≈ 86 h |
| Without PBL, 3-hourly, full period | 133.7 GB | ≈ 14 h | ≈ 65 h |
| T2m + u10 + v10 only, 3-hourly, full period | 76.9 GB | ≈ 8 h | ≈ 37 h |
| T2m + u10 + v10 only, 6-hourly, full period | 38.7 GB | ≈ 4 h | ≈ 19 h |
| T2m + u10 + v10, 6-hourly, 2016 only (val + test) | 10.1 GB | ≈ 1.1 h | ≈ 5 h |
| T2m + u10 + v10, 6-hourly, test half only | 5.2 GB | ≈ 0.6 h | ≈ 2.5 h |

Throughput measured here: one 18.0 MB range request took 31.6 s (0.57 MB/s); 8 parallel 2 MB range requests moved 16 MB in 6.1 s (≈ 2.6 MB/s). Bandwidth is shared with other jobs on this machine, so 2.6 MB/s is optimistic for a multi-hour run.

Every scope that covers the requested period is 8–35× over the 5 GB budget. The only scope under the budget is the test half with three variables, which cannot be used on its own: §1.4 requires choosing on val, and a model fed forecast weather has to be trained or at least calibrated on forecast weather from an earlier period.

## What works already (checked, not a blocker)

- `pip install cfgrib eccodes xarray` into `.venv` (Windows, Python 3.11) installed `cfgrib 0.9.15.1`, `eccodes 2.50.1` (the wheel brings its own ecCodes library; `codes_get_api_version()` = 2.50.1), `findlibs 0.1.5`, `xarray 2026.9.0`. Nothing was upgraded or downgraded. `requirements.txt` was not edited.
- `xarray.open_dataset(..., engine="cfgrib")` read an 18 MB byte-range slice (24 TMP 2 m messages of 2016-01-15 00 UTC) in 1.6 s. The nearest 0.25° point to Dongsi (39.929 N, 116.417 E) is 40.00 N, 116.50 E.
- `src/weather_forecast/gefs.py` holds the idx parser, the byte-range planner, the volume estimate and the point extractor (issue_time, valid_time, lead_h, local time = UTC+8), with unit tests (`tests/unit/test_weather_forecast_gefs.py`). `scripts/fetch_gefs_reforecast.py --estimate` reproduces the numbers above. The fetch mode refuses to start past the budget unless `--max-gb` is raised explicitly.
- Smoke run, end to end: 1 run (2016-01-15 00 UTC), TMP 2 m + UGRD 10 m, leads 3–24 h. 12.5 MB in 31.8 s, 192 rows in `data/external/gefs/smoke_beijing_points.parquet` (not the main file). The 12 stations fall on **4 grid points**: (40.00, 116.25) Guanyuan, Gucheng, Wanliu, Wanshouxigong; (40.00, 116.50) Aotizhongxin, Dongsi, Nongzhanguan, Tiantan; (40.25, 116.25) Changping, Dingling; (40.25, 116.75) Huairou, Shunyi. As a plausibility check only: Dongsi forecast T2m against the station thermometer over those 8 valid times has a mean absolute difference of 1.2 °C.
- Leakage guard: each row has `issue_time_local` (08:00 local), `valid_time_local`, `lead_h` and `available_time_local = issue + 6 h` (an assumed latency, constant `AVAILABILITY_LAG_H`). `usable_at(points, t)` keeps rows with available ≤ t and valid > t, from the latest such run.

## Limitations (apply if this is reopened)

- A reforecast is not what forecasters had in 2013–2016. GEFSv12 (FV3 core, operational from 2020) is newer than the GEFS versions that ran then, and its initial conditions come from a reanalysis made for the reforecast. Skill measured with it is likely better than an honest real-time replay.
- No lead 0; 3-hourly steps must be interpolated to hourly horizons; precipitation is an accumulation that must be differenced; RH must be derived.
- 0.25° is ~25 km: the 12 stations fall on 4 grid points, so the forecast weather is identical within each group of stations.

## Alternatives, not attempted

- **ECMWF TIGGE** (from 10/2006) can be cropped to an area at retrieval, which would cut the volume to megabytes, but it needs registration and an ECMWF account/API key. Not attempted, per the task brief.
- Operational GEFS on AWS (`noaa-gefs-pds`) starts at `gefs.20170101/` (listing checked), outside the study window.
- Smaller reopen options for the team to decide: (a) 2016 only, three variables, 6-hourly, ≈ 10 GB, run overnight; (b) perfect-prog training on observed weather plus GEFS only at val/test, labelled as such.

| Branch | Status |
|---|---|
| GEFSv12 reforecast for H3 mode (B) | `DEFER` — 125.6 MB/run × 1,405 runs ≈ 176 GB, ≈ 19 h at the best measured rate |
| GRIB2 reading on Windows | works (`cfgrib` + `eccodes` wheel) |
| ECMWF TIGGE | not attempted (registration) |
