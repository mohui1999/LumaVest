"""Deterministic research context loader (portfolio metrics + intent)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from lumavest import config as cfg_mod
from lumavest.agents import Intent, parse_intent
from lumavest.db import store
from lumavest.orchestrator import rules
from lumavest.orchestrator.context import format_memory_preferences


def normalize_holdings_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Map DB holding rows into the rules-layer field names without recalculating."""
    return [{
        "symbol": row.get("symbol"),
        "name": row.get("short_name") or row.get("name") or "",
        "broker_name": row.get("broker_name") or "",
        "qty": row.get("quantity"),
        "avg_cost": row.get("avg_cost"),
        "price": row.get("current_price"),
        "market_value": row.get("market_value"),
        "pnl": row.get("pnl"),
        "pnl_pct": row.get("pnl_pct"),
    } for row in rows]


def _intent_from_values(values: dict[str, Any], query: str) -> tuple[str, list[str]]:
    raw = values.get("intent") or values.get("research_intent")
    symbols = [str(s).upper() for s in (values.get("symbols") or []) if str(s).strip()]
    if isinstance(raw, Intent):
        return raw.value, symbols
    if isinstance(raw, str) and raw.strip():
        text = raw.strip().upper()
        try:
            return Intent[text].value if text in Intent.__members__ else Intent(text).value, symbols
        except ValueError:
            pass
    intent, parsed_symbols = parse_intent(query)
    return intent.value, symbols or parsed_symbols


def load_research_context(values: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the shared research context from local SQLite + intent routing.

    Portfolio numbers are quoted from the DB/adapter layer. This function only
    derives portfolio-level aggregates via ``rules.portfolio_metrics``.
    """
    values = dict(values or {})
    # Reuse a context already prepared by context_builder within the same run.
    if values.get("context_ready") and isinstance(values.get("metrics"), dict):
        return {
            "context_ready": True,
            "market": str(values.get("market") or ""),
            "query": str(values.get("query") or values.get("research_query") or ""),
            "intent": str(values.get("intent") or ""),
            "symbols": list(values.get("symbols") or []),
            "portfolio_rows": list(values.get("portfolio_rows") or []),
            "metrics": dict(values.get("metrics") or {}),
            "userPreferences": list(
                values.get("userPreferences")
                or format_memory_preferences(
                    values.get("user_preferences") or values.get("recalled_memories")
                )
            ),
            "fetchedAt": str(values.get("fetchedAt") or ""),
            "source": str(values.get("source") or "sqlite:holdings"),
        }

    cfg = cfg_mod.load()
    market = str(values.get("market") or cfg.portfolio.default_market)
    query = str(values.get("query") or values.get("research_query") or "")
    intent, symbols = _intent_from_values(values, query)
    raw_rows = [dict(row) for row in store.latest_holdings(market)]
    rows = normalize_holdings_rows(raw_rows)
    metrics = rules.portfolio_metrics(rows)
    fetched_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    preferences = format_memory_preferences(
        values.get("user_preferences") or values.get("recalled_memories"),
    )
    return {
        "context_ready": True,
        "market": market,
        "query": query,
        "research_query": query,
        "intent": intent,
        "symbols": symbols,
        "portfolio_rows": rows,
        "metrics": metrics,
        "userPreferences": preferences,
        "fetchedAt": fetched_at,
        "source": "sqlite:holdings",
    }


__all__ = ["load_research_context", "normalize_holdings_rows"]
