"""Compatibility shim: intent-bound execution replaces the ReAct planner LLM.

``make_planner_decider`` historically ran a Planner LLM ReAct loop. Intent is
now classified exclusively by ``route_capability(..., prefer_llm=True)`` in the
server IntentStage; this module only exposes the deterministic intent→action
binding used by HybridRuntime.
"""

from __future__ import annotations

from typing import Any

from .intent_plan import make_intent_decider, plan_from_intent


def make_planner_decider(gateway: Any = None, cfg: Any = None, registry: Any = None):
    """Return an intent-bound decide callable.

    ``gateway`` / ``cfg`` / ``registry`` are accepted for call-site compatibility
    but unused — planning no longer calls an LLM.
    """
    del gateway, cfg, registry
    return make_intent_decider()


__all__ = ["make_planner_decider", "make_intent_decider", "plan_from_intent"]
