"""Independent witness: the US Embassy PM2.5 monitor (UCI #394, "PM_US Post").

For a flagged station-hour the station reading and the virtual-station
estimate disagree. The embassy monitor is a separate instrument with a separate
operator, so it can say which of the two it resembles. It reads higher than the
city network on average, so the comparison is on the log gap relative to the
normal gap between the embassy and that station, measured on train hours.

    gap_ref, scale  = median and 1.4826·MAD of log1p(US) − log1p(station),
                      per station × season, train hours, flagged hours left out
    z_station       = (log1p(US) − log1p(observed) − gap_ref) / scale
    z_virtual       = (log1p(US) − log1p(virtual)  − gap_ref) / scale
    separation      = |log1p(observed) − log1p(virtual)| / scale

Vote: ``virtual`` if |z_virtual| < |z_station|, else ``station``; ``undecided``
when separation < MIN_SEPARATION (the witness cannot tell the two apart);
``no_witness`` / ``no_virtual`` / ``no_observed`` when a value is missing.
The strict vote asks whether the witness is within CONSISTENT_Z of one side
only.

Time labels: the MEP columns of #394 equal #501 one hour later (97% identical
at that shift, see artifacts/quality/witness/alignment.csv), and US Post lines
up with them, so ``load_uci394_beijing`` adds UCI394_HOUR_SHIFT_H to every
#394 label. The #394 MEP columns are the same feed as #501, not a witness.

Runs (outputs in artifacts/quality/witness/):
    # headline: H1 flags recomputed with the leave-one-train-year-out virtual
    python -m src.quality.witness --flags artifacts/quality/flags.parquet \
        --train-oof artifacts/quality/train_oof_virtual_cache.parquet
    # H1 files as shipped (virtual in-sample on train years) -> *_h1_insample
    python -m src.quality.witness --flags artifacts/quality/flags.parquet \
        --virtual artifacts/quality/virtual_series.parquet
    # provisional: spatial flags + IDW virtual -> *_provisional
    python -m src.quality.witness
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.forecasting.constants import ML_START, TRAIN_END  # noqa: E402

UCI394_CSV = ROOT / "data" / "external" / "uci394" / "BeijingPM20100101_20151231.csv"
UCI_DIR = ROOT / "data" / "raw" / "uci"
STATIONS_CSV = ROOT / "data" / "raw" / "reference" / "stations.csv"
STATION_MAP = ROOT / "data" / "clustering" / "station_cluster_assignment.csv"
OUT = ROOT / "artifacts" / "quality" / "witness"

# #501 label = #394 label + 1 h (best lag in alignment.csv for both stations).
UCI394_HOUR_SHIFT_H = 1
UCI394_COLUMNS = {
    "PM_US Post": "us_post",
    "PM_Dongsi": "Dongsi",
    "PM_Nongzhanguan": "Nongzhanguan",
    "PM_Dongsihuan": "Dongsihuan",
}
WITNESS_STATIONS: tuple[str, ...] = ("Dongsi", "Nongzhanguan")
ALIGN_LAGS: tuple[int, ...] = (-3, -2, -1, 0, 1, 2, 3)

# Vote rule, fixed before any flag was scored.
MIN_SEPARATION = 2.0  # station vs virtual must differ by >= 2 normal-gap scales
CONSISTENT_Z = 2.0  # strict vote: witness within 2 scales of one side only
SCALE_FLOOR = 0.05  # log units; guards a tiny MAD
MIN_REFERENCE_HOURS = 200  # per station × season, else fall back to all seasons
# Background: unflagged hours binned by direction × separation. A flag's vote
# is compared with the share of unflagged hours in the same bin that also
# side with the virtual estimate (an independent site leans toward the
# neighbour mean whenever one station deviates, flagged or not).
SEPARATION_BINS: tuple[float, ...] = (MIN_SEPARATION, 3.0, 4.0, 6.0, 8.0, 12.0, np.inf)

SEASON_OF_MONTH = {
    12: "winter", 1: "winter", 2: "winter",
    3: "spring", 4: "spring", 5: "spring",
    6: "summer", 7: "summer", 8: "summer",
    9: "autumn", 10: "autumn", 11: "autumn",
}


def season_of(times: Iterable) -> np.ndarray:
    months = pd.DatetimeIndex(pd.to_datetime(times)).month
    return np.asarray(pd.Index(months).map(SEASON_OF_MONTH), dtype=object)


def load_uci394_beijing(path: Path = UCI394_CSV, *, shift_hours: int = UCI394_HOUR_SHIFT_H) -> pd.DataFrame:
    """Beijing PM columns of UCI #394 on #501 time labels. Weather columns are dropped."""
    raw = pd.read_csv(path)
    missing = [c for c in UCI394_COLUMNS if c not in raw.columns]
    if missing:
        raise KeyError(f"UCI #394 Beijing file lacks {missing}")
    times = pd.to_datetime(raw[["year", "month", "day", "hour"]]) + pd.Timedelta(hours=shift_hours)
    out = raw.loc[:, list(UCI394_COLUMNS)].rename(columns=UCI394_COLUMNS).astype(float)
    out.index = pd.DatetimeIndex(times, name="event_time_local")
    if not out.index.is_unique:
        raise ValueError("UCI #394 has duplicate hours")
    return out


