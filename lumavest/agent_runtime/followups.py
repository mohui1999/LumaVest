"""Contextual next-step chips after a turn (蚂蚁式「顺手挂」)。"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, timezone
from math import isfinite
from typing import Any

from lumavest.market_symbols import extract_market_symbols, is_broad_market_query


def build_followups(
    *,
    query: str = "",
    capability: str = "",
    symbols: list[str] | None = None,
) -> list[dict[str, str]]:
    """Return up to 3 follow-up chips: ``{id, label, query}``."""
    text = query or ""
    cap = str(capability or "").strip().lower()
    resolved = extract_market_symbols(text, symbols or [])
    primary = resolved[0] if resolved else ""
    broad_market = is_broad_market_query(text, resolved)

    if cap == "chat":
        return [
            {"id": "holdings", "label": "持仓分析", "query": "根据我的持仓做一次体检，指出集中度与主要风险"},
            {"id": "ashare", "label": "A股实时行情", "query": "看看今天A股实时行情"},
            {"id": "watch", "label": "解读个股信号", "query": "帮我解读一只近期值得关注的股票信号"},
        ]

    # A股/大盘查询：验收要求「解释今日涨跌」「对照我的持仓」，不要落到指数代码深挖。
    if cap == "query" and broad_market:
        return [
            {"id": "explain", "label": "解释今日涨跌", "query": "解释一下今天主要指数的涨跌原因"},
            {"id": "vs-portfolio", "label": "对照我的持仓", "query": "结合今天的行情，看看对我持仓有什么影响"},
            {"id": "news", "label": "相关资讯", "query": "搜索今天A股与主要指数相关的最新资讯"},
        ]

    if cap == "query" and primary:
        return [
            {
                "id": "deepen",
                "label": f"继续深挖 {primary}",
                "query": f"请深入分析 {primary} 的基本面、估值与风险，给出观察重点",
            },
            {
                "id": "watch",
                "label": f"帮我盯 {primary}",
                "query": f"帮我盯住 {primary}，说明近期需要关注的价位、事件与风险",
            },
            {
                "id": "vs-portfolio",
                "label": "对照我的持仓",
                "query": f"把 {primary} 和我当前持仓做个对比分析",
            },
        ]

    if cap == "query":
        return [
            {"id": "explain", "label": "解释今日涨跌", "query": "解释一下今天主要指数的涨跌原因"},
            {"id": "vs-portfolio", "label": "对照我的持仓", "query": "结合今天的行情，看看对我持仓有什么影响"},
            {"id": "news", "label": "相关资讯", "query": f"搜索与「{text[:40]}」相关的最新资讯"},
        ]

    if cap == "analyze" and primary:
        return [
            {
                "id": "quote",
                "label": f"查看 {primary} 行情",
                "query": f"查一下 {primary} 的实时行情",
            },
            {
                "id": "risk",
                "label": "审查风险",
                "query": f"从风控视角审查 {primary}，列出主要风险与否决点",
            },
            {
                "id": "vs-portfolio",
                "label": "对照持仓权重",
                "query": f"分析 {primary} 在我持仓中的权重是否过高，并给出调整建议",
            },
        ]

    if cap == "analyze":
        return [
            {"id": "risk", "label": "风险体检", "query": "对我的持仓做一次风险体检"},
            {"id": "concentration", "label": "集中度", "query": "分析我的持仓集中度，指出过度集中的标的"},
            {"id": "weekly", "label": "本周复盘", "query": "帮我做一份本周持仓复盘"},
        ]

    if cap == "ingest":
        return [
            {"id": "holdings", "label": "查看持仓", "query": "展示我当前持仓概览"},
            {"id": "risk", "label": "录入后体检", "query": "持仓已更新，请做一次风险体检"},
            {"id": "quote", "label": "刷新行情", "query": "根据我的持仓刷新一遍实时行情"},
        ]

    return [
        {"id": "holdings", "label": "持仓分析", "query": "根据我的持仓做一次体检"},
        {"id": "ashare", "label": "A股行情", "query": "看看今天A股实时行情"},
        {"id": "deepen", "label": "解读个股", "query": "帮我解读一只股票的关键信号"},
    ]


def quote_widget_from_tool_result(result: dict[str, Any]) -> dict[str, Any] | None:
    """Build a MarketOverview WidgetSpec from a successful quote tool result."""
    if not isinstance(result, dict) or result.get("ok") is False:
        return None
    data = result.get("data") if isinstance(result.get("data"), dict) else {}
    rows = data.get("rows") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    return {
        "id": "global-market",
        "type": "MarketOverview",
        "version": "1.0",
        "agent": "macro",
        "topicKey": "global-market",
        "title": "实时行情",
        "layout": {"zone": "hero", "span": 12, "order": 0},
        "state": "ready",
        "data": {
            "rows": rows,
            "requested": data.get("requested") or [],
            "note": data.get("note") or "",
        },
        "evidence": {
            "source": result.get("source") or "market-adapter",
            "fetchedAt": next(
                (str(row.get("fetchedAt") or "") for row in rows if row.get("fetchedAt")),
                str(result.get("fetchedAt") or data.get("fetchedAt") or ""),
            ),
        },
    }


def _bar_date(value: Any) -> date | None:
    try:
        if isinstance(value, (int, float)) or (isinstance(value, str) and value.isdecimal()):
            timestamp = float(value)
            if isinstance(value, str) and len(value) == 8:
                return datetime.strptime(value, "%Y%m%d").date()
            if timestamp >= 1_000_000_000_000:
                timestamp /= 1000
            return datetime.fromtimestamp(timestamp, tz=timezone.utc).date()
        if isinstance(value, str):
            return date.fromisoformat(value[:10])
    except (ValueError, OverflowError, OSError):
        pass
    return None


def chart_widget_from_tool_result(result: dict[str, Any], *, range_: str) -> dict[str, Any] | None:
    """Project normalized history bars into the existing TrendChart contract."""
    data = result.get("data")
    if not isinstance(data, dict) or not data.get("symbol") or not isinstance(data.get("recent"), list):
        return None
    symbol = data["symbol"]
    by_date = {}
    for bar in data["recent"]:
        if not isinstance(bar, dict):
            continue
        day = _bar_date(bar.get("time"))
        close = bar.get("close")
        if day and isinstance(close, (int, float)) and isfinite(close):
            by_date[day] = close
    series = []
    if by_date:
        latest = max(by_date)
        months = int(range_[:-2]) if range_.endswith("mo") else 12 * int(range_[:-1])
        year, month = divmod(latest.year * 12 + latest.month - 1 - months, 12)
        earliest = date(year, month + 1, min(latest.day, monthrange(year, month + 1)[1]))
        series = [{"t": day.isoformat(), "c": by_date[day]} for day in sorted(by_date) if day >= earliest]
    topic = f"market-trend-{symbol.lower()}"
    return {
        "id": topic,
        "type": "TrendChart",
        "version": "1.0",
        "agent": "technic",
        "topicKey": topic,
        "title": f"{symbol} 股价走势",
        "layout": {"zone": "main", "span": 12, "order": 0},
        "state": "ready",
        "data": {"series": series, "range": f"{series[0]['t']} – {series[-1]['t']}" if series else ""},
        "evidence": {"source": result.get("source") or "market-adapter"},
    }


__all__ = ["build_followups", "chart_widget_from_tool_result", "quote_widget_from_tool_result"]
