"""Optional LLM persona fanout with per-agent rules fallback.

Failures never abort the research workflow: a broken or over-budget model
falls back to ``rules_persona`` for that agent (or the whole cast).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any, Callable

from lumavest import config as cfg_mod
from lumavest.orchestrator.prompts import analyst_prompt

from .research_contracts import normalize_report
from .rules_persona import persona_report


def gateway_usable(gateway: Any) -> bool:
    """True when a gateway exists, is in budget, and looks callable."""
    if gateway is None:
        return False
    chat_json = getattr(gateway, "chat_json", None)
    if not callable(chat_json):
        return False
    budget_ok = getattr(gateway, "budget_ok", None)
    if callable(budget_ok):
        try:
            if not budget_ok():
                return False
        except Exception:  # noqa: BLE001 - budget probe must not kill the run
            return False
    return True


def _portfolio_for_prompt(metrics: dict[str, Any]) -> dict[str, Any]:
    """Pass metrics (incl. rows) through as the prompt portfolio block."""
    return {
        "rows": list(metrics.get("rows") or []),
        "totalMarketValue": metrics.get("totalMarketValue"),
        "totalPnl": metrics.get("totalPnl"),
        "positions": metrics.get("positions"),
        "top3Pct": metrics.get("top3Pct"),
    }


def run_llm_persona(
    gateway: Any,
    agent: str,
    *,
    query: str,
    metrics: dict[str, Any],
    market: str,
    lang: str,
    memories: list[dict[str, Any]] | None = None,
    skill_addon: str = "",
) -> dict[str, Any] | None:
    """Call the model for one persona. Return None on any failure/budget miss."""
    if agent == "evidence":
        # Provenance stays deterministic; LLM must not invent sources.
        return None
    if not gateway_usable(gateway):
        return None
    try:
        prompt = analyst_prompt(
            agent,
            query,
            _portfolio_for_prompt(metrics),
            market,
            lang,
            memories=memories,
            skill_addon=skill_addon,
        )
        raw = gateway.chat_json([{"role": "user", "content": prompt}], deep=False)
        if not isinstance(raw, dict):
            return None
        return normalize_report({**raw, "agent": agent, "source": "llm"}, agent=agent)
    except Exception:  # noqa: BLE001 - degrade to rules for this agent
        return None


def fanout_llm_reports(
    gateway: Any,
    agents: list[str],
    metrics: dict[str, Any],
    *,
    query: str = "",
    intent: str = "",
    market: str = "",
    lang: str | None = None,
    memories: list[dict[str, Any]] | None = None,
    skill_addon: str = "",
    max_workers: int | None = None,
    rules_fallback: Callable[..., dict[str, Any]] = persona_report,
) -> tuple[list[dict[str, Any]], bool | str]:
    """Fan out personas; each LLM miss falls back to rules.

    Returns ``(reports, llm_flag)`` where ``llm_flag`` is ``True`` / ``False`` /
    ``\"partial\"``.
    """
    cfg = cfg_mod.load()
    language = lang or cfg.output_language
    market_id = market or cfg.portfolio.default_market
    workers = max(1, int(max_workers or cfg.debate.max_parallel_agents))

    ordered = [str(a).strip() for a in agents if str(a).strip()]
    seen: set[str] = set()
    cast_list: list[str] = []
    for agent in ordered:
        if agent not in seen:
            seen.add(agent)
            cast_list.append(agent)

    def _one(agent: str) -> dict[str, Any]:
        if agent == "evidence":
            return rules_fallback(agent, metrics, query=query, intent=intent)
        llm_report = run_llm_persona(
            gateway,
            agent,
            query=query,
            metrics=metrics,
            market=market_id,
            lang=language,
            memories=memories,
            skill_addon=skill_addon,
        )
        if llm_report is not None:
            return llm_report
        return rules_fallback(agent, metrics, query=query, intent=intent)

    reports_by_agent: dict[str, dict[str, Any]] = {}
    if not gateway_usable(gateway):
        for agent in cast_list:
            reports_by_agent[agent] = rules_fallback(agent, metrics, query=query, intent=intent)
    elif len(cast_list) == 1 or workers == 1:
        for agent in cast_list:
            reports_by_agent[agent] = _one(agent)
    else:
        with ThreadPoolExecutor(max_workers=min(workers, len(cast_list))) as pool:
            futures = {pool.submit(_one, agent): agent for agent in cast_list}
            for future in as_completed(futures):
                agent = futures[future]
                try:
                    reports_by_agent[agent] = future.result()
                except Exception:  # noqa: BLE001
                    reports_by_agent[agent] = rules_fallback(
                        agent, metrics, query=query, intent=intent,
                    )

    reports = [reports_by_agent[agent] for agent in cast_list if agent in reports_by_agent]
    sources = {str(r.get("source") or "rules") for r in reports if r.get("agent") != "evidence"}
    if not sources or sources == {"rules"}:
        llm_flag: bool | str = False
    elif sources == {"llm"}:
        llm_flag = True
    else:
        llm_flag = "partial"
    return reports, llm_flag


__all__ = ["fanout_llm_reports", "gateway_usable", "run_llm_persona"]
