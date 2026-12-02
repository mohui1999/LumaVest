# Security & Privacy Policy

> **Language:** **English** | [简体中文](SECURITY.zh-CN.md)

## Threat model

LumaVest is **open source** yet handles highly sensitive **personal financial data**.
These two facts are in natural tension, so all defenses are built into the defaults rather than left to user configuration.

We assume the following will happen and defend in advance:

| Risk scenario | Default defense |
|---|---|
| Accidentally `git add .`-ing local data | Data lives in the OS standard user directory, never inside the repo; `.gitignore` also excludes `*.db` |
| An API key written into code and committed | Keys come only from env vars or `credentials.toml`; pre-commit installs `detect-secrets` |
| Diagnostics leaking credentials | `_safe_err()` redacts all error messages; `config.redacted()` masks before printing |
| Config files read by other local users | `chmod 0600` immediately on creation (Windows uses icacls to strip inheritance) |
| Accidental telemetry | `telemetry` defaults to `false`, and the project contains **no** reporting code at all |

---

## Where data is stored

Data **never** uses the current working directory (cwd), so `git add .` can never catch it.

| Platform | Data directory | Config directory |
|---|---|---|
| macOS | `~/Library/Application Support/lumavest` | `~/Library/Application Preferences/lumavest` |
| Windows | `%LOCALAPPDATA%\lumavest\lumavest` | `%APPDATA%\lumavest` |
| Linux | `~/.local/share/lumavest` | `~/.config/lumavest` |

Run `lumavest config path` to see the actual paths on your machine.

---

## Permission requirements

```
Data directory          0700   owner-only rwx
Database / cache        0600   owner-only rw
config.toml             0600   owner-only rw (no secrets)
credentials.toml        0600   <- the only place secrets are stored
Exported files          0600
```

On Windows, call `icacls <path> /inheritance:r /grant:r <user>:(OI)(CI)F`.
If `icacls` is unavailable it degrades silently — the Windows user directory already has ACL isolation.

Re-check at any time with:

```bash
lumavest doctor
```

It checks: Python version, directory permissions, database state, and a **sensitive-file scan of the repo**.

---

## Config and secret layering

```
Environment var  LUMAVEST_LLM__API_KEY          highest priority, ideal for CI
    ↓
credentials.toml  (~/.config/lumavest/)          secrets only, 0600
    ↓
config.toml       (~/.config/lumavest/)          non-sensitive prefs only, 0600
    ↓
Built-in defaults                               no real values anywhere
```

**Rule: no sensitive value ever goes into `config.toml`, and never into code.**

---

## What is not allowed in this repo

Self-check before committing. A PR containing any of the following will be closed immediately:

- ❌ Any API key / token / password
- ❌ Any personal self-hosted domain, internal IP, server address
- ❌ Any real holdings, trade records, account balances
- ❌ Any email address, phone number, real name
- ❌ `.env`, `*.db`, screenshots, or log files containing the above

---

## Reporting a security issue

If you find a flaw in LumaVest that could leak user data, please **do not** open a public issue.

Report it privately via [GitHub Security Advisories](https://github.com/mohui1999/LumaVest/security/advisories).
We respond within 72 hours.

---

## User responsibility

1. This project **does not** place trades for you — it only outputs analysis.
2. All analysis is based on data you provide and third-party public quotes; **accuracy is not guaranteed**.
3. LLMs hallucinate. **Verify every number with `lumavest doctor` and the in-component `ⓘ trace` before use.**
4. Investment decisions and their consequences are entirely your own.
