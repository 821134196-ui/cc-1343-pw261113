"""根据 results/sim_results.json 与 seed_sweep.json 出图。

遵循 dataviz 规范：校验过的分类色、2px 线、发丝网格、图例 + 端点直标、
浅色 surface #fcfcfb；状态语义（故障/限写）用中性灰阴影而非状态色堆叠。
"""
from __future__ import annotations

import json
import os
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

# ---- 校验通过的调色板（light 模式）----
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, VIOLET = (
    "#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#6250d6")
RED = "#e34948"
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
IDLE_GRAY = "#c3c2b7"
BLOCK_COLOR = YELLOW
DEAD_COLOR = RED

plt.rcParams.update({
    "font.family": "sans-serif",
    "font.sans-serif": ["DejaVu Sans"],
    "font.size": 10,
    "axes.edgecolor": "#c3c2b7",
    "axes.labelcolor": INK2,
    "axes.titlecolor": INK,
    "xtick.color": MUTED,
    "ytick.color": MUTED,
    "axes.grid": True,
    "grid.color": GRID,
    "grid.linewidth": 0.8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "figure.facecolor": SURFACE,
    "axes.facecolor": SURFACE,
    "savefig.facecolor": SURFACE,
})

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RES = os.path.join(ROOT, "results")
FIG = os.path.join(RES, "figures")
STAGING_CAP = 40
HI = 32
THROTTLES = [(800, 1600), (2200, 2700)]
FAILURES = [(700, 1, 1300), (1500, 5, 2150), (2500, 2, 3100)]


def load():
    with open(os.path.join(RES, "sim_results.json")) as f:
        sim = json.load(f)
    with open(os.path.join(RES, "seed_sweep.json")) as f:
        sweep = json.load(f)
    return sim, sweep


def shade_events(ax, ymax):
    for s, e in THROTTLES:
        ax.axvspan(s, e, color=MUTED, alpha=0.13, lw=0, zorder=0)
    for t, node, ret in FAILURES:
        ax.axvline(t, color=INK2, lw=0.9, ls=(0, (3, 3)), alpha=0.55, zorder=1)
        ax.plot(t, ymax * 0.03, marker="v", color=INK2, ms=7, zorder=3)


def end_label(ax, x, y, text, color):
    ax.annotate(f" {text}", xy=(x, y), xytext=(6, 0),
                textcoords="offset points", va="center",
                color=color, fontsize=9, fontweight="bold", clip_on=False)


def rolling(vals, w=30):
    """居中滚动平均，窗口 w 拍；边界收缩窗口，保持等长。"""
    out = []
    n = len(vals)
    half = w // 2
    for i in range(n):
        lo, hi = max(0, i - half), min(n, i + half + 1)
        out.append(sum(vals[lo:hi]) / (hi - lo))
    return out


