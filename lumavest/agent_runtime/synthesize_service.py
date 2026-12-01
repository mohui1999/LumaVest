"""Final research synthesizer: optional LLM verdict + sanitized actions/widgets."""

from __future__ import annotations

from typing import Any

from lumavest import config as cfg_mod
from lumavest.agents.widget_grid import normalize_widget
from lumavest.orchestrator.prompts import final_prompt

from .evidence_guard import allowed_numbers_from_metrics
from .llm_persona import gateway_usable
from .research_contracts import empty_tally, normalize_stance
from .research_service import result_widgets
from .rules_persona import persona_summary_widget, synthesize_rules_verdict


def _portfolio_block(metrics: dict[str, Any]) -> dict[str, Any]:
    return {
        "rows": list(metrics.get("rows") or []),
        "totalMarketValue": metrics.get("totalMarketValue"),
        "totalPnl": metrics.get("totalPnl"),
        "positions": metrics.get("positions"),
        "top3Pct": metrics.get("top3Pct"),
    }


def _plan_and_risk_text(values: dict[str, Any]) -> tuple[str, str]:
    result = values.get("analyst_results") or {}
    verdict = result.get("verdict") if isinstance(result, dict) else {}
    plan = str((verdict or {}).get("summary") or "")
    rounds = values.get("debate_rounds") or []
    if rounds:
        last = rounds[-1]
        plan = (
            f"{plan}\n辩论: 多 {last.get('bullStance')} / 空 {last.get('bearStance')} · "
            f"{last.get('hostNote') or ''}"
        ).strip()
    risk_views = values.get("risk_views") or []
    risk_text = "\n".join(
        f"- {v.get('role') or 'risk'}: {v.get('stance')} · {v.get('reason')}"
        for v in risk_views if isinstance(v, dict)
    ) or "（无风控意见）"
    return plan or "（暂无计划摘要）", risk_text


def _known_symbols(metrics: dict[str, Any]) -> set[str]:
    return {
        str(row.get("symbol") or "").upper()
        for row in (metrics.get("rows") or [])
        if isinstance(row, dict) and row.get("symbol")
    }


def _price_allowed(value: Any, allowed: set[str]) -> bool:
    if value is None or value == "":
        return True
    try:
        number = float(value)
    except (TypeError, ValueError):
        return False
    forms = {
        f"{number:.4f}".rstrip("0").rstrip(".") or "0",
        str(int(number)) if float(number).is_integer() else str(number),
        f"{number:.2f}",
    }
    return bool(forms & allowed)


def sanitize_actions(
    actions: list[dict[str, Any]] | None,
    metrics: dict[str, Any],
) -> list[dict[str, Any]]:
    """Keep at most 5 actions; drop unknown symbols; null-out invented prices."""
    allowed = allowed_numbers_from_metrics(metrics)
    symbols = _known_symbols(metrics)
    out: list[dict[str, Any]] = []
    for raw in actions or []:
        if not isinstance(raw, dict):
            continue
        symbol = str(raw.get("symbol") or "").upper().strip()
        if symbols and symbol and symbol not in symbols:
            continue
        action = str(raw.get("action") or "").upper()
        if action not in {"BUY", "ADD", "TRIM", "SELL", "HOLD"}:
            continue
        price = raw.get("price")
        stop = raw.get("stopLoss")
        take = raw.get("takeProfit")
        qty = raw.get("qty")
        out.append({
            "action": action,
            "symbol": symbol or None,
            "price": price if _price_allowed(price, allowed) else None,
            "qty": qty if _price_allowed(qty, allowed) else None,
            "reason": str(raw.get("reason") or "").strip()[:160],
            "stopLoss": stop if _price_allowed(stop, allowed) else None,
            "takeProfit": take if _price_allowed(take, allowed) else None,
        })
        if len(out) >= 5:
            break
    return out


def _rules_final(values: dict[str, Any], metrics: dict[str, Any]) -> dict[str, Any]:
    result = values.get("analyst_results") or {}
    reports = list(result.get("reports") or []) if isinstance(result, dict) else []
    baseline = synthesize_rules_verdict(reports, metrics) if reports else dict(result.get("verdict") or {})
    if not baseline:
        baseline = {
            "verdict": "HOLD",
            "confidence": 40,
            "divergenceScore": float(values.get("divergence_score") or 0),
            "tally": empty_tally(),
            "veto": None,
            "actions": [],
            "summary": "规则终裁：信息不足，维持观察。",
        }
    aggregate = values.get("risk_aggregate") or {}
    if aggregate.get("veto"):
        baseline["veto"] = aggregate.get("reason") or baseline.get("veto") or "风控圆桌否决"
        if baseline.get("verdict") in {"BUY", "ADD", "HOLD"}:
            baseline["verdict"] = "TRIM"
        baseline["summary"] = (
            f"{baseline.get('summary') or ''} 风控否决：{baseline['veto']}"
        ).strip()[:320]
    elif aggregate.get("stance") == "REDUCE" and baseline.get("verdict") in {"BUY", "ADD"}:
        baseline["verdict"] = "HOLD"
    baseline["divergenceScore"] = float(
        values.get("divergence_score")
        or baseline.get("divergenceScore")
        or 0
    )
    baseline["actions"] = sanitize_actions(baseline.get("actions"), metrics)
    baseline["source"] = "rules"
    return baseline


