#!/usr/bin/env python3
"""Per-feature importance charts (every feature, not just groups) for the v3 models.

  h2   H2 flip model, switch hours: reads artifacts/classification_v3/flip/importance_features.csv
       (permutation per feature on validation, already computed by run_classification_flip.py).
  h3b  H3b episode end: computes permutation importance per feature on validation with the
       deployed bundle (models/pm25_episode_end_v3/bundle.joblib) and the cached rows of the last
       fit, same score and seed as the grouped importance, then writes importance_features.csv.

Bars are coloured by the feature's group (same names as the grouped charts). Validation only.

    python scripts/plot_feature_importance_v3.py --task all
"""

from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import textwrap
from pathlib import Path

import joblib
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.classification import episode_end as ee  # noqa: E402
from src.classification.importance import grouped_permutation_importance  # noqa: E402

FLIP = ROOT / "artifacts" / "classification_v3" / "flip"
EE = ROOT / "artifacts" / "classification_v3" / "episode_end"
INK, INK_2, GRID = "#191919", "#666666", "#e6e6e6"
# Categorical slots in fixed order (src/theme.ts SERIES), assigned by group order below.
SLOTS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"]

POLL = {"pm25": "PM2.5", "pm10": "PM10", "co": "CO", "no2": "NO₂"}
POINT = {"zjk": "Trương Gia Khẩu", "eh": "Erenhot"}
ERA = {
    "pressure_msl": "áp suất",
    "temperature_2m": "nhiệt độ",
    "dew_point_2m": "điểm sương",
    "relative_humidity_2m": "độ ẩm",
    "wind_speed_10m": "tốc độ gió",
    "wind_u": "gió hướng đông–tây",
    "wind_v": "gió hướng bắc–nam",
    "precipitation": "mưa",
    "boundary_layer_height": "độ cao lớp biên",
}
FIXED = {
    "hour": "Giờ trong ngày",
    "month": "Tháng",
    "day_of_week": "Thứ trong tuần",
    "season_code": "Mùa",
    "station_key": "Mã trạm",
    "cluster_id": "Cụm trạm",
    "hours_into_episode": "Số giờ đã vào đợt",
    "in_episode_flag": "Đang trong đợt",
    "hours_so_far": "Số giờ đợt đã kéo dài",
    "peak_so_far": "Đỉnh PM2.5 của đợt tới giờ",
    "drop_from_peak": "PM2.5 đã giảm từ đỉnh",
    "pm25_gap_to_threshold": "Khoảng cách PM2.5 tới 115",
    "neighbor_pm25_mean": "PM2.5 trạm lân cận (TB)",
    "neighbor_pm25_lag1": "PM2.5 trạm lân cận, 1 giờ trước",
    "neighbor_pm25_lag3": "PM2.5 trạm lân cận, 3 giờ trước",
    "spatial_gradient": "Chênh với trạm lân cận",
    "upwind_pm25": "PM2.5 trạm đầu gió",
    "upwind_pm25_lag1": "PM2.5 trạm đầu gió, 1 giờ trước",
    "upwind_minus_local": "Đầu gió trừ tại chỗ",
    "upwind_unavailable": "Không có trạm đầu gió",
    "upwind_weak_wind": "Gió yếu (không xác định đầu gió)",
    "temperature_c": "Nhiệt độ",
    "relative_humidity_pct": "Độ ẩm",
    "wind_speed_m_s": "Tốc độ gió",
    "wind_dir_sin": "Hướng gió (sin)",
    "wind_dir_cos": "Hướng gió (cos)",
    "wind_speed_mean_3h": "Tốc độ gió TB 3 giờ",
    "wind_north_change_3h": "Gió bắc tăng trong 3 giờ",
    "wind_north_change_6h": "Gió bắc tăng trong 6 giờ",
    "wind_dir_change_3h": "Đổi hướng gió trong 3 giờ",
    "wind_dir_change_6h": "Đổi hướng gió trong 6 giờ",
    "rh_change_3h": "Độ ẩm đổi trong 3 giờ",
    "rain_mm": "Mưa",
    "rain_sum_6h": "Mưa cộng 6 giờ",
    "city_n_ge_threshold": "Số trạm đang ≥ 115",
    "rg_near_nw_pressure_minus_bj": "Áp suất trạm gác gần − Bắc Kinh",
    "rg_near_nw_temperature_minus_bj": "Nhiệt độ trạm gác gần − Bắc Kinh",
    "rg_near_nw_north_wind_strong": "Gió bắc ở trạm gác gần",
    "rg_far_nw_pressure_minus_bj": "Áp suất trạm gác xa − Bắc Kinh",
    "rg_far_nw_temperature_minus_bj": "Nhiệt độ trạm gác xa − Bắc Kinh",
    "rg_far_nw_north_wind_strong": "Gió bắc ở trạm gác xa",
}
WEATHER = {"temperature_c": "Nhiệt độ", "relative_humidity_pct": "Độ ẩm", "wind_speed_m_s": "Tốc độ gió"}


