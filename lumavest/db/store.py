"""本地数据库访问层。

后端选择
--------
``sqlite``（默认）— Python 标准库自带，零外部依赖，macOS/Windows 行为完全一致，
                    适合事务型读写：持仓、交易、股息、Agent 运行记录。

``duckdb``（可选）— 列式 OLAP，适合本地大规模分析（多年 K 线回测、相关性矩阵）。
                    可以直接 ``ATTACH`` 同一个 SQLite 文件读取，无需搬迁数据。

无论哪个后端，数据库文件都落在 ``paths.data_dir()`` 下并被立刻收紧到 0600，
且仓库 ``.gitignore`` 已排除 ``*.db`` —— 数据永不入 git。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from lumavest import paths
from lumavest.agent_logging import write_agent_event
from lumavest.db.migrations import apply as apply_migrations
from lumavest.db.migrations import validate as validate_schema
from lumavest.db.migrations import validate_version_bootstrap

# ---------------------------------------------------------------------------
# 连接
# ---------------------------------------------------------------------------
_transaction = ContextVar('store_transaction', default=None)

@contextmanager
def atomic():
    """Let ingest helpers share one transaction for confirmed imports."""
    with connect() as conn:
        conn.execute('BEGIN IMMEDIATE')
        token = _transaction.set(conn)
        try:
            yield conn
        finally:
            _transaction.reset(token)

@contextmanager
def connect(db: Path | None = None) -> Iterator[sqlite3.Connection]:
    """打开连接。退出时自动提交/回滚并关闭，且保证文件权限是 0600。"""
    if db is None and _transaction.get() is not None:
        yield _transaction.get()
        return
    db = db or paths.db_path()
    db.parent.mkdir(parents=True, exist_ok=True)

    # WAL mode is a database-level setting. Negotiating it on every request can
    # make concurrent desktop processes reopen the journal and surface
    # transient ``disk I/O error`` failures. It is enabled once by init_db().
    conn = sqlite3.connect(str(db), timeout=30, detect_types=sqlite3.PARSE_DECLTYPES)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
        # 每次写完后重新收紧权限（WAL 会新建 -wal / -shm 文件）
        paths.lockdown(db)
        paths.lockdown(db.with_suffix(".db-wal"))
        paths.lockdown(db.with_suffix(".db-shm"))


def init_db(db: Path | None = None) -> Path:
    """建表（幂等）。返回数据库路径。"""
    resource_root = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    schema = resource_root / "lumavest" / "db" / "schema.sql"
    sql = schema.read_text(encoding="utf-8")
    with connect(db) as conn:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        validate_version_bootstrap(conn)
        conn.executescript(sql)
        apply_migrations(conn)
        validate_schema(conn, sql)
    target = db or paths.db_path()
    paths.lockdown(target)
    return target


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def record_llm_usage(provider_id: str, provider: str, model: str, prompt_tokens: int,
                     completion_tokens: int, request_type: str = "chat", cost_usd: float = 0,
                     session_id: str = "") -> None:
    total = prompt_tokens + completion_tokens
    with connect() as conn:
        conn.execute(
            "INSERT INTO llm_usage(provider_id,provider,model,request_type,prompt_tokens,"
            "completion_tokens,total_tokens,cost_usd,session_id) VALUES (?,?,?,?,?,?,?,?,?)",
            (provider_id, provider, model, request_type, prompt_tokens, completion_tokens,
             total, cost_usd, session_id or None),
        )


def llm_usage_summary(session_id: str | None = None) -> dict[str, Any]:
    """LLM 用量汇总。传 ``session_id`` 时只看该会话。"""
    session_filter = "WHERE session_id = ?" if session_id else ""
    args: tuple[Any, ...] = (session_id,) if session_id else ()
    daily_filter = ("WHERE session_id = ? AND " if session_id else "WHERE ") + "date(created_at)=date('now')"
    daily_args: tuple[Any, ...] = (session_id,) if session_id else ()
    with connect() as conn:
        total = conn.execute(
            f"SELECT COALESCE(SUM(prompt_tokens),0) prompt, COALESCE(SUM(completion_tokens),0) completion, "
            f"COALESCE(SUM(total_tokens),0) total, COALESCE(SUM(cost_usd),0) cost "
            f"FROM llm_usage {session_filter}", args,
        ).fetchone()
        daily = conn.execute(
            f"SELECT COALESCE(SUM(total_tokens),0) total, COALESCE(SUM(cost_usd),0) cost "
            f"FROM llm_usage {daily_filter}", daily_args,
        ).fetchone()
        by_provider = [dict(r) for r in conn.execute(
            f"SELECT provider_id, provider, model, SUM(total_tokens) total_tokens, "
            f"SUM(cost_usd) cost_usd, COUNT(*) requests FROM llm_usage {session_filter} "
            f"GROUP BY provider_id, provider, model ORDER BY total_tokens DESC", args,
        )]
    return {"total": dict(total), "today": dict(daily), "byProvider": by_provider}


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:16]}" if prefix else uuid.uuid4().hex[:16]


def stable_trade_uid(row: dict[str, Any], market: str) -> str:
    """给**源没给流水号**的交易算一个稳定键。

    为什么要这个：重复同步是常态（用户手动 sync、定时任务、多来源兜底）。
    如果每次同步都随机生成一个新键，同一笔成交会被反复写入 —— 交易流水翻倍，
    成本与盈亏随之算错。所以回退键必须**只由行内容决定**。

    同一账户同一天同一时刻、同方向同价同量，会被视为同一笔（真实成交里
    这种完全重合的重复报单极少；若确有，应由源提供 ``tradeUid`` 区分）。
    """
    parts = [
        market,
        str(row.get("symbol") or ""),
        str(row.get("brokerId") or row.get("broker_id") or ""),
        str(row.get("tradeDate") or row.get("trade_date") or ""),
        str(row.get("tradeTime") or row.get("trade_time") or ""),
        str(row.get("action") or row.get("side") or row.get("type") or ""),
        str(row.get("quantity") or ""),
        str(row.get("price") or ""),
    ]
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]
    return f"auto-{digest}"


def upsert(conn: sqlite3.Connection, table: str, data: dict[str, Any], *, pk: list[str]) -> None:
    """UPSERT helper。``pk`` 是唯一键列。"""
    cols = list(data.keys())
    placeholders = ", ".join(f":{c}" for c in cols)
    updates = ", ".join(f"{c}=excluded.{c}" for c in cols if c not in pk)
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT({', '.join(pk)}) DO UPDATE SET {updates}"
        if updates
        else f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({placeholders}) "
        f"ON CONFLICT({', '.join(pk)}) DO NOTHING"
    )
    conn.execute(sql, data)


def audit(conn: sqlite3.Connection, action: str, target: str = "", detail: str = "", ok: bool = True) -> None:
    conn.execute(
        "INSERT INTO audit_log (action, target, detail, ok) VALUES (?,?,?,?)",
        (action, target, detail, int(ok)),
    )


# ---------------------------------------------------------------------------
# 持仓
# ---------------------------------------------------------------------------
def save_holdings(
    rows: list[dict[str, Any]], *, market: str, source: str, snapshot_date: str | None = None
) -> int:
    """保存持仓快照。``avg_cost`` / ``market_value`` / ``pnl`` 一律原样入库，本地不重算。"""
    saved, _ = save_holdings_report(rows, market=market, source=source, snapshot_date=snapshot_date)
    return saved


def save_holdings_report(
    rows: list[dict[str, Any]], *, market: str, source: str, snapshot_date: str | None = None
) -> tuple[int, list[str]]:
    """同 :func:`save_holdings`，但**逐条隔离失败**并回报原因。

    整批一个事务地在同一批里混进坏行，会让好行一起回滚 ——
    用户看到的是「同步了 0 条」，却不知道为什么。这里改成坏行跳过、好行入库。
    """
    if not rows:
        return 0, []
    default_snap = snapshot_date or datetime.now().strftime("%Y-%m-%d")
    fetched = now_iso()
    n, errors = 0, []
    with connect() as conn:
        for i, r in enumerate(rows):
            try:
                # 行自带快照日就用行自带的（用户源可能给的是历史某一时点）
                snap = str(r.get("snapshotDate") or r.get("snapshot_date") or "").strip()[:10] or default_snap
                upsert(
                    conn,
                    "holdings",
                    {
                        "market": r.get("market") or market,
                        "symbol": r["symbol"],
                        "broker_id": r.get("brokerId") or r.get("broker_id") or 0,
                        "quantity": r["quantity"],
                        "avg_cost": r.get("avgCost", r.get("avg_cost")),
                        "current_price": r.get("currentPrice", r.get("current_price")),
                        "market_value": r.get("marketValue", r.get("market_value")),
                        "pnl": r.get("pnl"),
                        "pnl_pct": r.get("pnlPct", r.get("pnl_pct")),
                        "currency": r.get("currency", "USD"),
                        "snapshot_date": snap,
                        "source": source,
                        "fetched_at": fetched,
                        "broker_name": r.get("brokerName") or r.get("broker_name") or "",
                        "raw_json": json.dumps(r, ensure_ascii=False, default=str),
                    },
                    pk=["market", "symbol", "broker_id", "snapshot_date"],
                )
                n += 1
            except Exception as e:  # noqa: BLE001 - 单行失败不拖累整批
                errors.append(f"#{i} {r.get('symbol', '?')}: {e}")
        audit(conn, "sync.holdings", f"{market}/{n}", source, ok=not errors)
    return n, errors


def latest_holdings(market: str | None = None) -> list[sqlite3.Row]:
    """取每个 symbol 最新一天的持仓。"""
    sql = """
    SELECT h.*, s.short_name, COALESCE(b.name, h.broker_name) AS broker_name
    FROM holdings h
    LEFT JOIN securities s ON s.market = h.market AND s.symbol = h.symbol
    LEFT JOIN brokers b ON b.id = h.broker_id
    WHERE h.snapshot_date = (
        SELECT MAX(snapshot_date) FROM holdings x
        WHERE x.market = h.market AND x.symbol = h.symbol
    )
    """
    params: list[Any] = []
    if market:
        sql += " AND h.market = ?"
        params.append(market)
    sql += " ORDER BY (h.market_value IS NULL), h.market_value DESC"
    with connect() as conn:
        return list(conn.execute(sql, params).fetchall())


def portfolio_snapshot_token(market: str) -> str:
    """Return a cheap, deterministic token for the local portfolio snapshot.

    Agent runs use this to detect a write between capabilities. It is not a
    content hash; the token only needs to change when the relevant local data
    set changes, while keeping every check a single SQLite read.
    """
    with connect() as conn:
        holdings = conn.execute(
            """SELECT COUNT(*) AS n, COALESCE(MAX(snapshot_date), '') AS latest_date,
                      COALESCE(MAX(fetched_at), '') AS latest_fetch
               FROM holdings WHERE market=?""", (market,)
        ).fetchone()
        trades = conn.execute(
            """SELECT COUNT(*) AS n, COALESCE(MAX(trade_date), '') AS latest_date
               FROM trades WHERE market=?""", (market,)
        ).fetchone()
        dividends = conn.execute(
            """SELECT COUNT(*) AS n, COALESCE(MAX(record_date), '') AS latest_date
               FROM dividends WHERE market=?""", (market,)
        ).fetchone()
    raw = '|'.join(map(str, (market, holdings['n'], holdings['latest_date'], holdings['latest_fetch'],
                             trades['n'], trades['latest_date'], dividends['n'], dividends['latest_date'])))
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]


def query_rows(sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute(sql, params).fetchall())


def save_snapshot(row: dict[str, Any]) -> None:
    with connect() as conn:
        upsert(conn, "dashboard_snapshots", row,
               pk=["market", "snapshot_date"])


def dashboard_history(market: str, start: str | None = None, end: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM dashboard_snapshots WHERE market=?"
    params: list[Any] = [market]
    if start:
        sql += " AND snapshot_date>=?"; params.append(start)
    if end:
        sql += " AND snapshot_date<=?"; params.append(end)
    sql += " ORDER BY snapshot_date"
    return query_rows(sql, tuple(params))


def save_fx_rate(base: str, quote: str, rate: float, source: str, fetched_at: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO fx_rates(base_currency,quote_currency,rate,source,fetched_at) VALUES(?,?,?,?,?)",
            (base.upper(), quote.upper(), rate, source, fetched_at or now_iso()),
        )


def latest_fx_rate(base: str, quote: str) -> sqlite3.Row | None:
    rows = query_rows(
        "SELECT * FROM fx_rates WHERE base_currency=? AND quote_currency=? "
        "ORDER BY fetched_at DESC LIMIT 1", (base.upper(), quote.upper())
    )
    return rows[0] if rows else None


def crud_rows(table: str, market: str | None = None) -> list[sqlite3.Row]:
    allowed = {"brokers", "securities", "trades", "dividends"}
    if table not in allowed:
        raise ValueError("unsupported table")
    sql = f"SELECT * FROM {table}"
    params: tuple[Any, ...] = ()
    if market and table != "trades":
        sql += " WHERE market=?"; params = (market,)
    elif market:
        sql += " WHERE market=?"; params = (market,)
    sql += " ORDER BY rowid DESC"
    return query_rows(sql, params)


# ---------------------------------------------------------------------------
# 交易 / 股息
# ---------------------------------------------------------------------------
def save_trades(rows: list[dict[str, Any]], *, market: str, source: str) -> tuple[int, list[str]]:
    """导入交易。``trade_uid`` 作为幂等键，重复导入只覆盖不新增。

    源没给流水号时用 :func:`stable_trade_uid` 按行内容算稳定键 —— 绝不能随机，
    否则每次 sync 都会把这批成交重新插一遍。
    """
    imported, errors = 0, []
    with connect() as conn:
        for i, r in enumerate(rows):
            try:
                uid = (r.get("tradeUid") or r.get("trade_uid")
                       or stable_trade_uid(r, market))
                upsert(
                    conn,
                    "trades",
                    {
                        "trade_uid": uid,
                        "market": market,
                        "symbol": r["symbol"],
                        "broker_id": r.get("brokerId") or r.get("broker_id"),
                        "trade_date": r["tradeDate"],
                        "trade_time": r.get("tradeTime"),
                        "action": (r.get("action") or r.get("type", "")).upper(),
                        "order_type": r.get("orderType") or r.get("type"),
                        "quantity": r["quantity"],
                        "price": r["price"],
                        "amount": r["amount"],
                        "commission": r.get("commission", 0),
                        "currency": r.get("currency", "USD"),
                        "realized_pnl": r.get("realizedPnl"),
                        "note": r.get("note"),
                        "source": source,
                    },
                    pk=["trade_uid"],
                )
                imported += 1
            except Exception as e:  # noqa: BLE001 - 单行失败不应中断整批
                errors.append(f"#{i} {r.get('symbol', '?')}: {e}")
        audit(conn, "sync.trades", f"{market}/{imported}", source, ok=not errors)
    return imported, errors


def save_dividends(rows: list[dict[str, Any]], *, source: str) -> int:
    n = 0
    with connect() as conn:
        for r in rows:
            upsert(
                conn,
                "dividends",
                {
                    "market": r.get("marketKey", "").lower() or r["market"],
                    "symbol": r["symbol"],
                    "broker_id": r.get("brokerId") or 0,
                    "record_date": r["date"],
                    "record_time": r.get("time"),
                    "action": r.get("action", "dividend"),
                    "amount": r.get("amount") or 0,
                    "gross_amount": r.get("grossAmount"),
                    "tax_amount": r.get("taxAmount"),
                    "currency": r.get("currency", "USD"),
                    "annual_yield": r.get("annualizedDividendYieldPercent"),
                    "note": r.get("note"),
                    "source": source,
                },
                pk=["market", "symbol", "record_date", "action", "amount"],
            )
            n += 1
        audit(conn, "sync.dividends", f"{n}", source)
    return n


# ---------------------------------------------------------------------------
# 行情缓存
# ---------------------------------------------------------------------------
def cache_quote(q: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO quotes "
            "(symbol,api_symbol,price,change,change_pct,volume,currency,source,fetched_at) "
            "VALUES (:symbol,:api_symbol,:price,:change,:change_pct,:volume,:currency,:source,:fetched_at)",
            {
                "symbol": q["symbol"],
                "api_symbol": q["apiSymbol"],
                "price": q["price"],
                "change": q.get("change"),
                "change_pct": q.get("changePct"),
                "volume": q.get("volume"),
                "currency": q.get("currency", "USD"),
                "source": q.get("source", "unknown"),
                "fetched_at": q.get("fetchedAt", now_iso()),
            },
        )


def get_cached_quote(api_symbol: str, max_age_sec: int = 60) -> sqlite3.Row | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM quotes WHERE api_symbol=? ORDER BY fetched_at DESC LIMIT 1", (api_symbol,)
        ).fetchone()
    if not row:
        return None
    fetched = datetime.fromisoformat(row["fetched_at"])
    age = (datetime.now(UTC) - fetched).total_seconds()
    return row if age <= max_age_sec else None


# ---------------------------------------------------------------------------
# Agent 运行
# ---------------------------------------------------------------------------
def create_run(query: str, intent: str = "", scope: dict[str, Any] | None = None,
               session_id: str | None = None) -> str:
    run_id = new_id("run_")
    with connect() as conn:
        conn.execute(
            "INSERT INTO agent_runs (run_id, query, intent, scope, status, session_id) VALUES (?,?,?,?,?,?)",
            (run_id, query, intent, json.dumps(scope or {}, ensure_ascii=False), "running", session_id),
        )
        audit(conn, "run.start", run_id, query)
    write_agent_event(run_id, "run.created", {"query": query, "intent": intent,
                                               "sessionId": session_id})
    return run_id


def bind_run_session(run_id: str, session_id: str) -> None:
    """Attach a run to its session once an implicit session has been created."""
    with connect() as conn:
        conn.execute("UPDATE agent_runs SET session_id=? WHERE run_id=?", (session_id, run_id))


def finish_run(
    run_id: str,
    *,
    verdict: str = "",
    confidence: float | None = None,
    divergence: float | None = None,
    agents: list[str] | None = None,
    tokens: int | None = None,
    cost_usd: float | None = None,
    error: str = "",
) -> None:
    status = "failed" if error else "done"
    with connect() as conn:
        conn.execute(
            "UPDATE agent_runs SET finished_at=?, status=?, verdict=?, confidence=?, divergence=?, "
            "agents_json=?, tokens_used=?, cost_usd=?, error=? WHERE run_id=?",
            (
                now_iso(), status, verdict, confidence, divergence,
                json.dumps(agents or [], ensure_ascii=False),
                tokens, cost_usd, error, run_id,
            ),
        )
        audit(conn, "run.end", run_id, status, ok=not error)
    write_agent_event(run_id, "run.finished", {
        "status": status, "verdict": verdict, "confidence": confidence,
        "tokens": tokens, "costUsd": cost_usd, "error": error,
    })


def save_widget(run_id: str, spec: dict[str, Any]) -> str:
    wid = run_id + ':' + (spec.get("id") or new_id("w_"))
    layout = spec.get("layout", {})
    with connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO agent_widgets "
            "(id,run_id,agent,widget_type,topic_key,title,zone,span,order_idx,state,"
            " payload_json,evidence_json,pinned) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                wid, run_id, spec.get("agent", "system"), spec.get("type", "NoteBlock"),
                spec.get("topicKey", ""), spec.get("title", ""),
                layout.get("zone", "main"), layout.get("span", 6), layout.get("order", 0),
                spec.get("state", "ready"),
                json.dumps(spec.get("data", {}), ensure_ascii=False),
                json.dumps(spec.get("evidence", []), ensure_ascii=False),
                int(spec.get("pin", False)),
            ),
        )
        conn.execute('UPDATE agent_widgets SET spec_json=? WHERE id=?',
                     (json.dumps(spec, ensure_ascii=False), wid))
    return wid


def patch_widget(run_id: str, widget_id: str, data_path: str, value: Any, state: str | None = None) -> bool:
    """Apply a persisted widget patch using the same dotted path as the UI."""
    wid = widget_id if widget_id.startswith(run_id + ':') else run_id + ':' + widget_id
    with connect() as conn:
        row = conn.execute('SELECT * FROM agent_widgets WHERE id=? AND run_id=?', (wid, run_id)).fetchone()
        if not row:
            return False
        payload = json.loads(row['payload_json'] or '{}')
        keys = [key for key in str(data_path or '').split('.') if key]
        if keys:
            target = payload
            for key in keys[:-1]:
                child = target.get(key)
                if not isinstance(child, dict):
                    child = {}
                    target[key] = child
                target = child
            target[keys[-1]] = value
        spec = json.loads(row['spec_json']) if row['spec_json'] else {
            'id': widget_id, 'type': row['widget_type'], 'agent': row['agent'],
            'topicKey': row['topic_key'], 'title': row['title'],
            'layout': {'zone': row['zone'], 'span': row['span'], 'order': row['order_idx']},
            'state': row['state'], 'data': json.loads(row['payload_json'] or '{}'),
        }
        spec['data'] = payload
        if state:
            spec['state'] = state
        conn.execute('UPDATE agent_widgets SET payload_json=?, state=?, spec_json=? WHERE id=?',
                     (json.dumps(payload, ensure_ascii=False), spec.get('state', row['state']),
                      json.dumps(spec, ensure_ascii=False), wid))
    return True


def run_widgets(run_id: str) -> list[sqlite3.Row]:
    with connect() as conn:
        return list(
            conn.execute(
                "SELECT * FROM agent_widgets WHERE run_id=? ORDER BY "
                "CASE zone WHEN 'hero' THEN 0 WHEN 'main' THEN 1 WHEN 'side' THEN 2 "
                "WHEN 'evidence' THEN 3 ELSE 4 END, order_idx",
                (run_id,),
            ).fetchall()
        )


def recent_runs(limit: int = 20) -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute("SELECT * FROM agent_runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall())


def session_runs(session_id: str, limit: int = 100) -> list[sqlite3.Row]:
    """Return all Agent runs belonging to one conversation session in time order."""
    with connect() as conn:
        return list(conn.execute(
            "SELECT * FROM agent_runs WHERE session_id=? ORDER BY created_at ASC, run_id ASC LIMIT ?",
            (session_id, max(1, min(limit, 500))),
        ).fetchall())


# ---------------------------------------------------------------------------
# 会话与消息（多轮对话上下文管理）
# ---------------------------------------------------------------------------
def create_session(title: str = "", meta: dict[str, Any] | None = None) -> str:
    sid = new_id("sess_")
    with connect() as conn:
        conn.execute(
            "INSERT INTO sessions (id, title, meta_json) VALUES (?,?,?)",
            (sid, title or "", json.dumps(meta or {}, ensure_ascii=False)),
        )
    return sid


def get_session(session_id: str) -> sqlite3.Row | None:
    rows = query_rows("SELECT * FROM sessions WHERE id=?", (session_id,))
    return rows[0] if rows else None


def recent_sessions(limit: int = 30) -> list[sqlite3.Row]:
    """Return session summaries for the local task switcher."""
    with connect() as conn:
        return list(conn.execute(
            """SELECT s.id,
                      CASE WHEN s.title = '新投研任务' THEN COALESCE(
                          (SELECT r.query FROM agent_runs r WHERE r.session_id=s.id
                           ORDER BY r.created_at ASC LIMIT 1), s.title) ELSE s.title END AS title,
                      s.status, s.created_at, s.updated_at,
                      (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS message_count,
                      (SELECT COUNT(*) FROM agent_runs r WHERE r.session_id=s.id) AS run_count,
                      (SELECT r.run_id FROM agent_runs r WHERE r.session_id=s.id
                       ORDER BY r.created_at DESC LIMIT 1) AS latest_run_id,
                      (SELECT r.status FROM agent_runs r WHERE r.session_id=s.id
                       ORDER BY r.created_at DESC LIMIT 1) AS latest_run_status
                 FROM sessions s WHERE s.status != 'closed' ORDER BY s.updated_at DESC LIMIT ?""", (limit,)
        ).fetchall())


def all_sessions(limit: int = 100) -> list[sqlite3.Row]:
    """Return active and closed local conversations for data management."""
    with connect() as conn:
        return list(conn.execute(
            """SELECT s.id, s.title, s.status, s.created_at, s.updated_at,
                      (SELECT COUNT(*) FROM messages m WHERE m.session_id=s.id) AS message_count,
                      (SELECT COUNT(*) FROM agent_runs r WHERE r.session_id=s.id) AS run_count
                 FROM sessions s ORDER BY s.updated_at DESC LIMIT ?""",
            (max(1, min(limit, 500)),),
        ).fetchall())


def touch_session(session_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET updated_at=datetime('now') WHERE id=?", (session_id,))


def close_session(session_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET status='closed', updated_at=datetime('now') WHERE id=?", (session_id,))


def rename_session(session_id: str, title: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET title=?, updated_at=datetime('now') WHERE id=?", (title[:120], session_id))


def add_message(session_id: str, role: str, content: Any, *, image_ref: str = "",
                token_est: int = 0) -> int:
    """追加一条消息。``content`` 为 str（纯文本）或 list（多模态 content 数组）。"""
    payload = json.dumps(content, ensure_ascii=False, default=str)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO messages (session_id, role, content_json, image_ref, token_est) "
            "VALUES (?,?,?,?,?)",
            (session_id, role, payload, image_ref or None, int(token_est or 0)),
        )
        conn.execute("UPDATE sessions SET updated_at=datetime('now') WHERE id=?", (session_id,))
        return int(cur.lastrowid or 0)


def recent_messages(session_id: str, limit: int = 40) -> list[sqlite3.Row]:
    return query_rows(
        "SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    )[::-1]  # 恢复时间正序


def message_count(session_id: str) -> int:
    with connect() as conn:
        row = conn.execute("SELECT COUNT(*) c FROM messages WHERE session_id=?", (session_id,)).fetchone()
    return int(row["c"]) if row else 0


def conversation_export(session_id: str) -> dict[str, Any] | None:
    """Build a secret-free JSON export for one local conversation."""
    session = get_session(session_id)
    if not session:
        return None
    messages = [dict(row) for row in recent_messages(session_id, 10000)]
    runs: list[dict[str, Any]] = []
    for row in session_runs(session_id, 500):
        run = dict(row)
        run["events"] = [dict(event) for event in query_rows(
            "SELECT * FROM run_events WHERE run_id=? ORDER BY id ASC", (row["run_id"],)
        )]
        run["widgets"] = [dict(widget) for widget in run_widgets(row["run_id"])]
        runs.append(run)
    return {"schemaVersion": 1, "exportedAt": now_iso(), "session": dict(session),
            "messages": messages, "runs": runs}


def delete_session(session_id: str) -> bool:
    """Delete one conversation and its agent artifacts, never portfolio data."""
    with connect() as conn:
        if not conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
            return False
        run_ids = [row[0] for row in conn.execute(
            "SELECT run_id FROM agent_runs WHERE session_id=?", (session_id,)
        ).fetchall()]
        for run_id in run_ids:
            conn.execute("DELETE FROM agent_runs WHERE run_id=?", (run_id,))
        conn.execute("DELETE FROM llm_usage WHERE session_id=?", (session_id,))
        conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
        audit(conn, "session.delete", session_id)
    return True


def purge_conversations(retention_days: int) -> int:
    """Delete only closed conversations older than the requested retention."""
    if retention_days <= 0:
        return 0
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM sessions WHERE status='closed' AND datetime(updated_at)<datetime('now', ?)",
            (f"-{retention_days} days",),
        ).fetchall()
    removed = sum(1 for row in rows if delete_session(row[0]))
    return removed


def session_usage(session_id: str) -> dict[str, Any]:
    return llm_usage_summary(session_id)


# ---------------------------------------------------------------------------
# 提醒
# ---------------------------------------------------------------------------
def add_alert(market: str, symbol: str, alert_type: str, target: float, channel: str = "local") -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO alerts (market,symbol,alert_type,target_price,channel) VALUES (?,?,?,?,?)",
            (market, symbol, alert_type.upper(), target, channel),
        )
        audit(conn, "alert.add", f"{market}/{symbol}", f"{alert_type}{target}")
        return int(cur.lastrowid or 0)


def check_alerts(price_fn) -> list[dict[str, Any]]:
    """轮询未触发的提醒。``price_fn(symbol, market) -> float | None``"""
    fired: list[dict[str, Any]] = []
    with connect() as conn:
        rows = conn.execute("SELECT * FROM alerts WHERE triggered=0").fetchall()
        for r in rows:
            price = price_fn(r["symbol"], r["market"])
            if price is None:
                continue
            hit = (r["alert_type"] == "ABOVE" and price >= r["target_price"]) or (
                r["alert_type"] == "BELOW" and price <= r["target_price"]
            )
            if hit:
                conn.execute("UPDATE alerts SET triggered=1, triggered_at=? WHERE id=?", (now_iso(), r["id"]))
                fired.append({"id": r["id"], "symbol": r["symbol"], "price": price, "target": r["target_price"]})
        if fired:
            audit(conn, "alert.fire", str(len(fired)))
    return fired


# ---------------------------------------------------------------------------
# 统计 / 导出
# ---------------------------------------------------------------------------
def stats() -> dict[str, int]:
    tables = ["brokers", "securities", "holdings", "trades", "dividends",
              "quotes", "agent_runs", "agent_widgets", "alerts", "sessions",
              "messages", "run_events", "agent_previews", "memories"]
    out: dict[str, int] = {}
    with connect() as conn:
        for t in tables:
            out[t] = int(conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"])  # noqa: S608
        out["db_size_kb"] = int(paths.db_path().stat().st_size / 1024)
    return out


def purge(retention_days: int) -> int:
    """按保留天数清理行情缓存与过期运行记录（retention_days<=0 表示不清理）。

    行情缓存另设硬上限 50,000 条（先到先删），防止短期高频刷新把库无限撑大。
    """
    removed = 0
    referenced_attachments = set()
    with connect() as conn:
        # 行情缓存条数硬上限（§2.4：30 天或 5 万条，先到为准）
        cap = conn.execute(
            "SELECT COUNT(*) - 50000 FROM quotes"
        ).fetchone()[0]
        if cap > 0:
            c = conn.execute(
                "DELETE FROM quotes WHERE rowid IN ("
                "  SELECT rowid FROM quotes ORDER BY fetched_at ASC LIMIT ?)",
                (cap,),
            )
            removed += int(c.rowcount or 0)

        if retention_days > 0:
            cutoff = f"-{retention_days} days"
            # Keep active conversations and pending confirmations. Default 0 remains permanent.
            s = conn.execute("DELETE FROM sessions WHERE status='closed' AND datetime(updated_at)<datetime('now', ?)", (cutoff,))
            removed += s.rowcount
            q = conn.execute("DELETE FROM quotes WHERE datetime(fetched_at) < datetime('now', ?)", (cutoff,))
            r = conn.execute("DELETE FROM agent_runs WHERE datetime(created_at) < datetime('now', ?)", (cutoff,))
            a = conn.execute("DELETE FROM tool_audit WHERE datetime(ts) < datetime('now', ?)", (cutoff,))
            removed += int(q.rowcount or 0) + int(r.rowcount or 0) + int(a.rowcount or 0)
            for row in conn.execute("SELECT image_ref FROM messages WHERE image_ref IS NOT NULL AND image_ref!=''"):
                try: referenced_attachments.update(json.loads(row[0]))
                except (json.JSONDecodeError, TypeError): referenced_attachments.add(row[0])
            for row in conn.execute('SELECT payload_json FROM agent_previews'):
                try: referenced_attachments.update(json.loads(row[0]).get('imageRefs', []))
                except (json.JSONDecodeError, TypeError): pass
        if removed:
            audit(conn, "db.purge", f"{retention_days}d")
    if retention_days > 0:
        from lumavest.attachments import purge_orphans
        removed += purge_orphans(referenced_attachments, (datetime.now(UTC)-timedelta(days=retention_days)).timestamp())
    return removed


def backup(dest: Path | None = None, *, keep: int = 3) -> Path:
    """用 SQLite 在线备份 API 生成一致备份（绝不复制正在写入的 WAL）。

    ``keep`` 控制最多保留几份滚动备份（超出删最旧的）。返回备份文件路径。
    """
    src = paths.db_path()
    if not src.exists():
        raise FileNotFoundError(f"数据库不存在：{src}")

    dest = Path(dest) if dest else (paths.backups_dir() / f"lumavest-{now_iso()[:10]}.db")
    dest.parent.mkdir(parents=True, exist_ok=True)

    source = sqlite3.connect(str(src))
    try:
        target = sqlite3.connect(str(dest))
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()

    paths.lockdown(dest)
    _rotate_backups(keep)
    return dest


def _rotate_backups(keep: int) -> None:
    """删除超出 ``keep`` 份的最旧备份。"""
    bdir = paths.backups_dir()
    files = sorted(bdir.glob("lumavest-*.db"), key=lambda p: p.stat().st_mtime)
    for stale in files[:-keep] if keep > 0 else files:
        try:
            stale.unlink()
        except OSError:  # noqa: BLE001 - 清理失败不影响主流程
            continue


def auto_backup_if_enabled() -> Path | None:
    """按 ``storage.auto_backup`` 配置，在关键写入前自动备份。失败静默（不阻断主流程）。"""
    try:
        from lumavest.config import load
        if not load().storage.auto_backup:
            return None
        return backup()
    except Exception:  # noqa: BLE001 - 备份失败绝不应阻断 init/sync
        return None


# ---------------------------------------------------------------------------
# 工具调用审计（★ 参数只存摘要，永不存原文）
# ---------------------------------------------------------------------------
def record_tool_audit(
    *, run_id: str = "", agent: str = "", source: str = "", tool_id: str = "",
    args_digest: str = "", status: str = "ok", ms: int = 0, result_source: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO tool_audit(run_id,agent,source,tool_id,args_digest,status,ms,result_source) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, agent, source, tool_id, args_digest, status, ms, result_source),
        )


def tool_audit_for_run(run_id: str) -> list[sqlite3.Row]:
    try:
        with connect() as conn:
            return list(conn.execute(
                "SELECT * FROM tool_audit WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall())
    except sqlite3.OperationalError:      # 尚未迁移（比如只跑了 CLI 没跑过 init/web）
        return []


def tool_audit_summary(limit: int = 200) -> dict[str, Any]:
    try:
        with connect() as conn:
            by_tool = [dict(r) for r in conn.execute(
                "SELECT tool_id, source, status, COUNT(*) calls, AVG(ms) avg_ms "
                "FROM tool_audit GROUP BY tool_id, source, status ORDER BY calls DESC LIMIT ?",
                (limit,),
            ).fetchall()]
            recent = [dict(r) for r in conn.execute(
                "SELECT ts, run_id, agent, tool_id, status, ms FROM tool_audit ORDER BY id DESC LIMIT 50"
            ).fetchall()]
    except sqlite3.OperationalError:
        return {"byTool": [], "recent": []}
    return {"byTool": by_tool, "recent": recent}


def record_financial_audit_step(
    *, step_id: str, run_id: str = "", session_id: str = "", op_class: str = "",
    action_id: str = "", decision_id: str = "", actor: str = "", status: str = "",
    args_digest: str = "", preview_id: str = "", revision: str = "",
    previous_hash: str = "", record_hash: str = "", reason: str = "",
    meta: dict[str, Any] | None = None, sealed_at: float = 0.0,
) -> None:
    """Persist one financial audit ladder step (no raw secrets/args)."""
    import json as _json
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO financial_audit_steps("
            "step_id,run_id,session_id,op_class,action_id,decision_id,actor,status,"
            "args_digest,preview_id,revision,previous_hash,record_hash,reason,"
            "meta_json,sealed_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                step_id, run_id, session_id, op_class, action_id, decision_id, actor,
                status, args_digest, preview_id, revision, previous_hash, record_hash,
                reason, _json.dumps(meta or {}, ensure_ascii=False), float(sealed_at or 0),
            ),
        )


def financial_audit_steps_for_run(run_id: str) -> list[dict[str, Any]]:
    try:
        with connect() as conn:
            rows = conn.execute(
                "SELECT * FROM financial_audit_steps WHERE run_id=? ORDER BY id",
                (run_id,),
            ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(row) for row in rows]


# ---------------------------------------------------------------------------
# 扩展（MCP / Skill）注册表
# ---------------------------------------------------------------------------
def upsert_extension(
    *, ext_id: str, kind: str, name: str = "", version: str = "", source: str = "",
    origin: str = "", manifest_json: str = "{}", checksum: str = "",
    enabled: bool = False, healthy: bool = False, error: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO extensions(id,kind,name,version,source,origin,enabled,healthy,"
            "manifest_json,checksum,error) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET kind=excluded.kind, name=excluded.name, "
            "version=excluded.version, source=excluded.source, origin=excluded.origin, "
            "manifest_json=excluded.manifest_json, checksum=excluded.checksum, "
            "updated_at=datetime('now')",
            (ext_id, kind, name, version, source, origin, int(enabled), int(healthy),
             manifest_json, checksum, error),
        )
        audit(conn, "extension.install", f"{kind}:{ext_id}", origin)


def list_extensions(kind: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT * FROM extensions"
    params: tuple[Any, ...] = ()
    if kind:
        sql += " WHERE kind=?"
        params = (kind,)
    sql += " ORDER BY kind, id"
    try:
        return query_rows(sql, params)
    except sqlite3.OperationalError:      # 表未建：当作「没有任何扩展」
        return []


def get_extension(ext_id: str) -> sqlite3.Row | None:
    try:
        rows = query_rows("SELECT * FROM extensions WHERE id=?", (ext_id,))
    except sqlite3.OperationalError:
        return None
    return rows[0] if rows else None


def set_extension_enabled(ext_id: str, enabled: bool, *, healthy: bool | None = None, error: str = "") -> None:
    with connect() as conn:
        if healthy is None:
            conn.execute(
                "UPDATE extensions SET enabled=?, error=?, updated_at=datetime('now') WHERE id=?",
                (int(enabled), error, ext_id),
            )
        else:
            conn.execute(
                "UPDATE extensions SET enabled=?, healthy=?, error=?, updated_at=datetime('now') WHERE id=?",
                (int(enabled), int(healthy), error, ext_id),
            )
        audit(conn, "extension.enable" if enabled else "extension.disable", ext_id, error, ok=not error)


def delete_extension(ext_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM extensions WHERE id=?", (ext_id,))
        audit(conn, "extension.uninstall", ext_id)


# ---------------------------------------------------------------------------
# 入库台账 / 组合数据新鲜度
#
# 「这批持仓是谁给的、什么时候给的」必须能查到 —— 否则 Agent 拿着三天前的
# 快照当实时汇报，用户无从察觉。所有写入路径都该记一笔。
# ---------------------------------------------------------------------------
_INGEST_RESOURCES = ("holdings", "trades", "dividends", "brokers", "securities")


def record_ingest(
    *, source: str, resource: str, market: str = "", rows: int = 0,
    skipped: int = 0, ok: bool = True, detail: str = "",
) -> None:
    """记一次入库。表不存在（老库未迁移）时静默跳过，绝不阻断写入主流程。"""
    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO ingest_log(source,market,resource,rows,skipped,ok,detail) "
                "VALUES (?,?,?,?,?,?,?)",
                (source, market or "", resource, int(rows), int(skipped), int(ok), (detail or "")[:800]),
            )
    except sqlite3.OperationalError:
        return


def ingest_summary(limit: int = 100) -> list[dict[str, Any]]:
    """最近若干次入库记录（新→旧）。"""
    try:
        rows = query_rows(
            "SELECT ts, source, market, resource, rows, skipped, ok, detail "
            "FROM ingest_log ORDER BY id DESC LIMIT ?", (int(limit),)
        )
    except sqlite3.OperationalError:
        return []
    return [dict(r) for r in rows]


def portfolio_inventory() -> dict[str, Any]:
    """本地组合库盘点：各市场条数、数据来源与最后同步时间。

    这是「持仓存储嵌合进 Agent」的可观测面 —— 前端与 Agent 都靠它判断
    「我现在有没有数据、数据有多新、是谁给的」。
    """
    out: dict[str, Any] = {"markets": {}, "totals": {}, "lastSyncAt": None}
    try:
        with connect() as conn:
            for market in ("us", "cn", "hk"):
                detail: dict[str, Any] = {"market": market}
                for resource in _INGEST_RESOURCES:
                    table = resource
                    if resource == "holdings":
                        # 持仓算「最新快照」的条数，而不是历史条数堆积
                        count = conn.execute(
                            "SELECT COUNT(*) c FROM holdings WHERE market=? AND snapshot_date=("
                            "  SELECT MAX(snapshot_date) FROM holdings x WHERE x.market=holdings.market)",
                            (market,),
                        ).fetchone()["c"]
                        detail["lastSnapshot"] = conn.execute(
                            "SELECT MAX(snapshot_date) m FROM holdings WHERE market=?", (market,)
                        ).fetchone()["m"]
                    else:
                        count = conn.execute(
                            f"SELECT COUNT(*) c FROM {table} WHERE market=?", (market,)  # noqa: S608
                        ).fetchone()["c"]
                    detail[resource] = int(count)
                out["markets"][market] = detail

            for resource in _INGEST_RESOURCES:
                if resource == "holdings":
                    total = conn.execute("SELECT COUNT(*) c FROM holdings").fetchone()["c"]
                else:
                    total = conn.execute(
                        f"SELECT COUNT(*) c FROM {resource}"  # noqa: S608
                    ).fetchone()["c"]
                out["totals"][resource] = int(total)

            row = conn.execute("SELECT MAX(fetched_at) t FROM holdings").fetchone()
            out["lastSyncAt"] = row["t"] if row else None
    except sqlite3.OperationalError:
        pass

    out["sources"] = [
        {"source": r["source"], "resource": r["resource"], "market": r["market"],
         "lastAt": r["ts"], "rows": r["rows"], "ok": bool(r["ok"])}
        for r in _latest_ingest_per_source()
    ]
    return out


def _latest_ingest_per_source() -> list[sqlite3.Row]:
    """每个 (source, resource, market) 的最后一次入库。"""
    try:
        return query_rows(
            "SELECT source, resource, market, rows, ok, MAX(ts) ts FROM ingest_log "
            "GROUP BY source, resource, market ORDER BY ts DESC"
        )
    except sqlite3.OperationalError:
        return []
