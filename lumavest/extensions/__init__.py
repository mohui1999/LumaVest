"""扩展子系统入口 —— 把 builtin / MCP / Skill 装配成**一个** ``ToolRegistry``。

编排层只认 ``build_registry()``：它不需要知道这次跑了几个来源、几个 server。
这层薄封装的目的就是「屏蔽来源差异」，让工具循环本身保持简单。
"""

from __future__ import annotations

import atexit
import logging
from typing import Any

from lumavest import config as cfg_mod
from lumavest.adapters.providers import (
    PortfolioBinding,
    QuoteBinding,
    binding_from_dict,
    data_source_resource,
    portfolio_binding_from_dict,
    sorted_bindings,
    sorted_portfolio_bindings,
)
from lumavest.extensions.mcp import MCPManager
from lumavest.extensions.skills import SkillManifest, SkillStore
from lumavest.extensions.skills.builtin import builtin_skills
from lumavest.tools import ToolRegistry

_MANAGER: MCPManager | None = None
_LOGGER = logging.getLogger(__name__)


def get_mcp_manager(cfg: Any | None = None) -> MCPManager:
    """进程内单例 —— 复用已启动的 MCP 会话，避免每次请求重启子进程。

    单例一旦建立就挂上 ``atexit`` 回收：``lumavest quote`` / ``market providers``
    这类一次性命令会**懒加载**注册表（从而启动 MCP 子进程），命令跑完进程就退出 ——
    不回收的话会留下一堆孤儿 server 进程。
    """
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = MCPManager(cfg or cfg_mod.load())
        atexit.register(_shutdown_manager)
    return _MANAGER


def _shutdown_manager() -> None:
    """退出时尽力关掉所有 MCP 子进程；失败不影响退出码。"""
    global _MANAGER
    manager, _MANAGER = _MANAGER, None
    if manager is None:
        return
    try:
        manager.close_all()
    except Exception:  # noqa: BLE001 - 退出路径绝不抛异常
        pass


def build_registry(cfg: Any | None = None, *, with_mcp: bool = True) -> ToolRegistry:
    """装配工具注册表。

    * 内建工具：恒有，零依赖。
    * MCP 工具：仅当 ``extensions.enabled`` 且 server「已启用 + 健康」时注入；
      启动失败的 server 会被静默跳过（Agent 看不到工具，而不是看到一堆报错）。
    """
    cfg = cfg or cfg_mod.load()
    ext = cfg.extensions

    reg = ToolRegistry(max_permission=ext.max_permission)
    from lumavest.tools import builtin
    builtin.register_all(reg)

    if ext.enabled and with_mcp:
        try:
            get_mcp_manager(cfg).register_into(reg)
        except Exception as exc:  # noqa: BLE001 - 扩展问题不能阻断主流程
            # Keep the core runtime available, but leave an actionable trace.
            _LOGGER.warning("MCP registry assembly failed: %s", exc)
    return reg


def enabled_skills(cfg: Any | None = None) -> list[SkillManifest]:
    cfg = cfg or cfg_mod.load()
    if not cfg.extensions.enabled:
        return []
    try:
        # 内置 Skill 随应用始终可用；用户安装的 Skill 继续由本地扩展仓库管理。
        return [*builtin_skills(), *SkillStore(cfg).enabled_manifests()]
    except Exception:  # noqa: BLE001
        return []


def skill_store(cfg: Any | None = None) -> SkillStore:
    return SkillStore(cfg or cfg_mod.load())


