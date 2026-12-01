"""Canonical query service backed exclusively by ToolRegistry."""

from __future__ import annotations

from typing import Any

from lumavest.tools import ToolContext, ToolRegistry

from .protocol import AgentEvent, NodeResult


def execute_query(registry: ToolRegistry, *, query: str, symbols: list[str],
                  run_id: str, market: str = "us") -> NodeResult:
    """Execute read-only query tools and convert results to runtime events."""
    context = ToolContext(run_id=run_id, agent="query", market=market,
                          max_permission="network", allow={
                              "builtin:market.quote", "builtin:portfolio.holdings",
                          }, registry=registry)
    events: list[AgentEvent] = []
    results: dict[str, Any] = {}
    if symbols:
        result = registry.invoke_by_id("builtin:market.quote",
                                       {"symbols": [str(s).upper() for s in symbols]},
                                       ctx=context)
        results["quotes"] = result
        events.append(AgentEvent("query.result", {"kind": "quotes", "result": result}))
    if not symbols or any(word in (query or "") for word in ("持仓", "成本", "市值", "仓位", "盈亏")):
        result = registry.invoke_by_id("builtin:portfolio.holdings", {"market": market}, ctx=context)
        results["holdings"] = result
        events.append(AgentEvent("query.result", {"kind": "holdings", "result": result}))
    return NodeResult({"query_results": results}, events=events)


__all__ = ["execute_query"]
