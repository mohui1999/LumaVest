"""Deterministic per-persona research reports (offline / budget fallback).

Each persona gets a differentiated stance from the same portfolio metrics.
No persona recalculates per-position avg_cost / market_value / pnl.
"""

from __future__ import annotations

from typing import Any

from lumavest import config as cfg_mod
from lumavest.agents import CATALOG, AgentId
from lumavest.agents.widget_grid import normalize_widget
from lumavest.orchestrator import rules

from .research_contracts import (
    divergence_from_reports,
    normalize_report,
    normalize_stance,
    tally_from_reports,
)


def _num(value: Any) -> float:
    try:
        if value is None or value == "":
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _top(metrics: dict[str, Any]) -> dict[str, Any] | None:
    rows = metrics.get("rows") or []
    return rows[0] if rows else None


def _metric_evidence(metrics: dict[str, Any], *, field: str, source: str = "sqlite:holdings") -> str:
    return f"{field}={metrics.get(field)} · source={source}"


def _report(
    agent: str,
    *,
    stance: str,
    confidence: int,
    summary: str,
    points: list[dict[str, str]],
    risks: list[str] | None = None,
) -> dict[str, Any]:
    return normalize_report({
        "agent": agent,
        "stance": stance,
        "confidence": confidence,
        "summary": summary,
        "points": points,
        "risks": risks or [],
        "source": "rules",
    })


def _empty_portfolio_report(agent: str) -> dict[str, Any]:
    return _report(
        agent,
        stance="WAIT",
        confidence=20,
        summary="本地库暂无持仓，无法形成流派判断。",
        points=[{"text": "持仓数为 0", "evidence": "positions=0 · source=sqlite:holdings"}],
        risks=["请先同步或录入持仓"],
    )