def skill_quote_bindings(cfg: Any | None = None) -> list[QuoteBinding]:
    """已启用 Skill 声明的**行情源绑定**。

    这是「用户用自己的 Skill 接自己的行情源」的落地点：Skill 里写一段
    ``[[data_sources]]``（或 ``SKILL.md`` 里一行 ``data_sources: mcp:xxx.quote``），
    它名下的 MCP 工具就会被接进行情来源链。

    注意 Skill **不提供能力** —— 它只是把 MCP 工具绑成行情源，
    所以 ``kind`` 记成 ``skill`` 是为了溯源（一眼看出这条是谁配的），
    真去取数的仍然是那个 MCP server。
    """
    cfg = cfg or cfg_mod.load()
    if not cfg.extensions.enabled:
        return []

    out: list[QuoteBinding] = []
    seen: set[str] = set()
    for manifest in enabled_skills(cfg):
        for index, raw in enumerate(manifest.data_sources, 1):
            try:
                data = dict(raw)
                if not str(data.get("kind") or "").strip():
                    data["kind"] = "skill"           # 由 Skill 声明 ⇒ 溯源自 skill
                if not data.get("id"):
                    tool_tail = str(data.get("tool") or "").split(".")[-1] or f"ds{index}"
                    data["id"] = f"{manifest.id}-{tool_tail}"
                binding = binding_from_dict(data, default_kind="skill", skill_id=manifest.id)
            except Exception:  # noqa: BLE001 - 单条坏声明不该让行情链整体失效
                continue
            if binding.id in seen:
                continue
            seen.add(binding.id)
            out.append(binding)
    return sorted_bindings(out)


def quote_binding_overview(cfg: Any | None = None) -> list[dict[str, Any]]:
    """所有行情源绑定（配置直连 + Skill 声明），供 CLI / 前端展示。"""
    cfg = cfg or cfg_mod.load()
    merged: dict[str, dict[str, Any]] = {}
    from lumavest.adapters.providers import binding_from_dict  # noqa: PLC0415 - 避免包级循环

    for raw in cfg.market.providers:
        try:
            payload = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
            merged[payload["id"]] = {**binding_from_dict(payload).to_public(), "declaredBy": "config"}
        except Exception:  # noqa: BLE001
            continue
    for binding in skill_quote_bindings(cfg):
        merged[binding.id] = {**binding.to_public(), "declaredBy": f"skill:{binding.skill_id}"}
    return sorted(merged.values(), key=lambda d: (-int(d.get("priority") or 0), str(d.get("id"))))


def skill_portfolio_bindings(cfg: Any | None = None) -> list[PortfolioBinding]:
    """已启用 Skill 声明的**组合数据源绑定**。

    这是「用户用自己的 Skill 把持仓取进本地库」的落地点：Skill 里写

    .. code-block:: toml

        [[data_sources]]
        resource = "portfolio"                  # 或 holdings / trades / dividends …
        id = "my-broker"
        tool = "mcp:my-broker.holdings"
        trades_tool = "mcp:my-broker.trades"
        [data_sources.holdings_map]
        symbol = "code"
        quantity = "qty"

    同一个 ``id`` 的多条声明会**合并**成一个绑定，所以也可以一条资源一条写法。
    与行情同理：**Skill 不提供能力**，真去取数的还是那个 MCP server。
    """
    cfg = cfg or cfg_mod.load()
    if not cfg.extensions.enabled:
        return []

    grouped: dict[str, dict[str, Any]] = {}
    owners: dict[str, str] = {}
    for manifest in enabled_skills(cfg):
        for index, raw in enumerate(manifest.data_sources, 1):
            try:
                ds = dict(raw)
            except Exception:  # noqa: BLE001
                continue
            resource = data_source_resource(ds)
            if resource in ("", "quote"):
                continue                                # 行情声明归 skill_quote_bindings 管

            gid = str(ds.get("id") or "").strip() or f"{manifest.id}-{resource}-{index}"
            entry = grouped.setdefault(gid, {"id": gid, "kind": str(ds.get("kind") or "skill")})
            owners.setdefault(gid, manifest.id)

            for key in ("priority", "enabled", "label", "name", "market",
                        "currency", "market_arg", "marketArg", "timeout_sec", "timeoutSec"):
                if key in ds and key not in entry:
                    entry[key] = ds[key]
            extra = ds.get("extra_args") or ds.get("extraArgs")
            if isinstance(extra, dict):
                merged_extra = entry.setdefault("extra_args", {})
                merged_extra.update(extra)

            tool = str(ds.get("tool") or "").strip()
            if tool:
                if resource == "portfolio":
                    entry["tool"] = tool
                    for key in ("trades_tool", "tradesTool", "dividends_tool", "dividendsTool",
                                "brokers_tool", "brokersTool", "securities_tool", "securitiesTool"):
                        if key in ds:
                            entry[key] = ds[key]
                else:
                    entry[f"{resource}_tool"] = tool

            mapping = (
                ds.get("map") or ds.get("field_map") or ds.get("fieldMap")
                or ds.get(f"{resource}_map") or ds.get(f"{resource}Map")
            )
            if isinstance(mapping, dict):
                slot = f"{resource}_map"
                entry[slot] = {**(entry.get(slot) or {}), **{str(k): str(v) for k, v in mapping.items()}}

    out: list[PortfolioBinding] = []
    for gid, entry in grouped.items():
        try:
            out.append(portfolio_binding_from_dict(
                entry, default_kind="skill", skill_id=owners.get(gid, ""),
            ))
        except Exception:  # noqa: BLE001 - 单条坏声明不该让整条来源链失效
            continue
    return sorted_portfolio_bindings(out)