def lag_alignment(reference: pd.Series, candidate: pd.Series, lags: Iterable[int] = ALIGN_LAGS) -> pd.DataFrame:
    """Compare candidate(t + lag) with reference(t) over the reference index."""
    ref = pd.to_numeric(reference, errors="coerce").astype(float)
    cand = pd.to_numeric(candidate, errors="coerce").astype(float)
    rows = []
    for lag in lags:
        other = cand.reindex(ref.index + pd.Timedelta(hours=lag)).to_numpy()
        base = ref.to_numpy()
        ok = np.isfinite(base) & np.isfinite(other)
        n = int(ok.sum())
        row = {"lag_h": int(lag), "n": n}
        if n >= 3:
            diff = other[ok] - base[ok]
            d_base = np.diff(np.log1p(base))
            d_other = np.diff(np.log1p(other))
            ok_d = np.isfinite(d_base) & np.isfinite(d_other)
            row.update(
                identical_share=float(np.mean(diff == 0)),
                within_1ug_share=float(np.mean(np.abs(diff) <= 1.0)),
                pearson_r=float(np.corrcoef(base[ok], other[ok])[0, 1]),
                pearson_r_log1p=float(np.corrcoef(np.log1p(base[ok]), np.log1p(other[ok]))[0, 1]),
                pearson_r_dlog1p=float(np.corrcoef(d_base[ok_d], d_other[ok_d])[0, 1]) if ok_d.sum() >= 3 else np.nan,
            )
        rows.append(row)
    return pd.DataFrame(rows)


def normal_gap(
    us_post: pd.Series,
    station: pd.Series,
    *,
    train_end: str = TRAIN_END,
    exclude: Iterable | None = None,
) -> pd.DataFrame:
    """Median and 1.4826·MAD of log1p(US) − log1p(station) per season, train hours only."""
    st = pd.to_numeric(station, errors="coerce").astype(float)
    st = st[st.index <= pd.Timestamp(train_end)]
    if exclude is not None:
        st = st[~st.index.isin(pd.DatetimeIndex(pd.to_datetime(list(exclude))))]
    us = pd.to_numeric(us_post, errors="coerce").astype(float).reindex(st.index)
    gap = (np.log1p(us) - np.log1p(st)).dropna()
    frame = pd.DataFrame({"gap": gap.to_numpy(), "season": season_of(gap.index)})
    rows = []

    def _stats(values: np.ndarray) -> tuple[float, float]:
        med = float(np.median(values))
        mad = float(np.median(np.abs(values - med))) * 1.4826
        return med, max(mad, SCALE_FLOOR)

    if frame.empty:
        raise ValueError("no train hour has both the witness and the station")
    all_med, all_scale = _stats(frame["gap"].to_numpy())
    for season in ("winter", "spring", "summer", "autumn"):
        values = frame.loc[frame["season"].eq(season), "gap"].to_numpy()
        if len(values) >= MIN_REFERENCE_HOURS:
            med, scale = _stats(values)
            source = "season"
        else:
            med, scale = all_med, all_scale
            source = "all_seasons"
        rows.append({"season": season, "n": int(len(values)), "gap_ref": med, "scale": scale, "source": source})
    return pd.DataFrame(rows)


