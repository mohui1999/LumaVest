"""内建工具 —— 不安装任何扩展，Agent 也能「按调用」拿数据。

全部复用既有实现，零新依赖、零外部风险：

============================  =========  ==========================================
工具 id                       权限       复用
============================  =========  ==========================================
portfolio.holdings            read       ``store.latest_holdings()``
portfolio.trades              read       ``store.query_rows('trades')``
portfolio.dividends           read       ``store.query_rows('dividends')``
portfolio.metrics             read       ``rules.portfolio_metrics()``
portfolio.provenance          read       ``store.portfolio_inventory()`` + 来源链
market.quote                  network    ``adapters.market.fetch_quotes()`` ★
market.chart                  network    ``adapters.market.fetch_chart()``  ★
risk.radar                    read       ``rules.risk_radar()``
local.sql                     read       只读 SQL（表白名单 + sqlite authorizer 双重加固）
============================  =========  ==========================================

★ 行情工具只认**一条来源链**，不关心数据是谁提供的：链上可以有内建公开源，
也可以是用户自建的 MCP / Skill 源（``market.providers`` 或 Skill 的 ``data_sources``）。
换数据源是**管线级配置**，不需要改动 Agent、角色 allowlist 或本文件 ——
这样「用户用自己的源取自己的行情」就不会污染角色分工。

持仓类工具读的永远是**本地库**。本地库的数据由 ``adapters.portfolio`` 的来源链
按需灌入（用户自建 MCP / Skill 源优先，随包内置适配器兜底）——
所以「用户用自己的源取自己的持仓」同样是一次配置的事。
Agent **没有**写库工具：入库走 CLI / API / 定时任务，避免模型误解「同步」为「下单」。

红线：所有出参一律原样引用本地库/适配器返回值，**本地零重算**。
``local.sql`` 是「让 Agent 用命令行做数据分析」的落点，但因此它必须最严：
单条 SELECT、表白名单、sqlite 层 authorizer 拒绝一切非读操作。
"""

from __future__ import annotations

import re
import sqlite3
import os
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import httpx

from lumavest import config as cfg_mod
from lumavest.db import store
from lumavest.tools import ToolContext, ToolError, ToolRegistry, ToolSpec


class _SearchResultParser(HTMLParser):
    """解析 DuckDuckGo HTML 结果页，避免引入额外 HTML 解析依赖。"""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit
        self.results: list[dict[str, str]] = []
        self._current: dict[str, str] | None = None
        self._field = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attrs_map = dict(attrs)
        classes = set((attrs_map.get("class") or "").split())
        if tag == "a" and "result__a" in classes and len(self.results) < self.limit:
            self._current = {"title": "", "url": attrs_map.get("href") or "", "snippet": ""}
            self._field = "title"
        elif self._current is not None and "result__snippet" in classes:
            self._field = "snippet"

    def handle_data(self, data: str) -> None:
        if self._current is not None and self._field:
            self._current[self._field] += data

    def handle_endtag(self, tag: str) -> None:
        if self._current is None:
            return
        if self._field == "snippet" and tag in {"div", "td"}:
            item = {key: " ".join(value.split()) for key, value in self._current.items()}
            if item["title"] and item["url"]:
                self.results.append(item)
            self._current = None
            self._field = ""


