"""投研 Agent 工作流的共享状态与结构化结果。

该模块不依赖具体编排框架，便于 CLI、桌面端和可选 LangGraph 适配器共用。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, TypedDict


class ContextBundle(TypedDict, total=False):
    """所有 Agent 必须看到的同一份只读事实。"""

    market: str
    portfolio: dict[str, Any]
    holdings: list[dict[str, Any]]
    metrics: dict[str, Any]
    constraints: dict[str, Any]
    symbols: list[str]
    query: str
    fetched_at: str
    user_preferences: list[dict[str, Any]]


class ResearchState(TypedDict, total=False):
    """一次研究运行的可持久化状态。"""

    run_id: str
    query: str
    intent: str
    symbols: list[str]
    context: ContextBundle
    selected_agents: list[str]
    analyst_results: dict[str, dict[str, Any]]
    evidence_results: list[dict[str, Any]]
    debate_rounds: list[dict[str, Any]]
    divergence_score: float
    risk_views: list[dict[str, Any]]
    verdict: dict[str, Any] | None
    widgets: list[dict[str, Any]]
    events: list[dict[str, Any]]
    fallback_reason: str | None
    tokens_used: int
    cost_usd: float


@dataclass
class NodeResult:
    """节点输出：状态增量和可选的事件。"""

    patch: dict[str, Any] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)


def merge_state(state: ResearchState, result: NodeResult) -> ResearchState:
    """合并节点结果，列表字段采用追加语义，其余字段覆盖。"""
    for key, value in result.patch.items():
        if key in {"events", "widgets", "debate_rounds", "risk_views", "evidence_results"}:
            state[key] = [*(state.get(key) or []), *(value or [])]  # type: ignore[literal-required]
        else:
            state[key] = value  # type: ignore[literal-required]
    if result.events:
        state["events"] = [*(state.get("events") or []), *result.events]
    return state


__all__ = ["ContextBundle", "NodeResult", "ResearchState", "merge_state"]