def _vote(z_station: float, z_virtual: float, separation: float, min_separation: float) -> str:
    if separation < min_separation:
        return "undecided"
    return "virtual" if abs(z_virtual) < abs(z_station) else "station"


def _strict(z_station: float, z_virtual: float, separation: float, min_separation: float, consistent_z: float) -> str:
    if separation < min_separation:
        return "undecided"
    near_s = abs(z_station) <= consistent_z
    near_v = abs(z_virtual) <= consistent_z
    if near_v and not near_s:
        return "virtual"
    if near_s and not near_v:
        return "station"
    return "both" if near_s else "neither"


def witness_votes(
    flags: pd.DataFrame,
    us_post: pd.Series,
    station: pd.Series,
    virtual: pd.Series,
    *,
    time_col: str = "event_time_local",
    gap: pd.DataFrame | None = None,
    train_end: str = TRAIN_END,
    min_separation: float = MIN_SEPARATION,
    consistent_z: float = CONSISTENT_Z,
) -> pd.DataFrame:
    """One vote per flag row of a single station.

    ``us_post``, ``station`` and ``virtual`` are hourly series indexed by
    #501 local time. The normal gap is fitted on train hours of ``station``
    with the flagged hours left out, unless ``gap`` is passed.
    """
    if time_col not in flags.columns:
        raise KeyError(f"flags need a {time_col} column")
    out = flags.copy()
    times = pd.DatetimeIndex(pd.to_datetime(out[time_col]))
    if gap is None:
        gap = normal_gap(us_post, station, train_end=train_end, exclude=times)
    ref = gap.set_index("season")
    obs = pd.to_numeric(station, errors="coerce").astype(float).reindex(times).to_numpy()
    vir = pd.to_numeric(virtual, errors="coerce").astype(float).reindex(times).to_numpy()
    wit = pd.to_numeric(us_post, errors="coerce").astype(float).reindex(times).to_numpy()
    seasons = season_of(times)
    gap_ref = ref.loc[seasons, "gap_ref"].to_numpy(dtype=float)
    scale = ref.loc[seasons, "scale"].to_numpy(dtype=float)
    with np.errstate(invalid="ignore"):
        z_s = (np.log1p(wit) - np.log1p(obs) - gap_ref) / scale
        z_v = (np.log1p(wit) - np.log1p(vir) - gap_ref) / scale
        sep = np.abs(np.log1p(obs) - np.log1p(vir)) / scale
    votes, strict = [], []
    for o, v, w, zs, zv, sp in zip(obs, vir, wit, z_s, z_v, sep):
        if not np.isfinite(o):
            votes.append("no_observed")
            strict.append("no_observed")
        elif not np.isfinite(v):
            votes.append("no_virtual")
            strict.append("no_virtual")
        elif not np.isfinite(w):
            votes.append("no_witness")
            strict.append("no_witness")
        else:
            votes.append(_vote(zs, zv, sp, min_separation))
            strict.append(_strict(zs, zv, sp, min_separation, consistent_z))
    out["observed_pm25"] = obs
    out["virtual_pm25"] = vir
    out["us_post_pm25"] = wit
    out["season"] = seasons
    out["gap_ref"] = gap_ref
    out["gap_scale"] = scale
    out["z_station"] = z_s
    out["z_virtual"] = z_v
    out["separation"] = sep
    out["vote"] = votes
    out["vote_strict"] = strict
    return out


def vote_shares(votes: pd.DataFrame) -> dict:
    """Counts and the share siding with the virtual station among decided votes."""
    counts = votes["vote"].value_counts().to_dict()
    strict = votes["vote_strict"].value_counts().to_dict()
    decided = int(counts.get("virtual", 0) + counts.get("station", 0))
    strict_decided = int(strict.get("virtual", 0) + strict.get("station", 0))
    return {
        "n_flags": int(len(votes)),
        "n_with_witness": int(sum(v for k, v in counts.items() if k not in {"no_witness", "no_virtual", "no_observed"})),
        "n_decided": decided,
        "n_virtual": int(counts.get("virtual", 0)),
        "n_station": int(counts.get("station", 0)),
        "n_undecided": int(counts.get("undecided", 0)),
        "n_no_witness": int(counts.get("no_witness", 0)),
        "share_virtual": (counts.get("virtual", 0) / decided) if decided else None,
        "strict": {k: int(v) for k, v in strict.items()},
        "strict_share_virtual": (strict.get("virtual", 0) / strict_decided) if strict_decided else None,
    }


