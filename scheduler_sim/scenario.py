"""可回放的负载场景：峰谷流量 + 后端限写 + 节点消失。

场景对象只保存"事实"（作业到达、作业工作量、限写窗口、节点故障），
不含任何调度策略。两种调度策略跑同一个 Scenario 实例，保证对照实验
除策略外完全一致（同一条到达流、同一组随机抽样、同一次故障）。
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

# ---- 拓扑常量 ----
N_NODES = 6
WORKERS_PER_NODE = 4          # 每节点 4 个 worker 进程，共 24
PARSE_HOME_NODES = (0, 1, 2, 3)   # 固定分池时归属解析池的节点（16 进程）
ARCHIVE_HOME_NODES = (4, 5)       # 固定分池时归属归档池的节点（8 进程）
STAGING_CAP = 40              # 暂存区容量（解析结果条目数）

HORIZON = 3600                # 作业到达截止时间；模拟器会继续跑到全部清空


@dataclass
class Job:
    jid: int
    arrival: float
    kind: str                  # 'retryable'（可重试，结果持久）或 'fragile'（不可重建中间结果）
    parse_work: float         # 解析所需工作量（满速秒）
    archive_work: float       # 归档所需工作量（后端满速秒）


@dataclass
class ThrottleWindow:
    start: float
    end: float
    factor: float              # 归档有效速度因子，0<factor<=1


@dataclass
class NodeFailure:
    t: float
    node: int
    return_t: float            # 节点恢复时间


@dataclass
class Scenario:
    seed: int
    jobs: list[Job]
    throttles: list[ThrottleWindow]
    failures: list[NodeFailure]
    horizon: int = HORIZON
    staging_cap: int = STAGING_CAP
    n_nodes: int = N_NODES
    workers_per_node: int = WORKERS_PER_NODE
    params: dict = field(default_factory=dict)

    def archive_speed(self, t: float) -> float:
        """t 时刻归档后端的写入速度因子。"""
        w = 1.0
        for win in self.throttles:
            if win.start <= t < win.end:
                w = min(w, win.factor)
        return w

    def node_alive(self, node: int, t: float) -> bool:
        for f in self.failures:
            if f.node == node and f.t <= t < f.return_t:
                return False
        return True


def arrival_rate(t: float, base: float, period: float, amp: float) -> float:
    """非齐次到达率：正弦峰谷，峰值 = base*(1+amp)。"""
    return base * (1.0 + amp * math.sin(2.0 * math.pi * t / period))


def build_scenario(seed: int = 20261205) -> Scenario:
    rng = random.Random(seed)

    base_rate = 0.38           # 平均到达率（jobs/s），周期 1200s，振幅 1.2 -> 峰值约 0.84
    period = 1200.0
    amp = 1.2
    fragile_fraction = 0.30    # 30% 作业持有不可重建的中间结果

    # --- 用稀疏法（thinning）生成非齐次泊松到达流 ---
    jobs: list[Job] = []
    t = 0.0
    lambda_max = base_rate * (1.0 + amp) * 1.05
    jid = 0
    while t < HORIZON:
        t += rng.expovariate(lambda_max)
        if t >= HORIZON:
            break
        if rng.random() < arrival_rate(t, base_rate, period, amp) / lambda_max:
            kind = "fragile" if rng.random() < fragile_fraction else "retryable"
            # 工作量指数分布，少量长尾大作业；归档侧更重，作为系统瓶颈
            parse_work = rng.expovariate(1.0 / 22.0)
            archive_work = rng.expovariate(1.0 / 16.0)
            jobs.append(Job(jid, round(t, 3), kind,
                            round(parse_work, 2), round(archive_work, 2)))
            jid += 1

    # --- 后端限写窗口（与流量峰、故障有意重叠）---
    throttles = [
        ThrottleWindow(800, 1600, 0.30),    # 长而重的限写，正撞第二个流量峰
        ThrottleWindow(2200, 2700, 0.50),   # 中度限写，撞第三个峰的爬升段
    ]

    # --- 节点消失：两个解析节点、一个归档节点，各宕机约 600s ---
    failures = [
        NodeFailure(700, 1, 1300),    # 解析节点
        NodeFailure(1500, 5, 2150),   # 归档节点（固定池下归档容量直接 -50%）
        NodeFailure(2500, 2, 3100),   # 解析节点，撞上限写窗口尾部
    ]

    return Scenario(
        seed=seed,
        jobs=jobs,
        throttles=throttles,
        failures=failures,
        params={
            "base_rate": base_rate, "period": period, "amp": amp,
            "fragile_fraction": fragile_fraction,
            "lambda_peak": base_rate * (1 + amp),
        },
    )


if __name__ == "__main__":
    s = build_scenario()
    nf = sum(1 for j in s.jobs if j.kind == "fragile")
    print(f"jobs={len(s.jobs)} fragile={nf} ({nf/len(s.jobs):.1%})")
    print(f"throttles={[(w.start, w.end, w.factor) for w in s.throttles]}")
    print(f"failures={[(f.t, f.node, f.return_t) for f in s.failures]}")
