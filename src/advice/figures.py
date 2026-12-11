"""Slide figure for the per-group advice: what each group's cut-off costs (test, 2016 H2)."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

from src.advice.constants import GROUPS, HORIZONS  # noqa: E402

INK = "#0f172a"
INK2 = "#475569"
GRID = "#e9eef4"
# theme.ts SERIES in fixed order (validated palette): blue, orange, aqua.
COLORS = ["#2a78d6", "#eb6834", "#1baf7a"]


def _style(ax) -> None:
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#cbd5e1")
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(color=GRID, linewidth=0.7)
    ax.set_axisbelow(True)


def _lines() -> list[tuple[str, list[str], float | None]]:
    """One line per distinct definition: Trẻ em and Người cao tuổi share band and target."""
    out: list[tuple[str, list[str], float | None]] = []
    seen: dict[tuple, int] = {}
    for g in GROUPS:
        sig = (g.unsafe_min_level, g.rule, g.recall_target)
        if sig in seen:
            label, keys, t = out[seen[sig]]
            out[seen[sig]] = (f"{label} / {g.label_vi}", [*keys, g.key], t)
        else:
            seen[sig] = len(out)
            out.append((g.label_vi, [g.key], g.recall_target))
    return out


def figure_tradeoff(test: pd.DataFrame, path: Path) -> None:
    """Two panels against the horizon: recall (with each group's validation target) and false alarms."""
    fig, axes = plt.subplots(1, 2, figsize=(11, 5.0), dpi=160, sharex=True)
    hs = [str(h) for h in HORIZONS]
    panels = (
        ("recall", "Bắt được giờ không an toàn (recall, %)"),
        ("false_alarm_rate", "Báo nhầm: % giờ an toàn bị báo không an toàn"),
    )
    for ax, (metric, title) in zip(axes, panels):
        _style(ax)
        for i, (label, keys, target) in enumerate(_lines()):
            sel = test[(test["group"] == keys[0]) & (test["scope"] == "all_rows") & (test["method"] == "model")
                       & (test["metric"] == metric)].set_index("horizon_h")
            y = [sel.loc[h, "point"] * 100 for h in hs]
            lo = [sel.loc[h, "ci_lo"] * 100 for h in hs]
            hi = [sel.loc[h, "ci_hi"] * 100 for h in hs]
            c = COLORS[i]
            ax.fill_between(HORIZONS, lo, hi, color=c, alpha=0.12, lw=0)
            ax.plot(HORIZONS, y, color=c, lw=2, marker="o", ms=5, markeredgecolor="white", markeredgewidth=1.2)
            ax.annotate(label, (HORIZONS[-1], y[-1]), xytext=(6, 0), textcoords="offset points", fontsize=9,
                        color=INK, va="center")
            if metric == "recall" and target is not None:
                ax.axhline(target * 100, color=c, lw=1, ls=(0, (4, 3)))
        ax.set_title(title, loc="left", fontsize=10, color=INK)
        ax.set_xticks(list(HORIZONS))
        ax.set_xticklabels([f"+{h}" for h in HORIZONS])
        ax.set_xlabel("Tầm báo (giờ sau giờ ra quyết định)", color=INK2, fontsize=9)
        ax.set_xlim(2, 33)
    axes[0].text(2.3, 51.5, "nét đứt: mục tiêu recall đặt trên validation (90%, 95%)", fontsize=8, color=INK2)
    axes[1].set_ylim(bottom=0)
    fig.suptitle(
        "Lời khuyên theo nhóm: nhóm nhạy cảm bắt được nhiều giờ xấu hơn, đổi lại báo nhầm nhiều hơn\n"
        "Tập kiểm tra 07–12/2016, mọi giờ gốc; dải mờ: KTC 95% (bootstrap khối 5 ngày). Trẻ em và người cao tuổi cùng định nghĩa.",
        x=0.01, ha="left", fontsize=10.5, color=INK,
    )
    fig.tight_layout(rect=(0, 0, 1, 0.93))
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, facecolor="white")
    plt.close(fig)


def run_figures(out: Path, log: Callable[[str], None]) -> None:
    test = pd.read_csv(out / "test_metrics.csv", dtype={"horizon_h": str})
    figure_tradeoff(test, out / "figures" / "tradeoff_by_group.png")
    log("figure: figures/tradeoff_by_group.png")
