"""Intent → fixed execution plan (no ReAct planner LLM).

Server-owned IntentStage classifies with ``route_capability(..., prefer_llm=True)``.
This module only binds a deterministic first action and a tiny post-tool finish
policy so HybridRuntime can run without a planner model loop.
"""

from __future__ import annotations

import re
from typing import Any

from lumavest.market_symbols import extract_market_symbols

_NEWS_HINTS = ("新闻", "资讯", "公告", "消息", "舆情")
_SEARCH_HINTS = ("搜索", "网上", "互联网", "最新", *_NEWS_HINTS)
_CHART_REQUEST = re.compile(r"走势|历史(?:股价|价格|行情)|[kK]\s*线|\b(?:price trend|price history|chart)\b", re.I)
_CHART_PERIODS = (
    (r"半年|[六6]\s*个?月|\b6\s*(?:mo|months?)\b", "6mo", "1wk"),
    (r"[三3]\s*个?月|\b3\s*(?:mo|months?)\b", "3mo", "1d"),
    (r"[一1]\s*个?月|\b1\s*(?:mo|months?)\b", "1mo", "1d"),
    (r"[五5]\s*年|\b5\s*(?:y|years?)\b", "5y", "1mo"),
    (r"[两二2]\s*年|\b2\s*(?:y|years?)\b", "2y", "1wk"),
    (r"[一1]\s*年|\b1\s*(?:y|years?)\b", "1y", "1wk"),
)


def plan_from_intent(
    decision: dict[str, Any],
    *,
    query: str = "",
    has_image: bool = False,
) -> dict[str, Any]:
    """Map one intent decision to a frozen ``planDecision`` action envelope."""
    capability = str(decision.get("capability") or "").strip().lower()
    text = query or str(decision.get("query") or "")
    symbols = extract_market_symbols(text, decision.get("symbols") or [])
    reply = str(decision.get("reply") or "").strip()

    if capability in {"chat", "clarify"}:
        question = reply or ("请补充你想分析或查询的标的与目标。" if capability == "clarify" else "")
        if capability == "clarify" and not reply:
            return {
                "action": {
                    "kind": "ask_user",
                    "name": "ask_user",
                    "args": {"question": question or "请补充股票代码或任务类型。"},
                },
                "reason": str(decision.get("reason") or "意图不足，需要澄清"),
            }
        return {
            "action": {
                "kind": "finish",
                "name": "finish",
                "args": {"reply": reply or "你好！我是 LumaVest 投资助手。告诉我你的目标即可。"},
            },
            "reason": str(decision.get("reason") or "对话回复"),
        }

    if capability == "ingest" or has_image and capability not in {"analyze", "query"}:
        return {
            "action": {"kind": "workflow", "name": "ingest", "args": {}},
            "reason": str(decision.get("reason") or "录入任务进入固定审批 workflow"),
        }

    if capability == "analyze":
        # Phase-1: when symbols are known, quote first so the UI can「顺手挂」行情卡,
        # then make_intent_decider continues into the research workflow.
        if symbols:
            return {
                "action": {
                    "kind": "tool",
                    "name": "builtin:market.quote",
                    "args": {"symbols": symbols},
                },
                "reason": str(decision.get("reason") or "分析前先挂实时行情"),
            }
        return {
            "action": {"kind": "workflow", "name": "research", "args": {}},
            "reason": str(decision.get("reason") or "投研任务进入固定研究 workflow"),
        }

    if capability == "query":
        if any(word in text for word in _NEWS_HINTS) or (not symbols and _is_search_request(text)):
            return {
                "action": {
                    "kind": "tool",
                    "name": "builtin:web.search",
                    "args": {"query": text, "limit": 5},
                },
                "reason": str(decision.get("reason") or "查询公开互联网信息"),
            }
        if len(symbols) == 1 and _CHART_REQUEST.search(text) and not any(
            word in text for word in ("今天", "今日", "日内", "分时")
        ):
            range_, interval = next(
                ((range_, interval) for pattern, range_, interval in _CHART_PERIODS
                 if re.search(pattern, text, re.I)),
                ("3mo", "1d"),
            )
            return {
                "action": {
                    "kind": "tool",
                    "name": "builtin:market.chart",
                    "args": {"symbol": symbols[0], "range": range_, "interval": interval},
                },
                "reason": "查询历史价格走势",
            }
        if symbols:
            return {
                "action": {
                    "kind": "tool",
                    "name": "builtin:market.quote",
                    "args": {"symbols": symbols},
                },
                "reason": str(decision.get("reason") or "查询实时行情"),
            }
        if _is_search_request(text) or _looks_like_open_web(text):
            return {
                "action": {
                    "kind": "tool",
                    "name": "builtin:web.search",
                    "args": {"query": text, "limit": 5},
                },
                "reason": str(decision.get("reason") or "缺少明确代码，改用互联网搜索"),
            }
        return {
            "action": {
                "kind": "ask_user",
                "name": "ask_user",
                "args": {"question": "请补充股票代码，或说明要查的指数/新闻。"},
            },
            "reason": "query 意图缺少可执行标的",
        }

    # Unknown / legacy agent → clarify rather than invent a ReAct planner loop.
    return {
        "action": {
            "kind": "ask_user",
            "name": "ask_user",
            "args": {"question": reply or "请补充股票代码或任务类型。"},
        },
        "reason": str(decision.get("reason") or "无法绑定执行计划"),
    }


