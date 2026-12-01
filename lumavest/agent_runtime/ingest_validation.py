"""Pure validation for ingest payloads."""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Any

#: Accounting fields that models must never invent on trade/dividend rows.
_TRADE_FORBIDDEN = ("avgCost", "currentPrice", "marketValue", "pnl", "pnlPct")
_DIVIDEND_FORBIDDEN = ("avgCost", "currentPrice", "marketValue", "pnl", "pnlPct", "quantity", "price")


def _symbol(value: Any) -> str | None:
    value = str(value or "").strip().upper()
    return value if re.fullmatch(r"[A-Z0-9.^-]{1,24}", value) else None


def _number(value: Any, *, required: bool = False, minimum: float | None = None) -> Any:
    if value is None:
        if required:
            raise ValueError("必填")
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("需要有效数字或空值")
    if minimum is not None and value < minimum:
        raise ValueError(f"不能小于 {minimum}")
    return value


def _currency(value: Any) -> str:
    if value not in ("USD", "CNY", "HKD"):
        raise ValueError("请确认币种")
    return value


def _market(value: Any) -> str:
    if value not in ("us", "cn", "hk"):
        raise ValueError("请选择正确的市场")
    return value


def _iso(value: Any, message: str) -> str:
    value = str(value or "").strip()[:10]
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError(message) from None
    return value


def _reject_forbidden(row: dict[str, Any], symbol: str, keys: tuple[str, ...]) -> None:
    present = [key for key in keys if row.get(key) is not None and row.get(key) != ""]
    if present:
        raise ValueError(f"{symbol} 禁止写入会计字段 {', '.join(present)}（不得猜测成本/市值/盈亏）")


def _validate_holdings(payload: dict[str, Any]) -> dict[str, Any]:
    market = _market(payload.get("market"))
    snapshot = _iso(payload.get("snapshotDate"), "请填写持仓快照日期 YYYY-MM-DD")
    rows = payload.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("需要 1–200 条持仓")
    clean, seen = [], set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index + 1} 行无效")
        symbol = _symbol(row.get("symbol"))
        if not symbol:
            raise ValueError(f"第 {index + 1} 行代码无效")
        currency = _currency(row.get("currency"))
        broker = str(row.get("brokerName") or "")[:100]
        if not broker:
            raise ValueError(f"{symbol} 请填写券商名称，避免覆盖其他账户")
        out = {"symbol": symbol, "market": market, "snapshotDate": snapshot,
               "currency": currency, "brokerName": broker}
        for key in ("quantity", "avgCost", "currentPrice", "marketValue", "pnl", "pnlPct"):
            out[key] = _number(row.get(key), required=key in ("quantity", "avgCost"), minimum=0 if key == "quantity" else None)
        key = (symbol, broker)
        if key in seen:
            raise ValueError(f"{symbol} 在同一券商重复，请合并后再确认")
        seen.add(key)
        clean.append(out)
    return {"resource": "holdings", "market": market, "snapshotDate": snapshot,
            "rows": clean, "warnings": payload.get("warnings", [])}


def _validate_trades(payload: dict[str, Any]) -> dict[str, Any]:
    market = _market(payload.get("market"))
    rows = payload.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("需要 1–200 条交易")
    clean, seen = [], set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index + 1} 行无效")
        symbol = _symbol(row.get("symbol"))
        if not symbol:
            raise ValueError(f"第 {index + 1} 行代码无效")
        _reject_forbidden(row, symbol, _TRADE_FORBIDDEN)
        currency = _currency(row.get("currency"))
        trade_date = _iso(row.get("tradeDate"), f"{symbol} 请填写成交日期 YYYY-MM-DD")
        action = str(row.get("action") or "").strip().upper()
        if action not in ("BUY", "SELL"):
            raise ValueError(f"{symbol} 方向需为 BUY 或 SELL")
        quantity = _number(row.get("quantity"), required=True, minimum=0)
        price = _number(row.get("price"), required=True, minimum=0)
        broker = str(row.get("brokerName") or "")[:100]
        if not broker:
            raise ValueError(f"{symbol} 请填写券商名称")
        amount = _number(row.get("amount"), minimum=0)
        derived: list[str] = []
        if amount is None:
            # price × quantity identity only — never invent avgCost/pnl/marketValue.
            amount = round(float(price) * float(quantity), 6)
            derived.append("amount")
        out = {"symbol": symbol, "market": market, "tradeDate": trade_date,
               "tradeTime": str(row.get("tradeTime") or "")[:8], "action": action,
               "quantity": quantity, "price": price, "amount": amount,
               "commission": _number(row.get("commission"), minimum=0) or 0,
               "currency": currency, "name": str(row.get("name") or "")[:100],
               "brokerName": broker}
        if derived:
            out["derivedFields"] = derived
        key = (symbol, broker, trade_date, action, price, quantity)
        if key in seen:
            raise ValueError(f"{symbol} {trade_date} {action} 重复，请确认")
        seen.add(key)
        clean.append(out)
    return {"resource": "trades", "market": market, "rows": clean,
            "warnings": payload.get("warnings", [])}


def _validate_dividends(payload: dict[str, Any]) -> dict[str, Any]:
    market = _market(payload.get("market"))
    rows = payload.get("rows")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 200:
        raise ValueError("需要 1–200 条股息")
    clean = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"第 {index + 1} 行无效")
        symbol = _symbol(row.get("symbol"))
        if not symbol:
            raise ValueError(f"第 {index + 1} 行代码无效")
        _reject_forbidden(row, symbol, _DIVIDEND_FORBIDDEN)
        currency = _currency(row.get("currency"))
        day = _iso(row.get("date"), f"{symbol} 请填写股息日期 YYYY-MM-DD")
        clean.append({"symbol": symbol, "market": market, "date": day,
                      "action": str(row.get("action") or "dividend").strip() or "dividend",
                      "amount": _number(row.get("amount"), required=True),
                      "grossAmount": _number(row.get("grossAmount")),
                      "taxAmount": _number(row.get("taxAmount")),
                      "currency": currency, "name": str(row.get("name") or "")[:100]})
    return {"resource": "dividends", "market": market, "rows": clean,
            "warnings": payload.get("warnings", [])}


def validate_payload(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise ValueError("预览必须是对象")
    resource = str(payload.get("resource") or "holdings").strip().lower()
    if resource == "holdings":
        return _validate_holdings(payload)
    if resource == "trades":
        return _validate_trades(payload)
    if resource == "dividends":
        return _validate_dividends(payload)
    raise ValueError(f"不支持的资源类型：{resource}（可选 holdings / trades / dividends）")


__all__ = ["validate_payload"]