def persona_report(agent: str, metrics: dict[str, Any], *, query: str = "", intent: str = "") -> dict[str, Any]:
    """Build one rules-backed persona report from portfolio metrics."""
    cfg = cfg_mod.load()
    cap = float(cfg.risk.max_single_position_pct)
    positions = int(metrics.get("positions") or 0)
    if positions <= 0:
        return _empty_portfolio_report(agent)

    top = _top(metrics) or {}
    top_sym = str(top.get("symbol") or "?")
    top_pct = _num(top.get("weightPct"))
    top3 = _num(metrics.get("top3Pct"))
    total_pnl = _num(metrics.get("totalPnl"))
    winners = int(metrics.get("winners") or 0)
    losers = int(metrics.get("losers") or 0)
    concentrated = top_pct > cap or top3 > 70
    pnl_positive = total_pnl > 0

    if agent == AgentId.RISK.value:
        stance = "TRIM" if concentrated else ("HOLD" if losers <= winners else "TRIM")
        veto_point = (
            f"{top_sym} 占 {top_pct}%，超过单一持仓上限 {cap}%"
            if top_pct > cap else f"前三集中度 {top3}%"
        )
        return _report(
            agent,
            stance=stance,
            confidence=70 if concentrated else 55,
            summary=("集中度越界，建议优先降风险。" if concentrated else "组合风险指标未触及硬阈值。"),
            points=[
                {"text": veto_point, "evidence": _metric_evidence(metrics, field="top3Pct")},
                {
                    "text": f"亏损面 {losers}/{positions}",
                    "evidence": _metric_evidence(metrics, field="losers"),
                },
            ],
            risks=["集中度回升", "相关性上升时回撤放大"],
        )

    if agent == AgentId.BULL.value:
        # Bull always argues the long case so debate_gate can see real opposition.
        stance = "ADD" if (pnl_positive or winners > 0) else "BUY"
        return _report(
            agent,
            stance=stance,
            confidence=58 if pnl_positive else 46,
            summary=(
                "浮盈支撑加仓叙事，集中度问题可用分批解决。"
                if pnl_positive else
                "回撤视为加仓窗口，空头把波动当成了趋势。"
            ),
            points=[
                {
                    "text": f"组合浮盈亏 {total_pnl}",
                    "evidence": _metric_evidence(metrics, field="totalPnl"),
                },
                {
                    "text": f"盈利持仓 {winners} / {positions}",
                    "evidence": _metric_evidence(metrics, field="winners"),
                },
            ],
            risks=["集中度上升会抵消浮盈优势"] if concentrated else ["行情反转"],
        )

    if agent == AgentId.BEAR.value:
        stance = "SELL" if concentrated and not pnl_positive else ("TRIM" if concentrated or losers > winners else "HOLD")
        return _report(
            agent,
            stance=stance,
            confidence=65 if concentrated or losers > winners else 48,
            summary=("结构与浮亏同向，空头论据占优。" if concentrated or not pnl_positive else "多头有浮盈，但结构风险仍在。"),
            points=[
                {
                    "text": f"前三集中度 {top3}%",
                    "evidence": _metric_evidence(metrics, field="top3Pct"),
                },
                {
                    "text": f"亏损持仓 {losers} 个",
                    "evidence": _metric_evidence(metrics, field="losers"),
                },
            ],
            risks=["逼空式反弹"],
        )

    if agent == AgentId.VALUE.value:
        stance = "TRIM" if top_pct > cap else "HOLD"
        return _report(
            agent,
            stance=stance,
            confidence=50,
            summary=f"价值视角先看仓位是否过分押注 {top_sym}。",
            points=[{
                "text": f"最大持仓 {top_sym} 权重 {top_pct}%",
                "evidence": f"weightPct={top_pct} · symbol={top_sym} · source=sqlite:holdings",
            }],
            risks=["缺乏估值分位数据时只能谈仓位"],
        )

    if agent == AgentId.GROWTH.value:
        stance = "HOLD" if pnl_positive else "TRIM"
        return _report(
            agent,
            stance=stance,
            confidence=45,
            summary="成长视角缺少增速数据，仅能参考浮盈分布。",
            points=[{
                "text": f"盈利/亏损持仓 {winners}/{losers}",
                "evidence": _metric_evidence(metrics, field="winners"),
            }],
            risks=["无 TAM/增速序列，结论偏弱"],
        )

    if agent == AgentId.TECHNIC.value:
        return _report(
            agent,
            stance="HOLD",
            confidence=35,
            summary="技术面需要行情序列；当前仅有持仓快照。",
            points=[{
                "text": "缺少 chart/quote 序列，方向判断数据不足",
                "evidence": "market.chart unavailable in rules path",
            }],
            risks=["无量价确认"],
        )

    if agent == AgentId.MACRO.value:
        return _report(
            agent,
            stance="HOLD",
            confidence=40,
            summary="宏观官在离线规则路径只提示组合风险环境，不下宏观定调。",
            points=[{
                "text": f"组合持仓 {positions} 个，总市值 {metrics.get('totalMarketValue')}",
                "evidence": _metric_evidence(metrics, field="totalMarketValue"),
            }],
            risks=["无利率/汇率实时序列"],
        )

    if agent == AgentId.INCOME.value:
        return _report(
            agent,
            stance="HOLD",
            confidence=40,
            summary="吃息视角需要股息记录；规则路径仅确认持仓存在。",
            points=[{
                "text": f"可审视持仓 {positions} 个",
                "evidence": _metric_evidence(metrics, field="positions"),
            }],
            risks=["股息日历未接入本路径"],
        )

    if agent == AgentId.QUANT.value:
        stance = "TRIM" if concentrated else "HOLD"
        return _report(
            agent,
            stance=stance,
            confidence=55 if concentrated else 45,
            summary=("执行层建议先削减超限仓位，再谈加仓节奏。" if concentrated else "暂无强制调仓触发器。"),
            points=[{
                "text": f"单一上限 {cap}%；当前最大 {top_pct}%",
                "evidence": f"max_single_position_pct={cap}; weightPct={top_pct}",
            }],
            risks=["分批节奏需结合实时报价"],
        )

    if agent == AgentId.CONTRARIAN.value:
        stance = "TRIM" if winners > losers and concentrated else "HOLD"
        return _report(
            agent,
            stance=stance,
            confidence=48,
            summary="一致浮盈且仓位集中时，逆向官默认提高警惕。",
            points=[{
                "text": f"浮盈持仓占比偏高且前三 {top3}%",
                "evidence": _metric_evidence(metrics, field="top3Pct"),
            }],
            risks=["拥挤交易反转"],
        )

    if agent == AgentId.FINANCIAL_REPORT.value:
        return _report(
            agent,
            stance="HOLD",
            confidence=30,
            summary="财报分析需要报告原文；规则路径仅标记待核验。",
            points=[{
                "text": "三大报表字段未在本地持仓上下文中提供",
                "evidence": "financial-report data unavailable",
            }],
            risks=["勿把缺失数据当成造假信号"],
        )

    if agent == AgentId.EVIDENCE.value:
        rows = metrics.get("rows") or []
        points = [
            {
                "text": "组合汇总指标来自本地 holdings 原样引用后的派生聚合",
                "evidence": _metric_evidence(metrics, field="totalMarketValue"),
            },
            {
                "text": f"持仓行数 {len(rows)}",
                "evidence": _metric_evidence(metrics, field="positions"),
            },
        ]
        if top:
            points.append({
                "text": f"最大持仓 {top_sym} 市值/权重原样引用库内字段",
                "evidence": f"marketValue={top.get('marketValue')} weightPct={top_pct}",
            })
        return _report(
            agent,
            stance="HOLD",
            confidence=80,
            summary="已核对组合层指标均可回溯到本地持仓快照。",
            points=points,
            risks=[],
        )

    # Default / unknown persona — stay conservative.
    _ = query, intent
    baseline = rules.rule_verdict(metrics)
    return _report(
        agent,
        stance=normalize_stance(baseline.get("verdict")),
        confidence=int(baseline.get("confidence") or 40),
        summary=str(baseline.get("summary") or "规则基线结论。")[:240],
        points=[{
            "text": f"持仓 {positions}，前三集中度 {top3}%",
            "evidence": _metric_evidence(metrics, field="top3Pct"),
        }],
        risks=["未识别流派，退回组合基线"],
    )


