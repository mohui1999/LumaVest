"""Rule-based 「AI 盯」insight from local holdings (no LLM required).

Fail-closed: returns ``None`` when there is nothing trustworthy to say.
Every emitted insight carries ``source`` + ``fetchedAt``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from lumavest.config import load
from lumavest.db import store
from lumavest.orchestrator.rules import portfolio_metrics


def build_today_insight(*, markets: tuple[str, ...] = ("us", "hk", "cn")) -> dict[str, Any] | None:
    """Return at most one proactive insight, or ``None`` when data is unavailable."""
    rows: list[dict[str, Any]] = []
    for market in markets:
        try:
            rows.extend(dict(r) for r in store.latest_holdings(market))
        except Exception:  # noqa: BLE001 - fail-closed per market
            continue
    if not rows:
        return None

    metrics = portfolio_metrics(rows)
    if metrics["positions"] <= 0:
        return None

    fetched_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    cfg = load()
    cap = float(cfg.risk.max_single_position_pct or 25.0)
    top = (metrics["rows"] or [None])[0]
    if not top:
        return None

    symbol = str(top.get("symbol") or "").strip()
    name = str(top.get("name") or symbol).strip() or symbol
    weight = float(top.get("weightPct") or 0.0)
    pnl = top.get("pnl")
    pnl_pct = top.get("pnlPct")

    # Priority 1: concentration breach — most actionable, pure local numbers.
    if weight > cap and symbol:
        return {
            "id": f"concentration-{symbol}",
            "title": f"AI 盯 · {name} 权重已达 {weight:.1f}%",
            "reason": f"单一持仓超过本地上限 {cap:.0f}%，建议做一次集中度与减仓路径分析。",
            "symbols": [symbol],
            "deepLinkQuery": (
                f"请分析 {symbol}（{name}）在我持仓中的权重是否过高，"
                f"当前约 {weight:.1f}%，并给出分批调整建议与主要风险。"
            ),
            "source": "local-holdings+rules",
            "fetchedAt": fetched_at,
            "kind": "concentration",
        }

    # Priority 2: largest loser among holdings (quote pnl from DB, never recompute).
    losers = [r for r in metrics["rows"] if _as_float(r.get("pnl")) is not None and _as_float(r.get("pnl")) < 0]
    if losers:
        worst = min(losers, key=lambda r: _as_float(r.get("pnl")) or 0.0)
        w_symbol = str(worst.get("symbol") or "").strip()
        w_name = str(worst.get("name") or w_symbol).strip() or w_symbol
        w_pnl = _as_float(worst.get("pnl"))
        w_pct = _as_float(worst.get("pnlPct"))
        if w_symbol and w_pnl is not None:
            pct_bit = f"（{w_pct:+.2f}%）" if w_pct is not None else ""
            return {
                "id": f"drawdown-{w_symbol}",
                "title": f"AI 盯 · {w_name} 浮亏最大",
                "reason": f"本地持仓显示浮亏 {w_pnl:,.2f}{pct_bit}，可先复盘基本面与仓位是否匹配。",
                "symbols": [w_symbol],
                "deepLinkQuery": (
                    f"请复盘 {w_symbol}（{w_name}）的浮亏原因与风险，"
                    f"并结合我的持仓权重给出观察或调整建议。"
                ),
                "source": "local-holdings+rules",
                "fetchedAt": fetched_at,
                "kind": "drawdown",
            }

    # Priority 3: portfolio pulse — always grounded in aggregated local metrics.
    total_pnl = metrics.get("totalPnl")
    positions = metrics.get("positions") or 0
    top3 = metrics.get("top3Pct") or 0.0
    if positions and total_pnl is not None:
        direction = "浮盈" if total_pnl >= 0 else "浮亏"
        lead = f"{name}（{symbol}）" if symbol else "最大仓位"
        return {
            "id": "portfolio-pulse",
            "title": f"AI 盯 · 组合{direction} {total_pnl:,.2f}",
            "reason": (
                f"{positions} 只持仓，前三合计 {top3:.1f}%；"
                f"最大仓位是 {lead}（约 {weight:.1f}%）。"
            ),
            "symbols": [symbol] if symbol else [],
            "deepLinkQuery": "根据我的持仓做一次体检，指出集中度、浮盈亏分布与主要风险。",
            "source": "local-holdings+rules",
            "fetchedAt": fetched_at,
            "kind": "pulse",
        }

    # Unused locals keep provenance intent explicit for future quote overlay.
    _ = (pnl, pnl_pct)
    return None


def _as_float(value: Any) -> float | None:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


__all__ = ["build_today_insight"]
