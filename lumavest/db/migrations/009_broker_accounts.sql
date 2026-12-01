-- 009: 券商账户分离
-- 用户维护展示名称与账户名称，code 仅作为本地内部稳定键，不再要求用户填写。
ALTER TABLE brokers ADD COLUMN account_name TEXT NOT NULL DEFAULT '';
CREATE INDEX IF NOT EXISTS idx_brokers_market_account ON brokers(market, account_name);