def fig_timeline(sim):
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(11, 7.2), sharex=True)
    colors = {"fixed": BLUE, "dynamic": ORANGE}
    labels = {"fixed": "fixed pools", "dynamic": "dynamic borrowing"}

    for pol in ("fixed", "dynamic"):
        rows = sim[pol]["series"]["rows"]
        t = [r["t"] for r in rows]
        ax1.plot(t, [r["staging"] for r in rows], lw=2,
                 color=colors[pol], label=labels[pol])
        ax2.plot(t, [r["done"] for r in rows], lw=2,
                 color=colors[pol], label=labels[pol])
        mk = sim[pol]["summary"]["makespan"]
        ax2.axvline(mk, color=colors[pol], lw=1.2, ls="--", alpha=0.7)
        ax2.annotate(f"{labels[pol]}\n{int(mk)}s", xy=(mk, 1380),
                     xytext=(7, 0), textcoords="offset points",
                     color=colors[pol], fontsize=8.5, va="top", ha="left")

    ax1.axhline(STAGING_CAP, color=RED, lw=1.3, ls="--", alpha=0.85)
    ax1.text(60, STAGING_CAP + 0.6, "staging cap = 40", color=RED, fontsize=8.5)
    ax1.axhline(HI, color=MUTED, lw=1.1, ls=":")
    ax1.text(60, HI + 0.6, "high-water mark = 32", color=MUTED, fontsize=8.5)
    shade_events(ax1, STAGING_CAP)
    ax1.set_ylim(0, 44)
    ax1.set_ylabel("staged items")
    ax1.set_title("Staging occupancy under write throttling and node losses", loc="left", fontweight="bold")

    shade_events(ax2, 1)
    ax2.set_ylabel("completed jobs")
    ax2.set_xlabel("simulation time (s)")
    ax2.set_title("Cumulative completions", loc="left", fontweight="bold")
    ax2.set_ylim(-60, 1480)
    ax2.legend(frameon=False, loc="upper left")

    # 图例补充：灰色阴影=限写，虚线三角=节点消失
    from matplotlib.patches import Patch
    from matplotlib.lines import Line2D
    handles = [
        Patch(facecolor=MUTED, alpha=0.25, label="backend write-throttle window"),
        Line2D([0], [0], color=INK2, lw=0.9, ls=(0, (3, 3)), marker="v",
               ms=6, label="node loss (recovery at dotted line end)"),
    ]
    ax1.legend(handles=ax1.get_legend_handles_labels()[0] + handles,
               frameon=False, loc="upper left", bbox_to_anchor=(0.265, 1.0),
               fontsize=8.5)

    fig.tight_layout()
    out = os.path.join(FIG, "fig1_timeline.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


def fig_occupancy(sim):
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6), sharey=True)
    layers = [
        ("parse_busy", "parse workers (busy)", BLUE),
        ("archive_busy", "archive workers (busy)", AQUA),
        ("parse_blocked", "back-pressured (staging full)", BLOCK_COLOR),
        ("idle", "idle", IDLE_GRAY),
        ("dead", "lost nodes", DEAD_COLOR),
    ]
    xmax = max(sim[p]["summary"]["makespan"] for p in ("fixed", "dynamic")) + 250
    for ax, pol in zip(axes, ("fixed", "dynamic")):
        rows = sim[pol]["series"]["rows"]
        t = [r["t"] for r in rows]
        bottoms = [0.0] * len(t)
        for key, _lab, col in layers:
            vals = rolling([r[key] for r in rows])
            ax.fill_between(t, bottoms, [b + v for b, v in zip(bottoms, vals)],
                            color=col, lw=0, alpha=0.95, label=_lab)
            # 层间 2px surface 缝隙效果：描一条底色细线
            ax.plot(t, [b + v for b, v in zip(bottoms, vals)],
                    color=SURFACE, lw=0.7)
            bottoms = [b + v for b, v in zip(bottoms, vals)]
        for s, e in THROTTLES:
            ax.axvspan(s, e, color=MUTED, alpha=0.10, lw=0, zorder=5)
        ax.set_ylim(0, 24)
        ax.set_xlim(-80, xmax)
        ax.set_xlabel("simulation time (s)")
        ax.set_title(f"{pol} pools", loc="left", fontweight="bold")
        ax.yaxis.set_major_locator(MaxNLocator(integer=True))
    axes[0].set_ylabel("worker processes (24 total)")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, ncol=5,
               loc="lower center", bbox_to_anchor=(0.5, -0.06), fontsize=8.5)
    fig.suptitle("Worker occupancy (30s rolling mean): where every process goes "
                 "(gray bands = throttling)",
                 x=0.02, ha="left", fontweight="bold", fontsize=12)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    out = os.path.join(FIG, "fig2_occupancy.png")
    fig.savefig(out, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return out


def fig_rework_sweep(sim, sweep):
    fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(13, 4.2))

    # (a) 返工拆分堆叠柱
    pols = ["fixed", "dynamic"]
    fail_rw = [sim[p]["summary"]["failure_rework_seconds"] for p in pols]
    pre_rw = [sim[p]["summary"]["preempt_rework_seconds"] for p in pols]
    x = range(2)
    b1 = ax1.bar(x, fail_rw, color=BLUE, width=0.55, label="rework from node failures")
    b2 = ax1.bar(x, pre_rw, bottom=fail_rw, color=ORANGE, width=0.55,
                 label="rework from policy preemption")
    for i, (a, b) in enumerate(zip(fail_rw, pre_rw)):
        ax1.text(i, a + b + 8, f"{a + b:.0f}s", ha="center", fontsize=9, color=INK)
    ax1.set_xticks(list(x), ["fixed", "dynamic"])
    ax1.set_ylabel("repeated processing (worker-seconds)")
    ax1.set_title("Duplicate work split by cause", loc="left", fontweight="bold")
    ax1.legend(frameon=False, fontsize=8.5)

    # (b)(c) 多种子
    seeds = [str(r["seed"]) for r in sweep["rows"]]
    xx = range(len(seeds))
    w = 0.38
    for i, pol in enumerate(("fixed", "dynamic")):
        off = -w / 2 if pol == "fixed" else w / 2
        col = BLUE if pol == "fixed" else ORANGE
        ms = [r[pol]["makespan"] for r in sweep["rows"]]
        ax2.bar([k + off for k in xx], ms, width=w, color=col, label=pol)
        sf = [r[pol]["staging_full_ticks"] for r in sweep["rows"]]
        ax3.bar([k + off for k in xx], sf, width=w, color=col, label=pol)
    ax2.set_xticks(list(xx), seeds, fontsize=8.5)
    ax3.set_xticks(list(xx), seeds, fontsize=8.5)
    ax2.set_ylabel("makespan (s)")
    ax3.set_ylabel("seconds staging area is full")
    ax2.set_xlabel("scenario seed")
    ax3.set_xlabel("scenario seed")
    ax2.set_title("Makespan across 5 replay seeds", loc="left", fontweight="bold")
    ax3.set_title("Staging saturation across 5 seeds", loc="left", fontweight="bold")
    for ax in (ax2, ax3):
        ax.legend(frameon=False, fontsize=8.5)

    fig.tight_layout()
    out = os.path.join(FIG, "fig3_rework_sweep.png")
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


def main():
    os.makedirs(FIG, exist_ok=True)
    sim, sweep = load()
    paths = [fig_timeline(sim), fig_occupancy(sim), fig_rework_sweep(sim, sweep)]
    for p in paths:
        print("wrote", os.path.relpath(p, ROOT))


if __name__ == "__main__":
    main()
