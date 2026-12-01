"""Canonical research service used by the research workflow."""

from __future__ import annotations

from typing import Any, Callable

from lumavest.agents import Intent, cast
from lumavest.agents.widget_grid import materialize_recipe, normalize_widget

from .llm_persona import fanout_llm_reports, gateway_usable
from .research_context import load_research_context
from .research_contracts import normalize_analyst_results
from .rules_persona import fanout_rules_reports, persona_summary_widget, synthesize_rules_verdict


def result_widgets(metrics: dict[str, Any], verdict: dict[str, Any], *, recipe: str = "research-board") -> list[dict[str, Any]]:
    """投研收口默认走预制栅格；缺数据的 slot 仍保留结构，便于前端骨架一致。"""
    rows = metrics.get("rows", [])
    summary = str(verdict.get("summary") or "")
    summary_type = "MarkdownDetail" if len(summary) > 240 else "MarkdownSummary"
    data = {
        "verdict": verdict,
        "summary": {"markdown": summary, "previewLimit": 240},
        "metrics": {
            "metrics": [
                {"label": "持仓数", "value": metrics.get("positions", 0)},
                {"label": "总市值", "value": metrics.get("totalMarketValue", 0)},
                {"label": "盈亏", "value": metrics.get("totalPnl", 0)},
                {"label": "前三集中度", "value": f"{metrics.get('top3Pct', 0)}%"},
            ],
        },
        "allocation": {
            "items": [
                {"label": r.get("symbol") or r.get("name") or "未知", "value": r.get("weightPct", 0)}
                for r in rows[:8]
            ],
            "unit": "%",
            "max": 100,
        },
    }
    try:
        widgets = materialize_recipe(recipe, data)
    except KeyError:
        widgets = materialize_recipe("research-board", data)
    out: list[dict[str, Any]] = []
    for widget in widgets:
        if widget.get("topicKey") == "allocation" and not rows:
            continue
        if widget.get("topicKey") == "summary":
            widget = {**widget, "type": summary_type, "data": data["summary"]}
        out.append(normalize_widget(widget))
    return out


def resolve_cast_agents(values: dict[str, Any]) -> list[str]:
    """Prefer explicit cast → UI selection → intent casting (always keeps evidence)."""
    for key in ("agents_cast", "selected_agents"):
        raw = values.get(key) or []
        if isinstance(raw, list) and raw:
            agents = [str(item).strip() for item in raw if str(item).strip()]
            if agents and "evidence" not in agents:
                agents.append("evidence")
            # de-dupe, preserve order
            seen: set[str] = set()
            ordered: list[str] = []
            for agent in agents:
                if agent not in seen:
                    seen.add(agent)
                    ordered.append(agent)
            return ordered

    intent_raw = str(values.get("intent") or "POSITION_REVIEW")
    try:
        intent = Intent(intent_raw) if intent_raw in {i.value for i in Intent} else Intent.POSITION_REVIEW
    except ValueError:
        intent = Intent.POSITION_REVIEW
    return [spec.id for spec in cast(intent)]


def _build_payload(
    *,
    context: dict[str, Any],
    agents: list[str],
    metrics: dict[str, Any],
    reports: list[dict[str, Any]],
    llm_flag: bool | str,
    recipe: str,
) -> dict[str, Any]:
    verdict = synthesize_rules_verdict(reports, metrics)
    widgets = result_widgets(metrics, verdict, recipe=recipe)
    order = 40
    for report in reports:
        if report.get("agent") == "evidence":
            continue
        widgets.append(persona_summary_widget(report, order=order))
        order += 1
    return normalize_analyst_results({
        "llm": llm_flag,
        "market": context.get("market"),
        "query": context.get("query"),
        "intent": context.get("intent"),
        "symbols": list(context.get("symbols") or []),
        "userPreferences": list(context.get("userPreferences") or []),
        "metrics": metrics,
        "reports": reports,
        "verdict": verdict,
        "divergenceScore": verdict.get("divergenceScore"),
        "tally": verdict.get("tally"),
        "gridRecipe": recipe,
        "widgets": widgets,
        "fetchedAt": context.get("fetchedAt"),
        "source": context.get("source"),
        "agents_cast": agents,
    })


def analyze_research(values: dict[str, Any]) -> dict[str, Any]:
    """Run multi-persona research: LLM fanout when gateway is usable, else rules.

    Gateway is read from ``values['gateway']`` (HybridRuntime / LASP entry already
    puts it there). Per-agent LLM failures degrade to rules; over-budget or missing
    key degrades the whole cast. Evidence stays rules-only.
    """
    context = load_research_context(values)
    merged = {**values, **context}
    agents = resolve_cast_agents(merged)
    metrics = dict(context.get("metrics") or {})
    recipe = str(values.get("grid_recipe") or values.get("gridRecipe") or "research-board")
    query = str(context.get("query") or "")
    intent = str(context.get("intent") or "")
    gateway = values.get("gateway")
    memories = list(values.get("recalled_memories") or values.get("user_preferences") or [])
    skill_addon = str(values.get("skill_prompt_addon") or "")

    if gateway_usable(gateway):
        reports, llm_flag = fanout_llm_reports(
            gateway,
            agents,
            metrics,
            query=query,
            intent=intent,
            market=str(context.get("market") or ""),
            memories=memories,
            skill_addon=skill_addon,
        )
    else:
        reports = fanout_rules_reports(agents, metrics, query=query, intent=intent)
        llm_flag = False

    return _build_payload(
        context=context,
        agents=agents,
        metrics=metrics,
        reports=reports,
        llm_flag=llm_flag,
        recipe=recipe,
    )


def make_analyze_research(gateway: Any = None) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """Bind a gateway into the analysis callable for explicit dependency injection."""

    def _analyze(values: dict[str, Any]) -> dict[str, Any]:
        merged = dict(values or {})
        if gateway is not None and merged.get("gateway") is None:
            merged["gateway"] = gateway
        return analyze_research(merged)

    return _analyze


__all__ = ["analyze_research", "make_analyze_research", "resolve_cast_agents", "result_widgets"]
