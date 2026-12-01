"""本地规则引擎 —— 不花钱、不联网也能给出真实结论。

定位
----
LLM 没配置、超预算、或调用失败时的**降级路径**，不是占位假数据。
它只做组合层面的派生计算（集中度、盈亏分布、阈值越界），
单标的的成本 / 盈亏 / 市值一律**原样引用本地库里的值**，绝不重算。

这条边界很重要：重算别人已经算好的账，只会引入错误。
"""

from __future__ import annotations

from typing import Any

from lumavest.config import load


def _num(v: Any) -> float | None:
    try:
        if v is None or v == "":
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def portfolio_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """从持仓行里汇总组合层指标。

    ``market_value`` / ``pnl`` / ``avg_cost`` 都直接引用库里的值；
    这里只做占比、排序、集中度这类**组合派生**计算。
    """
    items: list[dict[str, Any]] = []
    total_mv = 0.0
    total_pnl = 0.0

    for r in rows:
        mv = _num(r.get("market_value")) or 0.0
        pnl = _num(r.get("pnl")) or 0.0
        total_mv += mv
        total_pnl += pnl
        items.append({
            "symbol": r.get("symbol"),
            "name": r.get("name") or "",
            "brokerName": r.get("broker_name") or "",
            "qty": r.get("qty"),
            "avgCost": r.get("avg_cost"),
            "currentPrice": r.get("price") or r.get("current_price"),
            "marketValue": r.get("market_value"),
            "pnl": r.get("pnl"),
            "pnlPct": r.get("pnl_pct"),
        })

    for it in items:
        mv = _num(it["marketValue"]) or 0.0
        it["weightPct"] = round(mv / total_mv * 100, 2) if total_mv else 0.0

    items.sort(key=lambda x: (_num(x["marketValue"]) or 0.0), reverse=True)

    top1 = items[0]["weightPct"] if items else 0.0
    top3 = round(sum(i["weightPct"] for i in items[:3]), 2)

    winners = [i for i in items if (_num(i["pnl"]) or 0) > 0]
    losers = [i for i in items if (_num(i["pnl"]) or 0) < 0]

    return {
        "totalMarketValue": round(total_mv, 2),
        "totalPnl": round(total_pnl, 2),
        "positions": len(items),
        "top1Pct": top1,
        "top3Pct": top3,
        "winners": len(winners),
        "losers": len(losers),
        "rows": items,
    }


def risk_radar(metrics: dict[str, Any]) -> list[dict[str, Any]]:
    """把组合指标映射成雷达图五维。分值越高 = 风险敞口越高。"""
    cfg = load()
    cap = cfg.risk.max_single_position_pct
    rows = metrics["rows"]

    concentration = min(100.0, metrics["top1Pct"] / cap * 100) if cap else 0.0
    top3 = min(100.0, metrics["top3Pct"] / min(100.0, cap * 2.5) * 100) if cap else 0.0
    concentration = max(concentration, top3 * 0.8)

    total = metrics["totalMarketValue"] or 1.0
    loss_ratio = (
        sum(abs(_num(i["pnl"]) or 0) for i in rows if (_num(i["pnl"]) or 0) < 0) / total * 100
    )
    drawdown = min(100.0, loss_ratio * 4)          # 浮亏占市值比，放大到可读取区间
    dispersion = min(100.0, 100 - min(100.0, metrics["top1Pct"] * 2))  # 越集中越危险，反向映射
    fragility = min(100.0, (metrics["losers"] / metrics["positions"] * 100) if metrics["positions"] else 0)
    liquidity = min(100.0, metrics["positions"] * 8)  # 持仓越分散，单笔流动性风险越低 → 反向

    return [
        {"key": "concentration", "label": "集中度", "value": round(concentration, 1), "max": 100},
        {"key": "drawdown", "label": "浮亏敞口", "value": round(drawdown, 1), "max": 100},
        {"key": "dispersion", "label": "分散不足", "value": round(dispersion, 1), "max": 100},
        {"key": "fragility", "label": "亏损面", "value": round(fragility, 1), "max": 100},
        {"key": "liquidity", "label": "流动性压力", "value": round(liquidity, 1), "max": 100},
    ]


def rule_verdict(metrics: dict[str, Any]) -> dict[str, Any]:
    """纯规则裁决：只依据风控阈值，不做任何主观判断。

    这是「最保守的一票」——LLM 在线时会被更完整的辩论覆盖，
    但即使 LLM 全挂，用户拿到的也是真实、可执行、不编造的结论。
    """
    cfg = load()
    rows = metrics["rows"]
    breaches: list[str] = []
    actions: list[dict[str, Any]] = []

    for it in rows:
        if it["weightPct"] > cfg.risk.max_single_position_pct:
            breaches.append(
                f"{it['symbol']} 占 {it['weightPct']}%，超单一持仓上限 {cfg.risk.max_single_position_pct}%"
            )

    if metrics["top3Pct"] > 70:
        breaches.append(f"前三大持仓合计 {metrics['top3Pct']}%，组合过度集中")

    veto = ""
    if breaches:
        top = rows[0] if rows else None
        if top and top["weightPct"] > cfg.risk.max_single_position_pct:
            veto = f"{top['symbol']} 单一持仓已达 {top['weightPct']}%，超过上限 {cfg.risk.max_single_position_pct}%"
            actions.append({
                "action": "TRIM",
                "symbol": top["symbol"],
                "price": None,
                "qty": None,
                "reason": f"单一持仓 {top['weightPct']}% 超限，建议分批削减至 {cfg.risk.max_single_position_pct}% 以内",
                "stopLoss": None,
                "takeProfit": None,
            })

    if metrics["positions"] == 0:
        return {
            "verdict": "WAIT",
            "confidence": 20,
            "divergenceScore": 0,
            "tally": {"bull": 0, "bear": 0, "neutral": 1},
            "veto": None,
            "actions": [],
            "summary": "本地库暂无持仓，先运行 lumavest sync 同步数据。",
        }

    losers = [i for i in rows if (_num(i["pnl"]) or 0) < 0]
    if len(losers) > metrics["positions"] / 2:
        verdict = "TRIM" if breaches else "HOLD"
    else:
        verdict = "HOLD"

    confidence = 45 if breaches else 60
    return {
        "verdict": verdict,
        "confidence": confidence,
        "divergenceScore": 10,
        "tally": {"bull": 0, "bear": len(losers), "neutral": max(1, metrics["positions"] - len(losers))},
        "veto": veto or None,
        "actions": actions,
        "summary": (
            f"{metrics['positions']} 个持仓，总市值 {metrics['totalMarketValue']}，"
            f"浮盈亏 {metrics['totalPnl']}。"
            + (f" 发现 {len(breaches)} 项风控越界。" if breaches else " 未触及风控阈值。")
        ),
    }
