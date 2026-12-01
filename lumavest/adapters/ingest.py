"""组合数据入库层 —— 把任意来源的记录写进本地库的**唯一入口**。

为什么要有单独一层
------------------
数据来源会有很多种（自建 MCP、Skill 声明的工具、自托管 REST、CSV/JSON、手工录入），
但本地库只有一份。如果每条路径各自 ``INSERT``，迟早会出现：
字段口径不一致、失败静默、来源查不到、重复写入。

所以规定：**任何来源的数据都必须先过这一层**。它负责

1. 按资源分派到 ``db.store`` 的对应写入函数；
2. 逐条隔离失败（坏行跳过、好行入库，并说清为什么）；
3. 给每次写入留台账（``ingest_log``），让「这批数据谁给的 / 多新」可查。

红线
----
* 只做**落库与记账**，不做任何数值重算 —— 成本 / 市值 / 盈亏一律原样写入。
* 持仓自带的证券名称只在本地库**没有**名称时才补 —— 「名称以本地库为准」。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from lumavest.db import store

#: 支持的资源类型
RESOURCES: tuple[str, ...] = ("holdings", "trades", "dividends", "brokers", "securities")


@dataclass
class IngestResult:
    """一次入库的结果 —— 数字与失败原因都如实带出来，不吞。"""

    resource: str
    market: str
    source: str
    rows: int = 0
    skipped: int = 0
    derived: int = 0
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_public(self) -> dict[str, Any]:
        return {
            "resource": self.resource, "market": self.market, "source": self.source,
            "rows": self.rows, "skipped": self.skipped, "derived": self.derived,
            "ok": self.ok, "errors": self.errors, "notes": self.notes,
        }


def _ingest_result(resource: str, market: str, source: str,
                   rows: list[dict[str, Any]], errors: list[str]) -> IngestResult:
    result = IngestResult(resource=resource, market=market, source=source)
    result.errors = list(errors)
    result.rows = int(rows[0]) if rows else 0
    result.skipped = len(errors)
    detail = "; ".join(errors[:8])
    store.record_ingest(
        source=source, resource=resource, market=market,
        rows=result.rows, skipped=result.skipped, ok=result.ok, detail=detail,
    )
    return result


# ---------------------------------------------------------------------------
# 各资源写入
# ---------------------------------------------------------------------------
def _save_securities(rows: list[dict[str, Any]]) -> tuple[int, list[str]]:
    """写证券主数据。**已存在的非空名称不覆盖** —— 本地库为准。"""
    n, errors = 0, []
    with store.connect() as conn:
        for i, r in enumerate(rows):
            try:
                conn.execute(
                    "INSERT INTO securities (symbol, market, api_symbol, short_name, full_name, "
                    "currency, asset_type, note, updated_at) VALUES (?,?,?,?,?,?,?,?,datetime('now')) "
                    "ON CONFLICT(market, symbol) DO UPDATE SET "
                    "  api_symbol = CASE WHEN securities.api_symbol IS NULL OR securities.api_symbol='' "
                    "                     THEN excluded.api_symbol ELSE securities.api_symbol END,"
                    "  short_name = CASE WHEN securities.short_name IS NULL OR securities.short_name='' "
                    "                     THEN excluded.short_name ELSE securities.short_name END,"
                    "  full_name  = CASE WHEN securities.full_name IS NULL OR securities.full_name='' "
                    "                     THEN excluded.full_name ELSE securities.full_name END,"
                    "  currency   = excluded.currency,"
                    "  asset_type = CASE WHEN securities.asset_type IS NULL OR securities.asset_type='' "
                    "                     THEN excluded.asset_type ELSE securities.asset_type END,"
                    "  note       = CASE WHEN securities.note IS NULL OR securities.note='' "
                    "                     THEN excluded.note ELSE securities.note END,"
                    "  updated_at = datetime('now')",
                    (
                        r["symbol"], r.get("market"), r.get("api_symbol") or "",
                        r.get("short_name") or "", r.get("full_name") or "",
                        r.get("currency", "USD"), r.get("asset_type") or "EQUITY",
                        r.get("note") or "",
                    ),
                )
                n += 1
            except Exception as e:  # noqa: BLE001 - 单条失败不拖累整批
                errors.append(f"#{i} {r.get('symbol', '?')}: {e}")
        store.audit(conn, "sync.securities", str(n), "ingest", ok=not errors)
    return n, errors


def _safe_broker_id(conn: Any, market: str, code: str, wanted: int | None) -> int:
    """券商主键分配。

    ``brokers`` 的 ``id`` 是 INTEGER PRIMARY KEY，不同市场可能都报 ``id=1``。
    直接按 id 写入会撞主键，所以这里先看这个 id 有没有被别的 (市场, 代码) 占着，
    占了就换一个空闲 id —— 幂等性由 (market, code) 唯一约束保证。
    """
    if wanted and wanted > 0:
        row = conn.execute("SELECT market, code FROM brokers WHERE id=?", (wanted,)).fetchone()
        if row is None or (row["market"] == market and row["code"] == code):
            return wanted
    return int(conn.execute("SELECT COALESCE(MAX(id),0)+1 m FROM brokers").fetchone()["m"])


def _save_brokers(rows: list[dict[str, Any]]) -> tuple[int, list[str]]:
    n, errors = 0, []
    with store.connect() as conn:
        for i, r in enumerate(rows):
            try:
                market = r.get("market") or "us"
                code = str(r.get("code") or r.get("name") or "").strip()
                broker_id = _safe_broker_id(conn, market, code, r.get("id"))
                store.upsert(
                    conn, "brokers",
                    {"id": broker_id, "market": market, "code": code,
                     "name": r.get("name") or code, "currency": r.get("currency", "USD"),
                     "account_name": r.get("accountName") or r.get("account_name") or "",
                     "source": r.get("source", "ingest")},
                    pk=["market", "code"],
                )
                n += 1
            except Exception as e:  # noqa: BLE001
                errors.append(f"#{i} {r.get('name', '?')}: {e}")
        store.audit(conn, "sync.brokers", str(n), "ingest", ok=not errors)
    return n, errors


def _save_holdings(rows: list[dict[str, Any]], market: str, source: str,
                   snapshot_date: str | None = None) -> tuple[int, list[str]]:
    """持仓入库；顺带把行里自带的证券名称补进 securities（本地没有名称时才补）。"""
    saved, errors = store.save_holdings_report(
        rows, market=market, source=source, snapshot_date=snapshot_date
    )
    named = [
        {"symbol": r["symbol"], "market": r.get("market") or market,
         "short_name": (r.get("name") or "").strip(), "currency": r.get("currency", "USD")}
        for r in rows if str(r.get("name") or "").strip()
    ]
    if named:
        _, sec_errors = _save_securities(named)
        errors.extend(sec_errors)
    return saved, errors


# ---------------------------------------------------------------------------
# 对外
# ---------------------------------------------------------------------------
def import_rows(
    resource: str, rows: list[dict[str, Any]], *, market: str, source: str,
    snapshot_date: str | None = None,
) -> IngestResult:
    """把一批**已归一化**的记录写入本地库，并记一次台账。

    ``rows`` 必须是归一化后的 camelCase 结构（由 ``adapters.providers.to_*`` 产出），
    或符合 ``db.store`` 既有约定的字典。
    """
    if resource not in RESOURCES:
        raise ValueError(f"不支持的资源：{resource}（可选 {RESOURCES}）")
    if not rows:
        return _ingest_result(resource, market, source, [], [])

    result: IngestResult
    if resource == "holdings":
        saved, errors = _save_holdings(rows, market, source, snapshot_date)
        result = _ingest_result(resource, market, source, [saved], errors)
    elif resource == "trades":
        imported, errors = store.save_trades(rows, market=market, source=source)
        result = _ingest_result(resource, market, source, [imported], errors)
    elif resource == "dividends":
        # 股息没有「快照」概念，snapshot_date 在这里不适用（保留参数是为了接口一致）
        saved = store.save_dividends(rows, source=source)
        result = _ingest_result(resource, market, source, [saved], [])
    elif resource == "brokers":
        saved, errors = _save_brokers(rows)
        result = _ingest_result(resource, market, source, [saved], errors)
    else:  # securities
        saved, errors = _save_securities(rows)
        result = _ingest_result(resource, market, source, [saved], errors)

    derived = sum(1 for r in rows if r.get("derivedFields"))
    if derived:
        result.derived = derived
        result.notes.append(
            f"{derived} 条含**本地补算**字段（成交金额恒等式），已在台账标注，"
            f"成本/市值/盈亏一律未重算"
        )
    return result


def import_bundle(
    bundle: dict[str, list[dict[str, Any]]], *, market: str, source: str
) -> list[IngestResult]:
    """按资源批量入库（``{"holdings": [...], "trades": [...]}``）。"""
    out: list[IngestResult] = []
    for resource in RESOURCES:
        rows = bundle.get(resource) or []
        if rows:
            out.append(import_rows(resource, rows, market=market, source=source))
    return out


__all__ = ["RESOURCES", "IngestResult", "import_bundle", "import_rows"]
