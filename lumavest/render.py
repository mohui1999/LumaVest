"""把 Agent 的结构化输出渲染成终端可视化块。

为什么不用网页
--------------
Agent 需要跑本地数据分析、调 duckdb、读写本地库 —— 命令行是一等公民，
能直接被 shell 脚本 / 定时任务 / MCP server 编排。
所以"可视化"要落在**终端**里：Rich Table / Panel / sparkline / 色块。

渲染规范
--------
* 每个组件左侧一条 3 空格宽的 Agent 主题色竖条，一眼看出是谁说的
* 标题即结论（写「集中度超标 78」而不是「集中度分析」）
* 涨跌色遵循中国习惯：**涨红跌绿**
* 每个数字块右下角带 ``ⓘ`` 溯源提示，指向 source + fetchedAt
"""

from __future__ import annotations

from typing import Any, Sequence

from rich import box
from rich.columns import Columns
from rich.console import Console, Group, RenderableType
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from lumavest.agents import AGENT_COLORS, AGENT_EMOJI

UP = "red"        # 涨 → 红（中国习惯）
DOWN = "green"    # 跌 → 绿

VERDICT_STYLE: dict[str, tuple[str, str]] = {
    "BUY":  ("强烈看多 · 建仓", "bold red"),
    "ADD":  ("加仓", "bold red"),
    "TRIM": ("减仓", "bold green"),
    "SELL": ("卖出 / 清仓", "bold green"),
    "HOLD": ("持有观察", "bold yellow"),
    "WAIT": ("暂不建议动作", "bold white"),
}


def _agent_bar(agent: str) -> str:
    return f"[{AGENT_COLORS.get(agent, 'white')}]▎[/]"


def _agent_label(agent: str, name: str = "") -> str:
    return f"{AGENT_EMOJI.get(agent, '•')} {name or agent}"


def _delta(value: float, unit: str = "%", signed: bool = True) -> Text:
    """带中国配色的涨跌数字。"""
    color = UP if value >= 0 else DOWN
    sign = "+" if signed and value >= 0 else ""
    return Text(f"{sign}{value:.2f}{unit}", style=color)


def _src(source: str, fetched: str = "") -> str:
    tail = f" · {fetched[11:19]}" if len(fetched) > 11 else ""
    return f"[dim]ⓘ {source}{tail}[/dim]" if source else ""


# ===========================================================================
# 组件渲染
# ===========================================================================
def verdict_card(spec: Any, console: Console | None = None) -> Panel:
    """① VerdictCard —— 每轮必产的主结论卡。"""
    d = spec["data"] if isinstance(spec, dict) else spec.data
    verdict = d.get("verdict", "WAIT")
    label, style = VERDICT_STYLE.get(verdict, (verdict, "bold"))
    conf = float(d.get("confidence", 0))
    divergence = float(d.get("divergenceScore", 0))
    tally = d.get("tally", {})

    filled = int(conf / 5)
    bar = Text()
    bar.append("█" * filled, style="yellow")
    bar.append("░" * (20 - filled), style="grey30")

    left = Table.grid(padding=(0, 3))
    left.add_column(style="dim"); left.add_column(justify="right")
    for k, v in (
        ("当前价", d.get("currentPrice")), ("目标价", d.get("targetPrice")),
        ("止损", d.get("stopLoss")), ("上行空间", d.get("upsidePct")),
    ):
        if v is None:
            continue
        if k == "上行空间":
            left.add_row(k, _delta(float(v)))
        else:
            left.add_row(k, Text(f"{v:,.4f}".rstrip("0").rstrip("."), style="bold"))

    tbar = Text()
    total = max(1, sum(tally.values()))
    for grp, color in (("bull", UP), ("bear", DOWN), ("neutral", "grey70")):
        n = tally.get(grp, 0)
        if n:
            tbar.append("█" * max(1, round(n / total * 24)), style=color)

    badge = "🟢" if divergence < 25 else "🟡" if divergence <= 55 else "🔴"
    body = Group(
        Columns([
            Group(Text("建议动作", style="dim"), Text(label, style=style + " blink" if False else style)),
            left,
        ], expand=True, equal=False),
        Text(""),
        Columns([Text("置信度 ", style="dim"), bar, Text(f" {conf:.0f}%", style="bold")], expand=False),
        Text(""),
        Text(tbar),
        Text(f"🐂{tally.get('bull',0)}  🐻{tally.get('bear',0)}  ⚪{tally.get('neutral',0)}   分歧度 {divergence:.0f} {badge}",
             style="dim"),
    )

    veto = d.get("veto")
    if veto:
        body = Group(body, Text(""), Text(f"⚠️  {veto}", style="coral"))

    agent = spec.get("agent", "host") if isinstance(spec, dict) else spec.agent
    title = spec["title"] if isinstance(spec, dict) else spec.title
    return Panel(
        body, title=f"{_agent_label(agent)} · {title}", border_style="bright_black",
        box=box.ROUNDED, padding=(1, 2), expand=True,
    )


