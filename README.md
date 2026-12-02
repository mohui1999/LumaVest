# 🐾 LumaVest

**Local-first multi-agent investment research CLI.**

> **Language:** **English** | [简体中文](README.zh-CN.md)

> ⚠️ **Disclaimer:** This is a personal research assistant. All outputs are information organization and logical inference only. **It does not constitute investment advice.** You bear full responsibility for your own investment decisions.

---

## What it is

LumaVest puts "multi-agent investment research" inside your terminal and your local database:

* **Local database** — your holdings, trades, dividends and quote cache all live in SQLite / DuckDB on your own machine. Nothing is uploaded anywhere.
* **Multi-agent collaboration** — 12 AI analysts with distinct personas apply different investment schools to the same set of facts, then **argue with each other**.
* **Visual-first output** — conclusions are rendered as structured components (decision cards, charts, debate stages, risk radar), not a wall of Markdown.
* **CLI-native** — orchestrate it from shell scripts, cron, GitHub Actions or an MCP server. Data analysis belongs on the command line.
* **Model-agnostic** — any OpenAI-compatible endpoint works (DeepSeek / Qwen / GLM / Grok / Ollama / vLLM).

---

## Quick start

Full install, init, config and desktop packaging steps are in **[DEPLOY.md](DEPLOY.md)** ([简体中文](DEPLOY.zh-CN.md)). Shortest path:

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[web]"
lumavest init && lumavest doctor
lumavest config set-key "sk-xxxx" --base-url "https://api.deepseek.com/v1"
lumavest web
```

Data is written only to standard OS user directories, **never inside the repo** (so it can't leak into git). Any OpenAI-compatible endpoint works.

### Common commands

```bash
lumavest web                     # browser mode, default http://127.0.0.1:8080
lumavest web --port 8787        # custom port
lumavest sync                     # sync holdings / trades / dividends into local DB
lumavest positions                # show positions (gain = red, loss = green)
lumavest positions --json         # JSON output, pipe to jq
lumavest quote AAPL MSFT 0700.HK  # live quotes (multi-source failover + 60s cache)
lumavest alert add NVDA 142 --type above
lumavest alert check
lumavest export trades -f csv     # export (BOM included, opens cleanly in Excel)
lumavest stats                    # local DB statistics
lumavest shell                    # drop into sqlite3
```

---

## Architecture

```
┌───────────────────────────────────────────────────────────┐
│  CLI  (typer + rich)                                      │
│  lumavest init / sync / positions / ask / alert / export   │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  Agent orchestration  lumavest/agents                      │
│   Lead Agent (CIO): casting → context → control → close    │
│   Sub-agents: value/growth/technic/macro/income/risk/      │
│               quant/contrarian/bull/bear/evidence/host     │
│   Output contract: WidgetSpec (structured, not Markdown)   │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  Render lumavest/render      Data lumavest/db              │
│  Rich Table/Panel/sparkline  SQLite (txn) + DuckDB (OLAP)  │
└──────────────────────┬────────────────────────────────────┘
                       │
┌──────────────────────┴────────────────────────────────────┐
│  Adapters lumavest/adapters                                │
│  · PortfolioAdapter  self-hosted API / CSV / JSON / mock   │
│  · QuoteAdapter      Yahoo / Tencent / Sina / EastMoney    │
│                      (with failover)                       │
└───────────────────────────────────────────────────────────┘
```

### How the agents argue

```
IntentRouter  →  Casting  →  ContextBuilder (same facts)
      │
      ▼
FanOut analysts  →  Bull/Bear debate  →  Risk panel  →  Synthesizer
```

**DivergenceScore** (0–100) decides whether an extra round is needed:

| Range | Meaning | Handling |
|---|---|---|
| < 25 🟢 | Strong consensus | Give an actionable conclusion |
| 25–55 🟡 | Mild disagreement | Show both sides, give a leaning conclusion |
| > 55 🔴 | Severe disagreement | Trigger one more round, or output "no action advised" + watch triggers |

Debate is **hard-capped at 3 rounds** to avoid burning tokens indefinitely.

---

## Privacy by design

This is open source, so **assume your data is sensitive by default**.

| Layer | Measure |
|---|---|
| Directory isolation | Data is written only to standard OS user directories, never inside the repo |
| File permissions | Data dir `0700`, data/credential files `0600` (icacls on Windows) |
| Config split | `config.toml` (no secrets) and `credentials.toml` (secrets only, stricter perms) |
| Git defense | Strict `.gitignore` + `detect-secrets` pre-commit hook |
| Self-check | `lumavest doctor` scans the repo for leaked sensitive files |
| Telemetry | **Off by default** — nothing is ever reported anywhere |
| Provenance | Every displayed number carries `source` + `fetchedAt`; unsourced values are not rendered |

See [SECURITY.md](SECURITY.md) ([简体中文](SECURITY.zh-CN.md)).

> ⚠️ PRs containing real holdings, domains or API keys will **not** be accepted.

---

## Cross-platform

| Platform | Status | Notes |
|---|---|---|
| macOS 12+ | ✅ Supported | Including Apple Silicon |
| Windows 10/11 | ✅ Supported | PowerShell 7 recommended; GBK encoding pitfalls handled |
| Linux | ✅ Supported | Ubuntu / Debian / Arch |

Windows-specific handling:
* Entry point forces UTF-8 reconfigure so Chinese table / holding names don't break
* Permissions use `icacls` instead of `chmod`, with silent fallback (user dirs are already ACL-isolated)
* CSV export uses `utf-8-sig` BOM so Excel opens Chinese text correctly

---

## Repository layout

```
LumaVest/
├── lumavest/
│   ├── cli.py              CLI entry point
│   ├── config.py           layered config (with secret isolation)
│   ├── paths.py            cross-platform paths + permission hardening
│   ├── db/                 local schema + data access
│   ├── adapters/           data-source adapters (abstract, no baked-in credentials)
│   ├── agents/             12 agent definitions + WidgetSpec contract
│   ├── llm/                unified LLM gateway
│   └── render.py           terminal visualization
├── scripts/                cross-platform bootstrap & packaging scripts
├── packaging/              PyInstaller / Inno Setup configs
└── tests/
```

Install and packaging: [DEPLOY.md](DEPLOY.md). Contributing: [CONTRIBUTING.md](CONTRIBUTING.md).

---

## Development

```bash
pip install -e ".[dev,web]"
pre-commit install

ruff check .
mypy lumavest
pytest
```

### System tests

With the development Python environment activated and Node.js 22 or later installed:

```bash
python -m pytest                                  # All backend tests
python -m pytest tests/test_system_smoke.py         # HTTP and WebSocket smoke, without a browser
npm --prefix web ci
npm --prefix web exec -- playwright install chromium
npm --prefix web run test:system                   # Protocol tests, build and browser smoke
```

The smoke tests start the real app with a temporary SQLite database and deterministic model and market responses. They cover session creation, a stock chart, a follow-up quote, session history replay, and the empty portfolio workspace. Browser failure traces are saved under `web/test-results/`. Live provider and deployment checks require their own credentials and environment.

---

## License

[MIT](LICENSE) © LumaVest Contributors