def label_vi(f: str) -> str:
    if f in FIXED:
        return FIXED[f]
    m = re.fullmatch(r"rg_(zjk|eh)_(.+?)(?:_chg_(\d+)h)?", f)
    if m and m.group(2) in ERA:
        base = f"{POINT[m.group(1)]}: {ERA[m.group(2)]}"
        return f"{base} đổi {m.group(3)} giờ" if m.group(3) else base
    m = re.fullmatch(r"(pm25|pm10|co|no2)(?:_ug_m3)?(?:_(lag|roll_mean|delta)_(\d+))?(_missing)?", f)
    if m:
        name = POLL[m.group(1)]
        if m.group(4):
            return f"{name} thiếu số"
        if m.group(2) == "lag":
            return f"{name} {m.group(3)} giờ trước"
        if m.group(2) == "roll_mean":
            return f"{name} TB {m.group(3)} giờ"
        if m.group(2) == "delta":
            return f"{name} đổi trong {m.group(3)} giờ"
        return f"{name} hiện tại"
    m = re.fullmatch(r"(temperature_c|relative_humidity_pct|wind_speed_m_s)(_lag_1|_missing)", f)
    if m:
        return WEATHER[m.group(1)] + (" 1 giờ trước" if m.group(2) == "_lag_1" else " thiếu số")
    return f


def plot(df: pd.DataFrame, value_col: str, group_col: str, group_order: list[str], title: str, xlabel: str,
         note: str, path: Path, unit: str = "") -> None:
    d = df.sort_values(value_col, ascending=True).reset_index(drop=True)
    colors = {g: SLOTS[i % len(SLOTS)] for i, g in enumerate(group_order)}
    n = len(d)
    fig, ax = plt.subplots(figsize=(8.6, 0.22 * n + 1.6), dpi=170)
    y = np.arange(n)
    vals = d[value_col].to_numpy()
    ax.barh(y, np.clip(vals, 0, None), height=0.72, color=[colors[g] for g in d[group_col]])
    neg = vals < 0
    if neg.any():
        ax.barh(y[neg], vals[neg], height=0.72, color="#c8cdd3")
    for yy, v in zip(y, vals):
        ax.text(max(v, 0) + vals.max() * 0.01, yy, f"{v:.1f}{unit}", va="center", ha="left", fontsize=6.5, color=INK_2)
    ax.set_yticks(y, d["label"], fontsize=7.5)
    ax.tick_params(axis="y", length=0)
    ax.set_ylim(-0.7, n - 0.3)
    ax.set_xlim(min(0, vals.min() * 1.1), vals.max() * 1.12)
    ax.axvline(0, color=INK_2, linewidth=0.6)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.xaxis.grid(True, color=GRID, linewidth=0.7)
    ax.set_axisbelow(True)
    ax.set_xlabel(xlabel, color=INK_2, fontsize=8.5)
    present = [g for g in group_order if g in set(d[group_col])]
    ax.legend([Patch(color=colors[g]) for g in present], present, loc="lower right", fontsize=7.5, frameon=False,
              title="Nhóm", title_fontsize=8)
    height = fig.get_figheight()
    fig.text(0.01, 1 - 0.12 / height, title, fontsize=11.5, color=INK, ha="left", va="top")
    fig.text(0.01, 0.06 / height, textwrap.fill(note, 150), fontsize=6.8, color=INK_2, ha="left", va="bottom")
    fig.tight_layout(rect=(0, 0.42 / height, 1, 1 - 0.45 / height))
    fig.savefig(path)
    plt.close(fig)
    print(f"wrote {path.relative_to(ROOT)} ({n} features)")


def add_share(d: pd.DataFrame) -> pd.DataFrame:
    """Share of the summed positive drops, in %; a feature whose shuffle does not hurt gets 0.
    Same normalisation as the grouped charts (share_of_positive_drop), so the bars sum to 100."""
    pos = d["drop_mean"].clip(lower=0)
    d["share_pct"] = 100 * pos / pos.sum()
    return d


PCT_NOTE = ("Tỉ lệ = mức giảm khi xáo đặc trưng đó / tổng mức giảm của mọi đặc trưng (đặc trưng xáo vào không làm "
            "kém đi tính 0%), cộng lại 100%. Đặc trưng giống nhau bù cho nhau, nên tỉ lệ từng đặc trưng chỉ để xếp hạng. ")


