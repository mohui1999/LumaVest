-- 005: 数据入库台账 + 组合数据新鲜度 + 持仓自带的券商名
--
-- 目的：让本地库能回答「这批持仓是谁给的、什么时候给的、写进去多少条」。
--   * 每次从任一来源（自建 MCP / Skill / 自托管 REST / mock / 手工导入）写入后记一行。
--   * 只记条数与来源标签，**不记原始数据** —— 原始 JSON 已在 holdings.raw_json 里留痕。
--   * Agent 靠这张表回答「数据新鲜度」，避免拿一份三天前的快照当实时。
--
-- holdings.broker_name：用户自建源常常只给「东方财富」这种券商名、不给数字 ID。
-- 以前只能靠 brokers 表 JOIN 出名字，自建源没建 brokers 行时名字就丢了。
-- 现在持仓自带一份，读取时 brokers.name 优先、其次用这一列。

CREATE TABLE IF NOT EXISTS ingest_log (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  ts        TEXT NOT NULL DEFAULT (datetime('now')),
  source    TEXT NOT NULL,                 -- mcp:my-broker / skill:xxx / rest-openapi / manual
  market    TEXT,                          -- us | cn | hk | '' (不区分市场)
  resource  TEXT NOT NULL,                 -- holdings | trades | dividends | brokers | securities
  rows      INTEGER NOT NULL DEFAULT 0,    -- 成功写入条数
  skipped   INTEGER NOT NULL DEFAULT 0,    -- 归一化失败被跳过的条数
  ok        INTEGER NOT NULL DEFAULT 1,
  detail    TEXT                           -- 失败原因 / 备注（前若干条）
);

CREATE INDEX IF NOT EXISTS idx_ingest_ts  ON ingest_log(ts DESC);
CREATE INDEX IF NOT EXISTS idx_ingest_src ON ingest_log(source, resource, market);

ALTER TABLE holdings ADD COLUMN broker_name TEXT;
