# LumaVest Deployment Guide

> **Language:** **English** | [简体中文](DEPLOY.zh-CN.md)

This doc covers only "how to install, configure, and package". For the project vision and architecture see [README.md](README.md); for the security and privacy model see [SECURITY.md](SECURITY.md).

> LumaVest is a **local-first** CLI. All data is written to the OS standard user directory by default, **never inside the repo**, so no server or database ops are needed.

---

## 1. Requirements

| Dependency | Version | Notes |
|---|---|---|
| Python | 3.10+ | Backend and CLI |
| Node.js | 18+ | Only for building the Web frontend / desktop package |
| npm | bundled with Node | Same |

Browser / desktop mode needs the `web` or `desktop` extra; pure CLI needs no Node.

---

## 2. Source install (development / CLI)

```bash
git clone https://github.com/mohui1999/LumaVest.git
cd LumaVest

# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
# python -m venv .venv
# .\.venv\Scripts\Activate.ps1

# CLI only
pip install -e .

# CLI + Web dashboard (recommended)
pip install -e ".[web]"

# Includes agent orchestration (larger, optional)
pip install -e ".[agents,web]"
```

If browser mode reports a missing WebSocket dependency, run `pip install -e ".[web]"` and restart `lumavest web`.

### Initialize

```bash
lumavest init          # create dirs + tighten permissions + create tables
lumavest doctor        # environment + privacy self-check
```

`lumavest init` creates files in the standard user data directory and **never writes into the working directory** (so they can't enter git by accident):

| Platform | Data directory |
|---|---|
| macOS | `~/Library/Application Support/lumavest` |
| Windows | `%LOCALAPPDATA%\lumavest\lumavest` |
| Linux | `~/.local/share/lumavest` |

### Configure

```bash
# 1. Configure the LLM (key written to a 0600 credentials file, never the repo)
lumavest config set-key "sk-xxxx" \
  --base-url "https://api.deepseek.com/v1" \
  --deep deepseek-v4-pro --fast deepseek-flash

# 2. Configure your own portfolio data source (optional; CSV / mock works without it)
lumavest config set-source "https://<your-host>/api/backend" --token "<TOKEN>"

# 3. Verify
lumavest doctor
```

Any OpenAI-compatible endpoint works (DeepSeek / Tongyi / GLM / Grok / Ollama / vLLM). See [.env.example](.env.example) for the full env var key list (**keys only, no real values**).

---

## 3. Run

```bash
lumavest web                     # browser mode, default http://127.0.0.1:8080
lumavest web --port 8787        # custom port
lumavest sync                     # sync holdings / trades / dividends to local DB
lumavest positions                # show holdings (gains red, losses green)
lumavest positions --json         # JSON output, pipe to jq
lumavest quote AAPL MSFT 0700.HK  # live quotes (multi-source failover + 60s cache)
lumavest alert add NVDA 142 --type above
lumavest alert check
lumavest export trades -f csv     # export (BOM included, Excel opens without mojibake)
lumavest stats                    # local DB stats
lumavest shell                    # drop into sqlite3
```

Other entry points:

```bash
lumavest-app          # pywebview desktop window
lumavest-worker       # remote durable worker
lumavest-app-server   # cross-process LASP event service
```

**Network security**: the service listens on the loopback interface by default. `--host 0.0.0.0` exposes it to the LAN, but this single-user local build has no auth — **do not use it on untrusted networks**. For remote access, put it behind a reverse proxy + OIDC/JWT (optional deps in `pyproject.toml` under `app-server-oidc`).

---

## 4. Package desktop / portable builds

Three cross-platform packaging scripts are provided; output goes to `dist_pkg/`:

### macOS (produces .dmg)

```bash
./scripts/build_macos.sh
# output: dist_pkg/LumaVest.dmg
```

### Linux (produces tar.gz portable dir)

```bash
./scripts/build_linux.sh
# output: dist_pkg/LumaVest-linux-<arch>.tar.gz
# desktop: dist/LumaVest/LumaVest
# browser: dist/LumaVest/run-web.sh
```

### Windows (produces exe / installer)

```powershell
.\scripts\build_windows.ps1
# output: dist_pkg\LumaVest.exe
# With Inno Setup installed, an installer is also generated (packaging\LumaVest.iss)
```

All three scripts first create `.build-venv`, install `.[desktop,build]`, run `npm ci && npm run build`, then package with PyInstaller (`packaging/lumavest.spec`). Build artifacts are excluded by `.gitignore` and never enter the repo.

---

## 5. Development / contributing

```bash
pip install -e ".[dev,web]"
pre-commit install

ruff check .
mypy lumavest
pytest
```

CI lives in `.github/workflows/`. Before committing, make sure `lumavest doctor` passes and no real holdings, domains, or API keys enter the repo.

---

## 6. Migrating data from the old repo

All LumaVest data lives in the local DB under the user directory, decoupled from the code repo. When upgrading or switching machines, just back up the corresponding user data directory (see the table in section 2) — there is nothing inside the repo to migrate.
