-- ============================================================================
-- LumaVest 本地数据库 Schema v1
--
-- 设计原则
--   1. 本地优先：所有表都在本机 SQLite 文件里，无云端依赖
--   2. 追溯性：每条记录带 source / fetched_at，任何数字都能查出出处
--   3. 幂等：同步操作用 upsert，重复跑不产生脏数据
--   4. 跨平台：只用标准 SQL + JSON 函数，SQLite / DuckDB 都能读
-- ============================================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA synchronous = NORMAL;

-- ---------------------------------------------------------------------------
-- 元数据
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schema_meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- ---------------------------------------------------------------------------
-- 券商 / 账户
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS brokers (
    id           INTEGER PRIMARY KEY,          -- 源系统 ID
    market       TEXT NOT NULL,                -- us | cn | hk
    code         TEXT NOT NULL,
    name         TEXT NOT NULL,
    account_name TEXT NOT NULL DEFAULT '',        -- 用户账户名称，同一券商可有多个账户
    currency     TEXT NOT NULL DEFAULT 'USD',
    source       TEXT NOT NULL DEFAULT 'sync', -- 数据出处
    created_at   TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at   TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (market, code)
);

-- ---------------------------------------------------------------------------
-- 证券主数据（名称以本地库为准，禁止从行情接口猜名称）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS securities (
    symbol        TEXT NOT NULL,
    market        TEXT NOT NULL,               -- us | cn | hk
    api_symbol    TEXT,                        -- 行情端符号，如 601288.SS / 0700.HK
    short_name    TEXT,
    full_name     TEXT,
    currency      TEXT NOT NULL DEFAULT 'USD',
    asset_type    TEXT DEFAULT 'EQUITY',       -- EQUITY | ETF | BOND | CRYPTO
    note          TEXT,
    updated_at    TEXT NOT NULL DEFAULT (datetime('now')),
    PRIMARY KEY (market, symbol)
);
CREATE INDEX IF NOT EXISTS idx_sec_api ON securities(api_symbol);

-- ---------------------------------------------------------------------------
-- 持仓快照（每次 sync 一条，保留历史便于回溯组合变化）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS holdings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    market        TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    broker_id     INTEGER,
    quantity      REAL NOT NULL,
    avg_cost      REAL NOT NULL,               -- 后端算好的，本地不重算
    current_price REAL,
    market_value  REAL,                        -- 后端算好的，本地不重算
    pnl           REAL,
    pnl_pct       REAL,
    currency      TEXT NOT NULL DEFAULT 'USD',
    snapshot_date TEXT NOT NULL,               -- YYYY-MM-DD
    source        TEXT NOT NULL,               -- 如 'mcp:my-broker' / 'portfolio-api:host/portfolio/us/holdings'
    fetched_at    TEXT NOT NULL,
    raw_json      TEXT,                        -- 原始返回，用于审计
    FOREIGN KEY (broker_id) REFERENCES brokers(id) ON DELETE SET NULL  -- 本地镜像，券商主数据可能滞后，FK 仅作提示不强制
);
CREATE INDEX IF NOT EXISTS idx_hold_snap ON holdings(market, symbol, snapshot_date DESC);
CREATE UNIQUE INDEX IF NOT EXISTS uq_hold ON holdings(market, symbol, broker_id, snapshot_date);