def _h_web_search(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("invalid_args", "query 不能为空")
    limit = max(1, min(int(args.get("limit") or 5), 10))
    try:
        with httpx.Client(timeout=12, follow_redirects=True, headers={
            "User-Agent": "Mozilla/5.0 LumaVest/1.0",
        }) as client:
            response = client.get("https://html.duckduckgo.com/html/", params={"q": query})
            response.raise_for_status()
        parser = _SearchResultParser(limit)
        parser.feed(response.text)
    except (httpx.HTTPError, ValueError) as error:
        raise ToolError("search_failed", f"互联网搜索失败：{error}") from error
    return {
        "data": {"query": query, "results": parser.results[:limit],
                 "fetchedAt": datetime.now(timezone.utc).isoformat()},
        "source": "duckduckgo-html",
    }
from lumavest.tools.process_policy import ProcessExecutionPolicy

# ---------------------------------------------------------------------------
# 只读 SQL 的白名单
# ---------------------------------------------------------------------------
ALLOWED_TABLES: frozenset[str] = frozenset({
    "holdings", "trades", "dividends", "securities", "brokers", "quotes",
    "dashboard_snapshots", "fx_rates", "agent_runs", "agent_widgets",
    "alerts", "llm_usage", "extensions", "tool_audit",
})

FORBIDDEN_KEYWORDS: tuple[str, ...] = (
    "insert", "update", "delete", "drop", "alter", "create", "replace",
    "attach", "detach", "pragma", "vacuum", "reindex", "trigger",
    "grant", "revoke", "load_extension", "writefile", "readfile",
)

FORBIDDEN_FUNCS: frozenset[str] = frozenset({"load_extension", "writefile", "readfile", "edit"})


def guard_sql(sql: str) -> str:
    """静态校验：只放行单条只读查询，且表必须在白名单内。返回可执行的 SQL。"""
    s = (sql or "").strip()
    while s.endswith(";"):
        s = s[:-1].strip()
    if not s:
        raise ToolError("invalid_args", "sql 不能为空")
    if ";" in s:
        raise ToolError("sql_rejected", "只允许单条语句（检测到分号）")

    # 去掉字符串字面量与注释后再做关键字扫描，避免误伤 like '%update%'
    probe = re.sub(r"'(?:[^']|'')*'", "''", s)
    probe = re.sub(r"--[^\n]*", " ", probe)
    low = probe.lower()

    if not (low.startswith("select") or low.startswith("with")):
        raise ToolError("sql_rejected", "只允许 SELECT / WITH 查询")
    for kw in FORBIDDEN_KEYWORDS:
        if re.search(rf"\b{kw}\b", low):
            raise ToolError("sql_rejected", f"禁止的关键字：{kw}")
    for table in re.findall(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", low):
        if table not in ALLOWED_TABLES:
            raise ToolError("sql_rejected", f"表不在白名单：{table}")
    return s


def _readonly_authorizer(action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
    """sqlite 层加固：除读操作与安全函数外，一律 DENY。"""
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION:
        if isinstance(arg2, str) and arg2.lower() in FORBIDDEN_FUNCS:
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


# ---------------------------------------------------------------------------
# 公共小工具
# ---------------------------------------------------------------------------
def _pick_market(args: dict[str, Any], ctx: ToolContext) -> str:
    return str(args.get("market") or ctx.market or cfg_mod.load().portfolio.default_market or "us").lower()


def _normalize(rows: list[Any]) -> list[dict[str, Any]]:
    """DB 列名 → rules 期望字段（与 orchestrator._normalize 语义保持一致）。"""
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        out.append({
            "symbol": d.get("symbol"),
            "name": d.get("short_name") or d.get("name") or "",
            "broker_name": d.get("broker_name") or "",
            "qty": d.get("quantity"),
            "avg_cost": d.get("avg_cost"),
            "price": d.get("current_price"),
            "market_value": d.get("market_value"),
            "pnl": d.get("pnl"),
            "pnl_pct": d.get("pnl_pct"),
        })
    return out


def _metrics_of(market: str) -> dict[str, Any]:
    from lumavest.orchestrator import rules  # 延迟导入，避免包级循环
    return rules.portfolio_metrics(_normalize(store.latest_holdings(market)))


# ---------------------------------------------------------------------------
# handlers
# ---------------------------------------------------------------------------
def _h_holdings(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    market = _pick_market(args, ctx)
    rows = [dict(r) for r in store.latest_holdings(market)]
    if not rows:
        return {"data": {"market": market, "count": 0, "rows": [],
                         "note": "本地库暂无该市场持仓；请声明「数据不可用」，不要臆造。"},
                "source": "lumavest.db"}
    out = [{
        "symbol": r.get("symbol"),
        "name": r.get("short_name") or "",
        "broker": r.get("broker_name") or "",
        "quantity": r.get("quantity"),
        "avgCost": r.get("avg_cost"),
        "currentPrice": r.get("current_price"),
        "marketValue": r.get("market_value"),
        "pnl": r.get("pnl"),
        "pnlPct": r.get("pnl_pct"),
        "currency": r.get("currency"),
        "snapshotDate": r.get("snapshot_date"),
    } for r in rows if not args.get("symbol") or str(r.get("symbol", "")).upper() == str(args["symbol"]).upper()]
    return {"data": {"market": market, "count": len(out), "rows": out[:60]}, "source": "lumavest.db"}


def _h_metrics(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    market = _pick_market(args, ctx)
    m = _metrics_of(market)
    return {"data": {
        "market": market,
        "positions": m.get("positions"),
        "totalMarketValue": m.get("totalMarketValue"),
        "top": (m.get("rows") or [])[:10],
    }, "source": "lumavest.rules"}


def _h_quote(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    symbols = args.get("symbols") or []
    if isinstance(symbols, str):
        symbols = [s.strip() for s in symbols.replace("，", ",").split(",") if s.strip()]
    symbols = [str(s).upper() for s in symbols][:20]
    if not symbols:
        raise ToolError("invalid_args", "symbols 不能为空")
    from lumavest.adapters.market import fetch_quotes
    # 复用编排层已装配的注册表：这样用户自建的行情源（MCP / Skill）也能被用上，
    # 且不会为每次取价重新启动 MCP 子进程。
    quotes = fetch_quotes(
        symbols,
        force=bool(args.get("refresh")),
        registry=getattr(ctx, "registry", None),
    )
    rows: list[dict[str, Any]] = []
    for q in quotes:
        if "error" in q:
            rows.append({"symbol": q.get("symbol"), "error": q["error"]})
        else:
            row = {
                "symbol": q.get("symbol"), "price": q.get("price"),
                "change": q.get("change"), "changePct": q.get("changePct"),
                "currency": q.get("currency"), "source": q.get("source"),
                "fetchedAt": q.get("fetchedAt"),
            }
            if q.get("provider"):
                row["provider"] = q["provider"]
            if q.get("derived"):
                # 源没给涨跌、由本地按昨收派生的字段，必须如实标注，不冒充源数据
                row["derived"] = q["derived"]
            rows.append(row)
    return {"data": {
        "rows": rows,
        "requested": symbols,
        "note": (
            "按配置的来源顺序做多源故障转移：用户自建源（MCP / Skill）默认优先，"
            "内建公开源兜底。每条的 source 字段标明实际取数来源，必须原样引用；"
            "单条 error 表示该标的在所有源都取不到，此时应声明「数据不可用」，不要臆造。"
        ),
    }, "source": "market-adapter"}


def _h_chart(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    symbol = str(args.get("symbol") or "").upper()
    if not symbol:
        raise ToolError("invalid_args", "symbol 不能为空")
    from lumavest.adapters.market import fetch_chart
    bars = fetch_chart(
        symbol,
        str(args.get("range") or "3mo"),
        str(args.get("interval") or "1d"),
        registry=getattr(ctx, "registry", None),
    )
    tail = bars[-120:] if isinstance(bars, list) else []
    return {"data": {"symbol": symbol, "bars": len(bars) if isinstance(bars, list) else 0,
                     "recent": tail,
                     "note": "K 线同样走来源链；未绑定 K 线工具的用户源会被自动跳过。"},
            "source": "market-adapter"}


def _h_radar(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from lumavest.orchestrator import rules  # 延迟导入
    market = _pick_market(args, ctx)
    axes = rules.risk_radar(_metrics_of(market))
    return {"data": {"axes": axes,
                     "note": "数值越大风险敞口越高；纯本地规则派生，未重算持仓成本。"},
            "source": "lumavest.rules"}


def _h_local_sql(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    sql = guard_sql(str(args.get("sql") or ""))
    limit = max(1, min(int(args.get("limit") or 200), 500))
    with store.connect() as conn:
        conn.set_authorizer(_readonly_authorizer)
        try:
            rows = [dict(r) for r in conn.execute(sql).fetchmany(limit)]
        finally:
            conn.set_authorizer(None)
    return {"data": {
        "columns": list(rows[0].keys()) if rows else [],
        "rowCount": len(rows),
        "rows": rows,
        "allowedTables": sorted(ALLOWED_TABLES),
        "note": "只读查询；仅允许 SELECT/WITH 与白名单表。",
    }, "source": "lumavest.db (read-only)"}


_MAX_CODE_BYTES = 50_000


def _process_policy() -> ProcessExecutionPolicy:
    context = cfg_mod.load().context
    return ProcessExecutionPolicy(
        Path.cwd().resolve(), sandbox_mode=context.execution_sandbox,
        network_mode=context.execution_network,
        memory_limit_mb=context.execution_memory_mb,
        cpu_limit_sec=context.execution_cpu_sec,
    )


def _execution_cwd(raw: Any) -> str:
    policy = _process_policy()
    try:
        return policy.resolve_cwd(raw)
    except ValueError as exc:
        raise ToolError("cwd_rejected", str(exc)) from exc


def _h_shell_run(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    policy = _process_policy()
    command = str(args.get("command") or "").strip()
    if not command:
        raise ToolError("invalid_args", "command 不能为空")
    if len(command.encode("utf-8")) > _MAX_CODE_BYTES:
        raise ToolError("invalid_args", "command 过长")
    cwd = _execution_cwd(args.get("cwd"))
    try:
        result = policy.run(
            command, cwd=cwd, timeout_sec=policy.timeout(args.get("timeoutSec"), 30),
        )
    except (TimeoutError, ValueError) as exc:
        raise ToolError("timeout" if isinstance(exc, TimeoutError) else "invalid_args", str(exc)) from exc
    return {"data": {"platform": "windows" if os.name == "nt" else "posix",
                      "cwd": cwd, **result}, "source": "local-shell"}


def _h_python_analyze(args: dict[str, Any], _ctx: ToolContext) -> dict[str, Any]:
    policy = _process_policy()
    code = str(args.get("code") or "")
    if not code.strip():
        raise ToolError("invalid_args", "code 不能为空")
    if len(code.encode("utf-8")) > _MAX_CODE_BYTES:
        raise ToolError("invalid_args", "code 过长")
    cwd = _execution_cwd(args.get("cwd"))
    # -I ignores user site/PYTHONPATH while retaining installed data-analysis
    # packages (numpy/pandas, when present) for legitimate calculations.
    try:
        result = policy.run(
            f'"{sys.executable}" -I -u -', cwd=cwd,
            timeout_sec=policy.timeout(args.get("timeoutSec"), 60), input_text=code,
        )
    except (TimeoutError, ValueError) as exc:
        raise ToolError("timeout" if isinstance(exc, TimeoutError) else "invalid_args", str(exc)) from exc
    return {"data": {"cwd": cwd, "interpreter": sys.executable, **result},
            "source": "local-python-analysis"}


def _h_trades(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """交易流水（本地库）。只回原始行，不做任何金额汇总 —— 要聚合请走 local.sql。"""
    market = _pick_market(args, ctx)
    limit = max(1, min(int(args.get("limit") or 50), 300))
    sql = "SELECT * FROM trades WHERE market=?"
    params: list[Any] = [market]
    if args.get("symbol"):
        sql += " AND UPPER(symbol)=?"
        params.append(str(args["symbol"]).upper())
    sql += " ORDER BY trade_date DESC, trade_time DESC LIMIT ?"
    params.append(limit)
    rows = [dict(r) for r in store.query_rows(sql, tuple(params))] if _has_table("trades") else []
    if not rows:
        return {"data": {"market": market, "count": 0, "rows": [],
                         "note": "本地库暂无该市场交易流水；请声明「数据不可用」，不要臆造。"},
                "source": "lumavest.db"}
    out = [{
        "symbol": r.get("symbol"), "brokerId": r.get("broker_id"),
        "tradeDate": r.get("trade_date"), "tradeTime": r.get("trade_time"),
        "action": r.get("action"), "orderType": r.get("order_type"),
        "quantity": r.get("quantity"), "price": r.get("price"), "amount": r.get("amount"),
        "commission": r.get("commission"), "currency": r.get("currency"),
        "realizedPnl": r.get("realized_pnl"), "note": r.get("note"),
        "source": r.get("source"),
    } for r in rows]
    return {"data": {"market": market, "count": len(out), "rows": out,
                     "note": "数值原样来自本地库（源自用户自己的数据源），本地不重算；"
                             "需要合计/分组请用 local.sql。"},
            "source": "lumavest.db"}


def _h_dividends(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """股息台账（本地库）。"""
    market = _pick_market(args, ctx)
    limit = max(1, min(int(args.get("limit") or 100), 500))
    sql = "SELECT * FROM dividends WHERE market=?"
    params: list[Any] = [market]
    if args.get("symbol"):
        sql += " AND UPPER(symbol)=?"
        params.append(str(args["symbol"]).upper())
    if args.get("year"):
        sql += " AND substr(record_date,1,4)=?"
        params.append(str(args["year"])[:4])
    sql += " ORDER BY record_date DESC LIMIT ?"
    params.append(limit)
    rows = [dict(r) for r in store.query_rows(sql, tuple(params))] if _has_table("dividends") else []
    if not rows:
        return {"data": {"market": market, "count": 0, "rows": [],
                         "note": "本地库暂无该市场股息记录；请声明「数据不可用」，不要臆造。"},
                "source": "lumavest.db"}
    out = [{
        "symbol": r.get("symbol"), "date": r.get("record_date"), "action": r.get("action"),
        "amount": r.get("amount"), "grossAmount": r.get("gross_amount"),
        "taxAmount": r.get("tax_amount"), "currency": r.get("currency"),
        "annualizedDividendYieldPercent": r.get("annual_yield"),
        "source": r.get("source"),
    } for r in rows]
    return {"data": {"market": market, "count": len(out), "rows": out,
                     "note": "年化股息率等均为后端已算好的值，原样引用，本地不重算。"},
            "source": "lumavest.db"}


def _h_provenance(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    """本地组合库的来源与新鲜度 —— 汇报数字前先看这个，避免拿陈旧快照当实时。"""
    inventory = store.portfolio_inventory()
    try:
        from lumavest.adapters.portfolio import portfolio_status
        chain = portfolio_status(registry=getattr(ctx, "registry", None))
    except Exception as e:  # noqa: BLE001 - 来源链解析失败不该影响「库里有啥」这件事
        chain = {"error": str(e), "sources": [], "issues": []}
    return {"data": {
        "totals": inventory.get("totals", {}),
        "markets": inventory.get("markets", {}),
        "lastSyncAt": inventory.get("lastSyncAt"),
        "ingestSources": inventory.get("sources", []),
        "recentIngest": store.ingest_summary(20),
        "sourceChain": chain.get("sources", []),
        "chainIssues": chain.get("issues", []),
        "note": (
            "回答任何涉及持仓的问题前先看这里：若 lastSyncAt 过旧或某市场条数为 0，"
            "必须如实说明数据的来源与新鲜度，**不要**把本地快照当成实时行情或最新持仓。"
        ),
    }, "source": "lumavest.db"}


def _has_table(name: str) -> bool:
    """表存在性检查（老库可能还没迁移到最新 schema）。"""
    try:
        rows = store.query_rows("SELECT name FROM sqlite_master WHERE type='table' AND name=?", (name,))
    except Exception:  # noqa: BLE001
        return False
    return bool(rows)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------
_SPECS: list[tuple[ToolSpec, Any]] = [
    (ToolSpec(
        id="builtin:portfolio.holdings", source="builtin", name="持仓查询",
        description="读取本地库中某市场的持仓明细（数量/成本/现价/市值/盈亏）。所有数值原样来自后端，本地不重算。",
        parameters={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["us", "cn", "hk"], "description": "市场，缺省用当前默认市场"},
            "symbol": {"type": "string", "description": "只看某个标的（可选）"},
        }},
    ), _h_holdings),
    (ToolSpec(
        id="builtin:portfolio.metrics", source="builtin", name="组合指标",
        description="本地规则引擎计算出的组合汇总指标（持仓数、总市值、各标的权重与盈亏）。",
        parameters={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["us", "cn", "hk"]},
        }},
    ), _h_metrics),
    (ToolSpec(
        id="builtin:market.quote", source="builtin", name="实时行情",
        description=(
            "拉取实时行情。按配置的来源顺序做多源故障转移：用户自建源（MCP / Skill 绑定）"
            "默认优先，内建公开源兜底；带本地 60s 缓存。"
            "返回最新价、涨跌、涨跌幅与实际取数 source，source 必须原样引用以便溯源。"
        ),
        parameters={"type": "object", "properties": {
            "symbols": {"type": "array", "items": {"type": "string"}, "description": "标的代码数组，如 [\"AAPL\",\"NVDA\"]"},
            "refresh": {"type": "boolean", "description": "忽略缓存强制刷新"},
        }, "required": ["symbols"]},
        permission="network",
    ), _h_quote),
    (ToolSpec(
        id="builtin:market.chart", source="builtin", name="K 线数据",
        description=(
            "拉取某标的的历史 K 线（日/周/月线），返回最近若干根 OHLCV，用于技术面判断。"
            "同样走来源链：用户自建源若绑定了 K 线工具则优先使用。"
        ),
        parameters={"type": "object", "properties": {
            "symbol": {"type": "string", "description": "标的代码"},
            "range": {"type": "string", "enum": ["1mo", "3mo", "6mo", "1y", "2y", "5y"]},
            "interval": {"type": "string", "enum": ["1d", "1wk", "1mo"]},
        }, "required": ["symbol"]},
        permission="network",
    ), _h_chart),
    (ToolSpec(
        id="builtin:web.search", source="builtin", name="互联网搜索",
        description=(
            "搜索公开互联网内容，适合查询公司新闻、公告、最新资讯和没有明确股票代码的事实。"
            "只返回标题、摘要、链接和抓取时间；不能代替行情工具，也不能访问用户指定的任意 URL。"
        ),
        parameters={"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索关键词或自然语言问题"},
            "limit": {"type": "integer", "description": "返回条数，1 到 10，默认 5"},
        }, "required": ["query"]},
        permission="network", timeout_sec=20, version="v1",
    ), _h_web_search),
    (ToolSpec(
        id="builtin:risk.radar", source="builtin", name="风险雷达",
        description="按本地规则计算的风险维度评分（集中度、回撤、波动等），用于风控视角论证。",
        parameters={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["us", "cn", "hk"]},
        }},
    ), _h_radar),
    (ToolSpec(
        id="builtin:local.sql", source="builtin", name="只读 SQL 查询",
        description=(
            "对本地数据库执行只读 SQL（仅 SELECT/WITH，仅白名单表），用于聚合、分组、排序等定量分析。"
            "可查表：holdings / trades / dividends / securities / brokers / quotes / "
            "dashboard_snapshots / fx_rates / agent_runs / agent_widgets / alerts / llm_usage。"
            "写操作一律被拒绝。"
        ),
        parameters={"type": "object", "properties": {
            "sql": {"type": "string", "description": "单条 SELECT 语句，禁止分号与写操作"},
            "limit": {"type": "integer", "description": "最多返回行数（默认 200，上限 500）"},
        }, "required": ["sql"]},
    ), _h_local_sql),
    (ToolSpec(
        id="builtin:shell.run", source="builtin", name="本地 Shell 执行",
        description=("在当前工作区内执行 macOS/Linux POSIX shell 或 Windows cmd 命令。"
                     "命令可能产生文件或系统副作用，必须经过用户审批；输出会截断到 20000 字符。"),
        parameters={"type": "object", "properties": {
            "command": {"type": "string", "description": "要执行的 shell/cmd 命令"},
            "cwd": {"type": "string", "description": "工作区内相对目录（可选）"},
            "timeoutSec": {"type": "integer", "description": "超时秒数，默认 30，上限 300"},
        }, "required": ["command"]},
        permission="write", requires_confirm=True, timeout_sec=30, version="v1",
        timeout_mode="process",
    ), _h_shell_run),
    (ToolSpec(
        id="builtin:analysis.python", source="builtin", name="Python 计算分析",
        description=("在独立 Python 子进程中运行计算分析代码，适合统计、数值计算和数据变换。"
                     "环境不注入 API key，工作目录限制在当前工作区，必须经过用户审批。"),
        parameters={"type": "object", "properties": {
            "code": {"type": "string", "description": "Python 代码；结果请 print 输出"},
            "cwd": {"type": "string", "description": "工作区内相对目录（可选）"},
            "timeoutSec": {"type": "integer", "description": "超时秒数，默认 60，上限 300"},
        }, "required": ["code"]},
        permission="write", requires_confirm=True, timeout_sec=60, version="v1",
        timeout_mode="process",
    ), _h_python_analyze),
    (ToolSpec(
        id="builtin:portfolio.trades", source="builtin", name="交易流水",
        description="读取本地库中某市场的成交记录（方向/数量/价格/成交额/手续费/已实现盈亏）。"
                    "只回原始行，不做任何金额汇总；需要合计或分组请用 local.sql。",
        parameters={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["us", "cn", "hk"], "description": "市场，缺省用当前默认市场"},
            "symbol": {"type": "string", "description": "只看某个标的（可选）"},
            "limit": {"type": "integer", "description": "最多返回条数（默认 50，上限 300）"},
        }},
    ), _h_trades),
    (ToolSpec(
        id="builtin:portfolio.dividends", source="builtin", name="股息台账",
        description="读取本地库中某市场的股息/红利记录（含税后金额、扣税、年化股息率）。"
                    "年化股息率是后端算好的值，原样引用。",
        parameters={"type": "object", "properties": {
            "market": {"type": "string", "enum": ["us", "cn", "hk"]},
            "symbol": {"type": "string", "description": "只看某个标的（可选）"},
            "year": {"type": "string", "description": "只看某一年，如 2026（可选）"},
            "limit": {"type": "integer", "description": "最多返回条数（默认 100，上限 500）"},
        }},
    ), _h_dividends),
    (ToolSpec(
        id="builtin:portfolio.provenance", source="builtin", name="数据来源与新鲜度",
        description="本地组合库的盘点：各市场条数、最后同步时间、每个数据来源贡献了多少行、"
                    "当前来源链与解析失败的原因。涉及持仓的结论必须结合它判断数据是否够新。",
        parameters={"type": "object", "properties": {}},
    ), _h_provenance),
]

def _h_memory_recall(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from lumavest.db import agent_store as memory_store

    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("invalid_args", "query 不能为空")
    session_id = str(args.get("sessionId") or ctx.session_id or "") or None
    rows = memory_store.recall(query, session_id)
    return {
        "data": {
            "query": query,
            "sessionId": session_id,
            "memories": [
                {
                    "key": row.get("key"),
                    "type": row.get("type"),
                    "category": row.get("category"),
                    "value": row.get("value"),
                    "importance": row.get("importance"),
                    "recallScore": row.get("recall_score"),
                    "recallReasons": row.get("recall_reasons"),
                }
                for row in rows
            ],
            "note": "以上为用户偏好/历史纠正，不是持仓或行情事实。",
        },
        "source": "local-memory",
    }


def _h_memory_remember(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    from lumavest.db import agent_store as memory_store

    value = str(args.get("value") or "").strip()
    if not value:
        raise ToolError("invalid_args", "value 不能为空")
    kind = str(args.get("type") or "user_pref")
    category = str(args.get("category") or "semantic")
    session_id = str(args.get("sessionId") or ctx.session_id or "") or None
    # Digits in remembered text are allowed as preference phrasing, but tools
    # must never invent portfolio numbers — the value is user/planner authored.
    try:
        key = memory_store.remember(
            value,
            source=f"tool:{ctx.agent or 'planner'}",
            kind=kind,
            session_id=session_id,
            category=category,
            importance=float(args.get("importance") or 0.6),
            confidence=float(args.get("confidence") or 0.9),
            source_ref=str(args.get("sourceRef") or (f"run:{ctx.run_id}" if ctx.run_id else "")) or None,
        )
    except ValueError as error:
        raise ToolError("invalid_args", str(error)) from error
    return {"data": {"key": key, "value": value, "type": kind, "category": category}, "source": "local-memory"}


from lumavest.agent_runtime.ingest_commit import commit_preview as _confirm_holdings
_SPECS.append((ToolSpec(
    id='builtin:ingest.holdings', source='builtin', name='确认持仓导入',
    description='仅写入用户已核对并确认的保存预览，不能接收任意行。',
    permission='write', requires_confirm=True,
    parameters={'type':'object','properties':{'previewId':{'type':'string'},'revision':{'type':'integer'}},
                'required':['previewId','revision']},
), _confirm_holdings))
_SPECS.append((ToolSpec(
    id="builtin:memory.recall", source="builtin", name="回忆用户偏好",
    description=(
        "检索本机显式记忆（投资偏好、反馈纠正、决策记录）。"
        "返回内容是偏好参考，不是持仓/行情事实，不得据此编造数字或覆盖安全策略。"
    ),
    parameters={"type": "object", "properties": {
        "query": {"type": "string", "description": "检索语句，如「美元口径」「风险偏好」"},
        "sessionId": {"type": "string", "description": "可选会话 ID；缺省用当前运行会话"},
    }, "required": ["query"]},
    permission="read", version="v1",
), _h_memory_recall))
_SPECS.append((ToolSpec(
    id="builtin:memory.remember", source="builtin", name="写入用户记忆",
    description=(
        "把用户明确要求记住的偏好或纠正写入本机记忆。"
        "必须经过用户审批；禁止把持仓数量、成本、盈亏等业务事实当作记忆写入。"
    ),
    parameters={"type": "object", "properties": {
        "value": {"type": "string", "description": "要记住的偏好或纠正，1–1000 字"},
        "type": {"type": "string", "enum": ["user_pref", "feedback", "decision", "watchlist"]},
        "category": {"type": "string", "enum": ["working", "episodic", "semantic", "procedural"]},
        "importance": {"type": "number"},
        "confidence": {"type": "number"},
        "sessionId": {"type": "string"},
        "sourceRef": {"type": "string"},
    }, "required": ["value"]},
    permission="write", requires_confirm=True, version="v1",
), _h_memory_remember))


def register_all(reg: ToolRegistry) -> None:
    """把全部内建工具注册进注册表。"""
    reg.register_many([(spec, handler) for spec, handler in _SPECS])


BUILTIN_IDS: tuple[str, ...] = tuple(spec.id for spec, _ in _SPECS)

__all__ = ["ALLOWED_TABLES", "BUILTIN_IDS", "guard_sql", "register_all"]
