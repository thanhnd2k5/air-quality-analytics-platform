#!/usr/bin/env python3
"""H3 (plan v3 §5): four-level PM2.5 alert for the whole next day (+3 … +24 h, every 3 h),
with per-hour explanations.

For each horizon h (one direct model per horizon, same features):
  * label = PM2.5(t+h) class (Xanh/Vàng/Cam/Đỏ) + binary ≥ 115, label kept inside its split;
  * causal mode (main numbers): FEATURE_COLS_V2 + neighbours + upwind + wind direction at t;
  * perfect_prog mode ("giả định"): + observed weather at t+h with fixed noise;
  * multiclass HistGB and multinomial logistic regression; decision rule, alert cut,
    model and best baseline are chosen on validation (rules in
    src/classification/multi_horizon.py) before test is scored;
  * explanations for test hours predicted Cam or Đỏ (src/classification/explain.py);
  * accuracy on "giờ đổi mức" (level at t+h ≠ level at t) for the model and every baseline.
Across horizons: the 8-cell strip is optionally smoothed (mean of the level probabilities
with the neighbouring horizons); raw vs smoothed is chosen on validation (SMOOTHING_RULE).
perfect_prog (four levels) runs at PERFECT_PROG_LEVEL_HORIZONS only.

Feature set (H3a ablation): ``--feature-set base`` (default) or ``--feature-set sentinel``
(+ the "Trạm gác ngoài Bắc Kinh" group, read at t). Selection rules are identical.
Which set the web uses is decided on validation by mh.FEATURE_SET_RULE
(scripts/run_sentinel_ablation_h3.py).

Outputs: --out (default artifacts/classification_v3/horizons/), --models-dir
(default models/pm25_alert_v3_horizons/). Old artifacts (artifacts/classification/,
models/pm25_alert/) are not touched.

Examples:
    python scripts/run_classification_v3.py --horizons 3 6 9 12 15 18 21 24
    python scripts/run_classification_v3.py --feature-set sentinel \
        --out artifacts/classification_v3/horizons_sentinel --models-dir models/pm25_alert_v3_horizons_sentinel
    python scripts/run_classification_v3.py --horizons 12 --val-only   # development: no test scoring, nothing written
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

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification import explain as ex  # noqa: E402
from src.classification import multi_horizon as mh  # noqa: E402
from src.classification.constants import TARGET_PM25_COL  # noqa: E402
from src.forecasting.constants import TEST_END, TEST_START, TRAIN_END, VAL_END, VAL_START, ML_START  # noqa: E402

OUT = ROOT / "artifacts" / "classification_v3" / "horizons"
FIG = OUT / "figures"
MODELS = ROOT / "models" / "pm25_alert_v3_horizons"

# Reference palette (dataviz skill): model blue, best baseline orange, perfect_prog aqua.
C_MODEL = "#257de0"
C_BASE = "#f47230"
C_PP = "#00b894"
C_OTHER = "#9c9c9c"
C_RED = "#ec4647"
INK = "#191919"
INK2 = "#666666"
GRID = "#e7e7e7"
AXIS = "#c2c2c2"
SEQ_BLUES = LinearSegmentedColormap.from_list("seq_blue", ["#ffffff", "#cce3fd", "#84b9f3", "#338ced", "#1b64be", "#0e3d7e"])


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def _style(ax) -> None:
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)


# ---------------------------------------------------------------------------
# One horizon × one mode
# ---------------------------------------------------------------------------
def run_mode(
    df: pd.DataFrame,
    feature_cols: tuple[str, ...],
    *,
    horizon: int,
    mode: str,
    score_test: bool,
) -> dict[str, Any]:
    split = df["split"].to_numpy()
    tr, va, te = split == "train", split == "val", split == "test"
    y = df[mh.LEVEL_COL].to_numpy(dtype=int)
    y_alert = (y == mh.RED_LEVEL).astype(int)
    current = mh.pm25_level(df["pm25_ug_m3"].to_numpy(dtype=float))
    prior = mh.class_prior(y[tr])
    x = mh.model_matrix(df, feature_cols)
    evalm = va | te

    models: dict[str, dict[str, Any]] = {}
    for name in mh.MODEL_NAMES:
        t0 = time.time()
        est = mh.fit_model(name, x.loc[tr], y[tr])
        proba = np.full((len(df), mh.N_LEVELS), np.nan)
        proba[evalm] = mh.full_proba(est, x.loc[evalm])
        alpha, alpha_scores = mh.choose_alpha(y[va], proba[va], prior)
        cut, cut_f1 = mh.tune_cut(y_alert[va], proba[va, mh.RED_LEVEL], mh.PROBA_CUT_GRID)
        pred = np.full(len(df), -1)
        pred[evalm] = mh.decide_level(proba[evalm], prior, alpha)
        alert = np.zeros(len(df), dtype=int)
        alert[evalm] = (proba[evalm, mh.RED_LEVEL] >= cut).astype(int)
        models[name] = {
            "estimator": est,
            "proba": proba,
            "pred": pred,
            "alert": alert,
            "alpha": alpha,
            "alpha_scores_val": alpha_scores,
            "cut": cut,
            "cut_val_f1": cut_f1,
            "fit_seconds": round(time.time() - t0, 1),
            "n_iter": int(getattr(est, "n_iter_", 0) or 0),
        }
        print(f"  [{mode} h={horizon}] {name}: fit+predict {models[name]['fit_seconds']}s, alpha={alpha}, cut={cut}", flush=True)

    val_scores = {}
    for name, m in models.items():
        val_scores[name] = mh.level_metrics(y[va], m["pred"][va], p_red=m["proba"][va, mh.RED_LEVEL], pred_alert=m["alert"][va])
    chosen = mh.choose_model(val_scores)

    baselines = mh.baseline_outputs(df)
    base_val = {}
    base_info = {}
    for name, b in baselines.items():
        grid = mh.PM_CUT_GRID if b.score_kind == "pm" else mh.PROBA_CUT_GRID
        cut, _ = mh.tune_cut(y_alert[va], b.alert_score[va], grid)
        alert = np.where(np.isfinite(b.alert_score), b.alert_score >= cut, False).astype(int)
        base_info[name] = {"output": b, "cut": cut, "alert": alert}
        base_val[name] = mh.level_metrics(y[va], b.pred_level[va], p_red=b.p_red[va], pred_alert=alert[va])
    best_level_baseline = mh.choose_best({k: v["macro_f1"] for k, v in base_val.items()}, mh.LEVEL_BASELINES)
    best_alert_baseline = mh.choose_best({k: v["alert_f1"] for k, v in base_val.items()}, mh.BINARY_BASELINES)

    selection = {
        "horizon_h": horizon,
        "mode": mode,
        "chosen_model": chosen,
        "decision_alpha": models[chosen]["alpha"],
        "alert_cut": models[chosen]["cut"],
        "best_level_baseline_val": best_level_baseline,
        "best_alert_baseline_val": best_alert_baseline,
        "baseline_alert_cuts": {k: v["cut"] for k, v in base_info.items()},
        "val_scores": {k: {m: v[m] for m in ("macro_f1", "kappa_qw", "f1_red", "alert_f1")} for k, v in val_scores.items()},
        "val_baselines": {k: {m: v[m] for m in ("macro_f1", "kappa_qw", "f1_red", "alert_f1")} for k, v in base_val.items()},
        "alpha_scores_val": {k: m["alpha_scores_val"] for k, m in models.items()},
        "fit_seconds": {k: m["fit_seconds"] for k, m in models.items()},
        "n_iter": {k: m["n_iter"] for k, m in models.items()},
        "rows": {"train": int(tr.sum()), "val": int(va.sum()), "test": int(te.sum())},
        "class_prior_train": [float(v) for v in prior],
        "selected_at_utc": _utc_now(),
    }

    out: dict[str, Any] = {"selection": selection, "models": models, "baselines": base_info, "metrics_rows": []}

    def _row(split_name: str, mask: np.ndarray, name: str, kind: str, pred, p_red, alert, extra: dict) -> dict:
        met = mh.level_metrics(y[mask], pred[mask], p_red=None if p_red is None else p_red[mask], pred_alert=alert[mask])
        return {
            "horizon_h": horizon,
            "mode": mode,
            "mode_label_vi": mh.MODE_LABEL_VI[mode],
            "split": split_name,
            "model": name,
            "kind": kind,
            **extra,
            **met,
            **mh.change_hour_scores(y[mask], pred[mask], current[mask]),
        }

    splits = [("val", va)] + ([("test", te)] if score_test else [])
    for split_name, mask in splits:
        for name, m in models.items():
            out["metrics_rows"].append(
                _row(
                    split_name,
                    mask,
                    name,
                    "model",
                    m["pred"],
                    m["proba"][:, mh.RED_LEVEL],
                    m["alert"],
                    {"chosen": name == chosen, "decision_alpha": m["alpha"], "alert_cut": m["cut"]},
                )
            )
        for name, info in base_info.items():
            b = info["output"]
            out["metrics_rows"].append(
                _row(
                    split_name,
                    mask,
                    name,
                    "baseline",
                    b.pred_level,
                    b.p_red,
                    info["alert"],
                    {
                        "chosen": False,
                        "best_level_baseline": name == best_level_baseline,
                        "best_alert_baseline": name == best_alert_baseline,
                        "decision_alpha": np.nan,
                        "alert_cut": info["cut"],
                    },
                )
            )
    if not score_test:
        return out

    # ---- test-only products (selection above is already fixed) ----
    cm_rows = []
    for name, pred in [(n, m["pred"]) for n, m in models.items()] + [(n, i["output"].pred_level) for n, i in base_info.items()]:
        for split_name, mask in (("val", va), ("test", te)):
            cm = mh.confusion(y[mask], pred[mask])
            for i in range(mh.N_LEVELS):
                for j in range(mh.N_LEVELS):
                    cm_rows.append(
                        {
                            "horizon_h": horizon,
                            "mode": mode,
                            "split": split_name,
                            "model": name,
                            "chosen": name == chosen,
                            "true_level": i,
                            "true_level_vi": mh.LEVEL_NAMES_VI[i],
                            "pred_level": j,
                            "pred_level_vi": mh.LEVEL_NAMES_VI[j],
                            "count": int(cm[i, j]),
                        }
                    )
    out["confusion_rows"] = cm_rows

    cal = []
    cal_sources = [(n, m["proba"][:, mh.RED_LEVEL]) for n, m in models.items()] + [("climatology", base_info["climatology"]["output"].p_red)]
    for name, p in cal_sources:
        for split_name, mask in (("val", va), ("test", te)):
            tab = mh.reliability_table(y_alert[mask], p[mask])
            tab.insert(0, "model", name)
            tab.insert(0, "split", split_name)
            tab.insert(0, "mode", mode)
            tab.insert(0, "horizon_h", horizon)
            tab["chosen"] = name == chosen
            tab["brier_red"] = mh.brier(y_alert[mask], p[mask])
            cal.append(tab)
    out["calibration"] = pd.concat(cal, ignore_index=True)

    # Always versus persistence (plan §5); also versus the val-best baseline when it differs.
    blocks = mh.block_ids(df.loc[te, "event_time_local"])
    boot = []
    for versus in dict.fromkeys(["persistence", best_level_baseline]):
        lvl = mh.bootstrap_level_deltas(blocks, y[te], models[chosen]["pred"][te], base_info[versus]["output"].pred_level[te])
        for metric, v in lvl.items():
            boot.append({"horizon_h": horizon, "mode": mode, "model": chosen, "versus": versus, "metric": metric, **v})
    for versus in dict.fromkeys(["persistence", best_alert_baseline]):
        gap = mh.bootstrap_f1_gap(blocks, y_alert[te], models[chosen]["alert"][te], base_info[versus]["alert"][te])
        boot.append(
            {
                "horizon_h": horizon,
                "mode": mode,
                "model": chosen,
                "versus": versus,
                "metric": "alert_f1",
                "delta": gap["gap"],
                "ci_lo": gap["ci_lo"],
                "ci_hi": gap["ci_hi"],
                "n_blocks": gap["n_blocks"],
            }
        )
    out["bootstrap_rows"] = boot
    return out


# ---------------------------------------------------------------------------
# Explanations
# ---------------------------------------------------------------------------
def build_explanations(
    df: pd.DataFrame,
    model: Any,
    feature_cols: tuple[str, ...],
    pred_level: np.ndarray,
    proba: np.ndarray,
    *,
    horizon: int,
    rows_mask: np.ndarray,
) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    groups = ex.feature_groups(feature_cols)
    explained = ex.explained_groups(groups)
    cand = np.flatnonzero(rows_mask)
    p_ge = proba[cand, 2] + proba[cand, mh.RED_LEVEL]
    pick = cand[ex.select_rows_to_explain(pred_level[cand], p_ge)]
    info = {
        "candidates_cam_or_red": int(len(cand[np.isin(pred_level[cand], ex.EXPLAIN_LEVELS)])),
        "explained": int(len(pick)),
        "cap": ex.MAX_EXPLAIN_ROWS_PER_HORIZON,
        "groups": list(explained),
        "sentinel_top_group": 0,
        "sentinel_point_named": 0,
    }
    train = df[df["split"].eq("train")]

    def predict(frame: pd.DataFrame) -> np.ndarray:
        return mh.full_proba(model, mh.model_matrix(frame, feature_cols))

    parts = []
    bg_rows = []
    sub = df.iloc[pick]
    t0 = time.time()
    for (station, season), grp in sub.groupby(["station_key", "season_code"], sort=True):
        bg = ex.sample_background(train, int(station), int(season), horizon=horizon)
        bg_rows.append(
            pd.DataFrame(
                {
                    "horizon_h": horizon,
                    "station_key": int(station),
                    "season_code": int(season),
                    "event_time_local": bg["event_time_local"].to_numpy(),
                }
            )
        )
        x = mh.model_matrix(grp, feature_cols)
        bgx = mh.model_matrix(bg, feature_cols)
        base_p, swapped = ex.group_contributions(predict, x, bgx, groups, explained=explained)
        pl = pred_level[grp.index.to_numpy()]
        leads, lead_info = ex.sentinel_leads(predict, x, bgx, groups, base_p, swapped, pl)
        info["sentinel_top_group"] += lead_info["top_sentinel"]
        info["sentinel_point_named"] += lead_info["named"]
        meta = grp.loc[:, ["station_key", "station_name", "event_time_local", "target_time_local"]]
        parts.append(
            ex.explanation_rows(
                meta,
                base_p,
                swapped,
                horizon=horizon,
                model_version=mh.MODEL_VERSION,
                pred_level=pl,
                sentinel_lead=leads,
            )
        )
    info["seconds"] = round(time.time() - t0, 1)
    expl = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    bgs = pd.concat(bg_rows, ignore_index=True) if bg_rows else pd.DataFrame()
    return expl, bgs, info


# ---------------------------------------------------------------------------
# Figures
# ---------------------------------------------------------------------------
def plot_confusion(cm_rows: pd.DataFrame, horizon: int, model: str, path: Path) -> None:
    sub = cm_rows[(cm_rows["horizon_h"] == horizon) & (cm_rows["mode"] == mh.MODE_CAUSAL) & (cm_rows["split"] == "test") & (cm_rows["model"] == model)]
    cm = sub.pivot(index="true_level", columns="pred_level", values="count").to_numpy(dtype=float)
    share = cm / cm.sum(axis=1, keepdims=True)
    fig, ax = plt.subplots(figsize=(4.6, 4.0))
    ax.imshow(share, cmap=SEQ_BLUES, vmin=0, vmax=1)
    for i in range(mh.N_LEVELS):
        for j in range(mh.N_LEVELS):
            color = "#ffffff" if share[i, j] > 0.55 else INK
            ax.text(j, i, f"{share[i, j]:.0%}\n{int(cm[i, j]):,}".replace(",", "."), ha="center", va="center", fontsize=8.5, color=color)
    ax.set_xticks(range(mh.N_LEVELS), mh.LEVEL_NAMES_VI)
    ax.set_yticks(range(mh.N_LEVELS), mh.LEVEL_NAMES_VI)
    ax.set_xlabel("Mức dự đoán")
    ax.set_ylabel("Mức thật")
    ax.tick_params(colors=INK2, labelsize=9)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title(f"Ma trận nhầm lẫn 4 mức, {horizon} giờ tới (test, theo hàng)\n{mh.MODEL_LABEL_VI[model]}, chế độ nhân quả", fontsize=10, color=INK)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_reliability(cal: pd.DataFrame, chosen: dict[tuple[int, str], str], path: Path) -> None:
    horizons = sorted(cal["horizon_h"].unique())
    fig, axes = plt.subplots(1, len(horizons), figsize=(4.2 * len(horizons), 4.0), sharey=True, squeeze=False)
    for ax, h in zip(axes[0], horizons):
        ax.plot([0, 1], [0, 1], color=AXIS, linewidth=1, linestyle=":", label="Hiệu chuẩn hoàn hảo")
        for mode, color, ls, label_suffix in (
            (mh.MODE_CAUSAL, C_MODEL, "-", ""),
            (mh.MODE_PERFECT_PROG, C_PP, "--", " (giả định)"),
        ):
            name = chosen.get((h, mode))
            if name is None:
                continue
            sub = cal[(cal["horizon_h"] == h) & (cal["mode"] == mode) & (cal["split"] == "test") & (cal["model"] == name) & (cal["n"] > 0)]
            if sub.empty:
                continue
            ax.plot(sub["mean_p"], sub["observed_rate"], marker="o", markersize=5, color=color, linestyle=ls, linewidth=2,
                    label=f"{mh.MODEL_LABEL_VI[name]}{label_suffix}, Brier {sub['brier_red'].iloc[0]:.3f}")
        clim = cal[(cal["horizon_h"] == h) & (cal["mode"] == mh.MODE_CAUSAL) & (cal["split"] == "test") & (cal["model"] == "climatology") & (cal["n"] > 0)]
        if not clim.empty:
            ax.plot(clim["mean_p"], clim["observed_rate"], marker="s", markersize=5, color=C_BASE, linewidth=2,
                    label=f"Khí hậu, Brier {clim['brier_red'].iloc[0]:.3f}")
        ax.set_xlim(0, 1)
        ax.set_ylim(0, 1)
        ax.set_xlabel("Xác suất Đỏ dự đoán (trung bình trong khoảng)")
        ax.set_title(f"{h} giờ tới", fontsize=10, color=INK)
        _style(ax)
        ax.legend(fontsize=7.5, frameon=False, loc="upper left")
    axes[0][0].set_ylabel("Tỉ lệ Đỏ thật")
    fig.suptitle("Đường hiệu chuẩn cho mức Đỏ (PM2.5 ≥ 115), tập test", fontsize=11, color=INK)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_macro_f1(metrics: pd.DataFrame, path: Path) -> None:
    test = metrics[metrics["split"] == "test"]
    horizons = sorted(test["horizon_h"].unique())
    fig, axes = plt.subplots(1, len(horizons), figsize=(4.6 * len(horizons), 3.8), sharex=True, squeeze=False)
    for ax, h in zip(axes[0], horizons):
        rows = []
        causal = test[(test["horizon_h"] == h) & (test["mode"] == mh.MODE_CAUSAL)]
        for _, r in causal[causal["kind"] == "baseline"].iterrows():
            rows.append((mh.BASELINE_LABEL_VI[r["model"]], r["macro_f1"], C_BASE if r.get("best_level_baseline") else C_OTHER, None))
        for _, r in causal[causal["kind"] == "model"].iterrows():
            rows.append((mh.MODEL_LABEL_VI[r["model"]] + (" (chọn)" if r["chosen"] else ""), r["macro_f1"], C_MODEL if r["chosen"] else "#84b9f3", None))
        pp = test[(test["horizon_h"] == h) & (test["mode"] == mh.MODE_PERFECT_PROG) & (test["kind"] == "model") & (test["chosen"] == True)]  # noqa: E712
        for _, r in pp.iterrows():
            rows.append((mh.MODEL_LABEL_VI[r["model"]] + " + thời tiết thật (giả định)", r["macro_f1"], C_PP, "//"))
        ys = np.arange(len(rows))
        for yv, (label, val, color, hatch) in zip(ys, rows):
            ax.barh(yv, val, color=color, height=0.62, hatch=hatch, edgecolor="#ffffff" if hatch is None else "#007a62", linewidth=0.0 if hatch is None else 0.6)
            ax.text(val + 0.01, yv, f"{val:.3f}", va="center", fontsize=8, color=INK)
        ax.set_yticks(ys, [r[0] for r in rows], fontsize=8)
        ax.set_xlim(0, 1)
        ax.set_xlabel("Macro-F1 (4 mức), test")
        ax.set_title(f"{h} giờ tới", fontsize=10, color=INK)
        _style(ax)
        ax.grid(axis="x", color=GRID, linewidth=0.8)
        ax.grid(axis="y", visible=False)
    fig.suptitle(
        "Macro-F1 4 mức trên test. Xanh đậm: mô hình chọn trên val; màu cam: mốc mạnh nhất trên val;\n"
        "thanh sọc: giả định có thời tiết thật tại t+h. Các thanh còn lại: chế độ nhân quả",
        fontsize=10,
        color=INK,
    )
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_explain_example(expl: pd.DataFrame, path: Path) -> dict[str, Any] | None:
    """Example rule (fixed): 24 h (or the largest horizon), predicted Đỏ, p_red closest
    to the median p_red of predicted-Đỏ hours; ties → earliest origin, lowest station_key."""
    if expl.empty:
        return None
    h = 24 if (expl["horizon_h"] == 24).any() else int(expl["horizon_h"].max())
    hours = expl[(expl["horizon_h"] == h) & (expl["pred_level"] == mh.RED_LEVEL)].drop_duplicates(["station_key", "event_time_local"])
    if hours.empty:
        hours = expl[expl["horizon_h"] == h].drop_duplicates(["station_key", "event_time_local"])
    med = hours["p_red"].median()
    hours = hours.assign(dist=(hours["p_red"] - med).abs()).sort_values(["dist", "event_time_local", "station_key"])
    pick = hours.iloc[0]
    sub = expl[(expl["horizon_h"] == h) & (expl["station_key"] == pick["station_key"]) & (expl["event_time_local"] == pick["event_time_local"])]
    sub = sub.sort_values("contribution_pp")
    fig, ax = plt.subplots(figsize=(7.6, 3.8))
    colors = [C_RED if v > 0 else C_MODEL for v in sub["contribution_pp"]]
    ax.barh(range(len(sub)), sub["contribution_pp"], color=colors, height=0.6)
    for yv, v in enumerate(sub["contribution_pp"]):
        ax.text(v + (0.6 if v >= 0 else -0.6), yv, f"{v:+.1f}", va="center", ha="left" if v >= 0 else "right", fontsize=8.5, color=INK)
    ax.set_yticks(range(len(sub)), sub["group_vi"], fontsize=8.5)
    ax.axvline(0, color=AXIS, linewidth=1)
    target_vi = "Đỏ" if pick["target"] == "p_red" else "từ Cam trở lên"
    ax.set_xlabel(f"Đóng góp vào khả năng báo {target_vi} (điểm %)")
    lim = max(5.0, float(sub["contribution_pp"].abs().max()) * 1.25)
    ax.set_xlim(-lim, lim)
    _style(ax)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.grid(axis="y", visible=False)
    ts = pd.Timestamp(pick["event_time_local"])
    fig.suptitle(
        f"Giải thích một giờ: trạm {pick['station_name']}, gốc {ts:%d/%m/%Y %H:%M}, báo {h} giờ tới\n"
        f"Dự đoán {pick['pred_level_vi']}, khả năng Đỏ {100 * pick['p_red']:.0f}%. "
        "Thanh đỏ: nhóm làm tăng khả năng; thanh xanh dương: làm giảm",
        fontsize=9.5,
        color=INK,
    )
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    top = sub.sort_values("rank").iloc[0]
    return {
        "rule": "horizon 24 h, predicted Đỏ, p_red closest to the median p_red of predicted-Đỏ test hours",
        "horizon_h": h,
        "station_name": str(pick["station_name"]),
        "event_time_local": str(pick["event_time_local"]),
        "p_red": float(pick["p_red"]),
        "summary_vi": str(top["summary_vi"]),
        "sentences_vi": sub.sort_values("rank")["sentence_vi"].tolist(),
    }


# ---------------------------------------------------------------------------
# The 24-hour strip: raw vs smoothed (chosen on validation)
# ---------------------------------------------------------------------------
STRIP_KEYS = ["station_key", "event_time_local"]


def evaluate_strip(
    strip_proba: dict[int, np.ndarray],
    strip_meta: dict[int, dict[str, Any]],
    label_rows: dict[int, pd.DataFrame],
    split_of_row: np.ndarray,
    *,
    score_test: bool,
) -> dict[str, Any]:
    """Score raw and smoothed strips per horizon on the labelled rows of that horizon.

    ``strip_proba[h]`` holds the chosen causal model's level probabilities on every val/test
    origin row (same row order for every h); ``label_rows[h]`` maps the labelled rows of
    horizon h to that order (column ``pos``).
    """
    smooth = mh.smooth_horizon_probas(strip_proba)
    hs = sorted(strip_proba)
    pred = {"raw": {}, "smoothed": {}}
    for h in hs:
        prior, alpha = strip_meta[h]["prior"], strip_meta[h]["alpha"]
        pred["raw"][h] = mh.decide_level(strip_proba[h], prior, alpha)
        pred["smoothed"][h] = mh.decide_level(smooth[h], prior, alpha)

    rows: list[dict] = []
    val_f1: dict[str, dict[int, float]] = {"raw": {}, "smoothed": {}}
    splits = ("val", "test") if score_test else ("val",)
    for h in hs:
        lab = label_rows[h]
        pos = lab["pos"].to_numpy()
        y = lab[mh.LEVEL_COL].to_numpy(dtype=int)
        cur = lab["current_level"].to_numpy(dtype=int)
        sp = lab["split"].to_numpy()
        for variant in mh.STRIP_VARIANTS:
            pl = pred[variant][h][pos]
            pr = (strip_proba[h] if variant == "raw" else smooth[h])[pos, mh.RED_LEVEL]
            for split_name in splits:
                m = sp == split_name
                met = mh.level_metrics(y[m], pl[m], p_red=pr[m])
                rows.append(
                    {
                        "horizon_h": h,
                        "split": split_name,
                        "variant": variant,
                        "model": strip_meta[h]["model"],
                        **{k: met[k] for k in ("n", "accuracy", "macro_f1", "kappa_qw", "f1_red", "brier_red")},
                        **mh.change_hour_scores(y[m], pl[m], cur[m]),
                    }
                )
                if split_name == "val":
                    val_f1[variant][h] = met["macro_f1"]
    display = mh.choose_strip_variant(val_f1)

    levels = {v: np.column_stack([pred[v][h] for h in hs]) for v in mh.STRIP_VARIANTS}
    switches = []
    for split_name in splits:
        m = split_of_row == split_name
        for v in mh.STRIP_VARIANTS:
            sw = mh.strip_switches(levels[v][m])
            switches.append(
                {
                    "split": split_name,
                    "variant": v,
                    "mean_switches_per_strip": float(sw.mean()),
                    "share_strips_with_3plus_switches": float((sw >= 3).mean()),
                    "n_strips": int(m.sum()),
                }
            )
    return {
        "smooth": smooth,
        "pred": pred,
        "rows": rows,
        "val_macro_f1": val_f1,
        "display": display,
        "switches": switches,
    }


def bootstrap_smoothed(
    strip: dict[str, Any],
    label_rows: dict[int, pd.DataFrame],
    model_of: dict[int, str],
) -> list[dict]:
    """Day-block CI of (smoothed strip − persistence) on test, same metrics as the raw model."""
    out = []
    for h, lab in sorted(label_rows.items()):
        te = lab["split"].eq("test").to_numpy()
        pos = lab["pos"].to_numpy()[te]
        y = lab[mh.LEVEL_COL].to_numpy(dtype=int)[te]
        cur = lab["current_level"].to_numpy(dtype=int)[te]
        blocks = mh.block_ids(lab.loc[te, "event_time_local"])
        lvl = mh.bootstrap_level_deltas(blocks, y, strip["pred"]["smoothed"][h][pos], cur)
        for metric, v in lvl.items():
            out.append({"horizon_h": h, "mode": "causal_smoothed", "model": model_of[h], "versus": "persistence", "metric": metric, **v})
    return out


def plot_strip_scores(metrics: pd.DataFrame, strip_rows: pd.DataFrame, display: str, path: Path) -> None:
    """Macro-F1 and accuracy on "giờ đổi mức" across horizons, test split."""
    test = metrics[(metrics["split"] == "test") & (metrics["mode"] == mh.MODE_CAUSAL)]
    model = test[(test["kind"] == "model") & (test["chosen"] == True)].sort_values("horizon_h")  # noqa: E712
    pers = test[test["model"] == "persistence"].sort_values("horizon_h")
    sm = strip_rows[(strip_rows["split"] == "test") & (strip_rows["variant"] == "smoothed")].sort_values("horizon_h")
    hs = model["horizon_h"].tolist()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.4, 3.9))
    ax1.plot(hs, model["macro_f1"], color=C_MODEL, marker="o", linewidth=2, label="Mô hình (thô)")
    ax1.plot(hs, sm["macro_f1"], color=C_MODEL, marker="o", linewidth=1.5, linestyle="--", alpha=0.7, label="Mô hình, làm mượt")
    ax1.plot(hs, pers["macro_f1"], color=C_BASE, marker="s", linewidth=2, label="Persistence")
    ax1.set_ylabel("Macro-F1 4 mức, test")
    ax1.set_ylim(0, 1)
    ax2.plot(hs, model["acc_change"], color=C_MODEL, marker="o", linewidth=2, label="Mô hình (thô)")
    ax2.plot(hs, sm["acc_change"], color=C_MODEL, marker="o", linewidth=1.5, linestyle="--", alpha=0.7, label="Mô hình, làm mượt")
    ax2.plot(hs, pers["acc_change"], color=C_BASE, marker="s", linewidth=2, label="Persistence (luôn 0)")
    ax2.set_ylabel("Tỉ lệ đúng ở giờ đổi mức, test")
    ax2.set_ylim(0, 1)
    for ax in (ax1, ax2):
        ax.set_xticks(hs, [f"+{h}" for h in hs])
        ax.set_xlabel("Tầm báo (giờ)")
        _style(ax)
        ax.legend(fontsize=8, frameon=False)
    fig.suptitle(f"Báo trước 4 mức cả ngày tới, tập test 07–12/2016 (web dùng bản {'làm mượt' if display == 'smoothed' else 'thô'}, chọn trên val)", fontsize=10.5, color=INK)
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def _float32(df: pd.DataFrame, decimals: int | None = None) -> pd.DataFrame:
    out = df.copy()
    for c in out.columns:
        if out[c].dtype == np.float64:
            out[c] = (out[c].round(decimals) if decimals is not None else out[c]).astype(np.float32)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--horizons", type=int, nargs="+", default=list(mh.MAIN_HORIZONS))
    ap.add_argument("--skip-perfect-prog", action="store_true", help="only the causal mode")
    ap.add_argument("--val-only", action="store_true", help="development: score validation only, write nothing")
    ap.add_argument("--feature-set", choices=mh.FEATURE_SETS, default=mh.FEATURE_SET_BASE,
                    help="base, or base + the H3a sentinel group (read at t)")
    ap.add_argument("--out", type=Path, default=None, help="artifact folder (default artifacts/classification_v3/horizons)")
    ap.add_argument("--models-dir", type=Path, default=None, help="model folder (default models/pm25_alert_v3_horizons)")
    args = ap.parse_args(argv)
    global OUT, FIG, MODELS
    if args.out is not None:
        OUT = (args.out if args.out.is_absolute() else ROOT / args.out).resolve()
        FIG = OUT / "figures"
    if args.models_dir is not None:
        MODELS = (args.models_dir if args.models_dir.is_absolute() else ROOT / args.models_dir).resolve()
    causal_feats = mh.causal_features(args.feature_set)
    pp_feats = (*causal_feats, *mh.FUTURE_WEATHER_FEATURES)
    print(f"feature set {args.feature_set}: {len(causal_feats)} causal columns; out {OUT}; models {MODELS}", flush=True)

    score_test = not args.val_only
    horizons = sorted(set(args.horizons))
    pp_horizons = [] if args.skip_perfect_prog else [h for h in horizons if h in mh.PERFECT_PROG_LEVEL_HORIZONS]
    t_start = time.time()
    base = mh.load_base_frame_from_root(ROOT, args.feature_set)
    weather = mh.load_hourly_weather(ROOT / mh.DEFAULT_INPUTS["raw_uci"]) if pp_horizons else None
    print(f"base frame {base.shape} in {time.time() - t_start:.1f}s", flush=True)

    # Every val/test origin row: the strip is scored on one shared row order.
    base_eval = base[base["split"].isin(["val", "test"])].reset_index(drop=True)
    base_pos = base_eval.loc[:, STRIP_KEYS].assign(pos=np.arange(len(base_eval)))

    metrics_rows: list[dict] = []
    cm_rows: list[dict] = []
    cal_frames: list[pd.DataFrame] = []
    boot_rows: list[dict] = []
    selections: list[dict] = []
    pred_frames: dict[int, pd.DataFrame] = {}
    expl_frames: dict[int, pd.DataFrame] = {}
    bg_frames: list[pd.DataFrame] = []
    expl_info: dict[str, Any] = {}
    model_files: dict[str, str] = {}
    strip_proba: dict[int, np.ndarray] = {}
    strip_meta: dict[int, dict[str, Any]] = {}
    label_rows: dict[int, pd.DataFrame] = {}

    if score_test:
        OUT.mkdir(parents=True, exist_ok=True)
        FIG.mkdir(parents=True, exist_ok=True)
        MODELS.mkdir(parents=True, exist_ok=True)

    for h in horizons:
        t_h = time.time()
        frame = mh.build_horizon_frame(base, h)
        modes = [mh.MODE_CAUSAL] + ([mh.MODE_PERFECT_PROG] if h in pp_horizons else [])
        for mode in modes:
            if mode == mh.MODE_CAUSAL:
                df, feats = frame, causal_feats
            else:
                df, feats = mh.add_perfect_prog_weather(frame, weather, h), pp_feats
            res = run_mode(df, feats, horizon=h, mode=mode, score_test=score_test)
            selections.append(res["selection"])
            metrics_rows.extend(res["metrics_rows"])
            sel = res["selection"]
            print(json.dumps({k: sel[k] for k in ("horizon_h", "mode", "chosen_model", "decision_alpha", "alert_cut", "best_level_baseline_val", "best_alert_baseline_val", "val_scores")}, ensure_ascii=False), flush=True)

            if mode == mh.MODE_CAUSAL:
                chosen = sel["chosen_model"]
                m = res["models"][chosen]
                ev = df["split"].isin(["val", "test"]).to_numpy()

                # Strip inputs: the chosen model on every val/test origin row (features ≤ t only).
                strip_proba[h] = mh.full_proba(m["estimator"], mh.model_matrix(base_eval, feats))
                strip_meta[h] = {"prior": np.asarray(sel["class_prior_train"]), "alpha": m["alpha"], "model": chosen}
                lab = df.loc[ev, [*STRIP_KEYS, "split", mh.LEVEL_COL, "pm25_ug_m3"]].merge(base_pos, on=STRIP_KEYS, how="left", validate="1:1")
                if lab["pos"].isna().any():
                    raise RuntimeError(f"h={h}: labelled rows missing from the shared strip rows")
                lab["pos"] = lab["pos"].astype(int)
                lab["current_level"] = mh.pm25_level(lab["pm25_ug_m3"].to_numpy(dtype=float))
                label_rows[h] = lab.drop(columns=["pm25_ug_m3"])
                # Same rows, same model → the strip's raw level equals the per-horizon decision.
                same = mh.decide_level(strip_proba[h][lab["pos"].to_numpy()], strip_meta[h]["prior"], m["alpha"])
                if not np.array_equal(same, m["pred"][ev]):
                    raise RuntimeError(f"h={h}: strip prediction differs from the horizon model's prediction")

                if args.val_only:
                    continue
                cm_rows.extend(res["confusion_rows"])
                cal_frames.append(res["calibration"])
                boot_rows.extend(res["bootstrap_rows"])
                p = m["proba"][ev]
                pred_frames[h] = pd.DataFrame(
                    {
                        "station_key": df.loc[ev, "station_key"].astype(int).to_numpy(),
                        "event_time_local": df.loc[ev, "event_time_local"].to_numpy(),
                        "target_time_local": df.loc[ev, "target_time_local"].to_numpy(),
                        "split": df.loc[ev, "split"].to_numpy(),
                        "horizon_h": h,
                        "model_version": mh.MODEL_VERSION,
                        "pm25_ug_m3": df.loc[ev, "pm25_ug_m3"].to_numpy(dtype=float),
                        "y_pm25_target": df.loc[ev, TARGET_PM25_COL].to_numpy(dtype=float),
                        "y_level": df.loc[ev, mh.LEVEL_COL].to_numpy(dtype=int),
                        "pred_level": m["pred"][ev].astype(int),
                        **{f"p_level_{k}": p[:, k].astype(np.float32) for k in range(mh.N_LEVELS)},
                        "y_alert": (df.loc[ev, mh.LEVEL_COL].to_numpy(dtype=int) == mh.RED_LEVEL).astype(int),
                        "pred_alert": m["alert"][ev].astype(int),
                        "p_red": p[:, mh.RED_LEVEL].astype(np.float32),
                    }
                )
                te = df["split"].eq("test").to_numpy()
                e, bgs, inf = build_explanations(df, m["estimator"], feats, m["pred"], m["proba"], horizon=h, rows_mask=te)
                expl_frames[h] = e
                bg_frames.append(bgs)
                expl_info[str(h)] = inf
                print(f"  explanations h={h}: {inf}", flush=True)

                mdir = MODELS / f"h{h}"
                mdir.mkdir(parents=True, exist_ok=True)
                joblib.dump(m["estimator"], mdir / "model.joblib", compress=3)
                meta = {
                    "model_version": mh.MODEL_VERSION,
                    "model_name": chosen,
                    "feature_set": args.feature_set,
                    "task": f"4-level PM2.5(t+{h}h) class (Xanh<35, Vàng 35–75, Cam 75–115, Đỏ≥115) + alert p(Đỏ)≥cut",
                    "horizon_hours": h,
                    "mode": mh.MODE_CAUSAL,
                    "level_edges": list(mh.LEVEL_EDGES),
                    "level_names_vi": list(mh.LEVEL_NAMES_VI),
                    "decision": "argmax of p_k / prior_k**alpha",
                    "decision_alpha": m["alpha"],
                    "class_prior_train": sel["class_prior_train"],
                    "alert_cut_p_red": m["cut"],
                    "feature_cols": list(feats),
                    "hyperparameters": mh.HISTGB_PARAMS if chosen == "hist_gradient_boosting" else mh.LOGREG_PARAMS,
                    "split": {
                        "train": {"start": ML_START, "end": TRAIN_END},
                        "val": {"start": VAL_START, "end": VAL_END},
                        "test": {"start": TEST_START, "end": TEST_END},
                        "label_inside_split": True,
                    },
                    "selection_rule": mh.MODEL_SELECTION_RULE,
                    "created_at_utc": _utc_now(),
                }
                (mdir / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                model_files[str(h)] = _rel(mdir / "model.joblib")
            else:
                if score_test:
                    cm_rows.extend(res["confusion_rows"])
                    cal_frames.append(res["calibration"])
                    boot_rows.extend(res["bootstrap_rows"])
                del df
            del res
            gc.collect()
        del frame
        gc.collect()
        print(f"h={h} done in {time.time() - t_h:.0f}s (total {time.time() - t_start:.0f}s)", flush=True)

    # ---- strip: raw vs smoothed, decided on validation (SMOOTHING_RULE) ----
    strip = evaluate_strip(strip_proba, strip_meta, label_rows, base_eval["split"].to_numpy(), score_test=score_test)
    strip_rows = pd.DataFrame(strip["rows"])
    print(strip_rows[strip_rows["split"] == "val"].to_string(index=False), flush=True)
    print(f"strip variant shown on the web (val rule): {strip['display']}", flush=True)
    print(pd.DataFrame(strip["switches"]).to_string(index=False), flush=True)

    if not score_test:
        print(f"val-only run done in {time.time() - t_start:.0f}s; nothing written", flush=True)
        return 0

    boot_rows.extend(bootstrap_smoothed(strip, label_rows, {h: strip_meta[h]["model"] for h in horizons}))

    metrics = pd.DataFrame(metrics_rows)
    metrics.to_csv(OUT / "metrics.csv", index=False)
    strip_rows.to_csv(OUT / "strip_smoothing.csv", index=False)
    cm_df = pd.DataFrame(cm_rows)
    cm_df.to_csv(OUT / "confusion_4x4.csv", index=False)
    cal = pd.concat(cal_frames, ignore_index=True)
    cal.to_csv(OUT / "calibration_red.csv", index=False)
    boot = pd.DataFrame(boot_rows)
    boot.to_csv(OUT / "bootstrap_test.csv", index=False)

    # Per-horizon files keep each artifact well under 20 MB.
    pred_dir, expl_dir = OUT / "predictions", OUT / "explanations_test"
    for d in (pred_dir, expl_dir):
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("h*.parquet"):
            old.unlink()
    for old in (OUT / "predictions_v3_horizons.parquet", OUT / "explanations_test.parquet"):
        if old.exists():
            old.unlink()
    for h in horizons:
        pf = pred_frames[h]
        pos = pf.loc[:, STRIP_KEYS].merge(base_pos, on=STRIP_KEYS, how="left", validate="1:1")["pos"].to_numpy(dtype=int)
        pf["pred_level_smooth"] = strip["pred"]["smoothed"][h][pos].astype(int)
        for k in range(mh.N_LEVELS):
            pf[f"ps_level_{k}"] = strip["smooth"][h][pos, k].astype(np.float32)
        pf.to_parquet(pred_dir / f"h{h:02d}.parquet", index=False, compression="zstd")
        _float32(expl_frames[h], 4).to_parquet(expl_dir / f"h{h:02d}.parquet", index=False, compression="zstd")
    pd.concat(bg_frames, ignore_index=True).to_csv(OUT / "explain_background.csv", index=False)

    chosen_map = {(s["horizon_h"], s["mode"]): s["chosen_model"] for s in selections}
    for old in FIG.glob("confusion_4x4_h*.png"):
        old.unlink()
    for h in horizons:
        plot_confusion(cm_df, h, chosen_map[(h, mh.MODE_CAUSAL)], FIG / f"confusion_4x4_h{h}.png")
    # The two older figures stay at the horizons that carry the perfect_prog reference.
    if pp_horizons:
        plot_reliability(cal[cal["horizon_h"].isin(pp_horizons)], chosen_map, FIG / "reliability_red.png")
        plot_macro_f1(metrics[metrics["horizon_h"].isin(pp_horizons)], FIG / "macro_f1_test.png")
    plot_strip_scores(metrics, strip_rows, strip["display"], FIG / "strip_by_horizon.png")
    example = plot_explain_example(pd.concat(list(expl_frames.values()), ignore_index=True), FIG / "explain_example.png")

    lock = {
        "model_version": mh.MODEL_VERSION,
        "created_at_utc": _utc_now(),
        "feature_set": args.feature_set,
        "feature_set_label_vi": mh.FEATURE_SET_LABEL_VI[args.feature_set],
        "n_causal_features": len(causal_feats),
        "sentinel": (
            {
                "group_vi": ex.GROUP_NAME_VI[ex.GROUP_SENTINEL],
                "rings": list(mh.SENTINEL_RINGS),
                "north_wind_threshold_m_s": mh.SENTINEL_NORTH_WIND_THRESHOLD_M_S,
                "n_columns": len(mh.SENTINEL_FEATURES),
                "join": "origin hour t (event_time_local); sentinel hours ≤ t only",
                "caveat": "Open-Meteo/ERA5 reanalysis assimilates a 12-h window, so the value at t is partly informed by later observations: gains are an upper bound for real time",
            }
            if args.feature_set == mh.FEATURE_SET_SENTINEL
            else None
        ),
        "horizons": horizons,
        "modes": {mh.MODE_CAUSAL: mh.MODE_LABEL_VI[mh.MODE_CAUSAL], mh.MODE_PERFECT_PROG: mh.MODE_LABEL_VI[mh.MODE_PERFECT_PROG]},
        "perfect_prog_level_horizons": pp_horizons,
        "modes_skipped": mh.MODE_SKIPPED,
        "rules": {
            "model_selection": mh.MODEL_SELECTION_RULE,
            "decision_alpha_grid": list(mh.DECISION_ALPHA_GRID),
            "proba_cut_grid": list(mh.PROBA_CUT_GRID),
            "pm_cut_grid": [mh.PM_CUT_GRID[0], mh.PM_CUT_GRID[-1], 5.0],
            "best_baseline": "max val macro_f1 (levels) / max val alert F1 (binary); ties → LEVEL_BASELINES order",
            "bootstrap": {
                "block_days": mh.BOOTSTRAP_BLOCK_DAYS,
                "reps": mh.BOOTSTRAP_REPS,
                "seed": mh.BOOTSTRAP_SEED,
                "versus": "persistence always; also the val-best baseline when it is not persistence",
            },
            "smoothing": mh.SMOOTHING_RULE,
            "change_hours": "level at t+h ≠ level of PM2.5(t); persistence scores 0 there by construction",
            "perfect_prog_noise": mh.PERFECT_PROG_NOISE,
            "explain": {
                "k": ex.EXPLAIN_K,
                "seed": ex.EXPLAIN_SEED,
                "levels": list(ex.EXPLAIN_LEVELS),
                "cap_per_horizon": ex.MAX_EXPLAIN_ROWS_PER_HORIZON,
                "explains": "the raw per-horizon model (before smoothing)",
                "groups": {g: ex.GROUP_NAME_VI[g] for g in ex.GROUP_ORDER},
            },
        },
        "selections": selections,
        "strip": {
            "display_variant": strip["display"],
            "val_macro_f1": {v: {str(h): f for h, f in d.items()} for v, d in strip["val_macro_f1"].items()},
            "val_macro_f1_mean": {v: float(np.mean(list(d.values()))) for v, d in strip["val_macro_f1"].items()},
            "switches": strip["switches"],
        },
        "explanations": expl_info,
        "explain_example": example,
        "model_files": model_files,
        "outputs": {
            "metrics": _rel(OUT / "metrics.csv"),
            "strip_smoothing": _rel(OUT / "strip_smoothing.csv"),
            "confusion": _rel(OUT / "confusion_4x4.csv"),
            "calibration": _rel(OUT / "calibration_red.csv"),
            "bootstrap": _rel(OUT / "bootstrap_test.csv"),
            "predictions": {str(h): _rel(pred_dir / f"h{h:02d}.parquet") for h in horizons},
            "explanations": {str(h): _rel(expl_dir / f"h{h:02d}.parquet") for h in horizons},
        },
        "runtime_seconds": round(time.time() - t_start, 1),
    }
    (OUT / "model_lock.json").write_text(json.dumps(lock, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    view = metrics[(metrics["split"] == "test")][["horizon_h", "mode", "model", "kind", "chosen", "macro_f1", "kappa_qw", "f1_red", "alert_f1", "acc_change"]]
    print(view.to_string(index=False), flush=True)
    print(boot.to_string(index=False), flush=True)
    print(json.dumps({"ok": True, "out": _rel(OUT), "runtime_s": lock["runtime_seconds"], "display": strip["display"]}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
