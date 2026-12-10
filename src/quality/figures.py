"""Figures for H1 (Vietnamese labels). Matplotlib, Agg backend."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from src.quality.detectors import alarm_union  # noqa: E402

BLUE = "#257de0"
ORANGE = "#f47230"
GREY = "#b4b4b4"
INK = "#191919"
INK2 = "#666666"
SEQ = "Blues"

FAULT_VI = {
    "DROP": "Tụt về 3",
    "SPIKE": "Nhảy ×3–5",
    "STUCK": "Đứng số",
    "DRIFT": "Lệch dần",
    "NOISE": "Nhiễu ×3 (chưa thiết kế)",
}


def _style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.spines["left"].set_color(INK2)
    ax.spines["bottom"].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=8)
    ax.grid(axis="y", color="#e6e6e6", linewidth=0.6)
    ax.set_axisbelow(True)


def figure_case(scored, masks, path: Path, *, station: str = "Wanshouxigong",
                start: str = "2016-12-19 12:00:00", end: str = "2016-12-21 12:00:00") -> None:
    a = scored.arrays
    j = a.station_names.index(station)
    sel = (a.times >= pd.Timestamp(start)) & (a.times <= pd.Timestamp(end))
    t = a.times[sel]
    fig, ax = plt.subplots(figsize=(8.0, 4.2))
    for k, name in enumerate(a.station_names):
        if k == j:
            continue
        ax.plot(t, a.pm[sel, k], color=GREY, linewidth=0.8, label="11 trạm còn lại" if k == (0 if j else 1) else None)
    ax.plot(t, scored.virtual[sel, j], color=ORANGE, linewidth=2, linestyle="--", label="Trạm ảo (ước lượng từ 11 trạm khác)")
    ax.plot(t, a.pm[sel, j], color=BLUE, linewidth=2, label=f"{station}: số đo")
    flag = alarm_union(masks["causal"])[sel, j]
    if flag.any():
        ax.scatter(t[flag], a.pm[sel, j][flag], s=70, facecolors="none", edgecolors=INK, linewidths=1.6, zorder=5,
                   label="Giờ bị gắn cờ (bản causal)")
    ax.axhline(115, color=INK2, linewidth=0.8, linestyle=":")
    ax.text(t[0], 118, "ngưỡng cảnh báo 115", fontsize=7, color=INK2, va="bottom")
    ax.set_ylabel("PM2.5 (µg/m³)", fontsize=9, color=INK)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d/%m %H:%M"))
    ax.set_title(f"{station}, 19–21/12/2016: số đo, trạm ảo và 11 trạm khác", fontsize=10, color=INK, loc="left")
    _style(ax)
    ax.legend(fontsize=7, frameon=False, loc="upper left")
    fig.text(0.01, 0.01, "Trạm ảo chỉ đọc PM2.5 của các trạm khác tại t và t−1, thời tiết tại t; không đọc số của chính trạm.",
             fontsize=7, color=INK2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_flags_station_year(summary: pd.DataFrame, path: Path) -> None:
    """Causal SPIKE_DROP + SPIKE_UP + STUCK episodes per station x year (DRIFT left out)."""
    frame = summary.copy()
    frame["value"] = (frame["causal_SPIKE_DROP_episodes"] + frame["causal_SPIKE_UP_episodes"]
                      + frame["causal_STUCK_episodes"])
    piv = frame.pivot(index="station_name", columns="year", values="value").sort_index()
    fig, ax = plt.subplots(figsize=(6.0, 4.8))
    im = ax.imshow(piv.to_numpy(dtype=float), cmap=SEQ, aspect="auto")
    vmax = float(np.nanmax(piv.to_numpy(dtype=float))) or 1.0
    for i in range(piv.shape[0]):
        for k in range(piv.shape[1]):
            v = piv.iat[i, k]
            ax.text(k, i, f"{int(v)}", ha="center", va="center", fontsize=8,
                    color="white" if v > 0.55 * vmax else INK)
    ax.set_xticks(range(piv.shape[1]), [str(c) for c in piv.columns], fontsize=8)
    ax.set_yticks(range(piv.shape[0]), piv.index, fontsize=8)
    ax.set_title("Số đợt báo động Tụt/nhảy + Đứng số (bản causal) theo trạm × năm", fontsize=10, loc="left", color=INK)
    fig.colorbar(im, ax=ax, fraction=0.04).ax.tick_params(labelsize=7)
    fig.text(0.01, 0.035, "2013–2015: trạm ảo ngoài mẫu (bỏ ra một năm khi fit); 2016: trạm ảo đã khóa. 2013 chỉ từ tháng 3.",
             fontsize=7, color=INK2)
    fig.text(0.01, 0.008, "Không gồm Lệch dần (xem decision note). Dữ liệu thật, không tiêm lỗi.", fontsize=7, color=INK2)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_injection_recall(results: pd.DataFrame, path: Path) -> None:
    r = results[(results["mode"] == "causal") & results["fault_type"].isin(list(FAULT_VI))].set_index("fault_type")
    r = r.reindex(list(FAULT_VI))
    fig, ax = plt.subplots(figsize=(6.4, 3.4))
    y = np.arange(len(r))
    ax.barh(y, r["episode_recall"], color=BLUE, height=0.55)
    ax.scatter(r["chance_hit_rate"], y, marker="|", s=200, color=INK, zorder=4)
    for i, (rec, n, d) in enumerate(zip(r["episode_recall"], r["episodes"], r["delay_median_h"])):
        delay = "" if not np.isfinite(d) else f", trễ trung vị {d:.0f} h"
        ax.text(min(rec, 1.0) + 0.01, i, f"{rec:.0%} (n={n}{delay})", va="center", fontsize=7, color=INK)
    ax.set_yticks(y, [FAULT_VI[f] for f in r.index], fontsize=8)
    ax.invert_yaxis()
    ax.set_xlim(0, 1.35)
    ax.set_xticks([0, 0.25, 0.5, 0.75, 1.0], ["0%", "25%", "50%", "75%", "100%"])
    ax.set_xlabel("Tỉ lệ đợt lỗi bị bắt (bản causal)", fontsize=8, color=INK)
    ax.set_title("Lỗi tiêm vào test 2016 H2: tỉ lệ đợt bị bắt theo kiểu lỗi", fontsize=10, loc="left", color=INK)
    _style(ax)
    ax.grid(axis="x", color="#e6e6e6", linewidth=0.6)
    fig.text(0.01, 0.01, "Vạch đen: tỉ lệ cửa sổ lỗi mà dữ liệu sạch đã có cờ sẵn (trùng ngẫu nhiên). 20 lần tiêm, mỗi lần ~1% trạm × giờ.",
             fontsize=7, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def figure_downstream(downstream: pd.DataFrame, path: Path) -> None:
    d = downstream[(downstream["scenario"] == "injected_test") & (downstream["subset"] == "affected_rows")]
    order = [("old_locked", "clean_reference", "Mô hình cũ, đầu vào sạch"),
             ("old_locked", "corrupted", "(A) Mô hình cũ, đầu vào hỏng"),
             ("old_locked", "substituted", "(B) Mô hình cũ, đã thay số"),
             ("h2_flip", "clean_reference", "Mô hình H2, đầu vào sạch"),
             ("h2_flip", "corrupted", "Mô hình H2, đầu vào hỏng"),
             ("h2_flip", "substituted", "(C) Mô hình H2, đã thay số")]
    labels, vals = [], []
    for model, inp, label in order:
        row = d[(d["model"] == model) & (d["input"] == inp)]
        if len(row) and "pooled_f1" in row.columns and np.isfinite(row["pooled_f1"].iloc[0]):
            labels.append(label)
            vals.append(float(row["pooled_f1"].iloc[0]))
    if not vals:
        return
    n = int(d["pooled_n"].dropna().iloc[0]) if "pooled_n" in d.columns and d["pooled_n"].notna().any() else 0
    fig, ax = plt.subplots(figsize=(6.4, 0.45 * len(vals) + 1.4))
    y = np.arange(len(vals))
    colors = [GREY if "sạch" in lab else BLUE for lab in labels]
    ax.hlines(y, 0.75, vals, color="#e6e6e6", linewidth=1.0)
    ax.scatter(vals, y, s=64, color=colors, zorder=3)
    for i, v in enumerate(vals):
        ax.text(v + 0.004, i, f"{v:.3f}", va="center", fontsize=8, color=INK)
    ax.set_yticks(y, labels, fontsize=8)
    ax.invert_yaxis()
    lo = 0.75
    ax.set_xlim(lo, 1.0)
    ax.set_xlabel("F1 cảnh báo t+1 (nhãn gốc, không bị tiêm lỗi)", fontsize=8, color=INK)
    ax.set_title("F1 trên các dòng test mà lỗi tiêm làm đổi đầu vào", fontsize=10, loc="left", color=INK)
    _style(ax)
    ax.grid(axis="x", color="#e6e6e6", linewidth=0.6)
    ax.grid(axis="y", visible=False)
    fig.text(0.01, 0.01, f"Gộp 20 lần tiêm, n = {n:,} dòng gốc. Trục ngang từ {lo:.2f}. Xám: đầu vào sạch (mốc so sánh).".replace(",", "."),
             fontsize=7, color=INK2)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)