-- ---------------------------------------------------------------------------
-- 交易流水
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS trades (
    trade_uid     TEXT PRIMARY KEY,            -- SYMBOL_YYYYMMDD_HHMMSS，幂等键
    market        TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    broker_id     INTEGER,
    trade_date    TEXT NOT NULL,               -- YYYY-MM-DD
    trade_time    TEXT,                        -- HH:MM:SS
    action        TEXT NOT NULL,               -- BUY | SELL
    order_type    TEXT,                        -- 买入/卖出/建仓/做T...
    quantity      REAL NOT NULL,               -- 永远正数，方向由 action 决定
    price         REAL NOT NULL,
    amount        REAL NOT NULL,
    commission    REAL DEFAULT 0,
    currency      TEXT NOT NULL DEFAULT 'USD',
    realized_pnl  REAL,                        -- 后端算好的
    note          TEXT,
    source        TEXT NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_trade_sym ON trades(market, symbol, trade_date DESC);
CREATE INDEX IF NOT EXISTS idx_trade_date ON trades(trade_date);

-- ---------------------------------------------------------------------------
-- 股息台账
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS dividends (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    market        TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    broker_id     INTEGER,
    record_date   TEXT NOT NULL,               -- YYYY-MM-DD
    record_time   TEXT,
    action        TEXT NOT NULL,               -- dividend | dividend_tax
    amount        REAL NOT NULL,               -- 净额（扣税后）
    gross_amount  REAL,
    tax_amount    REAL,
    currency      TEXT NOT NULL DEFAULT 'USD',
    annual_yield  REAL,                        -- 年化股息率，直接引用后端 Dietz 结果
    note          TEXT,
    source        TEXT NOT NULL,
    UNIQUE (market, symbol, record_date, action, amount)
);
CREATE INDEX IF NOT EXISTS idx_div_sym ON dividends(market, symbol, record_date DESC);

-- ---------------------------------------------------------------------------
-- 行情缓存（时序，带 TTL）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS quotes (
    symbol        TEXT NOT NULL,
    api_symbol    TEXT NOT NULL,
    price         REAL NOT NULL,
    change        REAL,
    change_pct    REAL,
    volume        REAL,
    currency      TEXT NOT NULL DEFAULT 'USD',
    source        TEXT NOT NULL,               -- 实际命中的行情源
    fetched_at    TEXT NOT NULL,
    PRIMARY KEY (api_symbol, fetched_at)
);
CREATE INDEX IF NOT EXISTS idx_quote_latest ON quotes(api_symbol, fetched_at DESC);

-- ---------------------------------------------------------------------------
-- Agent 运行记录
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_runs (
    run_id        TEXT PRIMARY KEY,            -- uuid
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    finished_at   TEXT,
    query         TEXT NOT NULL,               -- 用户原始输入
    intent        TEXT,                        -- POSITION_REVIEW / STOCK_DEEPDIVE / ...
    scope         TEXT,                        -- JSON: {market, symbols[]}
    status        TEXT NOT NULL DEFAULT 'running',  -- running|done|failed|aborted
    verdict       TEXT,                        -- BUY|ADD|TRIM|SELL|HOLD|WAIT
    confidence    REAL,                        -- 0-100
    divergence    REAL,                        -- 0-100 分歧度
    agents_json   TEXT,                        -- 参与的 agent 列表
    tokens_used   INTEGER,
    cost_usd      REAL,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS idx_run_time ON agent_runs(created_at DESC);

-- ---------------------------------------------------------------------------
-- Agent 产出的可视化组件（WidgetSpec 落库，便于复用与回放）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agent_widgets (
    id            TEXT PRIMARY KEY,            -- nanoid
    run_id        TEXT NOT NULL,
    agent         TEXT NOT NULL,
    widget_type   TEXT NOT NULL,               -- VerdictCard / TrendChart / ...
    topic_key     TEXT NOT NULL,               -- 去重键
    title         TEXT,
    zone          TEXT NOT NULL,               -- hero|main|side|evidence
    span          INTEGER NOT NULL DEFAULT 6,
    order_idx     INTEGER NOT NULL DEFAULT 0,
    state         TEXT NOT NULL DEFAULT 'ready',
    payload_json  TEXT NOT NULL,               -- 完整 WidgetSpec.data
    evidence_json TEXT,                        -- 数据溯源
    pinned        INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (run_id) REFERENCES agent_runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_wg_run ON agent_widgets(run_id, zone, order_idx);
CREATE INDEX IF NOT EXISTS idx_wg_topic ON agent_widgets(topic_key, created_at DESC);

-- ---------------------------------------------------------------------------
-- 辩论记录（多轮对辩留痕，可回放）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS debate_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    round_idx     INTEGER NOT NULL,
    side          TEXT NOT NULL,               -- bull | bear | host
    claim         TEXT NOT NULL,
    confidence    REAL,
    evidence_ref  TEXT,
    status        TEXT,                        -- SETTLED | STILL_OPEN
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (run_id) REFERENCES agent_runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_debate_run ON debate_log(run_id, round_idx, side);

-- ---------------------------------------------------------------------------
-- 价格提醒
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS alerts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    market        TEXT NOT NULL,
    symbol        TEXT NOT NULL,
    alert_type    TEXT NOT NULL,               -- ABOVE | BELOW
    target_price  REAL NOT NULL,
    channel       TEXT DEFAULT 'local',        -- local | bark | webhook
    triggered     INTEGER NOT NULL DEFAULT 0,
    triggered_at  TEXT,
    note          TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_alert_active ON alerts(triggered, market, symbol);

-- ---------------------------------------------------------------------------
-- 审计日志（谁在什么时候动了什么 —— 本地单人使用，但保留可追溯性）
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL DEFAULT (datetime('now')),
    action        TEXT NOT NULL,               -- sync.import / config.update / run.start ...
    target        TEXT,
    detail        TEXT,
    ok            INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts DESC);

-- ---------------------------------------------------------------------------
-- 初始元数据
-- ---------------------------------------------------------------------------
INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('schema_version', '1');
INSERT OR IGNORE INTO schema_meta (key, value) VALUES ('created_at', datetime('now'));

-- 哨兵券商：未关联券商的持仓统一指向 id=0，满足 holdings.broker_id 的外键约束
INSERT OR IGNORE INTO brokers (id, market, code, name, currency)
VALUES (0, 'us', 'NA', '未关联券商', 'USD');
