#!/usr/bin/env python3
"""Blind review of H1 flags on real data (plan §3.4.5).

Export (default):
    python scripts/export_blind_review.py
writes the raters' folder artifacts/quality/blind_review/ (hand only this folder to raters;
it holds nothing else):
    cases.csv          100 shuffled cases: case_id, station, hour, figure,
                       empty label_rater1 / label_rater2 columns
    figures/Cxxx.png   one small chart per case: the station's PM2.5 and PM10
                       and the other 11 stations, 24 h either side. No virtual
                       station, no z, no flag is drawn.
    huong_dan.txt      rater instructions (Vietnamese)
and, in a separate folder the raters never get, artifacts/quality/blind_review_key/
    answer_key.csv     what the monitor concluded (open only after labelling)

Cases: 50 flagged = one hour per causal alarm episode (its largest |z|),
sampled at random from 2013-03..2016-12; 50 unflagged near-misses = the hours
with the largest |z| that no detector flagged (either mode), with the same
20 µg/m³ gap guard as the spike detector, at most one per station-day and not
within 24 h of a flagged hour at that station.

Score (after both raters filled their column independently):
    python scripts/export_blind_review.py --score
prints and writes blind_review_key/scores.json: Cohen's kappa between raters,
flag precision per rater and on agreed cases, and how many near-misses the
raters called broken. Labels: 1 / hong / hỏng = broken; 0 / khong / không hỏng = not broken.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.quality import constants as C  # noqa: E402
from src.quality.panel import load_hourly_panel  # noqa: E402

N_FLAGGED = 50
N_NEAR_MISS = 50
SEED = 20161220
PERIOD_END = "2016-12-31 23:00:00"
OUT = C.BLIND  # raters' folder: cases.csv, figures/, huong_dan.txt only
KEY_DIR = C.OUT / "blind_review_key"  # answer key and scores, kept away from the raters
KEY = KEY_DIR / "answer_key.csv"
SCORES = KEY_DIR / "scores.json"
RATER_FILES = {"cases.csv", "figures", "huong_dan.txt"}
BROKEN = {"1", "hong", "hỏng", "broken", "y", "yes", "co", "có"}
NOT_BROKEN = {"0", "khong", "không", "khong hong", "không hỏng", "ok", "n", "no"}

INSTRUCTIONS = """Hướng dẫn duyệt mù (H1)

Mỗi ca là một trạm × một giờ (đường dọc trên hình). Hình vẽ PM2.5 của trạm (xanh đậm),
PM10 của trạm (nét đứt) và PM2.5 của 11 trạm còn lại (xám), 24 giờ trước và sau.
Hãy tự quyết định, không bàn với người kia. Kết luận của máy không nằm trong thư mục này;
đừng tìm xem trước khi điền xong:
  1 = số đo PM2.5 ở giờ đó có vẻ do máy đo hỏng (tụt/nhảy vô lý, đứng số, lệch dần)
  0 = số đo có vẻ là thật (ô nhiễm cục bộ, gió đổi, mưa...)