def task_h2() -> None:
    d = pd.read_csv(FLIP / "importance_features.csv")
    d = d[d["model"] == "flip_switch_hours"].copy()
    d["label"] = d["feature"].map(label_vi)
    d["drop_pts"] = d["drop_mean"] * 100
    order = ["Mức bụi tại trạm", "Trạm lân cận + đầu gió", "Chất ô nhiễm khác", "Đà tăng giảm", "Thời tiết", "Lịch"]
    order += [g for g in d["group"].unique() if g not in order]
    plot(
        d, "drop_pts", "group", order,
        f"Cảnh báo đổi trạng thái: độ quan trọng của từng đặc trưng ({len(d)} đặc trưng)",
        f"F1 nhận ra giờ đổi giảm bao nhiêu điểm (gốc {d['baseline'].iloc[0] * 100:.0f} điểm) khi xáo trộn, không phải %",
        "Hoán vị từng đặc trưng trên đúng các giờ mô hình mới học, xáo trong cùng trạng thái hiện tại. "
        "Số âm (xám): xáo trộn không làm kém đi. Nguồn: flip/importance_features.csv",
        FLIP / "figures" / "importance_features_diem.png",
    )
    add_share(d)
    plot(
        d, "share_pct", "group", order,
        f"Cảnh báo đổi trạng thái (giờ tới): tỉ lệ quan trọng của từng đặc trưng ({len(d)} đặc trưng)",
        "% độ quan trọng (tập val 2016 H1, giờ đổi trạng thái)",
        PCT_NOTE + "Nguồn: flip/importance_features.csv",
        FLIP / "figures" / "importance_features.png", unit="%",
    )


def _load_episode_script():
    spec = importlib.util.spec_from_file_location("run_episode_end", ROOT / "scripts" / "run_episode_end.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def task_h3b(recompute: bool) -> None:
    out = EE / "importance_features.csv"
    if recompute or not out.is_file():
        run = _load_episode_script()
        bundle = joblib.load(run.BUNDLE)
        cols = list(bundle["feature_cols"])
        rows = pd.read_parquet(run.CACHE)
        missing = [c for c in cols if c not in rows.columns]
        if missing:
            raise SystemExit(f"cached rows lack {len(missing)} model columns (refit with the deployed feature set)")
        val = rows.loc[rows["split"] == "val"].reset_index(drop=True)
        g = bundle["censoring_curve"]
        x_val = ee.feature_frame(val, cols)

        def score_fn(x: pd.DataFrame) -> float:
            return -run.brier_mean_only(val, ee.predict_cdf(bundle["histgb"], x, cols), g)

        base_check = -score_fn(x_val)
        imp = grouped_permutation_importance(
            score_fn, x_val, {c: [c] for c in cols}, n_repeats=run.PERMUTATION_REPEATS, seed=run.PERMUTATION_SEED
        )
        feat_group = {c: grp for grp, cs in bundle["feature_groups"].items() for c in cs}
        imp = imp.rename(columns={"group": "feature"})
        imp["group"] = imp["feature"].map(feat_group)
        imp["group_vi"] = imp["group"].map(ee.GROUP_NAME_VI)
        imp["score"] = "minus mean IPCW Brier at 6/12/24 h (validation, each station episode weight 1)"
        imp["val_brier_mean"] = base_check
        imp.to_csv(out, index=False)
        print(f"wrote {out.relative_to(ROOT)} (val Brier {base_check:.4f})")
    d = pd.read_csv(out)
    d["label"] = d["feature"].map(label_vi)
    d["drop_x1000"] = d["drop_mean"] * 1000
    grouped = pd.read_csv(EE / "importance_groups.csv").sort_values("drop_mean", ascending=False)
    order = [g for g in grouped["group_vi"] if g in set(d["group_vi"])]
    plot(
        d, "drop_x1000", "group_vi", order,
        f"Khi nào đợt ô nhiễm kết thúc: độ quan trọng của từng đặc trưng ({len(d)} đặc trưng)",
        "Brier tăng thêm khi xáo trộn đặc trưng (×1000), tập validation",
        "Hoán vị từng đặc trưng (5 lần) với mô hình đang dùng. Các đặc trưng cùng nhóm thay thế được cho nhau, "
        "nên tổng từng đặc trưng nhỏ hơn mức của cả nhóm. Nguồn: episode_end/importance_features.csv",
        EE / "figures" / "importance_features_diem.png",
    )
    add_share(d)
    plot(
        d, "share_pct", "group_vi", order,
        f"Khi nào đợt ô nhiễm kết thúc: tỉ lệ quan trọng của từng đặc trưng ({len(d)} đặc trưng)",
        "% độ quan trọng (tập validation)",
        PCT_NOTE + "Nguồn: episode_end/importance_features.csv",
        EE / "figures" / "importance_features.png", unit="%",
    )


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--task", choices=("h2", "h3b", "all"), default="all")
    p.add_argument("--recompute", action="store_true", help="H3b: recompute even if the CSV exists")
    a = p.parse_args()
    if a.task in ("h2", "all"):
        task_h2()
    if a.task in ("h3b", "all"):
        task_h3b(a.recompute)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