def fanout_rules_reports(
    agents: list[str],
    metrics: dict[str, Any],
    *,
    query: str = "",
    intent: str = "",
) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    seen: set[str] = set()
    for agent in agents:
        agent_id = str(agent or "").strip()
        if not agent_id or agent_id in seen:
            continue
        seen.add(agent_id)
        reports.append(persona_report(agent_id, metrics, query=query, intent=intent))
    return reports


def synthesize_rules_verdict(
    reports: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    """Merge persona tallies onto the conservative rules baseline."""
    baseline = rules.rule_verdict(metrics)
    tally = tally_from_reports(reports)
    divergence = divergence_from_reports(
        reports,
        baseline=float(baseline.get("divergenceScore") or 10),
    )
    risk_report = next((r for r in reports if r.get("agent") == "risk"), None)
    bull = next((r for r in reports if r.get("agent") == "bull"), None)
    bear = next((r for r in reports if r.get("agent") == "bear"), None)

    verdict = normalize_stance(baseline.get("verdict"))
    if risk_report and risk_report.get("stance") in {"TRIM", "SELL"} and verdict == "HOLD":
        verdict = str(risk_report["stance"])
    if tally["bear"] > tally["bull"] + tally["neutral"]:
        verdict = "TRIM" if verdict in {"HOLD", "WAIT", "ADD"} else verdict

    confidence = int(baseline.get("confidence") or 50)
    if reports:
        confs = [int(r.get("confidence") or 0) for r in reports if r.get("agent") not in {"evidence", "host"}]
        if confs:
            confidence = int(round(sum(confs) / len(confs)))

    summary_bits = [str(baseline.get("summary") or "").strip()]
    if bull and bear:
        summary_bits.append(
            f"多空规则分歧：多头 {bull.get('stance')} / 空头 {bear.get('stance')}。"
        )
    if risk_report:
        summary_bits.append(str(risk_report.get("summary") or ""))

    return {
        "verdict": verdict,
        "confidence": confidence,
        "divergenceScore": divergence,
        "tally": tally,
        "veto": baseline.get("veto"),
        "actions": list(baseline.get("actions") or []),
        "summary": " ".join(bit for bit in summary_bits if bit)[:320],
    }


def persona_summary_widget(report: dict[str, Any], *, order: int = 40) -> dict[str, Any]:
    agent = str(report.get("agent") or "host")
    try:
        spec = CATALOG.get(AgentId(agent))
    except ValueError:
        spec = None
    title = spec.name if spec else agent
    lines = [
        f"**{report.get('stance')}** · 置信度 {report.get('confidence')}",
        str(report.get("summary") or ""),
    ]
    for point in report.get("points") or []:
        evidence = point.get("evidence") or ""
        lines.append(f"- {point.get('text')}" + (f"（{evidence}）" if evidence else ""))
    return normalize_widget({
        "id": f"persona-{agent}",
        "type": "MarkdownSummary",
        "version": "1.0",
        "agent": agent,
        "topicKey": f"persona-{agent}",
        "title": title,
        "layout": {"zone": "main", "span": 6, "order": order},
        "state": "ready",
        "data": {"markdown": "\n\n".join(line for line in lines if line).strip(), "previewLimit": 240},
        "evidence": [
            {"label": point.get("text"), "source": point.get("evidence")}
            for point in (report.get("points") or [])
            if point.get("evidence")
        ],
        "source": "rules",
    })


__all__ = [
    "fanout_rules_reports",
    "persona_report",
    "persona_summary_widget",
    "synthesize_rules_verdict",
]