def portfolio_binding_overview(cfg: Any | None = None) -> list[dict[str, Any]]:
    """所有组合源绑定（配置直连 + Skill 声明），供 CLI / 前端展示。"""
    cfg = cfg or cfg_mod.load()
    merged: dict[str, dict[str, Any]] = {}
    for raw in cfg.portfolio.providers:
        try:
            payload = raw.model_dump(mode="json") if hasattr(raw, "model_dump") else dict(raw)
            merged[payload["id"]] = {
                **portfolio_binding_from_dict(payload).to_public(), "declaredBy": "config",
            }
        except Exception:  # noqa: BLE001
            continue
    for binding in skill_portfolio_bindings(cfg):
        merged[binding.id] = {**binding.to_public(), "declaredBy": f"skill:{binding.skill_id}"}
    return sorted(merged.values(), key=lambda d: (-int(d.get("priority") or 0), str(d.get("id"))))


def overview(cfg: Any | None = None) -> dict[str, Any]:
    """供 CLI / API / 前端展示的扩展总览（不含任何密钥）。"""
    cfg = cfg or cfg_mod.load()
    ext = cfg.extensions
    manager = get_mcp_manager(cfg)
    installed_skills = skill_store(cfg).list()
    installed_ids = {item.get("id") for item in installed_skills}
    builtin_skill_rows = []
    for skill in builtin_skills():
        if skill.id in installed_ids:
            continue
        public = skill.to_public()
        builtin_skill_rows.append({
            "id": skill.id, "kind": "skill", "name": skill.name,
            "version": skill.version, "description": skill.description,
            "author": skill.author, "triggers": list(skill.triggers),
            "targets": list(skill.targets), "declaresTools": list(skill.declares_tools),
            "expectedWidgets": list(skill.expected_widgets),
            "dataSources": list(skill.data_sources), "permissions": list(skill.permissions),
            "format": "builtin", "promptChars": public.get("promptChars", 0),
            "enabled": True, "builtin": True, "error": "", "installedAt": None,
        })
    health = health_summary(cfg)
    return {
        "enabled": ext.enabled,
        "maxPermission": ext.max_permission,
        "maxToolSteps": ext.max_tool_steps,
        "toolTimeoutSec": ext.tool_timeout_sec,
        "allowlist": list(ext.allowlist),
        "mcp": manager.list(),
        "skills": [*builtin_skill_rows, *installed_skills],
        "health": health,
        "quoteBindings": quote_binding_overview(cfg),
        "portfolioBindings": portfolio_binding_overview(cfg),
    }


