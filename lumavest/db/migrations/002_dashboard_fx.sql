-- Dashboard snapshots, benchmark series and FX cache.
CREATE TABLE IF NOT EXISTS dashboard_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    market TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    asset_value REAL,
    cost_value REAL,
    pnl REAL,
    pnl_pct REAL,
    cash_value REAL,
    currency TEXT NOT NULL DEFAULT 'USD',
    source TEXT NOT NULL DEFAULT 'local',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (market, snapshot_date)
);
CREATE INDEX IF NOT EXISTS idx_dashboard_snapshot ON dashboard_snapshots(market, snapshot_date);

CREATE TABLE IF NOT EXISTS fx_rates (
    base_currency TEXT NOT NULL,
    quote_currency TEXT NOT NULL,
    rate REAL NOT NULL,
    source TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (base_currency, quote_currency, fetched_at)
);
CREATE INDEX IF NOT EXISTS idx_fx_latest ON fx_rates(base_currency, quote_currency, fetched_at DESC);