Người 1 điền cột label_rater1, người 2 điền cột label_rater2. Không để trống.
Sau khi cả hai điền xong: python scripts/export_blind_review.py --score
"""


def _pick_flagged(flags: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    alarms = flags[(flags["mode"] == "causal") & flags["is_alarm"]].copy()
    alarms = alarms[alarms["event_time_local"] <= pd.Timestamp(PERIOD_END)]
    alarms["abs_z"] = alarms["z"].abs()
    per_hour = (
        alarms.sort_values("detector")
        .groupby(["station_key", "event_time_local", "alarm_episode_id"], as_index=False)
        .agg(detectors=("detector", "+".join), z=("z", "first"), abs_z=("abs_z", "first"),
             observed_pm25=("observed_pm25", "first"), virtual_pm25=("virtual_pm25", "first"),
             station_name=("station_name", "first"))
    )
    rep = per_hour.sort_values("abs_z", ascending=False).drop_duplicates("alarm_episode_id")
    take = rng.choice(len(rep), size=min(N_FLAGGED, len(rep)), replace=False)
    out = rep.iloc[np.sort(take)].copy()
    out["group"] = "flagged"
    return out


def _pick_near_miss(vser: pd.DataFrame, flags: pd.DataFrame, k_spike: float) -> pd.DataFrame:
    v = vser[vser["event_time_local"] <= pd.Timestamp(PERIOD_END)].copy()
    any_flag = flags[flags["is_alarm"]][["station_key", "event_time_local"]].drop_duplicates()
    v = v[np.isfinite(v["z"]) & np.isfinite(v["observed_pm25"]) & np.isfinite(v["virtual_pm25"])]
    v = v[(v["observed_pm25"] - v["virtual_pm25"]).abs() >= C.SPIKE_MIN_GAP_UG]
    v = v[v["z"].abs() < k_spike]
    near = set()
    for key, g in any_flag.groupby("station_key"):
        times = g["event_time_local"].to_numpy(dtype="datetime64[h]").astype(np.int64)
        for d in range(-24, 25):
            near.update(zip([int(key)] * len(times), (times + d).tolist()))
    hours = v["event_time_local"].to_numpy(dtype="datetime64[h]").astype(np.int64)
    keep = np.array([(int(k), int(h)) not in near for k, h in zip(v["station_key"], hours)])
    v = v[keep]
    v["abs_z"] = v["z"].abs()
    v["day"] = v["event_time_local"].dt.floor("D")
    v = v.sort_values("abs_z", ascending=False).drop_duplicates(["station_key", "day"]).head(N_NEAR_MISS)
    v["group"] = "unflagged_near_miss"
    v["detectors"] = ""
    v["alarm_episode_id"] = ""
    return v.drop(columns=["day"])


def _plot_case(case_id: str, station: str, when: pd.Timestamp, wide_pm: pd.DataFrame, wide_pm10: pd.DataFrame, path: Path) -> None:
    lo, hi = when - pd.Timedelta(hours=24), when + pd.Timedelta(hours=24)
    sub = wide_pm.loc[lo:hi]
    fig, ax = plt.subplots(figsize=(5.0, 2.8))
    for name in sub.columns:
        if name != station:
            ax.plot(sub.index, sub[name], color="#b4b4b4", linewidth=0.7)
    ax.plot(sub.index, wide_pm10.loc[lo:hi, station], color="#191919", linewidth=1.0, linestyle="--", label="PM10 trạm")
    ax.plot(sub.index, sub[station], color="#257de0", linewidth=2.0, label="PM2.5 trạm")
    ax.axvline(when, color="#191919", linewidth=0.8, alpha=0.7)
    ax.set_title(f"{case_id}: {station}, {when:%d/%m/%Y %H:%M}", fontsize=8, loc="left")
    ax.set_ylabel("µg/m³", fontsize=7)
    ax.tick_params(labelsize=6)
    ax.xaxis.set_major_locator(mdates.HourLocator(byhour=[0, 12]))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m\n%Hh"))
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.legend(fontsize=6, frameon=False, loc="upper left")
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)


def export() -> int:
    flags = pd.read_parquet(C.OUT / "flags.parquet")
    vser = pd.read_parquet(C.OUT / "virtual_series.parquet")
    names = flags.drop_duplicates("station_key").set_index("station_key")["station_name"].to_dict()
    panel = load_hourly_panel()
    names.update(panel.drop_duplicates("station_key").set_index("station_key")["station_name"].to_dict())
    vser["station_name"] = vser["station_key"].map(names)
    k_spike = float(C.FROZEN_THRESHOLDS["k_drop"]) if C.FROZEN_THRESHOLDS else 12.0
    rng = np.random.default_rng(SEED)
    flagged = _pick_flagged(flags, rng)
    near = _pick_near_miss(vser, flags, k_spike)
    cols = ["group", "station_key", "station_name", "event_time_local", "detectors", "alarm_episode_id",
            "z", "observed_pm25", "virtual_pm25"]
    cases = pd.concat([flagged[cols], near[cols]], ignore_index=True)
    cases = cases.iloc[rng.permutation(len(cases))].reset_index(drop=True)
    cases.insert(0, "case_id", [f"C{i + 1:03d}" for i in range(len(cases))])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "figures").mkdir(exist_ok=True)
    for old in (OUT / "figures").glob("C*.png"):
        old.unlink()
    wide_pm = panel.pivot(index="event_time_local", columns="station_name", values="pm25").sort_index()
    wide_pm10 = panel.pivot(index="event_time_local", columns="station_name", values="pm10").sort_index()
    for row in cases.itertuples(index=False):
        _plot_case(row.case_id, row.station_name, pd.Timestamp(row.event_time_local), wide_pm, wide_pm10,
                   OUT / "figures" / f"{row.case_id}.png")
    blind = cases[["case_id", "station_name", "event_time_local"]].copy()
    blind["figure"] = "figures/" + blind["case_id"] + ".png"
    blind["label_rater1"] = ""
    blind["label_rater2"] = ""
    blind.to_csv(OUT / "cases.csv", index=False, encoding="utf-8")
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    cases.to_csv(KEY, index=False, encoding="utf-8")
    (OUT / "huong_dan.txt").write_text(INSTRUCTIONS, encoding="utf-8")
    # An older export kept the key (and scores) next to the cases: remove them from the raters' folder.
    for stale in ("answer_key.csv", "scores.json"):
        (OUT / stale).unlink(missing_ok=True)
    check_rater_folder()
    summary = {
        "cases": int(len(cases)),
        "flagged": int((cases["group"] == "flagged").sum()),
        "unflagged_near_miss": int((cases["group"] == "unflagged_near_miss").sum()),
        "flagged_detectors": cases.loc[cases["group"] == "flagged", "detectors"].value_counts().to_dict(),
        "near_miss_abs_z_range": [float(near["abs_z"].min()), float(near["abs_z"].max())] if len(near) else None,
        "seed": SEED,
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def _parse(label) -> float:
    if pd.isna(label):
        return np.nan
    s = str(label).strip().lower()
    if s in BROKEN:
        return 1.0
    if s in NOT_BROKEN:
        return 0.0
    if s.endswith(".0") and s[:-2] in {"0", "1"}:
        return float(s[:-2])
    raise ValueError(f"unknown label {label!r}")


def check_rater_folder() -> None:
    """The raters' folder must hold only the cases, the figures and the instructions."""
    extra = sorted(p.name for p in OUT.iterdir() if p.name not in RATER_FILES)
    if extra:
        raise RuntimeError(f"{OUT} must hold only {sorted(RATER_FILES)}; found also {extra}")
    other_figs = sorted(p.name for p in (OUT / "figures").iterdir() if p.suffix.lower() != ".png")
    if other_figs:
        raise RuntimeError(f"{OUT / 'figures'} must hold only the case figures; found {other_figs}")