def _health_item(
    *, ext_id: str, kind: str, name: str, status: str, reason: str = "",
    last_checked: str | None = None,
) -> dict[str, Any]:
    return {
        "id": ext_id,
        "kind": kind,
        "name": name or ext_id,
        "status": status,
        "reason": reason or "",
        "lastChecked": last_checked,
    }


def _healthy_mcp_server_ids(manager: MCPManager) -> set[str]:
    return {
        str(item.get("id") or "")
        for item in manager.list()
        if item.get("enabled") and item.get("healthy") and item.get("id")
    }


def _skill_missing_tools(declares: list[str] | tuple[str, ...], healthy_mcp: set[str]) -> list[str]:
    """声明工具是否「当前可见」——不启动 MCP 子进程，只做诚实的静态判断。"""
    if not declares:
        return []
    try:
        from lumavest.tools import ToolRegistry, builtin
        reg = ToolRegistry()
        builtin.register_all(reg)
        known = {spec.id for spec in reg.all_specs()}
    except Exception:  # noqa: BLE001
        known = set()

    missing: list[str] = []
    for tool in declares:
        tool_id = str(tool or "").strip()
        if not tool_id or tool_id in known:
            continue
        if tool_id.startswith("mcp:"):
            server = tool_id[4:].split(".", 1)[0]
            if server and server in healthy_mcp:
                continue
        missing.append(tool_id)
    return missing


