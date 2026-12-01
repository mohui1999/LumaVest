"""LumaVest 命令行入口。

跨平台要点
----------
* Windows 控制台默认 GBK，中文表格会炸 —— 入口处强制 UTF-8。
* 不使用任何 Unix-only 的 syscall（无 fcntl / nohup / SIGKILL）。
* 终端宽度自适应：Windows Terminal / macOS Terminal / iTerm2 都通过 ``shutil`` 探测。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from typing import Any

import typer
from rich import box
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from lumavest import config as cfg_mod
from lumavest import paths
from lumavest.db import store

app = typer.Typer(
    name="lumavest",
    help="🐾 LumaVest — 本地优先的可视化多 Agent 投研助手",
    no_args_is_help=True,
    add_completion=True,  # 支持 bash/zsh/powershell 补全
    rich_markup_mode="rich",
)

# Windows UTF-8 兜底
if sys.platform.startswith("win"):
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001, S110
            pass

console = Console(width=max(80, shutil.get_terminal_size().columns - 2), soft_wrap=False)


# ===========================================================================
# 基础
# ===========================================================================
@app.command()
def desktop() -> None:
    """🖥️ 启动本地桌面窗口（macOS / Windows / Linux）。"""
    from lumavest.desktop import run

    run()


@app.command("web")
def web(
    host: str = typer.Option("127.0.0.1", "--host", help="监听地址；默认仅本机浏览器可访问"),
    port: int = typer.Option(8080, "--port", min=1, max=65535, help="监听端口"),
) -> None:
    """🌐 启动浏览器模式（Linux 无桌面环境也可使用）。"""
    if host not in {"127.0.0.1", "localhost", "::1"}:
        console.print("[yellow]警告：非本机监听会暴露本地持仓数据；当前版本无登录鉴权。[/yellow]")
    console.print(f"[green]LumaVest Web[/green] → http://{host}:{port}/")
    from lumavest.desktop import run_web

    run_web(host, port)


@app.command()
def init(
    force: bool = typer.Option(False, "--force", help="重建数据库"),
) -> None:
    """🚀 初始化本地环境：建目录 → 收紧权限 → 建表。"""
    dd = paths.data_dir()
    cd = paths.config_dir()

    if force and paths.db_path().exists():
        paths.db_path().unlink()
        console.print("[dim]已删除旧数据库[/dim]")
    elif not force and paths.db_path().exists():
        store.auto_backup_if_enabled()

    db = store.init_db()
    console.print(Panel.fit(
        f"[bold green]✔ 初始化完成[/bold green]\n\n"
        f"  数据目录  [cyan]{dd}[/cyan]\n"
        f"  配置目录  [cyan]{cd}[/cyan]\n"
        f"  数据库    [cyan]{db}[/cyan]\n"
        f"  平台      [cyan]{sys.platform}[/cyan]",
        title="🐾 LumaVest", border_style="green",
    ))

    if not cfg_mod.load().telemetry:
        console.print("\n[dim]遥测处于关闭状态（默认）。本项目不上传任何个人数据。[/dim]")


@app.command()
def doctor() -> None:
    """🩺 环境与隐私自检：Python 版本、目录权限、数据库、配置泄漏扫描。"""
    t = Table(box=box.SIMPLE_HEAVY, title="环境自检", title_style="bold cyan")
    t.add_column("检查项", style="dim")
    t.add_column("结果")
    t.add_column("说明", overflow="fold")

    checks: list[tuple[str, bool, str]] = []

    # Python 版本
    v = sys.version_info
    ok = v >= (3, 10)
    checks.append(("Python 版本", ok, f"{v.major}.{v.minor}.{v.micro}" + ("" if ok else " 需要 >= 3.10")))

    # 数据目录权限
    dd = paths.data_dir()
    checks.append(("数据目录", dd.exists(), str(dd)))
    if not paths.IS_WINDOWS:
        checks.append(("目录权限", paths.assert_private(dd), "0700 仅属主可访问"))

    # 数据库
    dbp = paths.db_path()
    db_ok = dbp.exists()
    checks.append(("数据库", db_ok, f"{dbp} ({dbp.stat().st_size // 1024} KB)" if db_ok else "尚未初始化，运行 lumavest init"))

    # 凭据文件泄漏扫描 —— 关键隐私检查
    sec_issues = _scan_security()
    checks.append((
        "敏感文件扫描", not sec_issues,
        "未发现问题" if not sec_issues else "⚠ " + "; ".join(sec_issues),
    ))

    # 配置
    try:
        c = cfg_mod.load()
        checks.append(("配置文件", True, f"llm.provider={c.llm.provider} model={c.llm.model_deep}"))
        if not c.llm.api_key:
            checks.append(("LLM Key", False, "未配置 → lumavest config set-key <KEY>"))
    except Exception as e:  # noqa: BLE001
        checks.append(("配置文件", False, str(e)))

    for name, ok, desc in checks:
        t.add_row(name, "[green]✔[/green]" if ok else "[yellow]⚠[/yellow]", desc)
    console.print(t)


def _scan_security() -> list[str]:
    """扫描是否有敏感文件可能落入 git 仓库。"""
    import os

    issues: list[str] = []
    root = _repo_root()
    if not root:
        return issues

    gitignored_patterns = (".env", ".env.local", "credentials.toml", "config.local.toml")
    tracked_env: list[str] = []
    for pat in gitignored_patterns:
        for p in root.rglob(pat):
            if ".git/" in str(p):
                continue
            tracked_env.append(p.name)
    if tracked_env:
        issues.append(f"仓库内出现敏感文件名：{sorted(set(tracked_env))}")

    if (root / ".env").exists():
        git_ok = False
        gi = root / ".gitignore"
        if gi.exists():
            git_ok = ".env" in gi.read_text(encoding="utf-8", errors="ignore")
        if not git_ok:
            issues.append(".env 存在但未被 .gitignore 覆盖")

    db_in_repo = [
        str(p.name) for p in list(root.rglob("*.db"))[:5]
        if ".git/" not in str(p)
    ]
    if db_in_repo:
        issues.append(f"仓库内出现数据库文件：{db_in_repo}")

    return issues


def _repo_root() -> Any:
    from pathlib import Path
    # 向上查找含 .gitignore 的目录
    cur = Path(__file__).resolve().parent
    for _ in range(5):
        if (cur / ".gitignore").exists():
            return cur
        cur = cur.parent
    return None


# ===========================================================================
# 配置
# ===========================================================================
config_app = typer.Typer(help="⚙️  配置管理（密钥写独立高权限文件）")
app.add_typer(config_app, name="config")


@config_app.command("show")
def config_show() -> None:
    """查看当前配置（密钥自动打码）。"""
    data = cfg_mod.redacted()
    console.print_json(json.dumps(data, ensure_ascii=False, indent=2))


@config_app.command("path")
def config_path() -> None:
    """打印配置文件所在目录。"""
    console.print(f"数据目录 [cyan]{paths.data_dir()}[/cyan]")
    console.print(f"配置目录 [cyan]{paths.config_dir()}[/cyan]")
    console.print(f"缓存目录 [cyan]{paths.cache_dir()}[/cyan]")


@config_app.command("set-key")
def config_set_key(
    key: str = typer.Argument(..., help="LLM API Key"),
    base_url: str = typer.Option("", "--base-url", help="自定义端点（OpenAI-compatible）"),
    model_fast: str = typer.Option("", "--fast", help="轻量模型名"),
    model_deep: str = typer.Option("", "--deep", help="重量模型名"),
) -> None:
    """🔐 设置 LLM API Key（写入 0600 凭据文件，不进普通配置）。"""
    from pydantic import SecretStr

    c = cfg_mod.load(reload=True)
    c.llm.api_key = SecretStr(key)
    if base_url:
        c.llm.base_url = base_url
        c.llm.provider = "openai-compatible"
    if model_fast:
        c.llm.model_fast = model_fast
    if model_deep:
        c.llm.model_deep = model_deep

    cfg_mod.save_config(c)                       # 非敏感部分
    cred = cfg_mod.save_config(c, credentials=True)  # 密钥单独存
    paths.lockdown(cred)
    console.print(f"[green]✔ 已保存[/green] 凭据 → [cyan]{cred}[/cyan]")
    console.print("[dim]该文件权限已设为仅当前用户可读，且已被 .gitignore 排除。[/dim]")


@config_app.command("set-source")
def config_set_source(
    base_url: str = typer.Argument(..., help="自托管组合后端地址"),
    token: str = typer.Option("", "--token", help="Bearer Token（写入凭据文件）"),
    adapter: str = typer.Option("rest-openapi", "--adapter", help="rest-openapi | mock"),
) -> None:
    """🔗 配置**兜底**组合数据源（地址与 Token 只存在本机）。

    这只是来源链的最后一环。要接自己的 MCP / Skill 数据源，
    用 [bold]lumavest portfolio bind[/bold]，本地库照样能灌满 ——
    不配这个也能跑。
    """
    from pydantic import SecretStr

    c = cfg_mod.load(reload=True)
    from lumavest.adapters.portfolio import normalize_adapter_id

    normalized = normalize_adapter_id(adapter)
    if not normalized:
        console.print(f"[red]未知适配器：{adapter}[/red]（可选 rest-openapi | mock）")
        raise typer.Exit(1)

    c.portfolio.adapter = normalized
    c.portfolio.base_url = base_url.rstrip("/")
    if token:
        c.portfolio.token = SecretStr(token)

    cfg_mod.save_config(c)
    cred = cfg_mod.save_config(c, credentials=True)
    paths.lockdown(cred)
    console.print(f"[green]✔ 数据源已配置[/green] {normalized} → {base_url}")


# ===========================================================================
# 同步
# ===========================================================================
@app.command()
def sync(
    market: list[str] = typer.Option([], "--market", "-m", help="us | cn | hk | all；可重复，留空=按来源各自的范围"),
    source: str = typer.Option("", "--source", "-s", help="只同步某个来源（绑定 id 或来源名）"),
) -> None:
    """🔄 从来源链同步持仓 / 交易 / 股息 / 券商 / 标的数据到本地库。

    来源链 = 用户自建源（MCP / Skill，优先）+ 随包内置的兜底适配器。
    只在报错时切换到下一个来源；「返回 0 条」是合法答案，不会触发切换。
    """
    from lumavest.adapters.portfolio import sync_all

    store.auto_backup_if_enabled()

    markets = [m for m in market if str(m).strip()] or None
    with console.status("[bold green]正在同步…", spinner="dots"):
        outcome = sync_all(markets=markets, only=source)

    _render_sync(outcome)


# ===========================================================================
# 查询
# ===========================================================================
@app.command()
def positions(
    market: str = typer.Option("", "--market", "-m", help="us | cn | hk，留空=全部"),
    json_out: bool = typer.Option(False, "--json", help="JSON 输出便于管道处理"),
) -> None:
    """💼 查看本地持仓。所有数字直接来自后端，本地不重算。"""
    rows = store.latest_holdings(market or None)
    if not rows:
        console.print("[yellow]本地暂无持仓数据。[/yellow] 先运行 [bold]lumavest sync[/bold]")
        return

    if json_out:
        typer.echo(json.dumps([dict(r) for r in rows], ensure_ascii=False, indent=2))
        return

    t = Table(box=box.SIMPLE_HEAVY, title="持仓")
    t.add_column("代码", style="bold")
    t.add_column("名称", overflow="fold")
    t.add_column("券商", style="dim")
    t.add_column("数量", justify="right")
    t.add_column("均价", justify="right")
    t.add_column("现价", justify="right")
    t.add_column("盈亏", justify="right")
    t.add_column("快照日", style="dim")

    for r in rows:
        pnl_raw = r["pnl_pct"]
        if pnl_raw is None:
            pnl_txt = "—"
        else:
            # 中国习惯：涨红跌绿
            color = "red" if pnl_raw >= 0 else "green"
            pnl_txt = f"[{color}]{pnl_raw:+.2f}%[/]"
        t.add_row(
            r["symbol"], r["short_name"] or "—", r["broker_name"] or "—",
            f"{r['quantity']:g}",
            f"{r['avg_cost']:.4f}".rstrip("0").rstrip("."),
            f"{r['current_price']:.4f}".rstrip("0").rstrip(".") if r["current_price"] else "—",
            pnl_txt, r["snapshot_date"],
        )
    console.print(t)
    console.print(f"[dim]共 {len(rows)} 条 · 数据来自本地库 {paths.db_path().name}[/dim]")


@app.command()
def quote(
    symbols: list[str] = typer.Argument(..., help="标的代码，空格分隔"),
    refresh: bool = typer.Option(False, "--refresh", help="忽略缓存强制拉取"),
) -> None:
    """📈 查实时行情（多源故障转移 + 本地 60s 缓存）。"""
    from lumavest.adapters.market import fetch_quotes

    with console.status("[bold green]拉取行情…", spinner="dots"):
        quotes = fetch_quotes(list(symbols), force=refresh)

    t = Table(box=box.SIMPLE_HEAVY, title="实时行情")
    t.add_column("代码", style="bold"); t.add_column("价格", justify="right")
    t.add_column("涨跌", justify="right"); t.add_column("涨跌%", justify="right")
    t.add_column("来源", style="dim"); t.add_column("时间", style="dim")

    for q in quotes:
        if "error" in q:
            t.add_row(q.get("symbol", "?"), f"[red]{q['error']}[/red]", "", "", "", "")
            continue
        pct = q.get("changePct") or 0
        color = "red" if pct >= 0 else "green"
        t.add_row(
            q["symbol"], f"{q['price']:.4f}".rstrip("0").rstrip("."),
            f"[{color}]{q.get('change', 0):+.4f}[/]",
            f"[{color}]{pct:+.2f}%[/]",
            q.get("source", "?"), q.get("fetchedAt", "")[11:19],
        )
    console.print(t)


# ===========================================================================
# 行情源：把用户自己的 MCP / Skill 接成实时行情来源
# ===========================================================================
market_app = typer.Typer(help="📡 行情源：把 MCP / Skill 接成你自己的实时行情来源")
app.add_typer(market_app, name="market")

_KIND_STYLE = {"builtin": "dim", "mcp": "cyan", "skill": "magenta"}


def _upsert_provider(cfg: Any, binding: Any) -> None:
    """把一条绑定写回 ``[market.providers]``（同 id 覆盖，其余保留）。"""
    import dataclasses

    from lumavest.config import QuoteProviderConfig

    entry = QuoteProviderConfig(**dataclasses.asdict(binding))
    kept = [p for p in cfg.market.providers if p.id != entry.id]
    cfg.market.providers = [*kept, entry]


@market_app.command("providers")
def market_providers(json_out: bool = typer.Option(False, "--json", help="JSON 输出")) -> None:
    """🧭 查看行情来源链的顺序与可用性（含被跳过的绑定及原因）。"""
    from lumavest.adapters.market import provider_status

    st = provider_status()
    if json_out:
        typer.echo(json.dumps(st, ensure_ascii=False, indent=2, default=str))
        return

    t = Table(box=box.SIMPLE_HEAVY, title="行情来源链（自上而下依次尝试）")
    t.add_column("#", justify="right", style="dim")
    t.add_column("来源", style="bold")
    t.add_column("类型")
    t.add_column("绑定", style="dim")
    for i, s in enumerate(st["order"], 1):
        style = _KIND_STYLE.get(s["kind"], "")
        t.add_row(str(i), s["name"], f"[{style}]{s['kind']}[/{style}]", s["bindingId"] or "—")
    console.print(t)

    if st["issues"]:
        it = Table(box=box.SIMPLE, title="被跳过的绑定")
        it.add_column("绑定", style="bold")
        it.add_column("原因", overflow="fold")
        for issue in st["issues"]:
            color = {"error": "red", "warn": "yellow"}.get(issue.get("level", ""), "dim")
            it.add_row(issue.get("binding", "?"), f"[{color}]{issue.get('reason')}[/{color}]")
        console.print(it)

    console.print(f"[dim]用户源优先={st['preferUserSources']} · 内建兜底={st['fallbackToBuiltin']} · "
                  f"内建链={', '.join(st['builtinSources']) or '无'} · "
                  f"注册表已加载={'是' if st['registryLoaded'] else '否（无用户源时不会加载）'}[/dim]")
    if not st["bindings"]:
        console.print("[dim]还没有自建源。用 [bold]lumavest market bind[/bold] 把 MCP 工具接进来。[/dim]")


@market_app.command("bind")
def market_bind(
    ext_id: str = typer.Argument(..., help="绑定 id，如 my-feed"),
    tool: str = typer.Option("", "--tool", "-t", help="mcp:{server}.{tool}；可写简写 server.tool"),
    kind: str = typer.Option("mcp", "--kind", "-k", help="mcp | skill | builtin"),
    priority: int = typer.Option(10, "--priority", "-p", help="越大越优先（内建源恒为最低）"),
    label: str = typer.Option("", "--label", help="展示用别名"),
    symbols_arg: str = typer.Option("", "--symbols-arg", help="标的入参名；留空按工具 schema 自动探测"),
    currency: str = typer.Option("", "--currency", help="源没给币种时的默认值"),
    chart_tool: str = typer.Option("", "--chart-tool", help="同时绑成 K 线源的工具 id"),
    chart_symbol_arg: str = typer.Option("", "--chart-symbol-arg", help="K 线工具的标的入参名；留空按 schema 自动探测"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """🔗 把你的 MCP 工具绑成行情源（只探测入参名，不发起调用）。

    字段映射要靠真实返回才能确定 —— 绑完请立刻用
    [bold]lumavest market probe <标的> --binding <id> --save[/bold] 验证并落盘映射。
    """
    from lumavest.adapters.market import collect_bindings, resolve_sources
    from lumavest.adapters.providers import (
        ProviderError,
        binding_from_dict,
        detect_symbols_arg,
        normalize_tool_id,
    )
    from lumavest.extensions import build_registry

    if kind not in ("mcp", "skill", "builtin"):
        console.print(f"[red]kind 必须是 mcp / skill / builtin，收到 {kind}[/red]")
        raise typer.Exit(1)

    c = cfg_mod.load(reload=True)
    if any(b.id == ext_id for b in collect_bindings(c)):
        console.print(f"[yellow]绑定 {ext_id} 已存在，将覆盖。[/yellow]")

    detected_arg = ""
    chart_id = normalize_tool_id(chart_tool, kind) if chart_tool else ""
    chart_sym = chart_symbol_arg
    if kind == "builtin":
        tool = tool or ext_id
    else:
        tool = normalize_tool_id(tool, kind)
        if not tool:
            console.print("[red]需要 --tool，例如 --tool mcp:my-server.quote[/red]")
            raise typer.Exit(1)
        try:
            reg = build_registry(c)
        except Exception as e:  # noqa: BLE001
            console.print(f"[red]装配工具注册表失败：{e}[/red]")
            raise typer.Exit(1) from e
        spec = reg.get(tool)
        if spec is None:
            console.print(f"[red]工具未注册：{tool}[/red]")
            console.print("[dim]先确认对应 MCP 已安装并启用：[bold]lumavest mcp list[/bold]；"
                          "再确认 manifest 的 allow_tools 放行了该工具。[/dim]")
            raise typer.Exit(1)
        if spec.permission not in ("read", "network"):
            console.print(f"[red]行情源只能是只读/联网工具，该工具权限为 {spec.permission}[/red]")
            raise typer.Exit(1)
        detected_arg = symbols_arg or detect_symbols_arg(spec.parameters)
        if not detected_arg:
            console.print("[yellow]⚠ 没能从工具 schema 推出标的参数名，请用 --symbols-arg 明确指定。[/yellow]")

        # K 线工具同样要校验 + 自动探测入参名 —— 否则绑了也静默不生效
        if chart_id:
            if chart_id in ("builtin:market.quote", "builtin:market.chart"):
                console.print(f"[red]K 线源不能指向内建行情工具自己（会无限递归）：{chart_id}[/red]")
                raise typer.Exit(1)
            chart_spec = reg.get(chart_id)
            if chart_spec is None:
                console.print(f"[red]K 线工具未注册：{chart_id}[/red]")
                raise typer.Exit(1)
            if chart_spec.permission not in ("read", "network"):
                console.print(f"[red]K 线源只能是只读/联网工具，该工具权限为 {chart_spec.permission}[/red]")
                raise typer.Exit(1)
            if not chart_sym:
                chart_sym = detect_symbols_arg(chart_spec.parameters)
                if not chart_sym:
                    console.print("[yellow]⚠ 没能推出 K 线工具的标的参数名，"
                                  "请用 --chart-symbol-arg 指定（否则 K 线会静默回落到内建源）。[/yellow]")

    try:
        binding = binding_from_dict({
            "id": ext_id, "kind": kind, "tool": tool, "priority": priority,
            "label": label, "symbols_arg": detected_arg, "currency": currency,
            "chart_tool": chart_id,
            "chart_symbol_arg": chart_sym,
        }, default_kind=kind)
    except ProviderError as e:
        console.print(f"[red]{e.message}[/red]")
        raise typer.Exit(1) from e

    _upsert_provider(c, binding)
    saved = cfg_mod.save_config(c)

    if json_out:
        typer.echo(json.dumps(binding.to_public(), ensure_ascii=False, indent=2))
        return

    console.print(f"[green]✔ 已绑定[/green] [bold]{binding.id}[/bold] → {binding.tool}")
    if detected_arg:
        console.print(f"[dim]标的入参自动探测为 [bold]{detected_arg}[/bold][/dim]")
    if chart_id:
        console.print(f"[dim]K 线工具 [bold]{binding.chart_tool}[/bold]"
                      + (f"，标的入参 [bold]{chart_sym}[/bold]" if chart_sym else "") + "[/dim]")
    console.print(f"[dim]写入 {saved}[/dim]")

    order = [s.name for s in resolve_sources(cfg_mod.load(reload=True))[0]]
    console.print(f"[dim]当前来源链：{' → '.join(order) or '（空）'}[/dim]")
    console.print("[yellow]下一步：[/yellow] "
                  f"[bold]lumavest market probe <标的> --binding {binding.id} --save[/bold] "
                  "验证字段映射并落盘。")


@market_app.command("unbind")
def market_unbind(ext_id: str = typer.Argument(...)) -> None:
    """🗑 解除一条行情源绑定（由 Skill 声明的请去改那个 Skill）。"""
    c = cfg_mod.load(reload=True)
    kept = [p for p in c.market.providers if p.id != ext_id]
    if len(kept) == len(c.market.providers):
        from lumavest.adapters.market import collect_bindings

        skill_owned = [b for b in collect_bindings(c) if b.id == ext_id and b.skill_id]
        if skill_owned:
            console.print(f"[yellow]{ext_id} 由 Skill [bold]{skill_owned[0].skill_id}[/bold] 声明，"
                          "请编辑该 Skill 的 data_sources（或停用该 Skill）。[/yellow]")
        else:
            console.print(f"[yellow]没有找到绑定：{ext_id}[/yellow]")
        raise typer.Exit(1)

    c.market.providers = kept
    cfg_mod.save_config(c)
    console.print(f"[green]✔ 已解除[/green] {ext_id}")


@market_app.command("probe")
def market_probe(
    symbols: list[str] = typer.Argument(..., help="标的代码，空格分隔"),
    binding: str = typer.Option("", "--binding", "-b", help="要测的绑定 id（与 --tool 二选一）"),
    tool: str = typer.Option("", "--tool", "-t", help="直接测某个工具，无需先建绑定"),
    save: bool = typer.Option(False, "--save", help="把探测到的字段映射写回该绑定"),
    show_raw: bool = typer.Option(True, "--raw/--no-raw", help="是否打印原始返回"),
) -> None:
    """🧪 真实打一次你的行情源，摊开「原始返回 → 字段映射 → 归一化」。

    接自建源最该先跑这一步：字段映射只是按键名猜的，真调一次才知道对不对。
    """
    from lumavest.adapters.market import collect_bindings, probe_provider
    from lumavest.adapters.providers import ProviderError, binding_from_dict

    c = cfg_mod.load(reload=True)
    target = None
    if binding:
        target = next((b for b in collect_bindings(c) if b.id == binding), None)
        if target is None:
            console.print(f"[red]没有找到绑定：{binding}[/red]")
            raise typer.Exit(1)
    elif tool:
        try:
            target = binding_from_dict({"id": "_probe", "kind": "mcp", "tool": tool})
        except ProviderError as e:
            console.print(f"[red]{e.message}[/red]")
            raise typer.Exit(1) from e
    else:
        console.print("[red]需要 --binding <id> 或 --tool <工具 id>[/red]")
        raise typer.Exit(1)

    with console.status("[bold green]调用中…", spinner="dots"):
        res = probe_provider(target, list(symbols), cfg=c)

    if not res.get("ok"):
        console.print(f"[red]✘ {res.get('error')}[/red] {res.get('message', '')}")
        console.print("[dim]排查顺序：MCP 是否启用 → allow_tools 是否放行 → "
                      "标的参数名是否正确 → 数据源本身是否可用。[/dim]")
        raise typer.Exit(1)

    if show_raw and res.get("raw") is not None:
        raw = json.dumps(res["raw"], ensure_ascii=False, default=str)
        console.print(Panel(raw[:1200] + ("…" if len(raw) > 1200 else ""),
                            title="原始返回（截断）", border_style="dim"))

    det = res.get("detected") or {}
    if det:
        console.print(f"[dim]rows 路径：[bold]{det.get('usedPath') or '—'}[/bold] · "
                      f"行数 {det.get('rowCount')} · "
                      f"自动识别字段 {det.get('fields') or '（无）'}[/dim]")
        if det.get("missing"):
            console.print(f"[yellow]⚠ 没能识别：{det['missing']} —— "
                          "可在绑定里用 quote_map 手工指定点路径。[/yellow]")
    if res.get("effectiveMap"):
        console.print(f"[dim]当前生效映射：{res['effectiveMap']}[/dim]")

    t = Table(box=box.SIMPLE_HEAVY, title="归一化结果（Agent 看到的就是这个）")
    t.add_column("代码", style="bold")
    t.add_column("价格", justify="right")
    t.add_column("涨跌", justify="right")
    t.add_column("涨跌%", justify="right")
    t.add_column("币种", style="dim")
    t.add_column("来源", style="dim")
    t.add_column("备注", style="dim", overflow="fold")
    ok_count = 0
    for q in res.get("quotes") or []:
        if "error" in q:
            t.add_row(q.get("symbol", "?"), f"[red]{q['error']}[/red]", "", "", "", "", "")
            continue
        ok_count += 1
        pct = q.get("changePct") or 0
        color = "red" if pct >= 0 else "green"
        note = f"本地派生 {q['derived']}" if q.get("derived") else ""
        t.add_row(
            q["symbol"], f"{q['price']:.4f}".rstrip("0").rstrip("."),
            f"[{color}]{q.get('change') or 0:+.4f}[/]",
            f"[{color}]{pct:+.2f}%[/]",
            q.get("currency", ""), q.get("source", ""), note,
        )
    console.print(t)

    if not ok_count:
        console.print("[red]没有一条成功归一化 —— 映射对不上，先按上面的字段识别结果调整 quote_map。[/red]")
        raise typer.Exit(1)

    if save and binding and det.get("ok"):
        import dataclasses

        merged = {**target.quote_map, **{k: v for k, v in det["fields"].items() if v}}
        if det.get("rowsPath"):
            merged["rows"] = det["rowsPath"]
        updated = dataclasses.replace(target, quote_map=merged)
        _upsert_provider(c, updated)
        cfg_mod.save_config(c)
        console.print(f"[green]✔ 已把探测到的映射写回绑定 {binding}[/green] {merged}")
    elif save:
        console.print("[yellow]探测结果不完整（缺 symbol/price），未写回。请手工指定 quote_map。[/yellow]")


@market_app.command("autodetect")
def market_autodetect(
    file: str = typer.Option(..., "--file", "-f", help="一份样例返回的 JSON 文件（- 表示从 stdin 读）"),
    chart: bool = typer.Option(False, "--chart", help="按 K 线字段表探测（time/OHLCV）"),
) -> None:
    """🔍 离线从一份样例 JSON 推断 rows 路径与字段映射，用于手写 quote_map。"""
    from pathlib import Path

    from lumavest.adapters.providers import detect_chart_map, detect_quote_map

    try:
        text = sys.stdin.read() if file == "-" else paths.read_text(Path(file))
        payload = json.loads(text)
    except Exception as e:  # noqa: BLE001 - 解析失败就是结果本身
        console.print(f"[red]读不出 JSON：{e}[/red]")
        raise typer.Exit(1) from e

    res = detect_chart_map(payload) if chart else detect_quote_map(payload)
    console.print_json(json.dumps(res, ensure_ascii=False, indent=2, default=str))
    if res.get("ok"):
        console.print("[green]✔ 识别完整[/green] 把上面的 rowsPath 与 fields 填进绑定的 "
                      "[bold]quote_map[/bold] 即可。")
    else:
        console.print(f"[yellow]⚠ 没能全部识别：{res.get('missing')}[/yellow] "
                      "请手工指定点路径（支持 data.list.0.price 这种下标写法）。")


# ===========================================================================
# 提醒
# ===========================================================================
# ===========================================================================
# 组合数据源：把用户自己的 MCP / Skill 接成持仓来源，灌进本地库
# ===========================================================================
_RESOURCE_LABEL = {
    "holdings": "持仓", "trades": "交易", "dividends": "股息",
    "brokers": "券商", "securities": "标的",
}


def _render_sync(outcome: dict[str, Any]) -> None:
    """渲染一次同步结果（有多少写进去、谁给的、哪些被跳过）。"""
    counts = outcome.get("counts") or {}
    t = Table(box=box.SIMPLE_HEAVY, title="同步结果")
    t.add_column("数据类型")
    t.add_column("条数", justify="right")
    t.add_column("状态")
    for key, label in _RESOURCE_LABEL.items():
        n = int(counts.get(key) or 0)
        t.add_row(label, str(n), "[green]✔[/green]" if n else "[dim]-[/dim]")
    console.print(t)

    if outcome.get("usedSources"):
        console.print(f"[dim]数据来自：{', '.join(outcome['usedSources'])}[/dim]")
    skipped = int(counts.get("skipped") or 0)
    if skipped:
        console.print(f"[yellow]⚠ {skipped} 条被跳过（归一化失败），原因见下。[/yellow]")

    for report in outcome.get("sources") or []:
        if report.get("errors"):
            console.print(f"[red]{report['name']}[/red] 报错：")
            for line in report["errors"][:6]:
                console.print(f"  [dim]{line}[/dim]")
        if report.get("warnings"):
            console.print(f"[yellow]{report['name']}[/yellow] 部分记录未入库：")
            for line in report["warnings"][:6]:
                console.print(f"  [dim]{line}[/dim]")

    if not counts.get("total"):
        console.print("[yellow]本次没有写入任何数据。[/yellow]")
        for issue in outcome.get("issues") or []:
            if issue.get("level") == "error":
                console.print(f"  [red]{issue.get('binding')}[/red] {issue.get('reason')}")
        console.print("[dim]先看 [bold]lumavest portfolio sources[/bold] 确认来源链；"
                      "再用 [bold]lumavest portfolio bind[/bold] 接一个源。"
                      "来源链整个为空时，本地库保持原样（不会清空）。[/dim]")


portfolio_app = typer.Typer(help="💼 持仓源：把 MCP / Skill 接成你自己的持仓数据来源")
app.add_typer(portfolio_app, name="portfolio")


def _upsert_portfolio_provider(cfg: Any, binding: Any) -> None:
    """把一条组合源绑定写回 ``[[portfolio.providers]]``（同 id 覆盖，其余保留）。"""
    from lumavest.config import PortfolioProviderConfig

    entry = PortfolioProviderConfig(
        id=binding.id, kind=binding.kind, enabled=binding.enabled, priority=binding.priority,
        label=binding.label, market=binding.market, currency=binding.currency,
        market_arg=binding.market_arg, timeout_sec=binding.timeout_sec,
        extra_args=dict(binding.extra_args),
        tool=binding.tool_for("holdings"),
        trades_tool=binding.tool_for("trades"),
        dividends_tool=binding.tool_for("dividends"),
        brokers_tool=binding.tool_for("brokers"),
        securities_tool=binding.tool_for("securities"),
        holdings_map=binding.map_for("holdings"),
        trades_map=binding.map_for("trades"),
        dividends_map=binding.map_for("dividends"),
        brokers_map=binding.map_for("brokers"),
        securities_map=binding.map_for("securities"),
    )
    kept = [p for p in cfg.portfolio.providers if p.id != entry.id]
    cfg.portfolio.providers = [*kept, entry]


@portfolio_app.command("sources")
def portfolio_sources(json_out: bool = typer.Option(False, "--json", help="JSON 输出")) -> None:
    """🧭 查看持仓来源链的顺序与可用性（含被跳过的绑定及原因）。"""
    from lumavest.adapters.portfolio import portfolio_status

    st = portfolio_status()
    if json_out:
        typer.echo(json.dumps(st, ensure_ascii=False, indent=2, default=str))
        return

    t = Table(box=box.SIMPLE_HEAVY, title="持仓来源链（自上而下依次取数）")
    t.add_column("#", justify="right", style="dim")
    t.add_column("来源", style="bold")
    t.add_column("类型")
    t.add_column("资源", style="dim")
    t.add_column("市场", style="dim")
    for i, s in enumerate(st["sources"], 1):
        style = _KIND_STYLE.get(s["kind"], "")
        t.add_row(
            str(i), s["name"], f"[{style}]{s['kind']}[/{style}]",
            ",".join(_RESOURCE_LABEL.get(r, r) for r in s["resources"]) or "全部",
            ",".join(s["markets"]) or "—",
        )
    console.print(t)

    if st["issues"]:
        it = Table(box=box.SIMPLE, title="被跳过的绑定")
        it.add_column("绑定", style="bold")
        it.add_column("原因", overflow="fold")
        for issue in st["issues"]:
            color = {"error": "red", "warn": "yellow"}.get(issue.get("level", ""), "dim")
            it.add_row(issue.get("binding", "?"), f"[{color}]{issue.get('reason')}[/{color}]")
        console.print(it)

    console.print(f"[dim]用户源优先={st['preferUserSources']} · 内置兜底={st['fallbackToBuiltin']} · "
                  f"兜底适配器={st['adapter']}{'（已配地址）' if st['hasRemote'] else '（未配地址）'} · "
                  f"默认市场={st['markets']['default']}[/dim]")
    if not st["sources"]:
        console.print("[dim]还没有可用来源。用 [bold]lumavest portfolio bind[/bold] 把你的 MCP 工具接进来 —— "
                      "本地库可以先手工导入，Agent 读的永远是本地库。[/dim]")


@portfolio_app.command("bind")
def portfolio_bind(
    ext_id: str = typer.Argument(..., help="绑定 id，如 my-broker"),
    tool: str = typer.Option("", "--tool", "-t", help="持仓工具 id，如 my-broker.holdings"),
    kind: str = typer.Option("mcp", "--kind", "-k", help="mcp | skill | builtin"),
    priority: int = typer.Option(10, "--priority", "-p", help="越大越优先（内置兜底恒为最低）"),
    label: str = typer.Option("", "--label", help="展示用别名"),
    market: str = typer.Option("", "--market", help="该源覆盖的市场 us|cn|hk|all；留空=配置默认市场"),
    currency: str = typer.Option("", "--currency", help="源没给币种时的默认值"),
    market_arg: str = typer.Option("", "--market-arg", help="市场入参名；留空按 schema 自动探测（探测不到就不传）"),
    trades_tool: str = typer.Option("", "--trades-tool", help="交易工具 id"),
    dividends_tool: str = typer.Option("", "--dividends-tool", help="股息工具 id"),
    brokers_tool: str = typer.Option("", "--brokers-tool", help="券商工具 id"),
    securities_tool: str = typer.Option("", "--securities-tool", help="标的（证券主数据）工具 id"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """🔗 把你的 MCP 工具绑成持仓数据源。

    绑完请用 [bold]lumavest portfolio probe --binding <id>[/bold] 真调一次验证字段映射，
    再用 [bold]lumavest portfolio sync[/bold] 灌进本地库。
    """
    from lumavest.adapters.portfolio import collect_portfolio_bindings, normalize_adapter_id
    from lumavest.adapters.providers import (
        ProviderError,
        detect_market_arg,
        normalize_tool_id,
        portfolio_binding_from_dict,
    )
    from lumavest.extensions import build_registry

    if kind not in ("mcp", "skill", "builtin"):
        console.print(f"[red]kind 必须是 mcp / skill / builtin，收到 {kind}[/red]")
        raise typer.Exit(1)

    c = cfg_mod.load(reload=True)
    if any(b.id == ext_id for b in collect_portfolio_bindings(c)):
        console.print(f"[yellow]绑定 {ext_id} 已存在，将覆盖。[/yellow]")

    tools: dict[str, str] = {}
    detected_arg = ""
    if kind == "builtin":
        adapter_id = normalize_adapter_id(tool or ext_id)
        if not adapter_id:
            console.print(f"[red]未知内置适配器：{tool or ext_id}[/red]（可选 rest-openapi | mock）")
            raise typer.Exit(1)
        tools["holdings"] = adapter_id
    else:
        raw_tools = {
            "holdings": tool,
            "trades": trades_tool,
            "dividends": dividends_tool,
            "brokers": brokers_tool,
            "securities": securities_tool,
        }
        if not any(str(v).strip() for v in raw_tools.values()):
            console.print("[red]至少要有 --tool（持仓工具），例如 --tool my-broker.holdings[/red]")
            raise typer.Exit(1)

        try:
            reg = build_registry(c)
        except Exception as e:  # noqa: BLE001
            console.print(f"[red]装配工具注册表失败：{e}[/red]")
            raise typer.Exit(1) from e

        from lumavest.adapters.portfolio import _SELF_REFERENTIAL_TOOLS  # noqa: PLC0415

        for slot, value in raw_tools.items():
            tool_id = normalize_tool_id(str(value or "").strip(), kind)
            if not tool_id:
                continue
            if tool_id in _SELF_REFERENTIAL_TOOLS:
                console.print(f"[red]{slot} 不能指向读本地库的内建工具（会读到自己刚写的数据）：{tool_id}[/red]")
                raise typer.Exit(1)
            spec = reg.get(tool_id)
            if spec is None:
                console.print(f"[red]{_RESOURCE_LABEL[slot]}工具未注册：{tool_id}[/red]")
                console.print("[dim]先确认对应 MCP 已安装并启用：[bold]lumavest mcp list[/bold]；"
                              "再确认 manifest 的 allow_tools 放行了该工具。[/dim]")
                raise typer.Exit(1)
            if spec.permission not in ("read", "network"):
                console.print(f"[red]{_RESOURCE_LABEL[slot]}工具只能是只读/联网工具，"
                              f"该工具权限为 {spec.permission}[/red]")
                raise typer.Exit(1)
            tools[slot] = tool_id
            if slot == "holdings" and not market_arg:
                detected_arg = detect_market_arg(spec.parameters)

    try:
        binding = portfolio_binding_from_dict({
            "id": ext_id, "kind": kind, "priority": priority, "label": label,
            "market": market, "currency": currency, "market_arg": market_arg or detected_arg,
            **{f"{slot}_tool": value for slot, value in tools.items()},
        }, default_kind=kind)
    except ProviderError as e:
        console.print(f"[red]{e.message}[/red]")
        raise typer.Exit(1) from e

    _upsert_portfolio_provider(c, binding)
    saved = cfg_mod.save_config(c)

    if json_out:
        typer.echo(json.dumps(binding.to_public(), ensure_ascii=False, indent=2))
        return

    console.print(f"[green]✔ 已绑定[/green] [bold]{binding.id}[/bold] → "
                  f"{binding.tool_for('holdings')}")
    for slot in binding.resources():
        if slot != "holdings":
            console.print(f"[dim]  {_RESOURCE_LABEL[slot]} ← {binding.tool_for(slot)}[/dim]")
    if detected_arg:
        console.print(f"[dim]市场入参自动探测为 [bold]{detected_arg}[/bold]（探测不到就不传，不会瞎塞参数）[/dim]")
    console.print(f"[dim]写入 {saved}[/dim]")
    console.print("[yellow]下一步：[/yellow] "
                  f"[bold]lumavest portfolio probe --binding {binding.id}[/bold] 验证字段映射，"
                  f"再用 [bold]lumavest portfolio sync --source {binding.id}[/bold] 入库。")


@portfolio_app.command("unbind")
def portfolio_unbind(ext_id: str = typer.Argument(...)) -> None:
    """🗑 解除一条持仓源绑定（由 Skill 声明的请去改那个 Skill）。"""
    c = cfg_mod.load(reload=True)
    kept = [p for p in c.portfolio.providers if p.id != ext_id]
    if len(kept) == len(c.portfolio.providers):
        from lumavest.adapters.portfolio import collect_portfolio_bindings

        skill_owned = [b for b in collect_portfolio_bindings(c) if b.id == ext_id and b.skill_id]
        if skill_owned:
            console.print(f"[yellow]{ext_id} 由 Skill [bold]{skill_owned[0].skill_id}[/bold] 声明，"
                          "请编辑该 Skill 的 data_sources（或停用该 Skill）。[/yellow]")
        else:
            console.print(f"[yellow]没有找到绑定：{ext_id}[/yellow]")
        raise typer.Exit(1)

    c.portfolio.providers = kept
    cfg_mod.save_config(c)
    console.print(f"[green]✔ 已解除[/green] {ext_id}")
    console.print("[dim]本地库里已同步的数据不会被删除 —— 要清掉用 local.sql 或直接删库。[/dim]")


@portfolio_app.command("probe")
def portfolio_probe(
    binding: str = typer.Option("", "--binding", "-b", help="要测的绑定 id（与 --tool 二选一）"),
    tool: str = typer.Option("", "--tool", "-t", help="直接测某个工具，无需先建绑定"),
    resource: str = typer.Option("holdings", "--resource", "-r",
                                 help="holdings | trades | dividends | brokers | securities"),
    market: str = typer.Option("", "--market", "-m", help="市场 us|cn|hk；留空取该源默认市场"),
    save: bool = typer.Option(False, "--save", help="把探测到的字段映射写回该绑定"),
    show_raw: bool = typer.Option(True, "--raw/--no-raw", help="是否打印原始返回"),
) -> None:
    """🧪 真实打一次你的持仓源，摊开「原始返回 → 字段映射 → 归一化」。

    接自建源最该先跑这一步：映射只是按键名猜的，真调一次才知道对不对得上。
    """
    from lumavest.adapters.portfolio import collect_portfolio_bindings, probe_source
    from lumavest.adapters.providers import (
        ProviderError,
        detect_market_arg,
        norm_resource,
        normalize_tool_id,
        portfolio_binding_from_dict,
    )
    from lumavest.extensions import build_registry

    res = norm_resource(resource) or "holdings"
    if res == "portfolio":
        res = "holdings"
    c = cfg_mod.load(reload=True)

    if tool and not binding:
        tool_id = normalize_tool_id(tool, "mcp")
        try:
            reg = build_registry(c)
            spec = reg.get(tool_id)
            if spec is None:
                console.print(f"[red]工具未注册：{tool_id}[/red]")
                raise typer.Exit(1)
            target = portfolio_binding_from_dict({
                "id": "probe", "kind": "mcp", f"{res}_tool": tool_id,
                "market_arg": detect_market_arg(spec.parameters),
            })
        except ProviderError as e:
            console.print(f"[red]{e.message}[/red]")
            raise typer.Exit(1) from e
    elif binding:
        matched = [b for b in collect_portfolio_bindings(c) if b.id == binding]
        if not matched:
            console.print(f"[yellow]没有找到绑定：{binding}[/yellow]")
            raise typer.Exit(1)
        target = matched[0]
        if not target.tool_for(res):
            console.print(f"[yellow]绑定 {binding} 没有配 {_RESOURCE_LABEL.get(res, res)} 工具，"
                          f"已绑资源：{[_RESOURCE_LABEL.get(r, r) for r in target.resources()]}[/yellow]")
            raise typer.Exit(1)
    else:
        console.print("[red]需要 --binding 或 --tool[/red]")
        raise typer.Exit(1)

    with console.status("[bold green]调用你的数据源…", spinner="dots"):
        try:
            result = probe_source(target, res, market, cfg=c)
        except ProviderError as e:
            console.print(f"[red]{e.code}: {e.message}[/red]")
            raise typer.Exit(1) from e

    if result.get("error"):
        console.print(f"[red]调用失败：{result['error']}[/red]")

    console.print(f"[bold]{result['provider']}[/bold] · {result['kind']} · "
                  f"{_RESOURCE_LABEL.get(res, res)} · [dim]{result['tool']}[/dim] · "
                  f"市场={result['market']} · 入参={result['args']}")

    if show_raw:
        console.print("[dim]原始返回：[/dim]")
        console.print(json.dumps(result["raw"], ensure_ascii=False, indent=2, default=str)[:2500], markup=False)

    det = result.get("detected") or {}
    if det:
        console.print(f"[dim]识别到 {det.get('rowCount', 0)} 条记录（路径 {det.get('usedPath') or 'root'}）[/dim]")
        ft = Table(box=box.SIMPLE, title="字段映射（自动探测）")
        ft.add_column("字段", style="bold")
        ft.add_column("源里的键")
        for k, v in (det.get("fields") or {}).items():
            ft.add_row(k, v)
        console.print(ft)
        if det.get("missing"):
            console.print(f"[red]必填字段没匹配上：{det['missing']} —— "
                          f"请用该绑定的 {res}_map 手工指定。[/red]")
        if det.get("missingOptional"):
            console.print(f"[yellow]源没提供这些可选字段：{det['missingOptional']} —— "
                          f"本地**不会**替你算（成本/市值/盈亏是后端的会计口径）。[/yellow]")

    rows = result.get("rows") or []
    if rows:
        t = Table(box=box.SIMPLE_HEAVY, title="归一化结果（前 10 条）")
        for col in ("字段", "值"):
            t.add_column(col)
        for row in rows[:10]:
            if row.get("error"):
                t.add_row("[red]✘[/red]", f"[red]{row['error']}[/red]")
                continue
            t.add_row(str(row.get("symbol")), " | ".join(
                f"{k}={v}" for k, v in row.items() if k not in ("symbol",) and v not in ("", None)
            )[:200])
        console.print(t)

    if save:
        if not binding:
            console.print("[yellow]--tool 模式没有绑定可写，请加 --binding <id> 再 --save。[/yellow]")
            return
        det_map = dict(det.get("fields") or {})
        if det.get("rowsPath"):
            det_map["rows"] = det["rowsPath"]
        if not det_map:
            console.print("[yellow]没探测到可用映射，未落盘。[/yellow]")
            return
        base = target.to_config_dict()
        updated = portfolio_binding_from_dict({
            **base,
            f"{res}_map": {**target.map_for(res), **det_map},
        }, skill_id=target.skill_id)
        _upsert_portfolio_provider(c, updated)
        cfg_mod.save_config(c)
        console.print(f"[green]✔ 已把 {res}_map 落盘到 {binding}[/green]")


@portfolio_app.command("map")
def portfolio_map(
    binding: str = typer.Argument(..., help="绑定 id"),
    resource: str = typer.Option("holdings", "--resource", "-r",
                                 help="holdings | trades | dividends | brokers | securities"),
    set_: list[str] = typer.Option([], "--set", help="标准字段=源里的键，如 marketValue=mkt_val；可重复", ),
    unset: list[str] = typer.Option([], "--unset", help="删掉某个映射键；可重复"),
    show: bool = typer.Option(False, "--show", help="只打印当前映射，不改动"),
) -> None:
    """🗺 手工指定字段映射（自动探测没认出来的键在这里补）。

    例：源里市值叫 ``mkt_val``、盈亏叫 ``pl``，自动探测认不出来 ——
    不补的话本地库存的市值/盈亏就是空的（本地**不会**替用户算）。
    """
    from lumavest.adapters.portfolio import collect_portfolio_bindings
    from lumavest.adapters.providers import (
        ALLOWED_PORTFOLIO_MAP_KEYS,
        ProviderError,
        norm_resource,
        portfolio_binding_from_dict,
    )

    res = norm_resource(resource) or "holdings"
    if res == "portfolio":
        res = "holdings"
    allowed = ALLOWED_PORTFOLIO_MAP_KEYS.get(res)
    if allowed is None:
        console.print(f"[red]未知资源：{resource}[/red]（可选 {sorted(ALLOWED_PORTFOLIO_MAP_KEYS)}）")
        raise typer.Exit(1)

    c = cfg_mod.load(reload=True)
    matched = [b for b in collect_portfolio_bindings(c) if b.id == binding]
    if not matched:
        console.print(f"[yellow]没有找到绑定：{binding}[/yellow]")
        raise typer.Exit(1)
    target = matched[0]

    if show or (not set_ and not unset):
        t = Table(box=box.SIMPLE, title=f"{binding} · {_RESOURCE_LABEL.get(res, res)} 字段映射")
        t.add_column("标准字段", style="bold")
        t.add_column("源里的键")
        current = target.map_for(res)
        for field in sorted(allowed):
            if field in ("rows",):
                continue
            t.add_row(field, current.get(field, "[dim]未映射[/dim]"))
        if current.get("rows"):
            t.add_row("rows（记录数组路径）", current["rows"])
        console.print(t)
        console.print(f"[dim]可写字段：{sorted(allowed)}[/dim]")
        return

    mapping = dict(target.map_for(res))
    for item in set_:
        if "=" not in item:
            console.print(f"[red]--set 需要 k=v 形式，收到 {item}[/red]")
            raise typer.Exit(1)
        key, _, value = item.partition("=")
        key, value = key.strip(), value.strip()
        if key not in allowed:
            console.print(f"[red]{key} 不是 {res} 的合法字段[/red]（可选 {sorted(allowed)}）")
            raise typer.Exit(1)
        mapping[key] = value
    for key in unset:
        mapping.pop(key.strip(), None)

    try:
        updated = portfolio_binding_from_dict(
            {**target.to_config_dict(), f"{res}_map": mapping}, skill_id=target.skill_id,
        )
    except ProviderError as e:
        console.print(f"[red]{e.message}[/red]")
        raise typer.Exit(1) from e

    _upsert_portfolio_provider(c, updated)
    saved = cfg_mod.save_config(c)
    console.print(f"[green]✔ 已更新[/green] {binding} 的 {res} 映射 → {mapping}")
    console.print(f"[dim]写入 {saved} · 跑 [bold]lumavest portfolio sync --source {binding}[/bold] 生效[/dim]")


@portfolio_app.command("sync")
def portfolio_sync(
    market: list[str] = typer.Option([], "--market", "-m", help="us | cn | hk | all；可重复"),
    source: str = typer.Option("", "--source", "-s", help="只同步某个来源（绑定 id 或来源名）"),
) -> None:
    """⬇️ 从来源链抓取持仓 / 交易 / 股息并写入本地库（幂等）。"""
    from lumavest.adapters.portfolio import sync_all

    store.auto_backup_if_enabled()
    markets = [m for m in market if str(m).strip()] or None
    with console.status("[bold green]正在同步…", spinner="dots"):
        outcome = sync_all(markets=markets, only=source)
    _render_sync(outcome)


@portfolio_app.command("show")
def portfolio_show(json_out: bool = typer.Option(False, "--json", help="JSON 输出")) -> None:
    """📦 本地组合库盘点：各市场条数、数据来源与最后同步时间。"""
    inv = store.portfolio_inventory()
    if json_out:
        typer.echo(json.dumps(inv, ensure_ascii=False, indent=2, default=str))
        return

    t = Table(box=box.SIMPLE_HEAVY, title="本地组合库")
    t.add_column("市场", style="bold")
    for key, label in _RESOURCE_LABEL.items():
        t.add_column(label, justify="right")
    t.add_column("最新快照", style="dim")
    for market, detail in inv.get("markets", {}).items():
        t.add_row(
            market,
            *(str(detail.get(key) or 0) for key in _RESOURCE_LABEL),
            detail.get("lastSnapshot") or "—",
        )
    console.print(t)
    console.print(f"[dim]最后同步：{inv.get('lastSyncAt') or '从未同步'} · "
                  f"库容量：{inv.get('totals')}[/dim]")

    if inv.get("sources"):
        st = Table(box=box.SIMPLE, title="数据来源")
        st.add_column("来源", style="bold")
        st.add_column("资源")
        st.add_column("市场", style="dim")
        st.add_column("条数", justify="right")
        st.add_column("时间", style="dim")
        for s in inv["sources"]:
            st.add_row(
                s["source"], _RESOURCE_LABEL.get(s["resource"], s["resource"]),
                s.get("market") or "—", str(s.get("rows") or 0), str(s.get("lastAt") or ""),
            )
        console.print(st)
    else:
        console.print("[dim]还没有任何来源写过数据。[/dim]")


alert_app = typer.Typer(help="🔔 价格提醒")
app.add_typer(alert_app, name="alert")


@alert_app.command("add")
def alert_add(
    symbol: str = typer.Argument(...),
    target: float = typer.Argument(...),
    direction: str = typer.Option("above", "--type", help="above | below"),
    market: str = typer.Option("us", "--market", "-m"),
) -> None:
    aid = store.add_alert(market, symbol, direction, target)
    console.print(f"[green]✔ 已创建提醒 #{aid}[/green] {symbol} {direction.upper()} {target}")


@alert_app.command("check")
def alert_check() -> None:
    from lumavest.adapters.market import fetch_quotes

    fired = store.check_alerts(lambda s, m: (fetch_quotes([s]) or [{}])[0].get("price"))
    if not fired:
        console.print("[dim]无触发的提醒[/dim]")
        return
    for f in fired:
        console.print(f"[bold yellow]🔔 {f['symbol']}[/bold yellow] 触发！现价 {f['price']} vs 目标 {f['target']}")


# ===========================================================================
# Agent 问答
# ===========================================================================
_ASK_STREAM_EVENTS = frozenset({
    "run.start", "agent.spawn", "agent.status", "debate.round",
    "risk.verdict", "run.verdict", "run.end", "run.error",
    "run.steering_applied", "planner.action", "workflow.node.start",
})


@app.command()
def ask(
    query: str = typer.Argument(..., help="投研问题 / 分析请求"),
    session: str = typer.Option("", "--session", "-s", help="复用已有会话 ID；缺省则新建"),
    json_out: bool = typer.Option(False, "--json", help="输出事件 JSON 数组（含 widgets）"),
) -> None:
    """💬 向本地多 Agent 运行时提问（复用 orchestrator.runtime.stream_run）。"""
    from lumavest.orchestrator.runtime import stream_run
    from lumavest.render import render_widget

    text = (query or "").strip()
    if not text:
        console.print("[yellow]请提供问题文本。[/yellow]")
        raise typer.Exit(2)

    store.init_db()
    session_id = (session or "").strip() or None
    if session_id:
        if not store.get_session(session_id):
            console.print(f"[yellow]会话不存在：[/yellow]{session_id}")
            raise typer.Exit(1)
    else:
        session_id = store.create_session(text[:40])

    events: list[dict[str, Any]] = []
    widgets: list[dict[str, Any]] = []
    run_id = ""

    if not json_out:
        console.print(Panel.fit(
            f"[bold]{text}[/bold]\n[dim]session={session_id}[/dim]",
            title="🐾 lumavest ask", border_style="cyan",
        ))

    try:
        for event, payload in stream_run(text, session_id=session_id):
            payload = dict(payload or {})
            run_id = str(payload.get("runId") or run_id)
            if json_out:
                events.append({"event": event, "payload": payload})
            elif event in _ASK_STREAM_EVENTS:
                detail = (
                    payload.get("status")
                    or payload.get("phase")
                    or payload.get("agent")
                    or payload.get("name")
                    or payload.get("message")
                    or ""
                )
                console.print(f"[dim]· {event}[/dim]" + (f"  {detail}" if detail else ""))

            widget = payload.get("widget") if isinstance(payload.get("widget"), dict) else None
            if event == "widget.emit" and widget:
                widgets.append(widget)
                if not json_out:
                    try:
                        render_widget(widget, console)
                    except Exception:  # noqa: BLE001 - never crash CLI on one bad widget
                        console.print(f"[dim]widget {widget.get('type', '?')}[/dim]")
    except typer.Exit:
        raise
    except Exception as error:  # noqa: BLE001
        # Keep secrets out of the terminal: never dump full exception args.
        console.print(f"[red]运行失败[/red] {type(error).__name__}: {error}")
        raise typer.Exit(1) from None

    if json_out:
        console.print(json.dumps({
            "sessionId": session_id,
            "runId": run_id or None,
            "events": events,
            "widgets": widgets,
        }, ensure_ascii=False, indent=2))
        return

    console.print(Panel.fit(
        f"[green]完成[/green]  widgets={len(widgets)}  "
        f"run={run_id or '—'}  session={session_id}",
        border_style="green",
    ))


# ===========================================================================
# 维护
# ===========================================================================
@app.command()
def stats() -> None:
    """📊 本地库统计。"""
    s = store.stats()
    t = Table(box=box.SIMPLE_HEAVY, title="本地数据库")
    t.add_column("表", style="dim"); t.add_column("行数", justify="right")
    for k, v in s.items():
        t.add_row(k, str(v))
    console.print(t)
    console.print(f"\n[dim]数据库路径 {paths.db_path()}[/dim]")


@app.command()
def backup() -> None:
    """💾 用 SQLite 在线备份生成一份一致性快照（保留最近 3 份）。"""
    try:
        dest = store.backup()
    except FileNotFoundError:
        console.print("[yellow]数据库尚未初始化。[/yellow] 先运行 [bold]lumavest init[/bold]")
        raise typer.Exit(1) from None
    console.print(f"[green]✔ 已备份[/green] [cyan]{dest}[/cyan]")


@app.command()
def purge(days: int = typer.Option(0, "--days", "-d", help="保留天数；0 = 只执行条数上限清理")) -> None:
    """🧹 清理过期行情缓存与运行记录；行情缓存另有 5 万条硬上限。"""
    n = store.purge(days)
    console.print(f"[green]✔ 已清理[/green] {n} 条"
                  + (f"（保留 {days} 天）" if days > 0 else "（仅条数上限）"))


@app.command()
def export(
    what: str = typer.Argument("positions", help="positions | trades | dividends"),
    fmt: str = typer.Option("csv", "--format", "-f", help="csv | json | parquet"),
    out: str = typer.Option("", "--out", "-o"),
) -> None:
    """📤 导出本地数据到 ~/.../lumavest/exports/。"""
    import csv

    from lumavest.db import connect

    target = paths.export_dir() / (out or f"{what}_{store.now_iso()[:10]}.{fmt}")
    with connect() as conn:
        rows = [dict(r) for r in conn.execute(
            f"SELECT * FROM {what}"  # noqa: S608 - 白名单见下方
            if what in {"positions", "holdings", "trades", "dividends"}
            else "SELECT * FROM holdings"
        ).fetchall()]

    if not rows:
        console.print("[yellow]无数据可导出[/yellow]")
        return

    if fmt == "json":
        paths.write_text(target, json.dumps(rows, ensure_ascii=False, indent=2))
    elif fmt == "parquet":
        import pandas as pd
        pd.DataFrame(rows).to_parquet(target, index=False)
    else:
        with target.open("w", newline="", encoding="utf-8-sig") as f:  # BOM 让 Excel 正确识别中文
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    paths.lockdown(target)
    console.print(f"[green]✔ 已导出[/green] [cyan]{target}[/cyan]")


@app.command()
def shell() -> None:
    """🐚 打开 sqlite3 CLI 直接查本地库（高级用法）。"""
    db = paths.db_path()
    sqlite = shutil.which("sqlite3")
    if not sqlite:
        console.print(f"[yellow]未找到 sqlite3 可执行文件。[/yellow]\n数据库路径：[cyan]{db}[/cyan]")
        return
    subprocess.run([sqlite, str(db)], check=False)  # noqa: S603


# ===========================================================================
# 工具内核
# ===========================================================================
tools_app = typer.Typer(help="🧰 工具：查看 Agent 能被允许调用哪些能力")
app.add_typer(tools_app, name="tools")

PERM_STYLE = {"read": "green", "network": "cyan", "write": "yellow", "trade": "red"}


def _tool_rows(specs) -> Table:
    t = Table(box=box.SIMPLE_HEAVY, title="可用工具")
    t.add_column("工具 id", style="bold")
    t.add_column("来源", style="dim")
    t.add_column("权限")
    t.add_column("说明", overflow="fold")
    for s in specs:
        style = PERM_STYLE.get(s.permission, "")
        t.add_row(s.id, s.source, f"[{style}]{s.permission}[/{style}]", s.description[:72])
    return t


@tools_app.command("list")
def tools_list(
    agent: str = typer.Option("", "--agent", "-a", help="只看某角色的 allowlist（如 technic / income）"),
    source: str = typer.Option("", "--source", "-s", help="builtin | mcp | skill"),
    json_out: bool = typer.Option(False, "--json", help="JSON 输出"),
) -> None:
    """📋 列出当前可用工具（按来源 / 角色过滤）。"""
    from lumavest import agents as agents_mod
    from lumavest.extensions import build_registry

    cfg = cfg_mod.load()
    reg = build_registry(cfg)

    allow = None
    if agent:
        dynamic = tuple(s.id for s in reg.all_specs() if s.source != "builtin")
        allow = list(agents_mod.tools_for(agent, dynamic))
    specs = reg.collect(allow)
    if source:
        specs = [s for s in specs if s.source == source]

    if json_out:
        typer.echo(json.dumps([s.to_public() for s in specs], ensure_ascii=False, indent=2))
        return
    if not specs:
        console.print("[yellow]没有可用工具。[/yellow] 检查 config.toml 的 [extensions] 段。")
        return
    console.print(_tool_rows(specs))
    console.print(f"[dim]共 {len(specs)} 个 · 权限上限 [bold]{cfg.extensions.max_permission}[/bold] · "
                  "write/trade 恒被工具内核拒绝[/dim]")


@tools_app.command("audit")
def tools_audit(
    run_id: str = typer.Option("", "--run", help="只看某次运行"),
    json_out: bool = typer.Option(False, "--json"),
) -> None:
    """🔍 查看工具调用审计（参数只存 sha256 摘要，不含原文）。"""
    if run_id:
        rows = [dict(r) for r in store.tool_audit_for_run(run_id)]
    else:
        rows = store.tool_audit_summary().get("recent", [])
    if json_out:
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        console.print("[dim]暂无工具调用记录[/dim]")
        return
    t = Table(box=box.SIMPLE_HEAVY, title="工具调用审计")
    for col in ("时间", "run", "Agent", "工具", "状态", "耗时"):
        t.add_column(col, overflow="fold")
    for r in rows:
        status = str(r.get("status") or "")
        color = "green" if status == "ok" else "yellow"
        t.add_row(str(r.get("ts", "")), str(r.get("run_id") or ""), str(r.get("agent") or ""),
                  str(r.get("tool_id") or ""), f"[{color}]{status}[/{color}]",
                  f"{r.get('ms') or 0}ms")
    console.print(t)


# ===========================================================================
# MCP
# ===========================================================================
mcp_app = typer.Typer(help="🔌 MCP：安装 / 启用 / 停用 / 调用外部工具服务")
app.add_typer(mcp_app, name="mcp")


@mcp_app.command("install")
def mcp_install(
    source: str = typer.Argument(
        ...,
        help="本地目录 | manifest.json | git URL | 远程 MCP URL | JSON 文本",
    ),
    enable: bool = typer.Option(True, "--enable/--no-enable", help="安装后立即启用并做健康检查"),
    confirm: bool = typer.Option(False, "--confirm", help="显式确认 write/trade 权限（默认拒绝）"),
    token: str | None = typer.Option(None, "--token", help="远程 MCP Bearer Token（写入 credentials.toml）"),
    transport: str | None = typer.Option(None, "--transport", help="远程传输：http（默认）或 sse"),
    capability: list[str] | None = typer.Option(
        None, "--capability", "-c",
        help="能力标签可重复：portfolio/market/research/quant/news/general",
    ),
    name: str | None = typer.Option(None, "--name", help="显示名称（远程快捷安装时有用）"),
    ext_id: str | None = typer.Option(None, "--id", help="扩展 id（远程快捷安装时有用）"),
) -> None:
    """📥 安装 MCP（本地 stdio 或远程 http/sse）。默认只读；write/trade 必须 --confirm。"""
    from lumavest.extensions import get_mcp_manager
    from lumavest.extensions.mcp.manifest import MCPManifestError

    manager = get_mcp_manager(cfg_mod.load(reload=True))
    install_source: Any = source
    credentials: dict[str, Any] | None = None
    if token:
        credentials = {"token": token}

    # 远程快捷：URL + 可选元数据 → 合成 manifest dict
    if source.startswith(("http://", "https://")) and not source.endswith(".git"):
        try:
            from lumavest.extensions.mcp.manager import resolve_manifest
            manifest = resolve_manifest(source)
            data = manifest.to_dict()
            if ext_id:
                data["id"] = ext_id
            if name:
                data["name"] = name
            if transport:
                data["transport"] = transport
            if capability:
                data["capabilities"] = list(capability)
            if token:
                data["headers"] = list(dict.fromkeys([*(data.get("headers") or []), "Authorization"]))
            install_source = data
        except MCPManifestError as e:
            console.print(f"[red]安装失败：[/red]{e}")
            raise typer.Exit(1) from None

    try:
        res = manager.install(
            install_source, enable=enable, confirm=confirm, credentials=credentials,
        )
    except Exception as e:  # noqa: BLE001 - CLI 需要可读错误
        console.print(f"[red]安装失败：[/red]{e}")
        raise typer.Exit(1) from None

    if not res.get("ok") and res.get("needConfirm"):
        console.print("[yellow]⚠ 该 MCP 申请敏感权限：[/yellow] " + ", ".join(res.get("permissions", [])))
        console.print("确认来源可信后再执行：[bold]--confirm[/bold]")
        raise typer.Exit(1)

    console.print(f"[green]✔ 已安装[/green] [bold]{res['id']}[/bold] · 权限 "
                  + ", ".join(res.get("permissions", [])))
    if res.get("health") == "healthy":
        console.print(f"  健康检查通过 · 暴露 [bold]{res.get('toolCount', 0)}[/bold] 个工具")
        for s in res.get("tools", []):
            console.print(f"    · {s['id']}")
    elif res.get("error"):
        console.print(f"  [yellow]未启用：{res['error']}[/yellow]")


@mcp_app.command("list")
def mcp_list(json_out: bool = typer.Option(False, "--json")) -> None:
    """📋 列出已安装的 MCP server 与健康状态。"""
    from lumavest.extensions import get_mcp_manager

    rows = get_mcp_manager(cfg_mod.load()).list()
    if json_out:
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        console.print("[dim]尚未安装任何 MCP server。[/dim] "
                      "本地：[bold]lumavest mcp install <目录|manifest.json>[/bold]；"
                      "远程：[bold]lumavest mcp install https://…/mcp --token … -c portfolio[/bold]")
        return
    t = Table(box=box.SIMPLE_HEAVY, title="MCP servers")
    for col in ("id", "名称", "版本", "启用", "健康", "工具数", "错误"):
        t.add_column(col, overflow="fold")
    for r in rows:
        t.add_row(r["id"], r["name"], r["version"],
                  "[green]✔[/green]" if r["enabled"] else "[dim]-[/dim]",
                  "[green]✔[/green]" if r["healthy"] else "[red]✘[/red]",
                  str(r["toolCount"]), r["error"][:40])
    console.print(t)


@mcp_app.command("inspect")
def mcp_inspect(ext_id: str = typer.Argument(...)) -> None:
    """🔎 查看某个 MCP server 的清单、权限与暴露的工具。"""
    from lumavest.extensions import get_mcp_manager

    info = get_mcp_manager(cfg_mod.load()).inspect(ext_id)
    if not info.get("ok"):
        console.print(f"[red]{info.get('error')}[/red]")
        raise typer.Exit(1)
    console.print_json(json.dumps(info, ensure_ascii=False, indent=2, default=str))


@mcp_app.command("tools")
def mcp_tools(ext_id: str = typer.Argument(...)) -> None:
    """🧰 列出该 server 贡献的工具。"""
    from lumavest.extensions import get_mcp_manager

    rows = get_mcp_manager(cfg_mod.load()).tools(ext_id)
    if not rows:
        console.print("[dim]没有拿到工具：server 可能未安装 / 未启用，或启动失败（看 mcp logs）。[/dim]")
        return
    for r in rows:
        console.print(f"· [bold]{r['id']}[/bold]  [dim]{r['permission']}[/dim]\n  {r['description'][:100]}")


@mcp_app.command("enable")
def mcp_enable(ext_id: str = typer.Argument(...)) -> None:
    """▶️ 启用：启动子进程 → initialize → tools/list → 注入 Agent。"""
    from lumavest.extensions import get_mcp_manager

    res = get_mcp_manager(cfg_mod.load()).enable(ext_id)
    if res.get("healthy"):
        console.print(f"[green]✔ 已启用[/green] {ext_id} · 工具 {res.get('toolCount', 0)} 个")
    else:
        console.print(f"[red]✘ 启用失败：[/red]{res.get('error')}")
        console.print("[dim]健康检查不通过的 server 不会向 Agent 注入任何工具。[/dim]")
        raise typer.Exit(1)


@mcp_app.command("disable")
def mcp_disable(ext_id: str = typer.Argument(...)) -> None:
    """⏹ 停用：停子进程并注销工具。"""
    from lumavest.extensions import get_mcp_manager

    get_mcp_manager(cfg_mod.load()).disable(ext_id)
    console.print(f"[green]✔ 已停用[/green] {ext_id}")


@mcp_app.command("logs")
def mcp_logs(
    ext_id: str = typer.Argument(...),
    limit: int = typer.Option(60, "--limit", "-n"),
) -> None:
    """📜 查看该 server 的 stderr 日志（已脱敏）。"""
    from lumavest.extensions import get_mcp_manager

    lines = get_mcp_manager(cfg_mod.load()).logs(ext_id, limit)
    if not lines:
        console.print("[dim]暂无日志[/dim]")
        return
    for line in lines:
        console.print(f"[dim]{line}[/dim]")


@mcp_app.command("uninstall")
def mcp_uninstall(ext_id: str = typer.Argument(...)) -> None:
    """🗑 卸载（停进程 + 删目录 + 清记录）。"""
    from lumavest.extensions import get_mcp_manager

    get_mcp_manager(cfg_mod.load()).uninstall(ext_id)
    console.print(f"[green]✔ 已卸载[/green] {ext_id}")


# ===========================================================================
# Skill
# ===========================================================================
skill_app = typer.Typer(help="🎓 Skill：声明式技能（双读 skill.toml 与 SKILL.md）")
app.add_typer(skill_app, name="skill")


@skill_app.command("install")
def skill_install(
    source: str = typer.Argument(..., help="技能目录（含 skill.toml / SKILL.md）"),
    enable: bool = typer.Option(True, "--enable/--no-enable"),
) -> None:
    """📥 安装一个声明式 Skill。"""
    from lumavest.extensions import skill_store

    try:
        res = skill_store(cfg_mod.load(reload=True)).install(source, enable=enable)
    except Exception as e:  # noqa: BLE001
        console.print(f"[red]安装失败：[/red]{e}")
        raise typer.Exit(1) from None
    console.print(f"[green]✔ 已安装[/green] [bold]{res['id']}[/bold] · 格式 {res['format']}")
    console.print(f"  [dim]{res['path']}[/dim]")


@skill_app.command("list")
def skill_list(json_out: bool = typer.Option(False, "--json")) -> None:
    """📋 列出已安装的 Skill。"""
    from lumavest.extensions import skill_store

    rows = skill_store(cfg_mod.load()).list()
    if json_out:
        typer.echo(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        console.print("[dim]尚未安装任何 Skill。[/dim]")
        return
    t = Table(box=box.SIMPLE_HEAVY, title="Skills")
    for col in ("id", "名称", "版本", "格式", "启用", "触发词", "注入目标"):
        t.add_column(col, overflow="fold")
    for r in rows:
        t.add_row(r["id"], r["name"], r["version"], r["format"],
                  "[green]✔[/green]" if r["enabled"] else "[dim]-[/dim]",
                  ", ".join(r["triggers"]) or "[dim]无[/dim]",
                  ", ".join(r["targets"]) or "[dim]全部[/dim]")
    console.print(t)


@skill_app.command("inspect")
def skill_inspect(ext_id: str = typer.Argument(...)) -> None:
    """🔎 查看某个 Skill 的完整清单与文件树。"""
    from lumavest.extensions import skill_store

    info = skill_store(cfg_mod.load()).inspect(ext_id)
    if not info.get("ok"):
        console.print(f"[red]{info.get('error')}[/red]")
        raise typer.Exit(1)
    console.print_json(json.dumps(info, ensure_ascii=False, indent=2, default=str))


@skill_app.command("validate")
def skill_validate(
    ext_id: str = typer.Argument("", help="已安装的 id（与 --path 二选一）"),
    path: str = typer.Option("", "--path", help="校验未安装的目录"),
) -> None:
    """✅ 校验：必填字段、幽灵工具、输出组件、版本兼容。"""
    from lumavest.extensions import build_registry, skill_store

    if not ext_id and not path:
        console.print("[yellow]请提供 ext_id 或 --path[/yellow]")
        raise typer.Exit(1)
    reg = build_registry(cfg_mod.load(), with_mcp=True)
    known = {s.id for s in reg.all_specs()}
    res = skill_store(cfg_mod.load()).validate(ext_id or None,
                                               path=path or None, known_tools=known)
    for w in res["warnings"]:
        console.print(f"[yellow]⚠ {w}[/yellow]")
    for e in res["errors"]:
        console.print(f"[red]✘ {e}[/red]")
    if not res["errors"]:
        console.print("[green]✔ 校验通过[/green]" + (f"（{len(res['warnings'])} 条提示）" if res["warnings"] else ""))
    else:
        raise typer.Exit(1)


@skill_app.command("enable")
def skill_enable(ext_id: str = typer.Argument(...)) -> None:
    """▶️ 启用 Skill。"""
    from lumavest.extensions import skill_store

    res = skill_store(cfg_mod.load()).enable(ext_id)
    if res.get("ok"):
        console.print(f"[green]✔ 已启用[/green] {ext_id} · 触发词 {', '.join(res.get('triggers') or []) or '无'}")
    else:
        console.print(f"[red]{res.get('error')}[/red]")
        raise typer.Exit(1)


@skill_app.command("disable")
def skill_disable(ext_id: str = typer.Argument(...)) -> None:
    """⏹ 停用 Skill。"""
    from lumavest.extensions import skill_store

    skill_store(cfg_mod.load()).disable(ext_id)
    console.print(f"[green]✔ 已停用[/green] {ext_id}")


@skill_app.command("uninstall")
def skill_uninstall(ext_id: str = typer.Argument(...)) -> None:
    """🗑 卸载 Skill。"""
    from lumavest.extensions import skill_store

    skill_store(cfg_mod.load()).uninstall(ext_id)
    console.print(f"[green]✔ 已卸载[/green] {ext_id}")


@skill_app.command("create")
def skill_create(
    directory: str = typer.Argument(..., help="要创建的目录"),
    name: str = typer.Option("", "--name", help="技能名"),
) -> None:
    """🏗 生成一份最小可用的 skill.toml + SKILL.md 模板。"""
    from pathlib import Path

    target = Path(directory).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    skill_name = name or target.name
    skill_id = "".join(c if (c.isalnum() or c in "-_") else "-" for c in skill_name.lower()).strip("-") or "my-skill"

    toml_path = target / "skill.toml"
    if toml_path.exists():
        console.print(f"[yellow]已存在，未覆盖：[/yellow]{toml_path}")
        raise typer.Exit(1)
    paths.write_text(toml_path, (
        f'id = "{skill_id}"\n'
        f'name = "{skill_name}"\n'
        'version = "0.1.0"\n'
        'description = "一句话说明这个技能解决什么问题"\n'
        'author = ""\n'
        'triggers = ["关键词1", "关键词2"]\n'
        'targets = ["technic", "risk"]          # 注入哪些分析师；留空 = 全部\n'
        'declares_tools = ["builtin:market.quote", "builtin:portfolio.holdings"]\n'
        'expected_widgets = ["TrendChart"]\n'
        'permissions = ["read_only"]\n'
        'requires_lumavest = ">=0.1.0"\n\n'
        'system_prompt = """\n'
        '在这里写「教 Agent 怎么做」。命中触发词后，这段文字会被追加到目标角色的提示词。\n'
        '硬规则不会被覆盖：数字必须有出处、数据不足必须明说、禁止编造。\n'
        '"""\n'
    ))
    paths.write_text(target / "SKILL.md", f"# {skill_name}\n\n（给人和生态看的说明；有 skill.toml 时以 toml 为权威）\n")
    console.print(f"[green]✔ 已创建模板[/green] [cyan]{target}[/cyan]")
    console.print("[dim]填好后：lumavest skill validate --path "
                  f"{target} && lumavest skill install {target}[/dim]")


