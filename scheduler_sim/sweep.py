"""多种子稳健性扫描：确认策略差异不是单一场景的偶然结果。"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scenario import build_scenario
from engine import Simulator

SEEDS = (20261205, 777, 4242, 99, 31337)
KEYS = (
    "makespan", "p95_latency", "lost", "max_staging", "mean_staging",
    "staging_full_ticks", "block_seconds", "preemptions",
    "failure_rework_seconds", "preempt_rework_seconds", "rework_total_seconds",
    "parse_eff_util", "archive_eff_util", "mean_idle",
)


def main():
    rows = []
    for seed in SEEDS:
        scn = build_scenario(seed)
        per = {}
        for policy in ("fixed", "dynamic"):
            per[policy] = Simulator(scn, policy).run().summary
        rows.append({"seed": seed, "fixed": per["fixed"], "dynamic": per["dynamic"]})

    # 聚合
    agg = {}
    for key in KEYS:
        fx = [r["fixed"][key] for r in rows]
        dy = [r["dynamic"][key] for r in rows]
        higher_better = key.endswith("_util")
        if higher_better:
            wins = sum(1 for a, b in zip(fx, dy) if b > a)
        else:
            wins = sum(1 for a, b in zip(fx, dy) if b < a)
        agg[key] = {
            "fixed_mean": sum(fx) / len(fx),
            "dynamic_mean": sum(dy) / len(dy),
            "delta_pct": (sum(dy) / len(dy) - sum(fx) / len(fx)) / (sum(fx) / len(fx))
                         if sum(fx) else None,
            "dynamic_wins_seeds": wins,
            "seeds": len(rows),
        }

    out = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "results", "seed_sweep.json"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as f:
        json.dump({"seeds": list(SEEDS), "rows": rows, "aggregate": agg}, f, indent=1)

    print(f"  {'指标':<22}{'固定均值':>12}{'动态均值':>12}{'差异':>10}  动态占优种子数")
    print("  " + "-" * 72)
    for key in KEYS:
        a = agg[key]
        d = "-" if a["delta_pct"] is None else f"{a['delta_pct']:+.1%}"
        fm = f"{a['fixed_mean']:.3f}" if isinstance(a["fixed_mean"], float) else str(a["fixed_mean"])
        dm = f"{a['dynamic_mean']:.3f}" if isinstance(a["dynamic_mean"], float) else str(a["dynamic_mean"])
        print(f"  {key:<22}{fm:>12}{dm:>12}{d:>10}  {a['dynamic_wins_seeds']}/{a['seeds']}")
    print(f"\n已写入 {out}")


if __name__ == "__main__":
    main()