def health_summary(cfg: Any | None = None) -> dict[str, Any]:
    """MCP / Skill 健康摘要（不含任何密钥）。

    status ∈ ``healthy | degraded | missing | disabled``：
    - healthy：已启用且可用
    - degraded：已启用但启动失败 / 报错 / 声明了不可见工具
    - missing：配置里点名但本地未安装
    - disabled：已安装未启用，或扩展总开关关闭
    """
    from datetime import datetime, timezone

    cfg = cfg or cfg_mod.load()
    ext = cfg.extensions
    checked_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    manager = get_mcp_manager(cfg)
    mcp_rows = manager.list()
    skill_rows = skill_store(cfg).list()
    healthy_mcp = _healthy_mcp_server_ids(manager) if ext.enabled else set()

    # 用 DB updated_at 作为 lastChecked（若有）
    last_by_id: dict[str, str | None] = {}
    try:
        from lumavest.db import store
        for row in store.list_extensions():
            if isinstance(row, dict):
                rid = str(row.get("id") or "")
                last_by_id[rid] = row.get("updated_at")
            else:
                rid = str(row["id"])
                keys = row.keys() if hasattr(row, "keys") else ()
                last_by_id[rid] = row["updated_at"] if "updated_at" in keys else None
    except Exception:  # noqa: BLE001
        last_by_id = {}

    mcp_items: list[dict[str, Any]] = []
    seen_mcp: set[str] = set()
    for item in mcp_rows:
        ext_id = str(item.get("id") or "")
        if not ext_id:
            continue
        seen_mcp.add(ext_id)
        last = last_by_id.get(ext_id)
        name = str(item.get("name") or ext_id)
        if not ext.enabled:
            mcp_items.append(_health_item(
                ext_id=ext_id, kind="mcp", name=name, status="disabled",
                reason="extensions 总开关已关闭", last_checked=last,
            ))
            continue
        if not item.get("enabled"):
            mcp_items.append(_health_item(
                ext_id=ext_id, kind="mcp", name=name, status="disabled",
                reason="已安装但未启用", last_checked=last,
            ))
            continue
        if item.get("healthy"):
            reason = ""
            if not item.get("running") and not int(item.get("toolCount") or 0):
                reason = "已标记健康，会话未在本进程运行（下次调用会按需拉起）"
            mcp_items.append(_health_item(
                ext_id=ext_id, kind="mcp", name=name, status="healthy",
                reason=reason, last_checked=last,
            ))
        else:
            mcp_items.append(_health_item(
                ext_id=ext_id, kind="mcp", name=name, status="degraded",
                reason=str(item.get("error") or "启用失败或已降级，不会向 Agent 注入工具"),
                last_checked=last,
            ))

    for ext_id in ext.enabled_mcp:
        sid = str(ext_id or "").strip()
        if not sid or sid in seen_mcp:
            continue
        mcp_items.append(_health_item(
            ext_id=sid, kind="mcp", name=sid, status="missing",
            reason="配置 enabled_mcp 中声明但本地未安装", last_checked=None,
        ))

    skill_items: list[dict[str, Any]] = []
    seen_skills: set[str] = set()
    for skill in builtin_skills():
        seen_skills.add(skill.id)
        if not ext.enabled:
            skill_items.append(_health_item(
                ext_id=skill.id, kind="skill", name=skill.name, status="disabled",
                reason="extensions 总开关已关闭", last_checked=None,
            ))
            continue
        missing_tools = _skill_missing_tools(skill.declares_tools, healthy_mcp)
        if missing_tools:
            skill_items.append(_health_item(
                ext_id=skill.id, kind="skill", name=skill.name, status="degraded",
                reason=f"声明工具当前不可见：{', '.join(missing_tools)}",
                last_checked=None,
            ))
        else:
            skill_items.append(_health_item(
                ext_id=skill.id, kind="skill", name=skill.name, status="healthy",
                reason="内置 Skill", last_checked=None,
            ))

    for item in skill_rows:
        ext_id = str(item.get("id") or "")
        if not ext_id or ext_id in seen_skills:
            continue
        seen_skills.add(ext_id)
        last = last_by_id.get(ext_id)
        name = str(item.get("name") or ext_id)
        if not ext.enabled:
            skill_items.append(_health_item(
                ext_id=ext_id, kind="skill", name=name, status="disabled",
                reason="extensions 总开关已关闭", last_checked=last,
            ))
            continue
        if not item.get("enabled"):
            skill_items.append(_health_item(
                ext_id=ext_id, kind="skill", name=name, status="disabled",
                reason="已安装但未启用", last_checked=last,
            ))
            continue
        error = str(item.get("error") or "").strip()
        missing_tools = _skill_missing_tools(item.get("declaresTools") or [], healthy_mcp)
        if error or missing_tools:
            parts = []
            if error:
                parts.append(error)
            if missing_tools:
                parts.append(f"声明工具当前不可见：{', '.join(missing_tools)}")
            skill_items.append(_health_item(
                ext_id=ext_id, kind="skill", name=name, status="degraded",
                reason="；".join(parts), last_checked=last,
            ))
        else:
            skill_items.append(_health_item(
                ext_id=ext_id, kind="skill", name=name, status="healthy",
                reason="", last_checked=last,
            ))

    for ext_id in ext.enabled_skills:
        sid = str(ext_id or "").strip()
        if not sid or sid in seen_skills:
            continue
        skill_items.append(_health_item(
            ext_id=sid, kind="skill", name=sid, status="missing",
            reason="配置 enabled_skills 中声明但本地未安装", last_checked=None,
        ))

    counts = {"healthy": 0, "degraded": 0, "missing": 0, "disabled": 0}
    for row in (*mcp_items, *skill_items):
        status = str(row.get("status") or "")
        if status in counts:
            counts[status] += 1

    return {
        "enabled": bool(ext.enabled),
        "checkedAt": checked_at,
        "mcp": mcp_items,
        "skills": skill_items,
        "summary": counts,
    }


__all__ = [
    "MCPManager",
    "PortfolioBinding",
    "QuoteBinding",
    "SkillManifest",
    "SkillStore",
    "binding_from_dict",
    "build_registry",
    "enabled_skills",
    "get_mcp_manager",
    "health_summary",
    "overview",
    "portfolio_binding_overview",
    "quote_binding_overview",
    "skill_portfolio_bindings",
    "skill_quote_bindings",
    "skill_store",
    "sorted_bindings",
    "sorted_portfolio_bindings",
]