def score() -> int:
    from sklearn.metrics import cohen_kappa_score

    if not KEY.is_file():
        print(json.dumps({"ok": False, "error": f"answer key not found at {KEY} (run the export first)"}))
        return 1
    cases = pd.read_csv(OUT / "cases.csv", dtype=str)
    key = pd.read_csv(KEY, dtype={"case_id": str})
    df = cases.merge(key[["case_id", "group"]], on="case_id", how="left")
    r1 = df["label_rater1"].map(_parse)
    r2 = df["label_rater2"].map(_parse)
    if r1.isna().any() or r2.isna().any():
        print(json.dumps({"ok": False, "error": "both label columns must be filled",
                          "missing_rater1": int(r1.isna().sum()), "missing_rater2": int(r2.isna().sum())}))
        return 1
    flagged = (df["group"] == "flagged").to_numpy()
    agree = (r1 == r2).to_numpy()
    out = {
        "cases": int(len(df)),
        "cohen_kappa": float(cohen_kappa_score(r1, r2)),
        "raw_agreement": float(agree.mean()),
        "flag_precision_rater1": float(r1[flagged].mean()),
        "flag_precision_rater2": float(r2[flagged].mean()),
        "flag_precision_both_broken": float(((r1 == 1) & (r2 == 1))[flagged].mean()),
        "flag_precision_on_agreed_cases": float(r1[flagged & agree].mean()) if (flagged & agree).any() else None,
        "agreed_flagged_cases": int((flagged & agree).sum()),
        "near_miss_called_broken_rater1": float(r1[~flagged].mean()),
        "near_miss_called_broken_rater2": float(r2[~flagged].mean()),
        "near_miss_called_broken_both": float(((r1 == 1) & (r2 == 1))[~flagged].mean()),
    }
    SCORES.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--score", action="store_true", help="compute kappa and flag precision from filled labels")
    args = parser.parse_args(argv)
    return score() if args.score else export()


if __name__ == "__main__":
    raise SystemExit(main())
