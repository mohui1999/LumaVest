"""Risk roundtable: optional LLM three-seat review with rules fallback."""

from __future__ import annotations

from typing import Any

from lumavest import config as cfg_mod
from lumavest.orchestrator.prompts import risk_prompt

from .llm_persona import gateway_usable

_ROLES = ("aggressive", "conservative", "neutral")
_VALID = frozenset({"APPROVE", "REDUCE", "VETO"})


def _portfolio_block(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "rows": list(metrics.get("rows") or []),
        "totalMarketValue": metrics.get("totalMarketValue"),
        "totalPnl": metrics.get("totalPnl"),
        "positions": metrics.get("positions"),
        "top3Pct": metrics.get("top3Pct"),
    }


def _plan_text(state_values: dict[str, Any]) -> str:
    result = state_values.get("analyst_results") or {}
    verdict = result.get("verdict") if isinstance(result, dict) else {}
    bits = [
        str((verdict or {}).get("summary") or ""),
        f"基线裁决: {(verdict or {}).get('verdict') or state_values.get('stance') or 'HOLD'}",
    ]
    rounds = state_values.get("debate_rounds") or []
    if rounds:
        last = rounds[-1]
        bits.append(
            f"辩论末轮: 多头 {last.get('bullStance')} / 空头 {last.get('bearStance')} · "
            f"{last.get('hostNote') or ''}"
        )
    risk_report = next(
        (r for r in (result.get("reports") or []) if isinstance(r, dict) and r.get("agent") == "risk"),
        None,
    ) if isinstance(result, dict) else None
    if risk_report:
        bits.append(f"风控官: {risk_report.get('stance')} · {risk_report.get('summary')}")
    return "\n".join(bit for bit in bits if bit).strip() or "（暂无明确交易计划，仅审组合风险）"


def _normalize_view(raw: dict[str, Any], *, role: str, source: str) -> dict[str, Any]:
    stance = str(raw.get("stance") or "APPROVE").upper()
    if stance not in _VALID:
        stance = "APPROVE"
    conditions = [str(c).strip()[:120] for c in (raw.get("conditions") or []) if str(c).strip()]
    max_pct = raw.get("maxPositionPct")
    try:
        max_pct = float(max_pct) if max_pct is not None else None
    except (TypeError, ValueError):
        max_pct = None
    return {
        "role": role,
        "stance": stance,
        "reason": str(raw.get("reason") or "").strip()[:160],
        "maxPositionPct": max_pct,
        "conditions": conditions[:4],
        "veto": stance == "VETO",
        "source": source,
    }


def _rules_views(metrics: dict[str, Any], risk_report: dict[str, Any] | None) -> list[dict[str, Any]]:
    cfg = cfg_mod.load()
    cap = float(cfg.risk.max_single_position_pct)
    top1 = float(metrics.get("top1Pct") or 0)
    top3 = float(metrics.get("top3Pct") or 0)
    concentrated = top1 > cap or top3 > 70
    persona_stance = str((risk_report or {}).get("stance") or "HOLD")

    aggressive = _normalize_view({
        "stance": "REDUCE" if concentrated and persona_stance == "SELL" else ("APPROVE" if not concentrated else "REDUCE"),
        "reason": "机会成本优先；集中度问题可用分批消化。" if concentrated else "未触及硬阈值，可维持敞口。",
        "maxPositionPct": cap,
        "conditions": ["分批调仓"] if concentrated else [],
    }, role="aggressive", source="rules")

    conservative = _normalize_view({
        "stance": "VETO" if top1 > cap * 1.5 else ("REDUCE" if concentrated or persona_stance in {"TRIM", "SELL"} else "APPROVE"),
        "reason": (risk_report or {}).get("summary") or (
            f"前三集中度 {top3}% / 单一 {top1}%，优先降风险。" if concentrated else "风险指标可接受。"
        ),
        "maxPositionPct": min(cap, 20.0),
        "conditions": ["单一持仓回到上限内"] if concentrated else [],
    }, role="conservative", source="rules")

    neutral = _normalize_view({
        "stance": "REDUCE" if concentrated else "APPROVE",
        "reason": "在进攻与防守之间，先处理越界仓位。" if concentrated else "维持观察，无需否决。",
        "maxPositionPct": cap,
        "conditions": ["复核相关性"] if concentrated else [],
    }, role="neutral", source="rules")
    return [aggressive, conservative, neutral]


def _llm_view(gateway: Any, role: str, *, plan: str, metrics: dict[str, Any], market: str, lang: str) -> dict[str, Any] | None:
    if not gateway_usable(gateway):
        return None
    try:
        raw = gateway.chat_json(
            [{"role": "user", "content": risk_prompt(role, plan, _portfolio_block(metrics), market, lang)}],
            deep=False,
        )
        if not isinstance(raw, dict):
            return None
        return _normalize_view(raw, role=role, source="llm")
    except Exception:  # noqa: BLE001
        return None


def run_risk_roundtable(
    *,
    gateway: Any = None,
    state_values: dict[str, Any] | None = None,
    metrics: dict[str, Any] | None = None,
    market: str = "",
    lang: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return ``(views, aggregate)`` for risk.verdict / synthesizer."""
    cfg = cfg_mod.load()
    values = dict(state_values or {})
    metrics = dict(metrics or values.get("metrics") or (values.get("analyst_results") or {}).get("metrics") or {})
    language = lang or cfg.output_language
    market_id = market or str(values.get("market") or cfg.portfolio.default_market)
    plan = _plan_text(values)
    result = values.get("analyst_results") or {}
    risk_report = next(
        (r for r in (result.get("reports") or []) if isinstance(r, dict) and r.get("agent") == "risk"),
        None,
    ) if isinstance(result, dict) else None

    views: list[dict[str, Any]] = []
    if gateway_usable(gateway):
        for role in _ROLES:
            view = _llm_view(gateway, role, plan=plan, metrics=metrics, market=market_id, lang=language)
            if view is None:
                # Fall back per-seat so a single bad role does not blank the table.
                fallback = next(v for v in _rules_views(metrics, risk_report) if v["role"] == role)
                views.append(fallback)
            else:
                views.append(view)
    else:
        views = _rules_views(metrics, risk_report)

    veto_views = [v for v in views if v.get("stance") == "VETO"]
    reduce_views = [v for v in views if v.get("stance") == "REDUCE"]
    veto = bool(veto_views)
    reason = None
    if veto_views:
        reason = veto_views[0].get("reason") or "风控圆桌否决"
    elif values.get("analyst_results", {}).get("verdict", {}).get("veto"):
        reason = values["analyst_results"]["verdict"]["veto"]
        veto = True

    sources = {v.get("source") for v in views}
    if sources == {"llm"}:
        source: bool | str = "llm"
    elif "llm" in sources:
        source = "partial"
    else:
        source = "rules"

    aggregate = {
        "veto": veto,
        "reason": reason,
        "reduceCount": len(reduce_views),
        "approveCount": sum(1 for v in views if v.get("stance") == "APPROVE"),
        "views": views,
        "source": source,
        "stance": "VETO" if veto else ("REDUCE" if reduce_views else "APPROVE"),
    }
    return views, aggregate


__all__ = ["run_risk_roundtable"]