# ===========================================================================
# 扩展体检
# ===========================================================================
ext_app = typer.Typer(help="🧩 扩展体检与总览")
app.add_typer(ext_app, name="ext")


@ext_app.command("doctor")
def ext_doctor() -> None:
    """🩺 体检所有扩展：启用状态、健康、权限、工具数、错误。"""
    from lumavest.extensions import build_registry, overview

    cfg = cfg_mod.load()
    info = overview(cfg)
    reg = build_registry(cfg)

    console.print(Panel.fit(
        f"[bold]扩展总开关[/bold] {'[green]开[/green]' if info['enabled'] else '[red]关[/red]'}    "
        f"[bold]权限上限[/bold] {info['maxPermission']}    "
        f"[bold]最大工具步数[/bold] {info['maxToolSteps']}    "
        f"[bold]单工具超时[/bold] {info['toolTimeoutSec']}s",
        title="🧩 扩展体检", border_style="cyan",
    ))

    mcp_rows = info["mcp"]
    skill_rows = info["skills"]
    tools_total = len(reg.all_specs())
    by_source: dict[str, int] = {}
    for s in reg.all_specs():
        by_source[s.source] = by_source.get(s.source, 0) + 1

    t = Table(box=box.SIMPLE_HEAVY, title="扩展状态")
    for col in ("类型", "id", "名称", "启用", "健康", "工具数", "问题"):
        t.add_column(col, overflow="fold")
    for r in mcp_rows:
        t.add_row("mcp", r["id"], r["name"],
                  "[green]✔[/green]" if r["enabled"] else "[dim]-[/dim]",
                  "[green]✔[/green]" if r["healthy"] else "[red]✘[/red]",
                  str(r["toolCount"]), r["error"][:40])
    for r in skill_rows:
        t.add_row("skill", r["id"], r["name"],
                  "[green]✔[/green]" if r["enabled"] else "[dim]-[/dim]",
                  "[green]✔[/green]" if r["enabled"] else "[dim]-[/dim]",
                  str(len(r["declaresTools"])), r["error"][:40])
    console.print(t)

    console.print(f"\n[bold]已注册工具[/bold] 共 {tools_total} 个 · "
                  + " · ".join(f"{k} {v}" for k, v in sorted(by_source.items())))
    console.print("[dim]默认只读；write/trade 工具由内核硬拒绝，任何扩展都无法绕过。[/dim]")

    problems = [r for r in mcp_rows if r["enabled"] and not r["healthy"]]
    if problems:
        console.print(f"\n[yellow]⚠ {len(problems)} 个已启用但异常的 MCP（未向 Agent 注入工具）："
                      + ", ".join(r["id"] for r in problems) + "[/yellow]")


if __name__ == "__main__":
    app()