def _bin_keys(votes: pd.DataFrame) -> pd.DataFrame:
    direction = np.where(votes["observed_pm25"] < votes["virtual_pm25"], "station_low", "station_high")
    sep_bin = pd.cut(votes["separation"], list(SEPARATION_BINS), right=False).astype(str)
    return pd.DataFrame({"direction": direction, "sep_bin": sep_bin}, index=votes.index)


def background_table(control: pd.DataFrame) -> pd.DataFrame:
    """Share of decided unflagged hours that side with the virtual estimate, per direction × separation bin."""
    decided = control[control["vote"].isin(["virtual", "station"])]
    keys = _bin_keys(decided)
    grouped = decided.assign(**keys, is_virtual=decided["vote"].eq("virtual")).groupby(["direction", "sep_bin"])
    table = grouped["is_virtual"].agg(n="size", n_virtual="sum").reset_index()
    table["share_virtual"] = table["n_virtual"] / table["n"]
    return table


def matched_expectation(votes: pd.DataFrame, background: pd.DataFrame) -> dict:
    """Virtual votes observed among decided flags vs the count the background bins predict."""
    decided = votes[votes["vote"].isin(["virtual", "station"])]
    if decided.empty:
        return {
            "n_decided": 0, "observed_virtual": 0, "n_matched": 0, "observed_virtual_matched": 0,
            "expected_virtual": None, "expected_share": None, "n_unmatched_bins": 0, "min_background_n": None,
        }
    keys = _bin_keys(decided)
    table = background.set_index(["direction", "sep_bin"])
    pairs = list(zip(keys["direction"], keys["sep_bin"]))
    probs = pd.Series([table["share_virtual"].get(p, np.nan) for p in pairs], index=decided.index)
    sizes = pd.Series([table["n"].get(p, np.nan) for p in pairs], index=decided.index)
    matched = probs.notna()
    is_virtual = decided["vote"].eq("virtual")
    return {
        "n_decided": int(len(decided)),
        "observed_virtual": int(is_virtual.sum()),
        "n_matched": int(matched.sum()),
        "observed_virtual_matched": int(is_virtual[matched].sum()),
        "expected_virtual": float(probs[matched].sum()),
        "expected_share": float(probs[matched].mean()) if matched.any() else None,
        "n_unmatched_bins": int((~matched).sum()),
        "min_background_n": int(sizes[matched].min()) if matched.any() else None,
    }


# --------------------------------------------------------------------------- runner


def _load_uci501(stations: Iterable[str] | None = None) -> pd.DataFrame:
    frames = []
    for path in sorted(UCI_DIR.glob("PRSA_Data_*_20130301-20170228.csv")):
        if stations is not None and not any(path.name == f"PRSA_Data_{s}_20130301-20170228.csv" for s in stations):
            continue
        raw = pd.read_csv(path, usecols=["year", "month", "day", "hour", "PM2.5", "PM10", "NO2", "CO", "station"])
        raw["event_time_local"] = pd.to_datetime(raw[["year", "month", "day", "hour"]])
        frames.append(
            raw.rename(
                columns={"PM2.5": "pm25_ug_m3", "PM10": "pm10_ug_m3", "NO2": "no2_ug_m3", "CO": "co_ug_m3", "station": "station_name"}
            ).drop(columns=["year", "month", "day", "hour"])
        )
    if not frames:
        raise FileNotFoundError(f"no UCI #501 station files in {UCI_DIR}")
    return pd.concat(frames, ignore_index=True)


def _series(frame: pd.DataFrame, station: str, col: str) -> pd.Series:
    sub = frame[frame["station_name"].eq(station)]
    return pd.Series(sub[col].to_numpy(dtype=float), index=pd.DatetimeIndex(pd.to_datetime(sub["event_time_local"])))