def position_table(rows: Sequence[dict[str, Any]], *, title: str = "持仓透视", source: str = "") -> Table:
    """④ PositionTable —— 数字直接来自后端，本地不重算。"""
    t = Table(title=title, box=box.SIMPLE_HEAVY, title_style="bold", header_style="dim")
    t.add_column("代码", style="bold")
    t.add_column("名称", overflow="fold", max_width=18)
    t.add_column("券商", style="dim", max_width=12)
    t.add_column("数量", justify="right")
    t.add_column("均价", justify="right")
    t.add_column("现价", justify="right")
    t.add_column("盈亏%", justify="right")
    t.add_column("占比", justify="right")

    for r in rows:
        pct = r.get("pnlPct")
        pnl_cell = _delta(float(pct)) if pct is not None else Text("—", style="dim")
        w = r.get("weightPct")
        over = w is not None and float(w) > 15
        t.add_row(
            str(r.get("symbol", "")), str(r.get("shortName") or "—"), str(r.get("brokerName") or "—"),
            f"{float(r.get('quantity', 0)):g}",
            _fmt(r.get("avgCost")), _fmt(r.get("currentPrice")), pnl_cell,
            Text(f"{float(w):.1f}%" if w is not None else "—", style="red" if over else None),
        )
    if source:
        t.caption = _src(source)
    return t


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    return f"{float(v):,.4f}".rstrip("0").rstrip(".") or "0"


