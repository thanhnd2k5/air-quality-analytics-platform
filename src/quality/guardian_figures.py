"""Slide figures for the guardian (every number read from artifacts/quality/...)."""

from __future__ import annotations

import pandas as pd

from src.quality import constants as C
from src.quality.severity import CRITICAL, GUARDIAN_OUT, LEVELS, NOTABLE, SEVERITY_PARQUET, WATCH

FIG_DIR = GUARDIAN_OUT / "figures"

# Project palette (dashboard/web/src/theme.ts)
CRIT = "#d03b3b"
SERIOUS = "#ec835a"
NEUTRAL = "#94a3b8"
BLUE = "#2a78d6"
ORANGE = "#eb6834"
INK = "#1f2937"
MUTED = "#6b7280"
LEVEL_COLOR = {CRITICAL: CRIT, NOTABLE: SERIOUS, WATCH: NEUTRAL}


def _pc(p) -> str:
    return f"{100 * float(p):.1f}%".replace(".", ",")


def _style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#cbd5e1")
    ax.tick_params(colors=MUTED, labelsize=9)
    ax.grid(axis="y", color="#e5e7eb", linewidth=0.8)
    ax.set_axisbelow(True)


def figure_case_timeline(path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt

    from src.quality.guardian_sim import SIM_SERIES

    s = pd.read_parquet(SIM_SERIES)
    s["event_time_local"] = pd.to_datetime(s["event_time_local"])
    lo, hi = pd.Timestamp("2016-12-20 06:00"), pd.Timestamp("2016-12-21 00:00")
    s = s[(s["event_time_local"] >= lo) & (s["event_time_local"] <= hi)]
    own = s[s["station_name"] == "Wanshouxigong"].sort_values("event_time_local")
    oth = s[s["station_name"] != "Wanshouxigong"].groupby("event_time_local")["real_observed"].agg(["min", "max"])
    notes = pd.read_parquet(GUARDIAN_OUT / "notifications.parquet")
    note = notes[(notes["station_name"] == "Wanshouxigong")
                 & (pd.to_datetime(notes["issued_at"]) == pd.Timestamp("2016-12-20 15:00"))].iloc[0]

    fig, ax = plt.subplots(figsize=(10, 4.8), dpi=150)
    _style(ax)
    ax.fill_between(oth.index, oth["min"], oth["max"], color=NEUTRAL, alpha=0.22, linewidth=0,
                    label="11 trạm khác (thấp nhất – cao nhất)")
    ax.plot(own["event_time_local"], own["real_virtual"], color=INK, linestyle="--", linewidth=1.6, label="Trạm ảo")
    ax.plot(own["event_time_local"], own["real_observed"], color=BLUE, linewidth=2, label="Số đo Wanshouxigong")
    flag = own[own["real_alarm"]]
    ax.scatter(flag["event_time_local"], flag["real_observed"], s=70, color=CRIT, edgecolor="white", linewidth=2,
               zorder=5, label="Giờ bị gắn cờ")
    ax.scatter(flag["event_time_local"], flag["real_used"], s=80, marker="D", color=ORANGE, edgecolor="white",
               linewidth=2, zorder=6, label="Số cảnh báo dùng")
    ax.axhline(115, color=MUTED, linestyle=":", linewidth=1)
    ax.text(hi, 118, "ngưỡng 115", color=MUTED, fontsize=8, ha="right", va="bottom")
    t = pd.Timestamp(note["issued_at"])
    msg = (f"{t:%H}:00 — Người gác báo [{note['severity']}]\n"
           f"Số đo {note['observed_pm25']:.0f} → dùng {note['pm25_used']:.0f} µg/m³\n"
           f"Khả năng vượt 115 giờ tới: {_pc(note['p_raw'])} → {_pc(note['p_sub'])}\n"
           f"Việc nên làm: {note['action']}")
    ax.annotate(msg, xy=(t, float(note["observed_pm25"])), xytext=(pd.Timestamp("2016-12-20 17:30"), 60),
                fontsize=9, color=INK, va="bottom",
                bbox={"boxstyle": "round,pad=0.5", "fc": "white", "ec": SERIOUS, "lw": 1.2},
                arrowprops={"arrowstyle": "-", "color": SERIOUS, "lw": 1.2})
    ax.set_ylim(0, max(float(oth["max"].max()), float(own["real_observed"].max())) * 1.08)
    ax.set_ylabel("PM2.5 (µg/m³)", color=MUTED, fontsize=9)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:00\n%d/%m"))
    ax.set_title("Wanshouxigong ngày 20/12/2016: số đo, trạm ảo và thông báo của người gác",
                 loc="left", fontsize=12, color=INK)
    ax.legend(loc="upper left", fontsize=8, frameon=False, ncol=3)
    fig.text(0.01, 0.01, "Nguồn: artifacts/quality/guardian/simulation_series.parquet (cột real_*), notifications.parquet",
             fontsize=7, color=MUTED)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def figure_severity_counts(path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sev = pd.read_parquet(SEVERITY_PARQUET, columns=["severity", "year", "station_name"])
    counts = sev["severity"].value_counts().reindex(LEVELS).fillna(0).astype(int)
    by_year = sev.groupby(["year", "severity"]).size().unstack(fill_value=0).reindex(columns=LEVELS, fill_value=0)

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10, 4), dpi=150, gridspec_kw={"width_ratios": [1, 1.4]})
    for ax in (a1, a2):
        _style(ax)
    bars = a1.bar(range(len(LEVELS)), counts.values, color=[LEVEL_COLOR[lv] for lv in LEVELS], width=0.6)
    for b, v in zip(bars, counts.values):
        a1.text(b.get_x() + b.get_width() / 2, v, f"{v:,}".replace(",", "."), ha="center", va="bottom",
                fontsize=10, color=INK)
    a1.set_xticks(range(len(LEVELS)), LEVELS, fontsize=9, color=INK)
    total = f"{int(counts.sum()):,}".replace(",", ".")
    a1.set_title(f"Giờ bị gắn cờ theo mức ({total} giờ, 2013–2016)",
                 loc="left", fontsize=11, color=INK)
    years = by_year.index.tolist()
    width = 0.38
    for i, lv in enumerate((CRITICAL, NOTABLE)):
        xs = [k + (i - 0.5) * width for k in range(len(years))]
        bb = a2.bar(xs, by_year[lv].values, width=width - 0.04, color=LEVEL_COLOR[lv], label=lv)
        for b, v in zip(bb, by_year[lv].values):
            a2.text(b.get_x() + b.get_width() / 2, v, str(int(v)), ha="center", va="bottom", fontsize=8, color=INK)
    a2.set_xticks(range(len(years)), [str(y) for y in years], fontsize=9, color=INK)
    a2.set_title("Hai mức cao theo năm (số giờ)", loc="left", fontsize=11, color=INK)
    a2.legend(frameon=False, fontsize=9)
    fig.text(0.01, 0.01, "Mức: Nghiêm trọng = đổi quyết định cảnh báo 0,5; Đáng chú ý = xác suất chênh ≥ 0,2. "
             "Nguồn: artifacts/quality/guardian/severity.parquet", fontsize=7, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def figure_h1_recall(path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    res = pd.read_csv(C.OUT / "injection_results.csv")
    res = res[(res["mode"] == "causal") & res["fault_type"].isin(["DROP", "SPIKE", "STUCK", "DRIFT", "NOISE"])]
    names = {"DROP": "Tụt về 3", "SPIKE": "Nhảy ×3–5", "STUCK": "Đứng số", "DRIFT": "Lệch dần", "NOISE": "Nhiễu (chưa thiết kế)"}
    res = res.set_index("fault_type").loc[["DROP", "SPIKE", "STUCK", "DRIFT", "NOISE"]]
    fig, ax = plt.subplots(figsize=(8, 3.8), dpi=150)
    _style(ax)
    vals = 100 * res["episode_recall"].to_numpy()
    bars = ax.bar(range(len(res)), vals, color=BLUE, width=0.6)
    for b, v, n, d in zip(bars, vals, res["episodes"], res["detected"]):
        ax.text(b.get_x() + b.get_width() / 2, v + 1, f"{v:.0f}%\n({int(d)}/{int(n)})".replace(".", ","),
                ha="center", va="bottom", fontsize=8, color=INK)
    ax.set_xticks(range(len(res)), [names[k] for k in res.index], fontsize=9, color=INK)
    ax.set_ylim(0, 110)
    ax.set_ylabel("Tỉ lệ đợt lỗi bắt được (%)", color=MUTED, fontsize=9)
    ax.set_title("Người gác (H1, chế độ tức thời): đợt lỗi tiêm vào bị bắt, theo loại lỗi",
                 loc="left", fontsize=11, color=INK)
    fig.text(0.01, 0.01, "20 lần tiêm trên nửa cuối 2016. Nguồn: artifacts/quality/injection_results.csv",
             fontsize=7, color=MUTED)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path)
    plt.close(fig)


def run_figures(log) -> None:
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    figure_case_timeline(FIG_DIR / "case_20161220_guardian.png")
    figure_severity_counts(FIG_DIR / "severity_counts.png")
    figure_h1_recall(FIG_DIR / "h1_recall_by_fault.png")
    log(f"figures written to {FIG_DIR}")