def _provisional_inputs(uci501: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Flags from score_spatial_quality, virtual = IDW of the 3 nearest stations at t."""
    from src.forecasting.spatial_quality import score_spatial_quality

    stations = pd.read_csv(STATIONS_CSV)
    scored = score_spatial_quality(uci501, stations)
    long = scored.loc[
        :, ["station_name", "event_time_local", "pm25_ug_m3", "neighbor_idw_mean", "suspect_spatiotemporal", "suspect_spatiotemporal_causal"]
    ].rename(columns={"pm25_ug_m3": "observed_pm25", "neighbor_idw_mean": "virtual_pm25"})
    pieces = []
    for mode, col in (("offline", "suspect_spatiotemporal"), ("causal", "suspect_spatiotemporal_causal")):
        hit = long[long[col].astype(bool)].copy()
        hit["mode"] = mode
        hit["reason"] = col
        hit["is_alarm"] = True
        pieces.append(hit.loc[:, ["station_name", "event_time_local", "mode", "reason", "is_alarm"]])
    flags = pd.concat(pieces, ignore_index=True)
    virtual = long.loc[:, ["station_name", "event_time_local", "observed_pm25", "virtual_pm25"]]
    return flags, virtual


def _h1_inputs(flags_path: Path, virtual_path: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    keys = pd.read_csv(STATION_MAP)[["station_key", "station_name"]]
    flags = pd.read_parquet(flags_path)
    virtual = pd.read_parquet(virtual_path)
    for frame in (flags, virtual):
        if "station_name" not in frame.columns:
            if "station_key" not in frame.columns:
                raise KeyError("H1 files need station_key or station_name")
            frame["station_key"] = frame["station_key"].astype(int)
            frame["station_name"] = frame["station_key"].map(keys.set_index("station_key")["station_name"])
        frame["event_time_local"] = pd.to_datetime(frame["event_time_local"])
    if "virtual_pm25" not in virtual.columns:
        raise KeyError(f"{virtual_path} has no virtual_pm25 column")
    if "mode" not in flags.columns:
        flags["mode"] = "unspecified"
    reason_col = next((c for c in ("reason", "reason_code", "detector") if c in flags.columns), None)
    flags["reason"] = flags[reason_col].astype(str) if reason_col else "any"
    flags["is_alarm"] = flags["is_alarm"].astype(bool) if "is_alarm" in flags.columns else True
    if "mode" in virtual.columns:
        # One virtual value per station-hour; prefer the causal row when both modes are stored.
        virtual = virtual.assign(_rank=virtual["mode"].astype(str).ne("causal").astype(int)).sort_values("_rank")
    virtual = virtual.drop_duplicates(["station_name", "event_time_local"], keep="first")
    keep_virtual = ["station_name", "event_time_local", "virtual_pm25"]
    return flags.loc[:, ["station_name", "event_time_local", "mode", "reason", "is_alarm"]], virtual.loc[:, keep_virtual]


def _h1_oof_inputs(oof_path: Path, flags_path: Path | None = None) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """H1 flags recomputed with the leave-one-train-year-out virtual on train years.

    Same construction as src/quality/pipeline.py::flags_summary_train_oof (H1's
    frozen thresholds, H1's detectors), read-only: nothing is written outside
    this module's output folder. Also re-derives the in-sample flags and checks
    them against flags.parquet for the witness stations, so a mismatch in how
    the H1 code is called would show up in the summary.
    """
    from dataclasses import replace

    from src.quality.detectors import flags_long
    from src.quality.monitor import detect, frozen_thresholds, load_virtual_station, score_panel
    from src.quality.panel import load_hourly_panel
    from src.quality.virtual_station import z_scores

    panel = load_hourly_panel()
    vs = load_virtual_station()
    scored = score_panel(panel, vs)
    a = scored.arrays
    th = frozen_thresholds()
    long = pd.read_parquet(oof_path)
    long["event_time_local"] = pd.to_datetime(long["event_time_local"])
    wide = (
        long.pivot(index="event_time_local", columns="station_key", values="virtual_pm25")
        .reindex(index=a.times, columns=a.station_keys)
        .to_numpy(dtype=float)
    )
    train = np.isfinite(wide).any(axis=1)
    virtual, resid, z = z_scores(vs, a, virtual=np.where(train[:, None], wide, scored.virtual))
    alt = replace(scored, virtual=virtual, resid=resid, z=z)
    flags = flags_long(detect(alt, th), a.times, a.station_keys, a.station_names, a.pm, virtual, z)
    flags = flags.rename(columns={"detector": "reason"})
    names = np.asarray(a.station_names, dtype=object)
    keep = np.isin(names, WITNESS_STATIONS)
    ti, sj = np.nonzero(train[:, None] & keep[None, :])
    virtual_frame = pd.DataFrame(
        {"station_name": names[sj], "event_time_local": a.times[ti], "virtual_pm25": virtual[ti, sj]}
    )
    check: dict = {"virtual_method": getattr(vs, "method", None), "train_hours_with_oof_virtual": int(train.sum())}
    if flags_path is not None:
        ins = flags_long(detect(scored, th), a.times, a.station_keys, a.station_names, a.pm, scored.virtual, scored.z)
        shipped = pd.read_parquet(flags_path)
        cols = ["station_name", "event_time_local", "mode", "detector"]

        def _keys(frame: pd.DataFrame) -> set:
            sub = frame[frame["station_name"].isin(WITNESS_STATIONS)].loc[:, cols]
            return set(map(tuple, sub.assign(event_time_local=pd.to_datetime(sub["event_time_local"])).to_numpy()))

        check["insample_rows_recomputed"] = len(_keys(ins))
        check["insample_rows_in_flags_parquet"] = len(_keys(shipped))
        check["insample_reproduces_flags_parquet"] = _keys(ins) == _keys(shipped)
    out = flags.loc[:, ["station_name", "event_time_local", "mode", "reason", "is_alarm"]]
    return out[out["station_name"].isin(WITNESS_STATIONS)].reset_index(drop=True), virtual_frame, check


# Detector groups reported next to each single detector. DRIFT is kept apart:
# its alarms last weeks (CUSUM hangover), spikes and stuck runs last hours.
DETECTOR_GROUPS: dict[str, tuple[str, ...]] = {
    "SPIKE_DROP+SPIKE_UP+STUCK": ("SPIKE_DROP", "SPIKE_UP", "STUCK"),
    "DRIFT": ("DRIFT",),
}


def _alignment(uci501: pd.DataFrame, uci394_raw: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    rows, extra = [], {}
    lo, hi = pd.Timestamp(ML_START), pd.Timestamp(TRAIN_END)
    for station in WITNESS_STATIONS:
        ref = _series(uci501, station, "pm25_ug_m3")
        ref = ref[(ref.index >= lo) & (ref.index <= hi)]
        for candidate, label in ((station, f"uci394_{station}"), ("us_post", "uci394_us_post")):
            table = lag_alignment(ref, uci394_raw[candidate])
            table.insert(0, "candidate", label)
            table.insert(0, "station", station)
            rows.append(table)
        best = -UCI394_HOUR_SHIFT_H
        shifted = uci394_raw[station].reindex(ref.index + pd.Timedelta(hours=best))
        diff = pd.Series(shifted.to_numpy() - ref.to_numpy(), index=ref.index).dropna()
        extra[station] = {
            "lag_h": best,
            "n": int(len(diff)),
            "identical_share": float((diff == 0).mean()),
            "abs_diff_eq_1_share": float((diff.abs() == 1).mean()),
            "abs_diff_gt_1_hours": int((diff.abs() > 1).sum()),
            "non_identical_share_by_year": {int(y): float(v) for y, v in (diff != 0).groupby(diff.index.year).mean().items()},
        }
    table = pd.concat(rows, ignore_index=True)
    return table, extra


def _group_summary(sub: pd.DataFrame, background: pd.DataFrame) -> dict:
    """Shares, matched background and per-bin counts for one set of station-hours."""
    out = vote_shares(sub)
    out["matched_background"] = matched_expectation(sub, background)
    decided = sub[sub["vote"].isin(["virtual", "station"])]
    keys = _bin_keys(decided)
    out["by_direction_separation"] = (
        decided.assign(**keys, is_virtual=decided["vote"].eq("virtual"))
        .groupby(["direction", "sep_bin"])["is_virtual"]
        .agg(n="size", n_virtual="sum")
        .reset_index()
        .to_dict(orient="records")
    )
    out["by_station"] = {s: vote_shares(g) for s, g in sub.groupby("station_name")}
    return out


def run(
    flags_path: Path | None,
    virtual_path: Path | None,
    out_dir: Path = OUT,
    *,
    train_oof: Path | None = None,
    suffix: str | None = None,
) -> dict:
    """Score the flags of the witness stations on train hours and write the outputs.

    Inputs: no flags -> provisional (spatial flags + IDW); --flags/--virtual ->
    H1 files as shipped (virtual in-sample on train); --train-oof -> H1 flags
    recomputed with the out-of-fold virtual (preferred on train years).
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    uci394_raw = load_uci394_beijing(shift_hours=0)
    uci394 = load_uci394_beijing()
    provisional = flags_path is None and train_oof is None
    uci501 = _load_uci501(None if provisional else WITNESS_STATIONS)

    alignment, align_detail = _alignment(uci501, uci394_raw)
    alignment.to_csv(out_dir / "alignment.csv", index=False)

    check: dict = {}
    if train_oof is not None:
        flags, virtual, check = _h1_oof_inputs(train_oof, flags_path)
        source = (
            f"H1 detectors and frozen thresholds, virtual = leave-one-train-year-out HistGB from "
            f"{train_oof.as_posix()} (flags recomputed as in flags_summary_train_oof)"
        )
        virtual_kind = "out_of_fold"
        default_suffix = ""
    elif not provisional:
        if virtual_path is None:
            raise ValueError("--virtual is required with --flags")
        flags, virtual = _h1_inputs(flags_path, virtual_path)
        source = f"H1 as shipped: {flags_path.as_posix()} + {virtual_path.as_posix()}"
        virtual_kind = "in_sample_on_train"
        default_suffix = "_h1_insample"
    else:
        flags, virtual = _provisional_inputs(uci501)
        source = "provisional: src/forecasting/spatial_quality.py flags, virtual = IDW of 3 nearest stations at t"
        virtual_kind = "idw3"
        default_suffix = "_provisional"
    suffix = default_suffix if suffix is None else suffix

    lo, hi = pd.Timestamp(ML_START), pd.Timestamp(TRAIN_END)
    us = uci394["us_post"]
    all_votes, control_votes, gaps = [], [], []
    alarms = flags[flags["is_alarm"].astype(bool)]
    for station in WITNESS_STATIONS:
        obs = _series(uci501, station, "pm25_ug_m3")
        vir = _series(virtual, station, "virtual_pm25")
        st_flags = flags[
            flags["station_name"].eq(station) & flags["event_time_local"].between(lo, hi)
        ].reset_index(drop=True)
        alarm_times = pd.DatetimeIndex(alarms.loc[alarms["station_name"].eq(station), "event_time_local"].unique())
        gap = normal_gap(us, obs, exclude=alarm_times)
        gap.insert(0, "station", station)
        gaps.append(gap)
        votes = witness_votes(st_flags, us, obs, vir, gap=gap.drop(columns="station"))
        all_votes.append(votes)
        control_times = obs.index[(obs.index >= lo) & (obs.index <= hi) & ~obs.index.isin(alarm_times)]
        control = pd.DataFrame({"station_name": station, "event_time_local": control_times})
        control_votes.append(witness_votes(control, us, obs, vir, gap=gap.drop(columns="station")))

    votes = pd.concat(all_votes, ignore_index=True)
    control = pd.concat(control_votes, ignore_index=True)
    gap_table = pd.concat(gaps, ignore_index=True)
    cols = [
        "station_name", "event_time_local", "mode", "reason", "is_alarm", "observed_pm25", "virtual_pm25", "us_post_pm25",
        "season", "gap_ref", "gap_scale", "z_station", "z_virtual", "separation", "vote", "vote_strict",
    ]
    votes.loc[:, cols].sort_values(["mode", "reason", "station_name", "event_time_local"]).to_csv(
        out_dir / f"witness_votes{suffix}.csv", index=False, float_format="%.4f"
    )

    background = background_table(control)
    by_reason = {
        f"{mode}|{reason}": _group_summary(sub, background)
        for (mode, reason), sub in votes.groupby(["mode", "reason"], sort=True)
    }
    alarm_votes = votes[votes["is_alarm"].astype(bool)]
    by_mode, by_group = {}, {}
    for mode, sub in alarm_votes.groupby("mode", sort=True):
        by_mode[mode] = _group_summary(sub.drop_duplicates(["station_name", "event_time_local"]), background)
        for group, members in DETECTOR_GROUPS.items():
            part = sub[sub["reason"].isin(members)].drop_duplicates(["station_name", "event_time_local"])
            if not part.empty:
                by_group[f"{mode}|{group}"] = _group_summary(part, background)
    drift_shift = []
    drift_rows = votes[votes["reason"].eq("DRIFT")]
    reference = control.assign(mode="no_alarm", reason="none")
    for (mode, station, year), sub in pd.concat([drift_rows, reference]).groupby(
        ["mode", "station_name", pd.to_datetime(pd.concat([drift_rows, reference])["event_time_local"]).dt.year]
    ):
        ok = sub[np.isfinite(sub["z_station"]) & np.isfinite(sub["z_virtual"])]
        if ok.empty:
            continue
        drift_shift.append(
            {
                "mode": mode, "station": station, "year": int(year), "n": int(len(ok)),
                # Medians in log units: what H1 sees (station vs virtual), and each side against the embassy
                # after removing the normal gap. A station that drifted shows up in us_minus_station.
                "station_minus_virtual": float(np.median(np.log1p(ok["observed_pm25"]) - np.log1p(ok["virtual_pm25"]))),
                "us_minus_station": float(np.median(ok["z_station"] * ok["gap_scale"])),
                "us_minus_virtual": float(np.median(ok["z_virtual"] * ok["gap_scale"])),
            }
        )
    decided_control = control[control["vote"].isin(["virtual", "station"])]
    summary = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "provisional": provisional,
        "flag_source": source,
        "virtual_on_train_years": virtual_kind,
        "h1_call_check": check,
        "period": {"start": str(lo), "end": str(hi), "split": "train (2013-03-01..2015-12-31): a check on real data, not a test score"},
        "witness": "UCI #394 PM_US Post (US Embassy monitor), labels shifted +1 h to #501 time",
        "uci394_hour_shift_h": UCI394_HOUR_SHIFT_H,
        "alignment_best_lag": align_detail,
        "rule": {
            "min_separation_scales": MIN_SEPARATION,
            "consistent_z": CONSISTENT_Z,
            "scale_floor_log": SCALE_FLOOR,
            "gap_reference": "per station x season, train hours, alarm hours excluded",
            "background": "train hours without an alarm (soft flags count as background)",
        },
        "normal_gap": gap_table.to_dict(orient="records"),
        "by_mode_station_hours": by_mode,
        "by_mode_note": "all alarm rows (is_alarm), one vote per station-hour; DRIFT dominates where it fires, see by_mode_group",
        "by_mode_group": by_group,
        "by_mode_reason": by_reason,
        "drift_gap_shift": drift_shift,
        "drift_gap_shift_note": "medians of log gaps net of the normal station-embassy gap; mode no_alarm = background hours",
        "control_unflagged_train_hours": {
            **vote_shares(control),
            "note": "train hours without an alarm; vote counted where station and virtual differ by >= min_separation",
            "n_decided_by_station": decided_control.groupby("station_name").size().to_dict(),
            "by_direction_separation": background.to_dict(orient="records"),
        },
    }
    (out_dir / f"witness_summary{suffix}.json").write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="US Embassy witness test for quality flags (UCI #394)")
    parser.add_argument("--flags", type=Path, default=None, help="H1 flags parquet; omit (and --train-oof) for provisional flags")
    parser.add_argument("--virtual", type=Path, default=None, help="H1 virtual_series parquet (with --flags)")
    parser.add_argument(
        "--train-oof", type=Path, default=None,
        help="H1 train_oof_virtual_cache.parquet: recompute H1 flags with the out-of-fold virtual (preferred)",
    )
    parser.add_argument("--suffix", default=None, help="output file suffix; default by input kind")
    parser.add_argument("--out-dir", type=Path, default=OUT)
    args = parser.parse_args(argv)
    summary = run(args.flags, args.virtual, args.out_dir, train_oof=args.train_oof, suffix=args.suffix)
    brief = {
        k: summary[k] for k in ("provisional", "flag_source", "virtual_on_train_years", "h1_call_check")
    }
    brief["groups"] = {
        k: {f: v[f] for f in ("n_flags", "n_decided", "n_virtual", "share_virtual")} | {"expected": v["matched_background"]["expected_virtual"]}
        for k, v in {**summary["by_mode_group"], **summary["by_mode_station_hours"]}.items()
    }
    print(json.dumps(brief, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
