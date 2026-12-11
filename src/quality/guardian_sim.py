"""Guardian step D.2: "Kịch bản mô phỏng" for the 18-21/12/2016 replay.

Three faults, fixed by SIM_SEED and written before the detectors were run on
them, are injected into the real hourly panel at three different stations:
one 8-hour stuck value, one fall to 3 µg/m³, one ×4 jump. The H1 code then
runs unchanged on the injected panel: virtual stations re-predicted for the
window (``monitor.score_panel`` with ``base``/``rows``, as in H1's evaluate
stage), the four detectors with FROZEN_THRESHOLDS, substitution, the old t+1
model raw vs substituted (step B) and the notification template (step C).
Faults the monitor misses are written as missed. Everything here is labelled
"Mô phỏng: lỗi được tiêm có chủ đích" on screen.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from src.quality import constants as C
from src.quality.severity import GUARDIAN_OUT, LEVELS

SIM_LABEL = "Mô phỏng: lỗi được tiêm có chủ đích"
SIM_SEED = 1422
SIM_WINDOW = ("2016-12-18 00:00:00", "2016-12-21 23:00:00")
# Fault starts are drawn uniformly in this range so every fault ends inside the window.
SIM_START_RANGE = ("2016-12-18 06:00:00", "2016-12-21 12:00:00")
# (fault type in src/quality/inject.py, hours, parameter). STUCK freezes the first fault hour's reading.
SIM_FAULTS = (
    ("STUCK", 8, None),
    ("DROP", 2, C.INJECT_DROP_VALUE),
    ("SPIKE", 2, 4.0),
)
SIM_FAULT_VI = {"STUCK": "Đứng số 8 giờ", "DROP": "Tụt về 3", "SPIKE": "Nhảy ×4"}
# The real 20/12 case stays untouched so the two views can be compared.
SIM_EXCLUDE_STATIONS = ("Wanshouxigong",)

SIM_FAULTS_PARQUET = GUARDIAN_OUT / "simulation_faults.parquet"
SIM_HOURS = GUARDIAN_OUT / "simulation_hours.parquet"
SIM_NOTIFICATIONS = GUARDIAN_OUT / "simulation_notifications.parquet"
SIM_SERIES = GUARDIAN_OUT / "simulation_series.parquet"
WINDOW_JSON = GUARDIAN_OUT / "window_20161218_21.json"


def plan_sim_faults(times: pd.DatetimeIndex, station_keys: list[int], station_names: list[str],
                    pm: np.ndarray, *, seed: int = SIM_SEED) -> pd.DataFrame:
    """Three faults at three different stations, deterministic given ``seed``."""
    rng = np.random.default_rng(seed)
    eligible = [j for j, n in enumerate(station_names) if n not in SIM_EXCLUDE_STATIONS]
    cols = [int(c) for c in rng.choice(eligible, size=len(SIM_FAULTS), replace=False)]
    lo = times.get_loc(pd.Timestamp(SIM_START_RANGE[0]))
    hi = times.get_loc(pd.Timestamp(SIM_START_RANGE[1]))
    rows = []
    for i, ((ftype, hours, param), j) in enumerate(zip(SIM_FAULTS, cols)):
        for _ in range(1000):
            s = int(rng.integers(lo, hi + 1))
            e = s + hours - 1
            if np.isfinite(pm[s : e + 1, j]).all():
                break
        else:
            raise RuntimeError(f"no fully observed window for the {ftype} fault")
        rows.append({
            "replicate": 0,
            "fault_id": f"sim-{i + 1}-{ftype.lower()}",
            "fault_type": ftype,
            "fault_vi": SIM_FAULT_VI[ftype],
            "station_key": int(station_keys[j]),
            "station_name": station_names[j],
            "col": j,
            "start": times[s],
            "end": times[e],
            "start_idx": s,
            "end_idx": e,
            "n_hours": hours,
            "param": float(pm[s, j]) if ftype == "STUCK" else float(param),
            "noise_seed": 0,
        })
    return pd.DataFrame(rows)


def _window(times: pd.DatetimeIndex) -> np.ndarray:
    return np.asarray((times >= pd.Timestamp(SIM_WINDOW[0])) & (times <= pd.Timestamp(SIM_WINDOW[1])))


def _alarm_hours_frame(masks_causal, scored, win: np.ndarray, pm_obs: np.ndarray) -> pd.DataFrame:
    from src.quality.detectors import flags_long
    from src.quality.severity import alarm_hours, others_range

    a = scored.arrays
    fl = flags_long({"causal": masks_causal}, a.times, a.station_keys, a.station_names, pm_obs,
                    scored.virtual, scored.z, rows=win)
    hours = alarm_hours(fl, "causal")
    if hours.empty:
        return hours
    T, S = pm_obs.shape
    long = pd.DataFrame({
        "station_key": np.tile(np.asarray(a.station_keys, dtype=int), T),
        "event_time_local": np.repeat(a.times.to_numpy(), S),
        "observed_pm25": pm_obs.reshape(-1),
    })
    long = long[np.repeat(win, S)]
    return pd.concat([hours, others_range(long, hours)], axis=1)


def _series(scored, masks_causal, pm_used: np.ndarray, win: np.ndarray, prefix: str) -> pd.DataFrame:
    from src.quality.detectors import alarm_union

    a = scored.arrays
    idx = np.flatnonzero(win)
    union = alarm_union(masks_causal)
    T, S = len(idx), len(a.station_keys)
    det = np.full((T, S), "", dtype=object)
    for code in C.ALARM_CODES:
        m = masks_causal[code][idx]
        det = np.where(m, np.where(det == "", code, det + "+" + code), det)
    return pd.DataFrame({
        "station_key": np.tile(np.asarray(a.station_keys, dtype=int), T),
        "station_name": np.tile(np.asarray(a.station_names, dtype=object), T),
        "event_time_local": np.repeat(a.times[idx].to_numpy(), S),
        f"{prefix}_observed": a.pm[idx].reshape(-1),
        f"{prefix}_virtual": scored.virtual[idx].reshape(-1),
        f"{prefix}_z": scored.z[idx].reshape(-1),
        f"{prefix}_alarm": union[idx].reshape(-1),
        f"{prefix}_detectors": det.reshape(-1),
        f"{prefix}_used": pm_used[idx].reshape(-1),
    })


def _used_grid(sub: pd.DataFrame, a) -> np.ndarray:
    return (sub.pivot(index="event_time_local", columns="station_key", values="pm25_used")
            .reindex(index=a.times, columns=a.station_keys).to_numpy(dtype=float))


def _tag_hours(hours: pd.DataFrame, faults: pd.DataFrame, clean_union: np.ndarray, a) -> pd.DataFrame:
    out = hours.copy()
    fid = np.full(len(out), "", dtype=object)
    origin = np.full(len(out), "collateral", dtype=object)
    t_idx = a.times.get_indexer(out["event_time_local"])
    pos = {k: j for j, k in enumerate(a.station_keys)}
    j_idx = out["station_key"].map(pos).to_numpy()
    for f in faults.itertuples(index=False):
        hit = (out["station_key"].to_numpy() == f.station_key) & (t_idx >= f.start_idx) & (t_idx <= f.end_idx)
        fid[hit] = f.fault_id
        origin[hit] = "injected"
    real = (origin != "injected") & clean_union[t_idx, j_idx]
    origin[real] = "real"
    out["fault_id"] = fid
    out["alarm_origin"] = origin
    return out


def run_simulate(log) -> dict:
    from src.quality.detectors import alarm_union
    from src.quality.evaluate import episode_table, load_old_model
    from src.quality.guardian import build_notifications, notifications_records, write_json
    from src.quality.inject import apply_faults, corrupted_panel
    from src.quality.monitor import detect, frozen_thresholds, load_virtual_station, score_panel
    from src.quality.pipeline import substitute_from_masks
    from src.quality.severity import SEVERITY_PARQUET, add_levels, model_columns, score_origins

    GUARDIAN_OUT.mkdir(parents=True, exist_ok=True)
    th = frozen_thresholds()
    from src.quality.panel import load_hourly_panel

    panel = load_hourly_panel()
    vs = load_virtual_station()
    base = score_panel(panel, vs)
    a = base.arrays
    log("clean panel scored")
    masks_clean = detect(base, th)
    clean_union = alarm_union(masks_clean["causal"])
    win = _window(a.times)

    # sanity: the clean rerun reproduces flags.parquet inside the window
    flags = pd.read_parquet(C.OUT / "flags.parquet", columns=["station_key", "event_time_local", "mode", "is_alarm"])
    flags = flags[(flags["mode"] == "causal") & flags["is_alarm"]]
    flags["event_time_local"] = pd.to_datetime(flags["event_time_local"])
    fw = flags[(flags["event_time_local"] >= SIM_WINDOW[0]) & (flags["event_time_local"] <= SIM_WINDOW[1])]
    stored = set(zip(fw["station_key"].astype(int), fw["event_time_local"]))
    ti, sj = np.nonzero(clean_union & win[:, None])
    rerun = {(int(a.station_keys[j]), a.times[t]) for t, j in zip(ti, sj)}
    if stored != rerun:
        raise RuntimeError(f"clean rerun differs from flags.parquet in the window: {stored ^ rerun}")
    log(f"clean rerun matches flags.parquet in the window ({len(rerun)} alarm station-hours)")

    faults = plan_sim_faults(a.times, a.station_keys, a.station_names, a.pm)
    pm_c, truth = apply_faults(a.pm, faults, np.zeros(a.pm.shape[1]))
    panel_c = corrupted_panel(panel, a.times, a.station_keys, pm_c)
    scored_c = score_panel(panel_c, vs, base=base, rows=win)
    masks_c = detect(scored_c, th)
    log("injected panel scored")

    # per-fault outcome with H1's own episode table
    ep = episode_table(faults, masks_c["causal"], clean_union, a.pm, pm_c, mode="causal")
    faults_out = faults.drop(columns=["replicate", "noise_seed"]).merge(
        ep[["fault_id", "detected", "delay_hours", "first_detectors", "hours_flagged", "chance_hit_clean",
            "material", "max_abs_change_ug"]], on="fault_id", how="left")
    faults_out["first_alarm_at"] = [
        f.start + pd.Timedelta(hours=int(f.delay_hours)) if f.detected else pd.NaT for f in faults_out.itertuples()
    ]
    faults_out["clean_pm25_first_hour"] = [float(a.pm[f.start_idx, f.col]) for f in faults_out.itertuples()]
    faults_out["injected_pm25_first_hour"] = [float(pm_c[f.start_idx, f.col]) for f in faults_out.itertuples()]
    faults_out["virtual_first_hour"] = [float(scored_c.virtual[f.start_idx, f.col]) for f in faults_out.itertuples()]
    faults_out["z_first_hour"] = [float(scored_c.z[f.start_idx, f.col]) for f in faults_out.itertuples()]
    faults_out["max_abs_z_in_fault"] = [
        float(np.nanmax(np.abs(scored_c.z[f.start_idx : f.end_idx + 1, f.col]))) for f in faults_out.itertuples()
    ]

    # alarm hours under the simulation, with severity (raw = injected reading)
    sub_c = substitute_from_masks(panel_c, scored_c, masks_c["causal"])
    hours = _alarm_hours_frame(masks_c["causal"], scored_c, win, pm_c)
    hours = _tag_hours(hours, faults, clean_union, a)
    bundle = load_old_model()
    matrix = pd.read_parquet(C.MATRIX, columns=model_columns(bundle))
    matrix["event_time_local"] = pd.to_datetime(matrix["event_time_local"])
    matrix = matrix[(matrix["event_time_local"] >= SIM_WINDOW[0]) & (matrix["event_time_local"] <= SIM_WINDOW[1])]
    sc = score_origins(hours, matrix, sub_c.loc[:, ["station_key", "event_time_local", "pm25_used"]], bundle,
                       raw_panel=panel_c.loc[:, ["station_key", "event_time_local", "pm25"]])
    hours = add_levels(hours.merge(sc, on=["station_key", "event_time_local"], how="left"))
    used_c = _used_grid(sub_c, a)
    t_idx = a.times.get_indexer(hours["event_time_local"])
    pos = {k: j for j, k in enumerate(a.station_keys)}
    hours["pm25_used"] = used_c[t_idx, hours["station_key"].map(pos).to_numpy()]
    hours["scenario"] = "simulation"
    hours.to_parquet(SIM_HOURS, index=False)
    notes = build_notifications(hours, scenario="simulation")
    notes.to_parquet(SIM_NOTIFICATIONS, index=False)
    log(f"simulation: {len(hours)} alarm station-hours, {len(notes)} notifications")

    # first notification per fault
    first_note = {}
    for n in notes.itertuples(index=False):
        if n.fault_id and n.fault_id not in first_note:
            first_note[n.fault_id] = (n.issued_at, n.severity)
    faults_out["notified_at"] = [first_note.get(f, (pd.NaT, ""))[0] for f in faults_out["fault_id"]]
    faults_out["notified_severity"] = [first_note.get(f, (pd.NaT, ""))[1] for f in faults_out["fault_id"]]
    faults_out["outcome_vi"] = np.where(faults_out["detected"], "Bắt được", "Bỏ sót")
    faults_out.to_parquet(SIM_FAULTS_PARQUET, index=False)

    # window series: real vs simulation, for the replay panel and the guardian page
    sub_real = substitute_from_masks(panel, base, masks_clean["causal"])
    real = _series(base, masks_clean["causal"], _used_grid(sub_real, a), win, "real")
    sim = _series(scored_c, masks_c["causal"], used_c, win, "sim")  # scored_c.arrays.pm is the injected grid
    series = real.merge(sim.drop(columns=["station_name"]), on=["station_key", "event_time_local"])
    series["sim_injected"] = truth[np.repeat(np.flatnonzero(win), len(a.station_keys)),
                                   np.tile(np.arange(len(a.station_keys)), int(win.sum()))]
    series.to_parquet(SIM_SERIES, index=False)

    sev_real = pd.read_parquet(SEVERITY_PARQUET)
    sev_real = sev_real[(sev_real["event_time_local"] >= SIM_WINDOW[0]) & (sev_real["event_time_local"] <= SIM_WINDOW[1])]
    real_notes = build_notifications(sev_real, scenario="real")
    write_window_json(series, sev_real, hours, faults_out, real_notes, notes)
    log(f"window json written ({WINDOW_JSON.stat().st_size / 1e3:.0f} kB)")

    return {
        "seed": SIM_SEED,
        "window": list(SIM_WINDOW),
        "thresholds": th.as_dict(),
        "faults": [
            {k: (str(v) if isinstance(v, pd.Timestamp) else (None if not isinstance(v, str) and pd.isna(v) else v))
             for k, v in rec.items()}
            for rec in faults_out.drop(columns=["col", "start_idx", "end_idx"]).to_dict("records")
        ],
        "caught": int(faults_out["detected"].sum()),
        "missed": int((~faults_out["detected"]).sum()),
        "alarm_station_hours": int(len(hours)),
        "alarm_hours_by_origin": hours["alarm_origin"].value_counts().to_dict(),
        "notifications": int(len(notes)),
        "notifications_by_level": {lv: int((notes["severity"] == lv).sum()) for lv in LEVELS},
        "clean_alarm_station_hours_in_window": len(rerun),
    }


def _r(v, nd=1):
    if v is None or pd.isna(v):
        return None
    return round(float(v), nd)


def write_window_json(series, sev_real, sim_hours, faults, real_notes, sim_notes) -> None:
    from src.quality.guardian import notifications_records, write_json

    def hour_map(h: pd.DataFrame) -> dict:
        out = {}
        for r in h.to_dict("records"):
            out[f"{int(r['station_key'])}|{pd.Timestamp(r['event_time_local']):%Y-%m-%dT%H:%M:%S}"] = {
                "p_raw": _r(r.get("p_raw"), 4), "p_sub": _r(r.get("p_sub"), 4), "severity": r["severity"],
            }
        return out

    real_sev, sim_sev = hour_map(sev_real), hour_map(sim_hours)
    stations = []
    for (key, name), g in series.groupby(["station_key", "station_name"], sort=True):
        g = g.sort_values("event_time_local")
        hours = [f"{t:%Y-%m-%dT%H:%M:%S}" for t in pd.to_datetime(g["event_time_local"])]

        def col(c, nd=1):
            return [_r(v, nd) for v in g[c]]

        def scenario(prefix: str, sev: dict) -> dict:
            return {
                "observed": col(f"{prefix}_observed"),
                "virtual": col(f"{prefix}_virtual"),
                "used": col(f"{prefix}_used"),
                "alarm": [bool(v) for v in g[f"{prefix}_alarm"]],
                "detectors": [str(v) for v in g[f"{prefix}_detectors"]],
                "p_raw": [sev.get(f"{int(key)}|{h}", {}).get("p_raw") for h in hours],
                "p_sub": [sev.get(f"{int(key)}|{h}", {}).get("p_sub") for h in hours],
                "severity": [sev.get(f"{int(key)}|{h}", {}).get("severity") for h in hours],
            }

        stations.append({
            "station_key": int(key),
            "station_name": name,
            "real": scenario("real", real_sev),
            "simulation": {**scenario("sim", sim_sev), "injected": [bool(v) for v in g["sim_injected"]]},
        })
    f = faults.drop(columns=["col", "start_idx", "end_idx"]).copy()
    faults_rec = []
    for r in f.to_dict("records"):
        faults_rec.append({k: (None if (not isinstance(v, str) and pd.isna(v)) else
                               (f"{v:%Y-%m-%dT%H:%M:%S}" if isinstance(v, pd.Timestamp) else
                                (round(float(v), 2) if isinstance(v, (float, np.floating)) else
                                 (bool(v) if isinstance(v, (bool, np.bool_)) else
                                  (int(v) if isinstance(v, (np.integer,)) else v)))))
                           for k, v in r.items()})
    payload = {
        "window": {"start": SIM_WINDOW[0].replace(" ", "T"), "end": SIM_WINDOW[1].replace(" ", "T")},
        "hours": [f"{t:%Y-%m-%dT%H:%M:%S}" for t in sorted(pd.to_datetime(series["event_time_local"].unique()))],
        "simulation_label": SIM_LABEL,
        "simulation_seed": SIM_SEED,
        "stations": stations,
        "faults": faults_rec,
        "notifications": {"real": notifications_records(real_notes), "simulation": notifications_records(sim_notes)},
        "source": "artifacts/quality/guardian/{severity,simulation_*}.parquet",
    }
    write_json(WINDOW_JSON, payload)