def sparkline(series: Sequence[float], *, width: int = 60) -> Text:
    """ASCII 迷你走势图（终端原生，无依赖）。"""
    if not series:
        return Text("")
    blocks = " ▁▂▃▄▅▆▇█"
    step = max(1, len(series) // width)
    sampled = series[::step][:width]
    lo, hi = min(sampled), max(sampled)
    rng = (hi - lo) or 1
    chars = "".join(blocks[min(8, int((v - lo) / rng * 8))] for v in sampled)
    end_up = sampled[-1] >= sampled[0]
    return Text(chars, style=UP if end_up else DOWN)


def trend_chart(candles: Sequence[dict[str, Any]], *, symbol: str, cost: float | None = None, title: str = "") -> Panel:
    """③ TrendChart —— 终端版 K 线走势（含你的持仓成本线）。"""
    closes = [float(c["close"]) for c in candles if c.get("close") is not None]
    line = sparkline(closes, width=64)

    rows: list[RenderableType] = [line]
    info = Table.grid(padding=(0, 2))
    info.add_column(style="dim"); info.add_column(justify="right")
    if closes:
        chg = (closes[-1] - closes[0]) / closes[0] * 100 if closes[0] else 0
        info.add_row("区间涨跌", _delta(chg))
        info.add_row("最高/最低", Text(f"{max(closes):.2f} / {min(closes):.2f}"))
    if cost is not None and closes:
        diff = (closes[-1] - cost) / cost * 100
        info.add_row(
            f"vs 你的均价 {cost:.4f}".rstrip("0").rstrip("."),
            _delta(diff),
        )
    rows.append(Text(""))
    rows.append(info)
    return Panel(Group(*rows), title=f"📉 {title or symbol} 走势", border_style="bright_black", box=box.ROUNDED)


def debate_stage(rounds: Sequence[dict[str, Any]], *, current: int = 0) -> Panel:
    """⑩ DebateStage —— 多空双栏辩论。"""
    if not rounds:
        return Panel("[dim]本轮未触发辩论（分歧度过低，直接收敛）[/dim]", title="⚖️ 辩论舞台")
    r = rounds[min(current, len(rounds) - 1)]

    def col(side: str, style: str, emoji: str) -> Table:
        t = Table.grid(padding=(0, 1))
        t.add_column()
        claims = r.get(side, {}).get("claims", [])
        for c in claims:
            t.add_row(Text(f"▸ {c}", style=style))
        reb = r.get(side, {}).get("rebuttal")
        if reb:
            t.add_row(Text(""))
            t.add_row(Text("— 反驳 —", style="dim"))
            t.add_row(Text(f"▸ {reb}", style=style))
        return t

    grid = Table.grid(padding=(0, 3), expand=True)
    grid.add_column(ratio=1); grid.add_column(ratio=1)
    grid.add_row(
        col("bull", UP, "🐂"),
        col("bear", DOWN, "🐻"),
    )
    body: list[RenderableType] = [grid]
    note = r.get("hostNote")
    if note:
        body += [Text(""), Text(f"🎙 {note}", style="italic dim")]
    return Panel(
        Group(*body),
        title=f"⚖️ 辩论舞台 · ROUND {r.get('index', current + 1)}/{len(rounds)}",
        border_style="bright_black", box=box.ROUNDED, padding=(1, 2),
    )


def action_plan(steps: Sequence[dict[str, Any]], *, effect: str = "") -> Panel:
    """⑮ ActionPlan —— 可执行步骤清单。"""
    t = Table.grid(padding=(0, 2))
    t.add_column(width=4); t.add_column(ratio=1)
    for i, s in enumerate(steps, 1):
        head = Text(s.get("action", ""), style="bold")
        body = f"{s.get('target', '')}  {s.get('price', '')}".strip()
        rationale = Text(f"  └ {s.get('rationale', '')}", style="dim")
        cell: RenderableType = Group(head, Text(body) if body else Text(""), rationale)
        t.add_row(Text(f"[{i}]", style="bold cyan"), cell)
    items: list[RenderableType] = [t]
    if effect:
        items += [Text(""), Text(effect, style="dim")]
    return Panel(Group(*items), title="🎲 操作清单", border_style="bright_black", box=box.ROUNDED, padding=(1, 2))


def consensus_gauge(agents: Sequence[dict[str, Any]], score: float) -> Panel:
    """② ConsensusGauge —— 谁在反对，一眼看清。"""
    t = Table.grid(padding=(0, 2))
    t.add_column(); t.add_column(ratio=1)
    for a in agents:
        stance = a.get("stance", "hold")
        color = {"buy": UP, "add": UP, "hold": "grey70", "trim": DOWN, "sell": DOWN}.get(stance, "grey70")
        t.add_row(
            Text(f"{AGENT_EMOJI.get(a['id'], '•')} {a.get('name', a['id'])}", style=color),
            Text(a.get("reason", ""), style="dim"),
        )
    filled = round(score / 5)
    bar = Text()
    bar.append("█" * filled, style="yellow")
    bar.append("░" * (20 - filled), style="grey30")
    return Panel(
        Group(Text(bar + Text(f"  {score:.0f}/100 共识", style="bold")), Text(""), t),
        title="🎙 共识仪表", border_style="bright_black", box=box.ROUNDED, padding=(1, 2),
    )


def agent_console(states: Sequence[dict[str, Any]]) -> Panel:
    """⑪ AgentConsole —— 运行中状态（让人感觉它们在干活）。"""
    t = Table.grid(padding=(0, 1))
    t.add_column(width=3); t.add_column(min_width=16); t.add_column(ratio=1)
    marks = {"running": ("●", "yellow"), "done": ("✔", "green"), "failed": ("✖", "red"), "pending": ("○", "dim")}
    for s in states:
        m, c = marks.get(s.get("status", "pending"), ("○", "dim"))
        line = Text.assemble((m, c), " ", (s.get("name", s.get("id", "")), ""), style=None)
        tail = s.get("output") or ""
        if s.get("status") == "running":
            tail = f"{s.get('elapsedMs', 0)/1000:.1f}s"
        t.add_row(line, Text(s.get("detail", ""), style="dim"), Text(str(tail), style="dim"))
    return Panel(t, title="🧠 思想流", border_style="bright_black", box=box.ROUNDED, padding=(0, 1))


def note_block(text: str) -> Panel:
    """⑯ NoteBlock —— 唯一允许大段文字的组件。"""
    return Panel(Text(text[:2000]), title="📝 备注", border_style="bright_black", box=box.ROUNDED)


# ---------------------------------------------------------------------------
def render_widget(spec: Any, console: Console) -> None:
    """按 type 分派渲染。未知类型降级为 NoteBlock。"""
    t = spec["type"] if isinstance(spec, dict) else spec.type
    data = spec["data"] if isinstance(spec, dict) else spec.data

    match t:
        case "VerdictCard":
            console.print(verdict_card(spec))
        case "PositionTable":
            console.print(position_table(data.get("rows", []), source=spec.get("source", "") if isinstance(spec, dict) else spec.source))
        case "TrendChart":
            console.print(trend_chart(data.get("candles", []), symbol=data.get("symbol", ""), cost=data.get("costLine")))
        case "DebateStage":
            for i in range(len(data.get("rounds", []))):
                console.print(debate_stage(data.get("rounds", []), current=i))
        case "ActionPlan":
            console.print(action_plan(data.get("steps", []), effect=data.get("expectedEffect", "")))
        case "ConsensusGauge":
            console.print(consensus_gauge(data.get("agents", []), data.get("finalScore", 0)))
        case "AgentConsole":
            console.print(agent_console(data.get("agents", [])))
        case _:
            console.print(note_block(data.get("markdown") or data.get("text") or str(data)[:500]))


__all__ = ["action_plan", "agent_console", "consensus_gauge", "debate_stage",
           "note_block", "position_table", "render_widget", "sparkline",
           "trend_chart", "verdict_card"]
