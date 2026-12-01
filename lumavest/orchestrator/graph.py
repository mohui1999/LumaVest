"""文档规定的投研工作流拓扑。

节点实现逐步迁移到这里；本文件先固定阶段边界和条件路由，避免业务逻辑继续
在 ``__init__.py`` 中无边界增长。
"""

from __future__ import annotations

from typing import Literal

from .state import ResearchState
from lumavest.agent_runtime import (CANONICAL_GRAPH_CONTRACT, CANONICAL_GRAPH_VERSION,
                                    CANONICAL_GRAPH_CONTENT_HASH, GRAPH_SCHEMA_VERSION,
                                    build_canonical_workflows, workflow_stage_order)

DebateRoute = Literal["debate", "risk_roundtable"]


def debate_route(state: ResearchState) -> DebateRoute:
    """按文档的分歧阈值决定是否进入 DebateArena。"""
    score = float(state.get("divergence_score") or 0)
    return "debate" if score >= 25 else "risk_roundtable"


def next_debate_route(state: ResearchState) -> Literal["debate", "risk_roundtable"]:
    """辩论后决定加赛或进入风控会审。"""
    score = float(state.get("divergence_score") or 0)
    rounds = len(state.get("debate_rounds") or [])
    max_rounds = int(state.get("context", {}).get("constraints", {}).get("max_debate_rounds", 2))
    if score > 55 and rounds < min(max_rounds, 3):
        return "debate"
    return "risk_roundtable"


def build_stage_order() -> tuple[str, ...]:
    """Return the live canonical research topology used by HybridRuntime."""
    return workflow_stage_order(build_canonical_workflows()["research"])


def graph_contract() -> dict:
    """Expose the immutable graph contract for inspection and linting."""
    return {"id": "lumavest", "version": CANONICAL_GRAPH_VERSION,
            "schemaVersion": GRAPH_SCHEMA_VERSION,
            "contentHash": CANONICAL_GRAPH_CONTENT_HASH,
            "workflows": CANONICAL_GRAPH_CONTRACT}


__all__ = ["build_stage_order", "graph_contract", "debate_route", "next_debate_route"]
