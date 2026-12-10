#!/usr/bin/env python3
"""H3 (plan v3 §5): how far ahead does the alert model beat the best simple rule?

Binary alert PM2.5(t+h) ≥ 115 at h = 1, 3, 6, 9, 12, 15, 18, 21, 24, 48, 72 (up to --max-h).
For every h:
  * HistGB (locked hyper-parameters) and logistic regression on the causal features,
    cut on p tuned on val; the learned model with the best val F1 is "the" model;
  * four baselines (persistence, 24 h mean, climatology rate, same-hour-same-season
    mean), each with its own cut tuned on val; the best on val F1 is "the" baseline;
  * test F1 of both, the gap, and a paired 5-day block bootstrap 95% CI of the gap.
The gap ends at the first h whose lower bound is ≤ 0 (GAP_END_RULE); the figure
says "muốn xa hơn cần dự báo thời tiết" there. A perfect_prog curve (observed
weather at t+h plus fixed noise) is drawn dashed and labelled "giả định".

Lines (plan §6): "(A) không trạm gác" = mode ``causal`` (base causal set),
"(A) có trạm gác" = mode ``causal_sentinel`` (+ the H3a group, read at t), and the
perfect_prog reference on the base set. (B) forecast weather does not exist (no H4b).
``--modes`` runs a subset; ``--keep-other-modes`` keeps the rows of the modes not
rerun from the existing horizon_curve.csv (same rules, same rows), so one line can
be added without refitting the others.

Outputs: artifacts/classification_v3/horizons/horizon_curve.csv,
         horizon_curve_summary.json, figures/horizon_curve.png

Examples:
    python scripts/run_horizon_curve.py --max-h 72
    python scripts/run_horizon_curve.py --max-h 24 --val-only    # development: nothing written
    python scripts/run_horizon_curve.py --max-h 72 --modes causal_sentinel --keep-other-modes
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification import multi_horizon as mh  # noqa: E402

OUT = ROOT / "artifacts" / "classification_v3" / "horizons"
FIG = OUT / "figures"

C_MODEL = "#257de0"
C_BASE = "#f47230"
C_PP = "#00b894"
C_SENT = "#8a4fd8"
LINE_LABEL_VI = {
    mh.MODE_CAUSAL: "(A) không trạm gác",
    mh.MODE_CAUSAL_SENTINEL: "(A) có trạm gác",
    mh.MODE_PERFECT_PROG: "Giả định: thêm thời tiết thật tại t+h (có nhiễu), không trạm gác",
}
CURVE_MODES = (mh.MODE_CAUSAL, mh.MODE_CAUSAL_SENTINEL, mh.MODE_PERFECT_PROG)
INK = "#191919"
INK2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"

# Reference only (already presented in v1, not purged): artifacts/classification/horizon_sensitivity.csv


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _f1(y, pred) -> float:
    return mh.f1_from_counts(*mh.binary_counts(y, pred))


def run_one(df: pd.DataFrame, feature_cols: tuple[str, ...], *, horizon: int, mode: str, score_test: bool) -> dict[str, Any]:
    split = df["split"].to_numpy()
    tr, va, te = split == "train", split == "val", split == "test"
    y = (df[mh.LEVEL_COL].to_numpy(dtype=int) == mh.RED_LEVEL).astype(int)
    x = mh.model_matrix(df, feature_cols)
    ev = va | te
    learned: dict[str, dict[str, Any]] = {}
    for name in mh.MODEL_NAMES:
        t0 = time.time()
        est = mh.fit_model(name, x.loc[tr], y[tr])
        p = np.full(len(df), np.nan)
        p[ev] = est.predict_proba(x.loc[ev])[:, 1]
        cut, val_f1 = mh.tune_cut(y[va], p[va], mh.PROBA_CUT_GRID)
        learned[name] = {
            "cut": cut,
            "val_f1": val_f1,
            "pred": np.where(np.isfinite(p), p >= cut, False).astype(int),
            "fit_seconds": round(time.time() - t0, 1),
        }
    # mh.CURVE_MODEL_RULE
    chosen = mh.choose_best({k: v["val_f1"] for k, v in learned.items()}, mh.MODEL_NAMES)
    cut, val_f1, pred = learned[chosen]["cut"], learned[chosen]["val_f1"], learned[chosen]["pred"]
    fit_s = sum(v["fit_seconds"] for v in learned.values())

    base = mh.baseline_outputs(df)
    b_val, b_cut, b_pred = {}, {}, {}
    for name, b in base.items():
        grid = mh.PM_CUT_GRID if b.score_kind == "pm" else mh.PROBA_CUT_GRID
        c, f = mh.tune_cut(y[va], b.alert_score[va], grid)
        b_cut[name], b_val[name] = c, f
        b_pred[name] = np.where(np.isfinite(b.alert_score), b.alert_score >= c, False).astype(int)
    best = mh.choose_best(b_val, mh.BINARY_BASELINES)
    pers115 = (df["pm25_ug_m3"].to_numpy(dtype=float) >= mh.ALERT_THRESHOLD).astype(int)

    row: dict[str, Any] = {
        "horizon_h": horizon,
        "mode": mode,
        "mode_label_vi": mh.MODE_LABEL_VI[mode],
        "model": chosen,
        **{f"val_f1_model_{k}": v["val_f1"] for k, v in learned.items()},
        "n_train": int(tr.sum()),
        "n_val": int(va.sum()),
        "n_test": int(te.sum()),
        "share_red_val": float(y[va].mean()),
        "model_cut": cut,
        "model_val_f1": val_f1,
        "best_baseline": best,
        "best_baseline_cut": b_cut[best],
        "best_baseline_val_f1": b_val[best],
        **{f"val_f1_{k}": v for k, v in b_val.items()},
        **{f"cut_{k}": v for k, v in b_cut.items()},
        "fit_seconds": fit_s,
    }
    print(f"  [{mode} h={horizon}] fit {fit_s}s, {chosen} val F1 {val_f1:.3f} (cut {cut}), best baseline {best} val F1 {b_val[best]:.3f}", flush=True)
    if not score_test:
        return row
    blocks = mh.block_ids(df.loc[te, "event_time_local"])
    gap = mh.bootstrap_f1_gap(blocks, y[te], pred[te], b_pred[best][te])
    row.update(
        {
            "share_red_test": float(y[te].mean()),
            "model_test_f1": _f1(y[te], pred[te]),
            **{f"test_f1_model_{k}": _f1(y[te], v["pred"][te]) for k, v in learned.items()},
            "best_baseline_test_f1": _f1(y[te], b_pred[best][te]),
            **{f"test_f1_{k}": _f1(y[te], v[te]) for k, v in b_pred.items()},
            "test_f1_persistence_fixed_115": _f1(y[te], pers115[te]),
            "gap": gap["gap"],
            "gap_ci_lo": gap["ci_lo"],
            "gap_ci_hi": gap["ci_hi"],
            "gap_positive": bool(gap["ci_lo"] > 0),
            "n_blocks": gap["n_blocks"],
        }
    )
    return row


def plot_curve(curve: pd.DataFrame, end_h: int | None, path: Path, end_label: str = "") -> None:
    causal = curve[curve["mode"] == mh.MODE_CAUSAL].sort_values("horizon_h")
    sent = curve[curve["mode"] == mh.MODE_CAUSAL_SENTINEL].sort_values("horizon_h")
    pp = curve[curve["mode"] == mh.MODE_PERFECT_PROG].sort_values("horizon_h")
    hs = causal["horizon_h"].tolist()
    pos = {h: i for i, h in enumerate(hs)}
    xs = np.arange(len(hs))
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7.2, 6.8), sharex=True, gridspec_kw={"height_ratios": [1.25, 1]})

    ax1.plot(xs, causal["model_test_f1"], color=C_MODEL, marker="o", markersize=6, linewidth=2, label=f"Mô hình {LINE_LABEL_VI[mh.MODE_CAUSAL]}")
    if not sent.empty:
        ax1.plot([pos[h] for h in sent["horizon_h"]], sent["model_test_f1"], color=C_SENT, marker="D", markersize=5, linewidth=2,
                 label=f"Mô hình {LINE_LABEL_VI[mh.MODE_CAUSAL_SENTINEL]}")
    ax1.plot(xs, causal["best_baseline_test_f1"], color=C_BASE, marker="s", markersize=6, linewidth=2, label="Mốc so sánh mạnh nhất (chọn trên val)")
    if not pp.empty:
        ax1.plot([pos[h] for h in pp["horizon_h"]], pp["model_test_f1"], color=C_PP, marker="o", markersize=5, linewidth=2, linestyle="--",
                 label="Giả định: thêm thời tiết thật tại t+h (có nhiễu)")
    ax1.set_ylabel("F1 cảnh báo Đỏ (≥ 115), test")
    ax1.set_ylim(0, 1)

    ax2.axhline(0, color=AXIS, linewidth=1)
    err = np.vstack([causal["gap"] - causal["gap_ci_lo"], causal["gap_ci_hi"] - causal["gap"]])
    ax2.errorbar(xs, causal["gap"], yerr=err, color=C_MODEL, marker="o", markersize=6, linewidth=2, capsize=3,
                 label=f"Chênh F1 {LINE_LABEL_VI[mh.MODE_CAUSAL]} (KTC 95%)")
    if not sent.empty:
        xs_s = np.array([pos[h] for h in sent["horizon_h"]]) + 0.12
        err_s = np.vstack([sent["gap"] - sent["gap_ci_lo"], sent["gap_ci_hi"] - sent["gap"]])
        ax2.errorbar(xs_s, sent["gap"], yerr=err_s, color=C_SENT, marker="D", markersize=5, linewidth=2, capsize=3,
                     label=f"Chênh F1 {LINE_LABEL_VI[mh.MODE_CAUSAL_SENTINEL]} (KTC 95%)")
    if not pp.empty:
        ax2.plot([pos[h] for h in pp["horizon_h"]], pp["gap"], color=C_PP, marker="o", markersize=5, linewidth=2, linestyle="--", label="Chênh F1, giả định thời tiết thật")
    ax2.set_ylabel("Chênh F1 trên test")

    for ax in (ax1, ax2):
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(AXIS)
        ax.tick_params(colors=INK2, labelsize=9)
        ax.yaxis.label.set_color(INK2)
    if end_h is not None and end_h in pos:
        x0 = pos[end_h] - 0.5
        for ax in (ax1, ax2):
            ax.axvspan(x0, len(hs) - 0.5, color="#efefef", zorder=0)
        ax1.text(len(hs) - 0.6, 0.03, f"Từ {end_h} giờ ({end_label}): mô hình không còn hơn mốc một cách chắc chắn.\n"
                 f"{mh.GAP_END_SENTENCE_VI[0].upper() + mh.GAP_END_SENTENCE_VI[1:]}.", fontsize=8.5, color=INK,
                 ha="right", va="bottom")
    handles = ax1.get_legend_handles_labels()[0] + ax2.get_legend_handles_labels()[0]
    labels = ax1.get_legend_handles_labels()[1] + ax2.get_legend_handles_labels()[1]
    fig.legend(handles, labels, loc="lower center", ncol=2, fontsize=8, frameon=False, bbox_to_anchor=(0.5, 0.0))
    ax2.set_xticks(xs, [f"{h} giờ" for h in hs])
    ax2.set_xlabel("Tầm báo trước")
    ax2.xaxis.label.set_color(INK2)
    ax1.set_title("Đường giới hạn tầm báo: cảnh báo PM2.5 ≥ 115, tập test 07–12/2016", fontsize=10.5, color=INK)
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--max-h", type=int, default=72)
    ap.add_argument("--skip-perfect-prog", action="store_true")
    ap.add_argument("--val-only", action="store_true", help="development: validation only, write nothing")
    ap.add_argument("--modes", nargs="+", choices=CURVE_MODES, default=list(CURVE_MODES))
    ap.add_argument("--keep-other-modes", action="store_true",
                    help="keep rows of modes not rerun from the existing horizon_curve.csv")
    args = ap.parse_args(argv)

    score_test = not args.val_only
    horizons = [h for h in mh.CURVE_HORIZONS if h <= args.max_h]
    modes = [m for m in CURVE_MODES if m in args.modes and not (args.skip_perfect_prog and m == mh.MODE_PERFECT_PROG)]
    t_start = time.time()
    # The sentinel frame is the base frame plus the rg_* columns (same rows), so every
    # mode can read it; each mode selects its own feature list.
    feature_set = mh.FEATURE_SET_SENTINEL if mh.MODE_CAUSAL_SENTINEL in modes else mh.FEATURE_SET_BASE
    base = mh.load_base_frame_from_root(ROOT, feature_set)
    weather = mh.load_hourly_weather(ROOT / mh.DEFAULT_INPUTS["raw_uci"]) if mh.MODE_PERFECT_PROG in modes else None

    rows = []
    for h in horizons:
        frame = mh.build_horizon_frame(base, h)
        for mode in modes:
            if mode == mh.MODE_CAUSAL:
                rows.append(run_one(frame, mh.CAUSAL_FEATURES, horizon=h, mode=mode, score_test=score_test))
            elif mode == mh.MODE_CAUSAL_SENTINEL:
                rows.append(run_one(frame, mh.CAUSAL_SENTINEL_FEATURES, horizon=h, mode=mode, score_test=score_test))
            else:
                df = mh.add_perfect_prog_weather(frame, weather, h)
                rows.append(run_one(df, mh.PERFECT_PROG_FEATURES, horizon=h, mode=mode, score_test=score_test))
                del df
            gc.collect()
        del frame
        gc.collect()

    curve = pd.DataFrame(rows)
    if not score_test:
        print(curve.to_string(index=False))
        print(f"val-only run done in {time.time() - t_start:.0f}s; nothing written")
        return 0

    OUT.mkdir(parents=True, exist_ok=True)
    FIG.mkdir(parents=True, exist_ok=True)
    kept_modes: list[str] = []
    if args.keep_other_modes and (OUT / "horizon_curve.csv").exists():
        old = pd.read_csv(OUT / "horizon_curve.csv")
        old = old[~old["mode"].isin(modes) & old["horizon_h"].isin(horizons)]
        kept_modes = sorted(old["mode"].unique().tolist())
        curve = pd.concat([old, curve], ignore_index=True)
    curve["line_label_vi"] = curve["mode"].map(LINE_LABEL_VI)
    curve["mode_label_vi"] = curve["mode"].map(mh.MODE_LABEL_VI)
    order = {m: i for i, m in enumerate(CURVE_MODES)}
    curve = curve.sort_values(["horizon_h", "mode"], key=lambda c: c.map(order) if c.name == "mode" else c).reset_index(drop=True)
    curve.to_csv(OUT / "horizon_curve.csv", index=False)
    ends = {m: (mh.gap_end_horizon(curve[curve["mode"] == m]) if (curve["mode"] == m).any() else None) for m in CURVE_MODES}
    end_h = ends[mh.MODE_CAUSAL]
    pp_end = ends[mh.MODE_PERFECT_PROG]
    # The figure marks the stop of the line the product uses (model_lock.json feature_set).
    try:
        product_set = json.loads((OUT / "model_lock.json").read_text(encoding="utf-8")).get("feature_set", mh.FEATURE_SET_BASE)
    except (OSError, ValueError):
        product_set = mh.FEATURE_SET_BASE
    has_sent = bool((curve["mode"] == mh.MODE_CAUSAL_SENTINEL).any())
    product_mode = mh.MODE_CAUSAL_SENTINEL if product_set == mh.FEATURE_SET_SENTINEL and has_sent else mh.MODE_CAUSAL
    plot_curve(curve, ends[product_mode], FIG / "horizon_curve.png", LINE_LABEL_VI[product_mode])
    summary = {
        "created_at_utc": _utc_now(),
        "horizons": horizons,
        "rule": mh.GAP_END_RULE,
        "model_rule": mh.CURVE_MODEL_RULE,
        "baseline_rule": "each baseline score gets its own val-tuned cut; best val F1 wins (ties → BINARY_BASELINES order)",
        "gap_end_horizon_causal": end_h,
        "gap_end_horizon_causal_sentinel": ends[mh.MODE_CAUSAL_SENTINEL],
        "gap_end_by_mode": ends,
        "line_label_vi": LINE_LABEL_VI,
        "product_feature_set": product_set,
        "product_mode": product_mode,
        "gap_end_horizon_product": ends[product_mode],
        "modes_run": modes,
        "modes_kept_from_previous_csv": kept_modes,
        "gap_end_sentence_vi": mh.GAP_END_SENTENCE_VI if ends[product_mode] is not None else None,
        "gap_end_horizon_perfect_prog_gia_dinh": pp_end,
        "bootstrap": {"block_days": mh.BOOTSTRAP_BLOCK_DAYS, "reps": mh.BOOTSTRAP_REPS, "seed": mh.BOOTSTRAP_SEED},
        "perfect_prog_noise": mh.PERFECT_PROG_NOISE,
        "modes_skipped": mh.MODE_SKIPPED,
        "outputs": {"curve": _rel(OUT / "horizon_curve.csv"), "figure": _rel(FIG / "horizon_curve.png")},
        "runtime_seconds": round(time.time() - t_start, 1),
    }
    (OUT / "horizon_curve_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    cols = ["horizon_h", "mode", "best_baseline", "model_val_f1", "best_baseline_val_f1", "model_test_f1", "best_baseline_test_f1", "gap", "gap_ci_lo", "gap_ci_hi"]
    print(curve[cols].to_string(index=False))
    print(json.dumps({"ok": True, "gap_end_by_mode": ends, "runtime_s": summary["runtime_seconds"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