def _llm_final(gateway: Any, values: dict[str, Any], metrics: dict[str, Any], *, market: str, lang: str) -> dict[str, Any] | None:
    if not gateway_usable(gateway):
        return None
    plan, risk_text = _plan_and_risk_text(values)
    try:
        raw = gateway.chat_json(
            [{
                "role": "user",
                "content": final_prompt(
                    str(values.get("query") or ""),
                    plan,
                    risk_text,
                    _portfolio_block(metrics),
                    market,
                    lang,
                ),
            }],
            deep=True,
        )
        if not isinstance(raw, dict):
            return None
        aggregate = values.get("risk_aggregate") or {}
        veto = raw.get("veto")
        if aggregate.get("veto") and not veto:
            veto = aggregate.get("reason")
        return {
            "verdict": normalize_stance(raw.get("verdict"), default="HOLD"),
            "confidence": max(0, min(100, int(raw.get("confidence") or 0))),
            "targetPrice": raw.get("targetPrice") if _price_allowed(raw.get("targetPrice"), allowed_numbers_from_metrics(metrics)) else None,
            "stopLoss": raw.get("stopLoss") if _price_allowed(raw.get("stopLoss"), allowed_numbers_from_metrics(metrics)) else None,
            "divergenceScore": float(
                raw.get("divergenceScore")
                or values.get("divergence_score")
                or 0
            ),
            "tally": dict(raw.get("tally") or empty_tally()),
            "veto": veto,
            "actions": sanitize_actions(raw.get("actions"), metrics),
            "summary": str(raw.get("summary") or "").strip()[:320],
            "source": "llm",
        }
    except Exception:  # noqa: BLE001
        return None


def build_final_widgets(
    *,
    metrics: dict[str, Any],
    verdict: dict[str, Any],
    reports: list[dict[str, Any]] | None = None,
    evidence_items: list[dict[str, Any]] | None = None,
    evidence_summary: dict[str, Any] | None = None,
    recipe: str = "research-board",
) -> list[dict[str, Any]]:
    widgets = result_widgets(metrics, verdict, recipe=recipe)
    # Ensure VerdictCard carries the final verdict payload even if recipe mapping differs.
    has_verdict = any(w.get("type") == "VerdictCard" for w in widgets)
    if not has_verdict:
        widgets.insert(0, normalize_widget({
            "id": "research-verdict",
            "type": "VerdictCard",
            "agent": "host",
            "topicKey": "verdict",
            "title": "综合结论",
            "layout": {"zone": "hero", "span": 12, "order": 10},
            "state": "ready",
            "data": verdict,
        }))
    else:
        widgets = [
            {**w, "data": {**(w.get("data") or {}), **verdict}} if w.get("type") == "VerdictCard" else w
            for w in widgets
        ]

    order = 40
    for report in reports or []:
        if report.get("agent") in {"evidence", "host"}:
            continue
        widgets.append(persona_summary_widget(report, order=order))
        order += 1

    if evidence_items and not any(w.get("topicKey") == "evidence" for w in widgets):
        widgets.append(normalize_widget({
            "id": "research-evidence",
            "type": "EvidenceList",
            "agent": "evidence",
            "topicKey": "evidence",
            "title": "数据溯源",
            "layout": {"zone": "evidence", "span": 12, "order": 90},
            "state": "ready",
            "data": {"items": evidence_items, "summary": evidence_summary or {}},
        }))
    return widgets


def synthesize_final(
    *,
    gateway: Any = None,
    state_values: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], str]:
    """Return ``(final_verdict, widgets, source)``."""
    cfg = cfg_mod.load()
    values = dict(state_values or {})
    result = values.get("analyst_results") or {}
    metrics = dict(
        values.get("metrics")
        or (result.get("metrics") if isinstance(result, dict) else {})
        or {}
    )
    market = str(values.get("market") or cfg.portfolio.default_market)
    lang = cfg.output_language
    recipe = str(values.get("grid_recipe") or values.get("gridRecipe") or "research-board")

    final = _llm_final(gateway, values, metrics, market=market, lang=lang)
    if final is None:
        final = _rules_final(values, metrics)
    source = str(final.get("source") or "rules")

    reports = list(result.get("reports") or []) if isinstance(result, dict) else []
    # Avoid duplicating persona cards already embedded by analyze_research widgets.
    widgets = build_final_widgets(
        metrics=metrics,
        verdict=final,
        reports=[],  # persona cards already in prior widgets if present
        evidence_items=list(values.get("evidence_items") or []),
        evidence_summary=dict(values.get("evidence_summary") or {}),
        recipe=recipe,
    )
    # Prefer merging prior persona/summary widgets without losing VerdictCard refresh.
    prior = list(result.get("widgets") or []) if isinstance(result, dict) else []
    prior_persona = [
        w for w in prior
        if isinstance(w, dict) and str(w.get("topicKey") or "").startswith("persona-")
    ]
    if prior_persona:
        widgets.extend(prior_persona)
    _ = reports  # reserved for future host-only synthesis without prior widgets
    return final, widgets, source


__all__ = ["build_final_widgets", "sanitize_actions", "synthesize_final"]
