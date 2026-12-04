"""离散时间模拟器（1 秒一拍）与两种调度策略。

容量模型
--------
24 个 worker 进程（6 节点 × 4）。两个容量池：
- parse   解析池，固定归属 16 进程（节点 0..3）
- archive 归档池，固定归属  8 进程（节点 4..5）

两种策略
--------
fixed   : 固定分池，容量不跨池流动；动态策略的全部水位线逻辑关闭，
          只保留物理约束（暂存区满则解析完成被阻塞）。
dynamic : 共享 24 进程，按暂存区水位线双向借用；
          - 高水位：解析受抑、空闲 worker 借去归档，必要时抢占可重试作业
          - 低水位：归档 worker 借去解析
          - fragile（不可重建中间结果）作业绝不被抢占；其暂存条目绑定
            产出节点，老化时强制提升归档目标容量

中断语义（重复处理的来源）
--------------------------
- 可重试作业：任何中断（节点消失、被抢占）都让当前阶段从头重做，restart+1
- fragile 作业：解析节点消失 = 中间结果不可重建，作业失败丢失；
  已入暂存区但尚未被归档取走时其产出节点消失 = 同样丢失；
  被归档 worker 取走后，持有 worker 所在节点消失 = 丢失。
  fragile 永不被策略抢占。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from scenario import (
    ARCHIVE_HOME_NODES, PARSE_HOME_NODES, Scenario,
)

HI = 0.80          # 暂存区高水位比例
LO = 0.45          # 低水位比例（迟滞带回差）
FRAGILE_AGE = 240  # fragile 在暂存区停留超过该秒数 -> 强制保归档
A_MIN = 2          # 任何时刻保留的最少归档 worker
P_MIN = 4          # 任何时刻保留的最少解析 worker


@dataclass
class JobState:
    jid: int
    kind: str
    parse_work: float
    archive_work: float
    arrival: float
    stage: str = "incoming"      # incoming/parse_queue/parsing/staged/archiving/done/lost
    remaining: float = 0.0
    pinned_node: int | None = None
    staged_at: float | None = None
    parse_restarts: int = 0       # 节点故障导致的解析重做
    archive_restarts: int = 0     # 节点故障导致的归档重做
    preempt_parse: int = 0        # 策略抢占导致的解析重做
    preempt_archive: int = 0      # 策略抢占导致的归档重做
    block_time: float = 0.0
    done_at: float | None = None
    lost_at: float | None = None
    lost_reason: str | None = None


@dataclass
class Worker:
    wid: int
    node: int
    home: str                    # 'parse' / 'archive'
    role: str                    # 当前角色
    alive: bool = True
    job: int | None = None       # 正在跑的 jid
    blocked: bool = False        # 解析完成但暂存区满，worker 被挂住


@dataclass
class EventRecord:
    t: float
    kind: str
    detail: str


@dataclass
class SimResult:
    policy: str
    jobs: list[JobState]
    events: list[EventRecord]
    series: dict                 # 每秒采样的时间序列
    summary: dict


def _home_role(node: int) -> str:
    return "parse" if node in PARSE_HOME_NODES else "archive"


class Simulator:
    def __init__(self, scenario: Scenario, policy: str):
        assert policy in ("fixed", "dynamic")
        self.scn = scenario
        self.policy = policy
        self.dynamic = policy == "dynamic"
        self.cap = scenario.staging_cap
        self.hi = HI * self.cap
        self.lo = LO * self.cap

        self.jobs: dict[int, JobState] = {}
        for j in scenario.jobs:
            self.jobs[j.jid] = JobState(
                j.jid, j.kind, j.parse_work, j.archive_work, j.arrival,
                remaining=j.parse_work,
            )
        self.workers = [
            Worker(wid, node, _home_role(node), _home_role(node))
            for node in range(scenario.n_nodes)
            for k in range(scenario.workers_per_node)
            for wid in [node * scenario.workers_per_node + k]
        ]
        self.staging: list[int] = []      # jid 列表，按入区顺序
        self.t = 0
        self.events: list[EventRecord] = []
        self.samples: list[dict] = []
        self.lost = 0

    # ---------- 工具 ----------
    def log(self, kind: str, detail: str):
        self.events.append(EventRecord(self.t, kind, detail))

    def alive_workers(self) -> list[Worker]:
        return [w for w in self.workers if w.alive]

    def role_workers(self, role: str) -> list[Worker]:
        return [w for w in self.alive_workers() if w.role == role]

    def idle(self, role: str) -> list[Worker]:
        return [w for w in self.role_workers(role) if w.job is None]

    def parse_queue(self) -> list[JobState]:
        return [j for j in self.jobs.values() if j.stage == "parse_queue"]

    def staged(self) -> list[JobState]:
        return [self.jobs[jid] for jid in self.staging]

    def aged_fragile(self) -> list[JobState]:
        return [j for j in self.staged()
                if j.kind == "fragile" and self.t - j.staged_at >= FRAGILE_AGE]

    def all_finished(self) -> bool:
        return all(j.stage in ("done", "lost") for j in self.jobs.values())

    # ---------- 节点故障/恢复 ----------
    def handle_node_changes(self):
        for f in self.scn.failures:
            if f.t == self.t:
                self.kill_node(f.node)
            if f.return_t == self.t:
                self.revive_node(f.node)

    def kill_node(self, node: int):
        self.log("node_down", f"node {node} lost")
        for w in self.workers:
            if w.node != node:
                continue
            w.alive = False
            if w.job is None:
                continue
            js = self.jobs[w.job]
            if js.kind == "retryable":
                # 可重试：当前阶段从头再来
                if js.stage == "parsing":
                    js.stage = "parse_queue"
                    js.remaining = js.parse_work
                    js.parse_restarts += 1
                    self.log("restart", f"job {js.jid} parse restarted (node {node} gone)")
                elif js.stage == "archiving":
                    js.stage = "staged"   # 暂存条目持久，换个归档 worker 重写
                    js.remaining = js.archive_work
                    js.archive_restarts += 1
                    self.log("restart", f"job {js.jid} archive restarted (node {node} gone)")
            else:
                # fragile：中间结果不可重建
                if js.stage == "parsing":
                    js.stage = "lost"
                    js.lost_at = self.t
                    js.lost_reason = f"parse node {node} lost"
                elif js.stage == "archiving":
                    js.stage = "lost"
                    js.lost_at = self.t
                    js.lost_reason = f"holding node {node} lost during archive"
                    if js.jid in self.staging:
                        self.staging.remove(js.jid)
                self.lost += 1
                self.log("lost", f"fragile job {js.jid} lost ({js.lost_reason})")
            w.job = None
            w.blocked = False
        # 暂存区里钉在该节点的 fragile 一并丢失
        for jid in list(self.staging):
            js = self.jobs[jid]
            if js.kind == "fragile" and js.pinned_node == node:
                self.staging.remove(jid)
                js.stage = "lost"
                js.lost_at = self.t
                js.lost_reason = f"pinned node {node} lost while staged"
                self.lost += 1
                self.log("lost", f"fragile job {jid} lost in staging (node {node} gone)")

    def revive_node(self, node: int):
        self.log("node_up", f"node {node} back")
        for w in self.workers:
            if w.node == node:
                w.alive = True
                w.job = None
                w.blocked = False
                # 两种策略都回到 home 角色，动态调度器下一拍再按水位线重新借用
                w.role = w.home

    # ---------- 推进与完成 ----------
    def progress(self):
        speed = self.scn.archive_speed(self.t)
        for w in self.alive_workers():
            if w.job is None or w.blocked:
                continue
            js = self.jobs[w.job]
            if js.stage == "parsing":
                js.remaining -= 1.0
            elif js.stage == "archiving":
                js.remaining -= speed
            if js.remaining <= 0:
                if js.stage == "parsing":
                    self.finish_parse(w, js)
                else:
                    self.finish_archive(w, js)

    def finish_parse(self, w: Worker, js: JobState):
        if len(self.staging) >= self.cap:
            # 暂存区满：解析 worker 被反压挂住，容量仍被占用
            w.blocked = True
            js.block_time += 1.0
            self.log("blocked", f"job {js.jid} parse done but staging full")
            return
        self.enter_staging(w, js)

    def enter_staging(self, w: Worker, js: JobState):
        js.stage = "staged"
        js.staged_at = self.t
        js.pinned_node = w.node
        js.remaining = js.archive_work
        self.staging.append(js.jid)
        w.job = None
        w.blocked = False

    def finish_archive(self, w: Worker, js: JobState):
        js.stage = "done"
        js.done_at = self.t
        self.staging.remove(js.jid)
        w.job = None

    def flush_blocked(self):
        """归档释放出暂存位后，被反压挂住的解析 worker 优先入区。"""
        for w in self.role_workers("parse"):
            if w.blocked and w.job is not None and len(self.staging) < self.cap:
                self.enter_staging(w, self.jobs[w.job])

    # ---------- 动态策略：目标容量与角色重分配 ----------
    def reassign_roles(self):
        if not self.dynamic:
            return
        total = len(self.alive_workers())
        a_home = sum(1 for w in self.alive_workers() if w.home == "archive")
        cur_a = len(self.role_workers("archive"))
        q = len(self.staging)

        target_a = cur_a
        if self.aged_fragile():
            target_a = max(target_a, min(total, a_home + 2))
        if q >= self.hi:
            # 高水位：归档目标随积压上涨，封顶到只剩 P_MIN 个解析
            wanted = max(a_home, q // 4)
            target_a = max(target_a, min(total - P_MIN, wanted))
        elif q <= self.lo:
            target_a = a_home      # 低水位：释放借用者回家
        target_a = max(A_MIN, min(total - P_MIN, target_a))

        # 需要扩归档：先转空闲解析，再抢占（只抢可重试，且先抢借用者）
        if target_a > cur_a:
            self.grow_archive(target_a)
        elif target_a < cur_a and q <= self.lo:
            # 缩归档只走"不续约"：空闲的借用者先回家，不抢占在跑的归档
            for w in self.role_workers("archive"):
                if len(self.role_workers("archive")) <= target_a:
                    break
                if w.job is None and w.home == "parse":
                    w.role = "parse"
            # 解析排队很深且暂存很低时，进一步借空闲归档 worker
            if len(self.parse_queue()) > 0 and q < self.lo * 0.6:
                self.grow_parse()

    def grow_archive(self, target_a: int):
        # 1) 空闲解析 worker
        for w in self.role_workers("parse"):
            if len(self.role_workers("archive")) >= target_a:
                return
            if w.job is None:
                w.role = "archive"
        # 2) 抢占：先 home=archive 的借用者（通常不存在），再 parse-home，只抢 retryable
        candidates = [w for w in self.role_workers("parse")
                      if w.job is not None and not w.blocked
                      and self.jobs[w.job].kind == "retryable"]
        candidates.sort(key=lambda w: 0 if w.home == "archive" else 1)
        for w in candidates:
            if len(self.role_workers("archive")) >= target_a:
                return
            self.preempt(w, to_role="archive")

    def grow_parse(self):
        total = len(self.alive_workers())
        target_p = total - A_MIN
        cur_p = len(self.role_workers("parse"))
        # 空闲归档 worker 先借
        for w in self.role_workers("archive"):
            if cur_p >= target_p:
                break
            if w.job is None:
                w.role = "parse"
                cur_p += 1
        # 仍不够且水位很低：抢占可重试归档（fragile 归档绝不抢）
        if cur_p < target_p and len(self.staging) < self.lo * 0.6:
            candidates = [w for w in self.role_workers("archive")
                          if w.job is not None
                          and self.jobs[w.job].kind == "retryable"]
            candidates.sort(key=lambda w: 0 if w.home == "parse" else 1)
            for w in candidates:
                if cur_p >= target_p:
                    break
                self.preempt(w, to_role="parse")
                cur_p += 1

    def preempt(self, w: Worker, to_role: str):
        js = self.jobs[w.job]
        assert js.kind == "retryable"
        if js.stage == "parsing":
            js.stage = "parse_queue"
            js.remaining = js.parse_work
            js.preempt_parse += 1
        elif js.stage == "archiving":
            js.stage = "staged"
            js.remaining = js.archive_work
            js.preempt_archive += 1
        self.log("preempt", f"job {js.jid} preempted from {w.role}, worker -> {to_role}")
        w.job = None
        w.blocked = False
        w.role = to_role

    # ---------- 派活 ----------
    def dispatch(self):
        self.dispatch_archive()
        self.dispatch_parse()

    def dispatch_archive(self):
        # 老化 fragile 优先（不可重建结果最危险），其余按入区顺序 FIFO
        waiting = sorted(
            self.staged(),
            key=lambda j: (0 if (j.kind == "fragile" and self.t - j.staged_at >= FRAGILE_AGE) else 1,
                           j.staged_at),
        )
        idle_a = self.idle("archive")
        for js in waiting:
            if not idle_a:
                break
            if js.stage != "staged":
                continue
            # fragile 条目只在其产出节点存活时可被取走（节点死亡时已被 kill_node 清除）；
            # 取走后中间结果由归档 worker 持有，任何 worker 都可承接
            if js.kind == "fragile" and not self.scn.node_alive(js.pinned_node, self.t):
                continue
            w = idle_a.pop(0)
            w.job = js.jid
            js.stage = "archiving"

    def dispatch_parse(self):
        q = len(self.staging)
        # 动态策略：高水位主动停止新解析（在跑的不抢，只不续约/必要时抢占已在角色重分配里处理）
        gate = self.hi if self.dynamic else self.cap
        if q >= gate:
            return
        queue = sorted(self.parse_queue(), key=lambda j: (j.arrival, j.jid))
        idle_p = self.idle("parse")
        for js in queue:
            if not idle_p or len(self.staging) >= gate:
                break
            w = idle_p.pop(0)
            w.job = js.jid
            js.stage = "parsing"

    # ---------- 采样 ----------
    def sample(self):
        parse_busy = parse_blocked = arc_busy = idle_n = dead_n = 0
        borrowed = 0
        for w in self.workers:
            if not w.alive:
                dead_n += 1
                continue
            if w.job is None:
                idle_n += 1
            elif w.blocked:
                parse_blocked += 1          # 被反压挂住的解析 worker 不计入忙碌
            elif w.role == "parse":
                parse_busy += 1
            elif w.role == "archive":
                arc_busy += 1
            if self.dynamic and w.role != w.home:
                borrowed += 1
        done = sum(1 for j in self.jobs.values() if j.stage == "done")
        n_alive = sum(1 for w in self.workers if w.alive)
        self.samples.append({
            "t": self.t,
            "staging": len(self.staging),
            "parse_roles": len(self.role_workers("parse")),
            "archive_roles": len(self.role_workers("archive")),
            "parse_busy": parse_busy,
            "parse_blocked": parse_blocked,
            "archive_busy": arc_busy,
            "idle": idle_n,
            "dead": dead_n,
            "borrowed": borrowed,
            "done": done,
            "speed": self.scn.archive_speed(self.t),
            "alive_workers": n_alive,
        })

    # ---------- 主循环 ----------
    def run(self, max_ticks: int = 20000) -> SimResult:
        # t=0：先接纳到达时刻为 0 的作业并采样初态
        self.admit_arrivals()
        self.sample()
        while not self.all_finished() and self.t < max_ticks:
            self.t += 1
            self.handle_node_changes()
            self.admit_arrivals()
            self.progress()
            self.flush_blocked()
            self.reassign_roles()
            self.dispatch()
            self.sample()
        return self.build_result()

    def admit_arrivals(self):
        for js in self.jobs.values():
            if js.arrival <= self.t and js.stage == "incoming":
                js.stage = "parse_queue"

    def build_result(self) -> SimResult:
        n = len(self.jobs)
        done = [j for j in self.jobs.values() if j.stage == "done"]
        lost = [j for j in self.jobs.values() if j.stage == "lost"]
        lat = sorted(j.done_at - j.arrival for j in done)
        rework_parse = sum(j.parse_restarts * j.parse_work for j in self.jobs.values())
        rework_archive = sum(j.archive_restarts * j.archive_work for j in self.jobs.values())
        preempt_parse_rew = sum(j.preempt_parse * j.parse_work for j in self.jobs.values())
        preempt_arc_rew = sum(j.preempt_archive * j.archive_work for j in self.jobs.values())
        block = sum(j.block_time for j in self.jobs.values())
        makespan = max((j.done_at for j in done), default=0)
        rows = self.samples
        mean_alive = sum(s["alive_workers"] for s in rows) / len(rows)
        parse_cap = sum(s["parse_roles"] for s in rows) / len(rows)
        arc_cap = sum(s["archive_roles"] for s in rows) / len(rows)
        parse_busy = sum(s["parse_busy"] for s in rows) / len(rows)
        arc_busy = sum(s["archive_busy"] for s in rows) / len(rows)
        blocked = sum(s["parse_blocked"] for s in rows) / len(rows)
        idle = sum(s["idle"] for s in rows) / len(rows)
        summary = {
            "policy": self.policy,
            "jobs": n,
            "completed": len(done),
            "lost": len(lost),
            "makespan": makespan,
            "p50_latency": lat[len(lat) // 2] if lat else None,
            "p95_latency": lat[int(len(lat) * 0.95)] if lat else None,
            "max_staging": max(s["staging"] for s in rows),
            "mean_staging": sum(s["staging"] for s in rows) / len(rows),
            "staging_full_ticks": sum(1 for s in rows if s["staging"] >= self.cap),
            "block_seconds": block,
            "parse_restarts": sum(j.parse_restarts for j in self.jobs.values()),
            "archive_restarts": sum(j.archive_restarts for j in self.jobs.values()),
            "preempt_parse": sum(j.preempt_parse for j in self.jobs.values()),
            "preempt_archive": sum(j.preempt_archive for j in self.jobs.values()),
            "preemptions": sum(1 for e in self.events if e.kind == "preempt"),
            "failure_rework_seconds": rework_parse + rework_archive,
            "preempt_rework_seconds": preempt_parse_rew + preempt_arc_rew,
            "rework_total_seconds": rework_parse + rework_archive
                                    + preempt_parse_rew + preempt_arc_rew,
            "mean_alive_workers": mean_alive,
            "mean_parse_capacity": parse_cap,
            "mean_archive_capacity": arc_cap,
            "mean_parse_busy": parse_busy,
            "mean_archive_busy": arc_busy,
            "mean_blocked": blocked,
            "mean_idle": idle,
            "parse_eff_util": parse_busy / parse_cap if parse_cap else 0.0,
            "archive_eff_util": arc_busy / arc_cap if arc_cap else 0.0,
            "dead_worker_seconds": sum(s["dead"] for s in rows),
        }
        return SimResult(self.policy, list(self.jobs.values()),
                         self.events, {"rows": self.samples}, summary)
