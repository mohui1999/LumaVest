# 🐾 LumaVest

**本地优先的多 Agent 可视化投研助手** · Local-first Multi-Agent Investment Research CLI

> **语言:** [English](README.md) | **简体中文**

> ⚠️ **免责声明**：本项目是个人投研辅助工具，所有输出均为信息整理与逻辑推演，
> **不构成任何投资建议**。使用者须自行承担投资决策的全部后果。

---

## 它是什么

LumaVest 把「多 Agent 投研」装进你的终端和本地数据库：

* **本地数据库** —— 你的持仓、交易、股息、行情缓存全部存在自己机器上的 SQLite / DuckDB 里，不上传任何地方。
* **多 Agent 协作** —— 12 位性格各异的 AI 分析师，各自用不同的投资流派看同一份数据，然后**互相吵架**。
* **可视化优先** —— 结论以结构化组件输出（决策卡、走势图、辩论舞台、风险雷达），不是一坨 Markdown。
* **CLI 原生** —— 能被 shell 脚本、cron、GitHub Actions、MCP server 编排。数据分析就该在命令行里跑。
* **模型自由** —— 任何 OpenAI 兼容接口都能接（DeepSeek / 通义 / GLM / Grok / Ollama / vLLM）。

---

## 快速开始

安装、初始化、配置与打包桌面版的完整步骤见 **[DEPLOY.md](DEPLOY.zh-CN.md)**（[English](DEPLOY.md)）。最短路径：

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[web]"
lumavest init && lumavest doctor
lumavest config set-key "sk-xxxx" --base-url "https://api.deepseek.com/v1"
lumavest web
```

数据只写入系统标准用户目录，**永远不会写在仓库内**（避免误入 git）。任何 OpenAI 兼容接口均可接入。

### 常用命令

```bash
lumavest web                     # 浏览器模式，默认打开 http://127.0.0.1:8080
lumavest web --port 8787        # 自定义端口
lumavest sync                     # 同步持仓/交易/股息到本地库
lumavest positions                # 查看持仓（涨红跌绿）
lumavest positions --json         # JSON 输出，方便管道给 jq
lumavest quote AAPL MSFT 0700.HK  # 实时行情（多源故障转移 + 60s 缓存）
lumavest alert add NVDA 142 --type above
lumavest alert check
lumavest export trades -f csv     # 导出（带 BOM，Excel 直接打开不乱码）
lumavest stats                    # 本地库统计
lumavest shell                    # 直接进 sqlite3 查库
```

---

## 架构

```
┌───────────────────────────────────────────────────────────┐
│  CLI  (typer + rich)                                      │
│  lumavest init / sync / positions / ask / alert / export   │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  Agent 编排层  lumavest/agents                             │
│   主 Agent(CIO): 选角 → 打包上下文 → 控流程 → 收口         │
│   子 Agent: value/growth/technic/macro/income/risk/       │
│             quant/contrarian/bull/bear/evidence/host      │
│   输出契约: WidgetSpec (结构化，非 Markdown)                │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  渲染层 lumavest/render         数据层 lumavest/db          │
│  Rich Table/Panel/sparkline    SQLite(事务) + DuckDB(OLAP) │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  适配器 lumavest/adapters                                  │
│  · PortfolioAdapter  自托管后端 / CSV / JSON / mock        │
│  · QuoteAdapter      Yahoo / 腾讯 / 新浪 / 东财 (含故障转移)│
└───────────────────────────────────────────────────────────┘
```

### 多 Agent 怎么吵

```
IntentRouter  →  Casting(选角)  →  ContextBuilder(同一份事实)
      │
      ▼
FanOut 并行分析师  →  Bull/Bear 多轮辩论  →  风控三方会审  →  Synthesizer
```

**分歧度 DivergenceScore**（0–100）决定是否加赛：

| 区间 | 含义 | 处理 |
|---|---|---|
| < 25 🟢 | 高度共识 | 直接给执行建议 |
| 25–55 🟡 | 温和分歧 | 展示双方理由，给倾向性结论 |
| > 55 🔴 | 严重分歧 | 触发加赛一轮，或输出「暂不建议动作」+ 观察触发器 |

辩论**硬上限 3 轮**，防止无限烧 token。

---

## 隐私设计

这是开源项目，**默认假设你的数据是敏感的**。

| 防护层 | 措施 |
|---|---|
| 目录隔离 | 数据只写入系统标准用户目录，绝不落在仓库目录内 |
| 文件权限 | 数据目录 `0700`，数据/凭据文件 `0600`（Windows 走 icacls 去继承） |
| 配置分离 | `config.toml`（无密钥） 与 `credentials.toml`（仅密钥，权限更严）分开存 |
| Git 防线 | 严格的 `.gitignore` + `detect-secrets` pre-commit hook |
| 自检 | `lumavest doctor` 会扫描仓库内是否有敏感文件漏网 |
| 遥测 | **默认完全关闭**，本项目不向任何地方上报数据 |
| 溯源 | 任何展示的数字都带 `source` + `fetchedAt`，无法溯源的不渲染 |

详见 [SECURITY.md](SECURITY.zh-CN.md)（[English](SECURITY.md)）。

> ⚠️ 本项目 **不接受** 任何含真实持仓、域名、API Key 的 PR。

---

## 跨平台支持

| 平台 | 状态 | 说明 |
|---|---|---|
| macOS 12+ | ✅ 支持 | 含 Apple Silicon |
| Windows 10/11 | ✅ 支持 | PowerShell 7 推荐；已处理 GBK 编码陷阱 |
| Linux | ✅ 支持 | Ubuntu / Debian / Arch |

Windows 特有处理：
* 入口强制 UTF-8 reconfigure，避免中文表名 / 持仓名炸掉
* 文件权限用 `icacls` 替代 `chmod`，失败静默降级（用户目录本身已 ACL 隔离）
* CSV 导出带 `utf-8-sig` BOM，Excel 打开中文不乱码

---

## 目录结构

```
LumaVest/
├── lumavest/
│   ├── cli.py              命令行入口
│   ├── config.py           分层配置（含密钥隔离）
│   ├── paths.py            跨平台路径 + 权限加固
│   ├── db/
│   │   ├── schema.sql      本地表结构
│   │   └── store.py        数据访问层
│   ├── adapters/           数据源适配（抽象，无内置凭据）
│   ├── agents/             12 位 Agent 定义 + WidgetSpec 契约
│   ├── llm/                统一 LLM Gateway
│   └── render.py           终端可视化渲染
├── scripts/                跨平台引导与打包脚本
├── packaging/              PyInstaller / Inno Setup 配置
└── tests/
```

安装与打包见 [DEPLOY.md](DEPLOY.zh-CN.md)。贡献指南见 [CONTRIBUTING.md](CONTRIBUTING.zh-CN.md)。

---

## 开发

```bash
pip install -e ".[dev,web]"
pre-commit install

ruff check .
mypy lumavest
pytest
```

---

## License

[MIT](LICENSE) © LumaVest Contributors