def make_intent_decider(fixed: dict[str, Any] | None = None):
    """Return a HybridRuntime decide callable bound to intent (not a planner LLM)."""

    def decide(envelope: dict[str, Any]) -> dict[str, Any]:
        state = envelope.get("state") or {}
        intent = state.get("intent_decision") or state.get("intentDecision") or {}
        if not isinstance(intent, dict):
            intent = {}
        capability = str(intent.get("capability") or "").strip().lower()

        if _tool_completed(state, "builtin:market.quote"):
            # Analyze turns quote first, then enter the fixed research workflow.
            if capability == "analyze":
                return {
                    "action": {"kind": "workflow", "name": "research", "args": {}},
                    "reason": "行情已挂载，进入投研 workflow",
                }
            return {
                "action": {"kind": "finish", "name": "finish", "args": {}},
                "reason": "查询工具已完成，展示已取得的结果",
            }
        if _tool_completed(state, "builtin:web.search"):
            return {
                "action": {"kind": "finish", "name": "finish", "args": {}},
                "reason": "搜索已完成，展示已取得的结果",
            }
        if _tool_completed(state, "builtin:market.chart"):
            return {
                "action": {"kind": "finish", "name": "finish", "args": {}},
                "reason": "历史走势查询已完成",
            }

        plan = fixed
        if not isinstance(plan, dict) or not isinstance(plan.get("action"), dict):
            plan = state.get("plan_decision") or state.get("planDecision")
        if isinstance(plan, dict) and isinstance(plan.get("action"), dict):
            return plan

        return plan_from_intent(
            intent,
            query=str(state.get("query") or ""),
            has_image=bool(state.get("images")),
        )

    return decide


def _tool_completed(state: dict[str, Any], tool_id: str) -> bool:
    last_action = state.get("last_action") or {}
    return (
        state.get("last_action_status") == "completed"
        and last_action.get("kind") == "tool"
        and last_action.get("name") == tool_id
        and isinstance(state.get("last_tool_result"), dict)
        and state["last_tool_result"].get("ok") is True
    )


def _is_search_request(query: str) -> bool:
    return any(word in (query or "").lower() for word in _SEARCH_HINTS)


def _looks_like_open_web(query: str) -> bool:
    return any(word in (query or "") for word in ("腾讯", "阿里", "英伟达", "特斯拉"))


__all__ = ["plan_from_intent", "make_intent_decider"]
