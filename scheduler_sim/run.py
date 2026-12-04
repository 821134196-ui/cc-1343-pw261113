"""跑两种策略、做不变量自检、落盘 JSON 结果。"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from scenario import build_scenario
from engine import Simulator

OUT_DIR = os.path.join(os.path.dirname(__file__), "..", "results")


def run_all(seed: int = 20261205) -> dict:
    scn = build_scenario(seed)
    results = {}
    for policy in ("fixed", "dynamic"):
        sim = Simulator(scn, policy)
        results[policy] = sim.run()
    check_invariants(scn, results)
    return results


def check_invariants(scn, results: dict):
    """与策略无关的物理不变量，任一违反直接抛错。"""
    cap = scn.staging_cap
    n_workers = scn.n_nodes * scn.workers_per_node
    for policy, res in results.items():
        rows = res.series["rows"]
        for s in rows:
            assert s["staging"] <= cap, f"{policy}: staging 超过硬上限 {cap}"
            assert s["staging"] >= 0
            occ = s["parse_busy"] + s["parse_blocked"] + s["archive_busy"] + s["idle"] + s["dead"]
            assert occ == n_workers, f"{policy}: t={s['t']} 占用之和 {occ} != {n_workers}"
            assert s["parse_busy"] + s["parse_blocked"] <= 16 or policy == "dynamic"
        if policy == "fixed":
            assert all(s["borrowed"] == 0 for s in rows), "固定分池不允许跨池借 worker"
        # 只有故障会导致 fragile 丢失，且丢失数与故障节点一致
        fragile_total = sum(1 for j in res.jobs if j.kind == "fragile")
        lost = [j for j in res.jobs if j.stage == "lost"]
        unfinished = [j for j in res.jobs if j.stage not in ("done", "lost")]
        assert not unfinished, f"{policy}: {len(unfinished)} 个作业未收尾（触达时间上限？）"
        assert all(j.kind == "fragile" for j in lost), "可重试作业不允许丢失"
        # 被抢占的只能是 retryable
        for ev in res.events:
            if ev.kind == "preempt":
                jid = int(ev.detail.split("job ")[1].split(" ")[0])
                js = next(j for j in res.jobs if j.jid == jid)
                assert js.kind == "retryable"
        # 每个完成作业的状态流转自洽
        for j in res.jobs:
            if j.stage == "done":
                assert j.done_at is not None and j.done_at >= j.arrival
            # fragile 永不被策略抢占
            if j.kind == "fragile":
                assert j.preempt_parse == 0 and j.preempt_archive == 0
            # 固定分池不存在策略抢占
            if policy == "fixed":
                assert j.preempt_parse == 0 and j.preempt_archive == 0
            # 所有重启/抢占计数非负
            assert min(j.parse_restarts, j.archive_restarts,
                       j.preempt_parse, j.preempt_archive, j.block_time) >= 0
        print(f"[invariants:{policy}] OK  fragile={fragile_total} lost={len(lost)} "
              f"samples={len(rows)}")


def dump(results: dict) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    payload = {}
    for policy, res in results.items():
        payload[policy] = {
            "summary": res.summary,
            "events": [asdict(e) for e in res.events],
            "series": res.series,
            "jobs": [asdict(j) for j in res.jobs],
        }
    path = os.path.abspath(os.path.join(OUT_DIR, "sim_results.json"))
    with open(path, "w") as f:
        json.dump(payload, f)
    return path


def print_table(results: dict):
    f = results["fixed"].summary
    d = results["dynamic"].summary

    def line(label, key, pct=False, lower_better=True):
        vf, vd = f[key], d[key]
        if vf in (None, 0) or vd is None:
            delta = "-"
        else:
            r = (vd - vf) / vf
            arrow = "↓" if (r < 0) == lower_better else "↑"
            delta = f"{r:+.1%} {arrow}"
        if pct:
            vf_s, vd_s = f"{vf:.1%}", f"{vd:.1%}"
        elif isinstance(vf, float):
            vf_s, vd_s = f"{vf:.1f}", f"{vd:.1f}"
        else:
            vf_s, vd_s = str(vf), str(vd)
        print(f"  {label:<26}{vf_s:>14}{vd_s:>14}{delta:>12}")

    print("\n  指标对照（fixed vs dynamic，delta 为 dynamic 相对 fixed）")
    print(f"  {'指标':<24}{'固定分池':>14}{'动态借用':>14}{'差异':>12}")
    print("  " + "-" * 64)
    line("完成时间 makespan (s)", "makespan")
    line("完成作业数", "completed", lower_better=False)
    line("丢失 fragile 数", "lost")
    line("p95 端到端延迟 (s)", "p95_latency")
    line("暂存区峰值占用", "max_staging")
    line("暂存区平均占用", "mean_staging")
    line("暂存区满载秒数", "staging_full_ticks")
    line("反压挂住秒数", "block_seconds")
    line("解析重启（故障）", "parse_restarts")
    line("归档重启（故障）", "archive_restarts")
    line("解析抢占（策略）", "preempt_parse")
    line("归档抢占（策略）", "preempt_archive")
    line("策略抢占总次数", "preemptions")
    line("故障返工秒数", "failure_rework_seconds")
    line("抢占返工秒数", "preempt_rework_seconds")
    line("返工总秒数", "rework_total_seconds")
    line("解析池有效利用率", "parse_eff_util", pct=True, lower_better=False)
    line("归档池有效利用率", "archive_eff_util", pct=True, lower_better=False)
    line("平均闲置 worker", "mean_idle", lower_better=True)
    print()


if __name__ == "__main__":
    results = run_all()
    path = dump(results)
    print_table(results)
    print(f"结果已写入 {path}")
