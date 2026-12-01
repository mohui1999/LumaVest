"""Canonical nodes for the protected research workflow."""

from __future__ import annotations

from typing import Any, Callable

from lumavest.agents import AGENT_COLORS, CATALOG, AgentId
from lumavest.agents.widget_grid import normalize_widget

from .debate_service import run_debate
from .dependencies import RuntimeDependencies
from .evidence_guard import guard_reports
from .protocol import AgentEvent, NodeResult, RunState
from .research_context import load_research_context
from .research_contracts import normalize_analyst_results
from .research_service import analyze_research, resolve_cast_agents
from .risk_service import run_risk_roundtable
from .synthesize_service import synthesize_final


def _agent_meta(agent_id: str) -> dict[str, Any]:
    try:
        spec = CATALOG.get(AgentId(agent_id))
    except ValueError:
        spec = None
    return {
        "agentId": agent_id,
        "name": spec.name if spec else agent_id,
        "color": AGENT_COLORS.get(agent_id, "white"),
        "emoji": spec.emoji if spec else "",
        "style": spec.style if spec else "",
    }


def make_research_nodes(deps: RuntimeDependencies | None) -> dict[str, Callable[[RunState], NodeResult]]:
    dependencies = deps or RuntimeDependencies()

    def context(state: RunState) -> NodeResult:
        loader = dependencies.load_research_context or load_research_context
        ctx = loader(state.values)
        return NodeResult({
            "context_ready": True,
            "research_query": ctx.get("query") or state.values.get("query", ""),
            "query": ctx.get("query") or state.values.get("query", ""),
            "market": ctx.get("market"),
            "intent": ctx.get("intent"),
            "symbols": list(ctx.get("symbols") or []),
            "portfolio_rows": list(ctx.get("portfolio_rows") or []),
            "metrics": dict(ctx.get("metrics") or {}),
            "userPreferences": list(ctx.get("userPreferences") or []),
            "fetchedAt": ctx.get("fetchedAt"),
            "source": ctx.get("source"),
        })

    def casting(state: RunState) -> NodeResult:
        agents = resolve_cast_agents(state.values)
        events = [
            AgentEvent("agent.spawn", {**_agent_meta(agent_id), "order": index})
            for index, agent_id in enumerate(agents)
        ]
        return NodeResult({"agents_cast": agents, "selected_agents": agents}, events=events)

    def analysts(state: RunState) -> NodeResult:
        runner = dependencies.run_analysis or analyze_research
        raw = runner(state.values)
        # Injected stubs (tests) may return a partial dict — normalize when possible.
        if isinstance(raw, dict) and ("reports" in raw or "verdict" in raw or "metrics" in raw):
            result = normalize_analyst_results(raw)
        else:
            result = dict(raw or {})
            result.setdefault("reports", [])
            if "verdict" not in result and "stance" in result:
                result["verdict"] = {
                    "verdict": result.get("stance"),
                    "confidence": result.get("confidence") or 0,
                    "divergenceScore": result.get("divergenceScore") or 0,
                    "tally": result.get("tally") or {"bull": 0, "bear": 0, "neutral": 1},
                    "veto": result.get("veto"),
                    "summary": result.get("summary") or "",
                    "actions": list(result.get("actions") or []),
                }

        events: list[AgentEvent] = []
        for report in result.get("reports") or []:
            agent_id = str(report.get("agent") or "")
            if not agent_id:
                continue
            events.append(AgentEvent("agent.status", {
                **_agent_meta(agent_id),
                "status": "done",
                "stance": report.get("stance"),
                "confidence": report.get("confidence"),
                "source": report.get("source"),
            }))
        if not result.get("reports"):
            for agent_id in state.values.get("agents_cast") or []:
                events.append(AgentEvent("agent.status", {
                    **_agent_meta(str(agent_id)),
                    "status": "done",
                    "source": "injected",
                }))
        return NodeResult({"analyst_results": result}, events=events)

    def evidence(state: RunState) -> NodeResult:
        if "analyst_results" not in state.values:
            raise ValueError("evidence gate requires analyst results")
        result = dict(state.values.get("analyst_results") or {})
        metrics = result.get("metrics") if isinstance(result.get("metrics"), dict) else {}
        if not metrics:
            metrics = dict(state.values.get("metrics") or {})
        cleaned_reports, items, summary = guard_reports(result.get("reports") or [], metrics)
        result["reports"] = cleaned_reports
        result["evidenceSummary"] = summary
        # Keep fetchedAt/source on items when context has them.
        fetched = str(state.values.get("fetchedAt") or result.get("fetchedAt") or "")
        source = str(result.get("source") or state.values.get("source") or "sqlite:holdings")
        for item in items:
            item.setdefault("fetchedAt", fetched)
            if item.get("source") in {None, "", "sqlite:holdings"} and item.get("label") in {
                "组合总市值", "前三集中度",
            }:
                item["source"] = source
        widget = normalize_widget({
            "id": "research-evidence",
            "type": "EvidenceList",
            "version": "1.0",
            "agent": "evidence",
            "topicKey": "evidence",
            "title": "数据溯源",
            "layout": {"zone": "evidence", "span": 12, "order": 90},
            "state": "ready" if summary.get("scrubbed", 0) == 0 else "partial",
            "data": {"items": items, "summary": summary},
            "source": source,
        }) if items else None
        events = [AgentEvent("widget.emit", {"widget": widget})] if widget else []
        return NodeResult(
            {
                "analyst_results": result,
                "evidence_checked": True,
                "evidence_items": items,
                "evidence_summary": summary,
            },
            events=events,
        )

    def debate_gate(state: RunState) -> NodeResult:
        result = state.values.get("analyst_results") or {}
        verdict = result.get("verdict", result) if isinstance(result, dict) else {}
        score = float(
            (verdict.get("divergenceScore") if isinstance(verdict, dict) else None)
            or result.get("divergenceScore")
            or state.values.get("divergence_score")
            or 0
        )
        cast_agents = {
            str(agent)
            for agent in (state.values.get("agents_cast") or state.values.get("selected_agents") or [])
        }
        has_sides = {"bull", "bear"}.issubset(cast_agents) or any(
            str(report.get("agent")) in {"bull", "bear"}
            for report in (result.get("reports") or [])
            if isinstance(report, dict)
        )
        required = score >= 25 and has_sides
        return NodeResult(
            {"divergence_score": score, "debate_required": required},
            events=[AgentEvent("debate.gate", {
                "divergenceScore": score,
                "required": required,
                "hasBullBear": has_sides,
            })],
            next_node="debate_arena" if required else "risk_roundtable",
        )

    def debate_arena(state: RunState) -> NodeResult:
        result = dict(state.values.get("analyst_results") or {})
        reports = list(result.get("reports") or [])
        baseline = float(state.values.get("divergence_score") or result.get("divergenceScore") or 40)
        rounds, event_payloads, final_score, source = run_debate(
            gateway=state.values.get("gateway"),
            query=str(state.values.get("query") or state.values.get("research_query") or ""),
            reports=reports,
            baseline_divergence=baseline,
        )
        # Persist debate-adjusted divergence onto the analyst verdict for synthesizer/risk.
        verdict = dict(result.get("verdict") or {})
        if verdict:
            verdict["divergenceScore"] = final_score
            result["verdict"] = verdict
        result["divergenceScore"] = final_score
        events = [AgentEvent("debate.round", payload) for payload in event_payloads]
        return NodeResult(
            {
                "debate_rounds": rounds,
                "divergence_score": final_score,
                "debate_source": source,
                "analyst_results": result,
            },
            events=events,
            next_node="risk_roundtable",
        )

    def risk_roundtable(state: RunState) -> NodeResult:
        views, aggregate = run_risk_roundtable(
            gateway=state.values.get("gateway"),
            state_values=state.values,
            metrics=state.values.get("metrics") or (state.values.get("analyst_results") or {}).get("metrics"),
            market=str(state.values.get("market") or ""),
        )
        return NodeResult(
            {"risk_views": views, "risk_aggregate": aggregate},
            events=[AgentEvent("risk.verdict", aggregate)],
        )

    def synthesize(state: RunState) -> NodeResult:
        final, widgets, source = synthesize_final(
            gateway=state.values.get("gateway"),
            state_values=state.values,
        )
        result = dict(state.values.get("analyst_results") or {})
        result["verdict"] = final
        result["finalSource"] = source
        events = [AgentEvent("widget.emit", {"widget": widget}) for widget in widgets if isinstance(widget, dict)]
        events.append(AgentEvent("run.verdict", {
            "verdict": final.get("verdict"),
            "confidence": final.get("confidence"),
            "divergenceScore": final.get("divergenceScore"),
            "summary": final.get("summary"),
            "veto": final.get("veto"),
            "tally": final.get("tally"),
            "source": source,
        }))
        return NodeResult(
            {"verdict": final, "widgets": widgets, "analyst_results": result, "final_source": source},
            events=events,
        )

    def validate_widgets(state: RunState) -> NodeResult:
        widgets = state.values.get("widgets", [])
        if not isinstance(widgets, list):
            raise ValueError("widgets must be a list")
        actual = {
            str(widget.get("type")) for widget in widgets
            if isinstance(widget, dict) and widget.get("type")
        }
        # After synthesizer a research run must expose VerdictCard (+ EvidenceList when audited).
        if state.values.get("final_source") is not None or isinstance(state.values.get("verdict"), dict):
            if "VerdictCard" not in actual:
                raise ValueError("missing required widget: VerdictCard")
            if state.values.get("evidence_items") and "EvidenceList" not in actual:
                raise ValueError("missing required widget: EvidenceList")
        expected = {
            widget
            for skill in state.values.get("skill_constraints", [])
            for widget in skill.get("widgets", [])
        }
        missing = sorted(expected - actual)
        if missing:
            raise ValueError(f"missing required skill widgets: {', '.join(missing)}")
        return NodeResult({"widgets": widgets, "widget_errors": []})

    def persist(_state: RunState) -> NodeResult:
        return NodeResult({"persisted": True})

    return {
        "context_builder": context, "casting": casting,
        "fanout_analysts": analysts, "evidence_gate": evidence,
        "debate_gate": debate_gate, "debate_arena": debate_arena,
        "risk_roundtable": risk_roundtable,
        "synthesizer": synthesize, "validate_widgets": validate_widgets,
        "persist_and_stream": persist,
    }


__all__ = ["make_research_nodes"]
