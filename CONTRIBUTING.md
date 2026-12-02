# Contributing

Thanks for helping make LumaVest better 🐾

> **Language:** **English** | [简体中文](CONTRIBUTING.zh-CN.md)

## Read this before you commit: the privacy red line

LumaVest is both an open-source project and a tool that handles sensitive financial data.
**Any of the following in a PR will get it closed immediately:**

- ❌ API keys / tokens / passwords
- ❌ Personal self-hosted domains, internal IPs, server addresses
- ❌ Real holdings, trade records, account balances
- ❌ Email addresses, phone numbers, real names
- ❌ Photos, screenshots, logs, or `.db` files containing any of the above

Self-check:

```bash
lumavest doctor          # scans the repo for leaked sensitive files
detect-secrets scan --all
```

---

## Development setup

```bash
git clone https://github.com/mohui1999/LumaVest.git
cd LumaVest

# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate

# Windows (PowerShell)
python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -e ".[dev]"
pre-commit install
```

Python ≥ 3.10 is required. For cross-platform PRs, verify on at least two of macOS / Windows / Linux.

---

## Code style

```bash
ruff check .      # auto-fix: ruff check --fix .
ruff format .     # optional
mypy lumavest      # type checking
pytest --cov      # test coverage
```

Conventions:

| Item | Rule |
|---|---|
| Line width | 100 (ruff E501 ignored, but don't go far over) |
| Type hints | Required on public functions |
| Docstrings | Google style; English preferred |
| Comments | Explain *why*, not *what* |
| Error messages | Must be redacted; never embed api_key / token in a string |

---

## Cross-platform is mandatory

Since macOS and Windows are both supported, keep in mind:

| Don't | Do instead |
|---|---|
| Unconditional `os.chmod` | Use `lumavest.paths.lockdown()` |
| Hardcoded `/Users/...`, `C:\...` | Use `platformdirs` or `lumavest.paths` |
| `fcntl` / `termios` / `SIGKILL` | Avoid, or guard with `sys.platform` |
| Assuming UTF-8 locale | Use `paths.write_text()` / explicit `encoding=` |
| `os.fork` | Use `subprocess` (no fork on Windows) |
| bash-only scripts | Python scripts, or also ship a `.ps1` |

---

## Pull request workflow

1. Fork and create a branch: `git checkout -b feat/your-idea`
2. Write code + add tests
3. Run `lumavest doctor` to confirm the privacy self-check passes
4. Run `pre-commit run --all-files`
5. Write the commit message following [Conventional Commits](https://www.conventionalcommits.org/):

```
feat(render): add LadderGrid component
fix(db): tighten WAL file permissions on Windows
docs(readme): add Windows PowerShell install instructions
chore(deps): upgrade httpx to 0.28
```

6. Open the PR and describe: **what changed / why / which platforms were verified**

---

## Adding a new component

1. Add a render function in `lumavest/render.py`: `def xxx_card(...) -> Panel`
2. Register its type in the `match` block of `render_widget()`
3. No schema change needed in `lumavest/db/schema.sql` — `widget_type` is a string field
4. Add `tests/test_render_xxx.py`
5. Update the component list in the README

---

## Code of conduct

Be kind, direct, and pragmatic. Technical disagreement is fine; personal attacks are not.
