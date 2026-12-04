"""把仿真结果渲染成自包含的 HTML 报告（含完整数据表与图）。"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RES = os.path.join(ROOT, "results")

# (summary 键, 中文名, 单位, 越低越好)
METRICS = [
    ("makespan", "完成时间 makespan", "s", True),
    ("completed", "完成作业数", "", False),
    ("lost", "丢失 fragile 数", "", True),
    ("p50_latency", "p50 端到端延迟", "s", True),
    ("p95_latency", "p95 端到端延迟", "s", True),
    ("max_staging", "暂存区峰值占用", "项", True),
    ("mean_staging", "暂存区平均占用", "项", True),
    ("staging_full_ticks", "暂存区满载时长", "s", True),
    ("block_seconds", "反压挂住总时长", "s", True),
    ("parse_restarts", "解析重启（节点故障）", "次", True),
    ("archive_restarts", "归档重启（节点故障）", "次", True),
    ("preempt_parse", "解析抢占（策略）", "次", True),
    ("preempt_archive", "归档抢占（策略）", "次", True),
    ("failure_rework_seconds", "故障导致返工", "worker·s", True),
    ("preempt_rework_seconds", "抢占导致返工", "worker·s", True),
    ("rework_total_seconds", "重复处理合计", "worker·s", True),
    ("parse_eff_util", "解析池有效利用率", "", False),
    ("archive_eff_util", "归档池有效利用率", "", False),
    ("mean_idle", "平均闲置 worker", "进程", True),
    ("dead_worker_seconds", "宕机容量损失", "worker·s", True),
]


def fmt(v, key):
    if v is None:
        return "—"
    if key.endswith("_util"):
        return f"{v:.1%}"
    if isinstance(v, float):
        return f"{v:,.1f}"
    return f"{v:,}"


def delta_cell(fv, dv, lower_better):
    if fv in (None, 0) or dv is None:
        return "<td class='num muted'>—</td>"
    r = (dv - fv) / fv
    good = (r < 0) == lower_better
    cls = "good" if good else "bad"
    if abs(r) < 0.005:
        txt = "持平"
        cls = "muted"
    else:
        arrow = "↓" if r < 0 else "↑"
        txt = f"{r:+.1%} {arrow}"
    return f"<td class='num {cls}'>{txt}</td>"


def build_html() -> str:
    with open(os.path.join(RES, "sim_results.json")) as f:
        sim = json.load(f)
    with open(os.path.join(RES, "seed_sweep.json")) as f:
        sweep = json.load(f)
    fs, ds = sim["fixed"]["summary"], sim["dynamic"]["summary"]

    rows = []
    for key, name, unit, lower in METRICS:
        fv, dv = fs[key], ds[key]
        rows.append(
            f"<tr><td>{name}</td><td class='num'>{fmt(fv, key)} {unit}</td>"
            f"<td class='num'>{fmt(dv, key)} {unit}</td>{delta_cell(fv, dv, lower)}</tr>"
        )

    sweep_rows = []
    for r in sweep["rows"]:
        sweep_rows.append(
            f"<tr><td>{r['seed']}</td>"
            f"<td class='num'>{r['fixed']['makespan']:,.0f}</td>"
            f"<td class='num'>{r['dynamic']['makespan']:,.0f}</td>"
            f"<td class='num'>{r['fixed']['staging_full_ticks']:,.0f}</td>"
            f"<td class='num'>{r['dynamic']['staging_full_ticks']:,.0f}</td>"
            f"<td class='num'>{r['fixed']['rework_total_seconds']:,.0f}</td>"
            f"<td class='num'>{r['dynamic']['rework_total_seconds']:,.0f}</td></tr>"
        )

    n_jobs = fs["jobs"]
    n_fragile = sum(1 for j in sim["fixed"]["jobs"] if j["kind"] == "fragile")

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>批处理集群调度器：固定分池 vs 动态借用 回放对照</title>
<style>
:root {{
  color-scheme: light dark;
  --surface: #fcfcfb; --plane: #f9f9f7; --ink: #0b0b0b; --ink2: #52514e;
  --muted: #898781; --grid: #e1e0d9; --border: rgba(11,11,11,0.10);
  --blue: #2a78d6; --orange: #eb6834; --good: #006300; --bad: #b32d2d;
  --throttle: rgba(137,135,129,0.16);
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --surface: #1a1a19; --plane: #0d0d0d; --ink: #f0efec; --ink2: #c3c2b7;
    --muted: #898781; --grid: #2c2c2a; --border: rgba(255,255,255,0.10);
    --blue: #3987e5; --orange: #d95926; --good: #0ca30c; --bad: #e66767;
    --throttle: rgba(195,194,183,0.14);
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0; background: var(--plane); color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC",
    "Microsoft YaHei", sans-serif; line-height: 1.65;
}}
.wrap {{ max-width: 1080px; margin: 0 auto; padding: 40px 28px 80px; }}
h1 {{ font-size: 26px; margin: 0 0 6px; }}
h2 {{ font-size: 19px; margin: 42px 0 12px; padding-top: 14px;
      border-top: 1px solid var(--grid); }}
h3 {{ font-size: 15px; margin: 22px 0 8px; color: var(--ink2); }}
p, li {{ font-size: 14.5px; color: var(--ink2); }}
strong {{ color: var(--ink); }}
.sub {{ color: var(--muted); font-size: 13px; margin-bottom: 26px; }}
.card {{ background: var(--surface); border: 1px solid var(--border);
  border-radius: 10px; padding: 20px 22px; margin: 14px 0; }}
.kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 18px 0; }}
.kpi {{ background: var(--surface); border: 1px solid var(--border);
  border-radius: 10px; padding: 14px 16px; }}
.kpi .v {{ font-size: 24px; font-weight: 700; }}
.kpi .k {{ font-size: 12.5px; color: var(--muted); margin-top: 2px; }}
.kpi .d {{ font-size: 12.5px; margin-top: 4px; font-weight: 600; }}
.good {{ color: var(--good); }} .bad {{ color: var(--bad); }} .muted {{ color: var(--muted); }}
table {{ width: 100%; border-collapse: collapse; font-size: 13.5px;
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  overflow: hidden; }}
th, td {{ padding: 8px 12px; border-bottom: 1px solid var(--grid); }}
th {{ text-align: left; color: var(--muted); font-weight: 600; font-size: 12.5px; }}
tr:last-child td {{ border-bottom: none; }}
.num {{ text-align: right; font-variant-numeric: tabular-nums; }}
figure {{ margin: 22px 0; }}
figure img {{ width: 100%; border: 1px solid var(--border); border-radius: 10px;
  background: var(--surface); }}
figcaption {{ font-size: 12.5px; color: var(--muted); margin-top: 8px; }}
.tag {{ display: inline-block; font-size: 11.5px; font-weight: 700;
  padding: 2px 8px; border-radius: 999px; margin-right: 6px; }}
.tag.fix {{ background: color-mix(in srgb, var(--blue) 16%, transparent); color: var(--blue); }}
.tag.dyn {{ background: color-mix(in srgb, var(--orange) 16%, transparent); color: var(--orange); }}
code {{ background: var(--grid); padding: 1px 6px; border-radius: 5px; font-size: 12.5px; }}
.callout {{ border-left: 3px solid var(--orange); padding: 10px 16px;
  background: color-mix(in srgb, var(--orange) 8%, transparent);
  border-radius: 0 8px 8px 0; margin: 14px 0; }}
</style>
</head>
<body>
<div class="wrap">

<h1>批处理集群调度器回放对照</h1>
<div class="sub">两类容量池（解析 / 归档）· 有限暂存区 · 可重试作业 vs 持有不可重建中间结果的作业 ·
峰谷流量 + 后端限写 + 节点消失同场回放 · 每拍 1 秒的离散事件仿真</div>

<h2>1. 实验设置（两种策略共用同一份可回放场景）</h2>
<div class="card">
<ul>
  <li><strong>拓扑</strong>：6 节点 × 4 进程 = 24 个 worker；固定归属为解析池 16（节点 0–3）、归档池 8（节点 4–5）。</li>
  <li><strong>暂存区</strong>：硬上限 40 条；解析完成时若已满，解析 worker 被反压挂住、容量继续被占用。</li>
  <li><strong>作业</strong>：{n_jobs} 个，非齐次泊松到达（1200s 周期正弦峰谷，峰值约为均值 2.2 倍）；
      其中 {n_fragile} 个（30%）为 <strong>fragile</strong>，持有不可重建的中间结果。</li>
  <li><strong>峰谷流量</strong>：平均 0.38 jobs/s，三个完整波峰；解析均量 22s、归档均量 16s（指数分布，带长尾）。</li>
  <li><strong>后端限写</strong>：800–1600s 写入速度降至 30%，2200–2700s 降至 50%。</li>
  <li><strong>节点消失</strong>：t=700 解析节点 1（600s）、t=1500 归档节点 5（650s）、t=2500 解析节点 2（600s）。</li>
</ul>
<h3>两种策略</h3>
<p><span class="tag fix">fixed</span><strong>固定分池</strong>：两池容量永不流动，仅保留物理反压。</p>
<p><span class="tag dyn">dynamic</span><strong>动态借用</strong>：24 进程共享；暂存水位 ≥80% 时抑制新解析、
空闲 worker 借去归档、必要时只抢占<em>可重试</em>作业；水位 ≤45% 时把空闲归档 worker 借去解析。
fragile 作业<strong>永不被抢占</strong>，其暂存条目老化超过 240s 时强制提升归档目标容量（至少保留 2 个归档、4 个解析进程）。</p>
<h3>重复处理的来源</h3>
<ul>
  <li>可重试作业被故障或抢占中断 → 当前阶段从头重做（restart 计数 + 返工秒数）。</li>
  <li>fragile 作业在结果被持久化前遭遇节点消失 → 不可重建，作业丢失（计 lost，不计返工）。</li>
</ul>
</div>

<h2>2. 核心结论（主种子）</h2>
<div class="kpis">
  <div class="kpi"><div class="v">{fs['makespan']} → {ds['makespan']}s</div>
    <div class="k">完成时间 makespan</div>
    <div class="d good">{(ds['makespan']-fs['makespan'])/fs['makespan']:+.1%} ↓</div></div>
  <div class="kpi"><div class="v">{fs['p95_latency']:.0f} → {ds['p95_latency']:.0f}s</div>
    <div class="k">p95 端到端延迟</div>
    <div class="d good">{(ds['p95_latency']-fs['p95_latency'])/fs['p95_latency']:+.1%} ↓</div></div>
  <div class="kpi"><div class="v">{fs['staging_full_ticks']} → {ds['staging_full_ticks']}s</div>
    <div class="k">暂存区满载时长</div>
    <div class="d good">{(ds['staging_full_ticks']-fs['staging_full_ticks'])/fs['staging_full_ticks']:+.1%} ↓</div></div>
  <div class="kpi"><div class="v">{fs['rework_total_seconds']:.0f} → {ds['rework_total_seconds']:.0f} worker·s</div>
    <div class="k">重复处理总量</div>
    <div class="d bad">{(ds['rework_total_seconds']-fs['rework_total_seconds'])/fs['rework_total_seconds']:+.1%} ↑</div></div>
</div>

<div class="callout">
<strong>关键张力</strong>：归档限写时，盲目扩解析只会把 40 格暂存区堆满并把解析 worker 反压挂住
（固定池满载 {fs['staging_full_ticks']}s、反压 {fs['block_seconds']:.0f} worker·s）。
动态策略在高水位把容量挪向归档并停止新解析，暂存几乎不再触顶；代价是 {ds['preemptions']} 次
仅限可重试作业的抢占，带来 {ds['preempt_rework_seconds']:.0f} worker·s 的策略性返工——
这是用确定的小量重复处理，换掉长时间的容量死等与排队。
</div>

<h2>3. 时间线：暂存占用与累计完成</h2>
<figure>
  <img src="figures/fig1_timeline.png" alt="暂存占用与累计完成时间线">
  <figcaption>图 1：灰带为后端限写窗口，虚线倒三角为节点消失时刻。固定池（蓝）在 t≈400 后长期贴着 40 上限，
  动态策略（橙）在 32 高水位附近主动回落；累计完成曲线在第一次限写后开始分叉。</figcaption>
</figure>

<h2>4. 占用结构：24 个进程都在做什么</h2>
<figure>
  <img src="figures/fig2_occupancy.png" alt="worker 占用结构堆叠图">
  <figcaption>图 2：30 秒滚动平均。左图固定池在限写期出现大片黄色（反压挂住）与灰色（归档池外的闲置），
  红色为宕机进程；右图动态池把闲置/被挂住的进程重新投入归档（绿色扩张），黄色反压基本消失。</figcaption>
</figure>

<h2>5. 重复处理与多种子稳健性</h2>
<figure>
  <img src="figures/fig3_rework_sweep.png" alt="返工拆分与多种子对比">
  <figcaption>图 3：左——动态策略的总返工更高，但增量全部来自策略抢占（橙），故障返工两策略相当；
  中/右——5 个随机种子下动态策略 makespan 与暂存满载时长全部占优。</figcaption>
</figure>

<h3>5 个种子的逐项数据</h3>
<table>
<thead><tr><th>seed</th><th class='num'>makespan 固定</th><th class='num'>makespan 动态</th>
<th class='num'>满载秒 固定</th><th class='num'>满载秒 动态</th>
<th class='num'>返工 固定</th><th class='num'>返工 动态</th></tr></thead>
<tbody>{''.join(sweep_rows)}</tbody>
</table>

<h2>6. 完整指标对照（主种子，含全部中间计数）</h2>
<table>
<thead><tr><th>指标</th><th class='num'><span class="tag fix">fixed</span>固定分池</th>
<th class='num'><span class="tag dyn">dynamic</span>动态借用</th><th class='num'>动态相对差异</th></tr></thead>
<tbody>{''.join(rows)}</tbody>
</table>
<p class="sub">利用率口径：忙碌 worker 数 / 当前角色容量（宕机进程不计入分母）；
差异列绿色=动态更优、红色=更差，方向按指标语义自动判定。</p>

<h2>7. 解读与适用边界</h2>
<div class="card">
<ol>
  <li><strong>动态借用赢在资源割裂的消除</strong>：限写与归档节点故障叠加时，固定池的 16 个解析进程
      既不能帮忙归档、又被暂存上限挂住；动态池把这部分容量转为归档吞吐，makespan 与 p95 延迟显著改善，
      且 5/5 种子稳定复现。</li>
  <li><strong>水位线迟滞是必要的</strong>：80% 借归档、45% 才释放，避免容量在两池间来回抖动；
      缩容只走"不续约"（空闲 worker 回家），抢占只在高水位触发。</li>
  <li><strong>不可重建结果决定了抢占边界</strong>：fragile 作业永远不被抢占，
      且老化条目强制保归档容量——所以两策略的 fragile 丢失数处于同一量级，
      动态策略没有以丢失不可重建结果为代价换取速度。</li>
  <li><strong>代价是真实的</strong>：抢占只落在可重试作业上，产生约
      {ds['preempt_rework_seconds']:.0f} worker·s 返工；当解析工作量远大于归档、或抢占成本很高时，
      应调高高水位阈值或关闭抢占、只保留空闲借用。</li>
</ol>
</div>

<p class="sub">复现：<code>python -I scheduler_sim/run.py</code>（主仿真+不变量自检）、
<code>python -I scheduler_sim/sweep.py</code>（多种子）、
<code>python -I scheduler_sim/plots.py</code>（出图）、
<code>python -I scheduler_sim/report.py</code>（本报告）。原始数据见 <code>results/</code>。</p>
</div>
</body>
</html>
"""


def main():
    html = build_html()
    out = os.path.join(RES, "report.html")
    with open(out, "w") as f:
        f.write(html)
    print("wrote", os.path.relpath(out, ROOT))


if __name__ == "__main__":
    main()
