"""Skill 安装 / 列表 / 校验 / 启停。

安装 = 把源目录**复制一份只读快照**到 ``{data_dir}/extensions/skills/{id}``，
之后源目录怎么改都不影响已安装版本 —— 便于回滚与比对。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from lumavest import config as cfg_mod
from lumavest import paths
from lumavest.db import store
from lumavest.extensions.skills.manifest import (
    SKILL_MD,
    SkillError,
    SkillManifest,
    load_manifest,
)

_COPY_IGNORE = shutil.ignore_patterns(".git", "__pycache__", "*.pyc", "node_modules", ".DS_Store")


def known_widget_types() -> set[str]:
    """已注册的 Widget 类型：栅格目录 ∪ 各 Agent 声明组件。"""
    out: set[str] = set()
    try:
        from lumavest.agents.widget_grid import REGISTERED_WIDGET_TYPES
        out.update(REGISTERED_WIDGET_TYPES)
    except Exception:  # noqa: BLE001
        pass
    try:
        from lumavest import agents as agents_mod
        for spec in agents_mod.CATALOG.values():
            out.update(spec.widgets)
    except Exception:  # noqa: BLE001
        pass
    return out


class SkillStore:
    """声明式技能的本地仓库。"""

    def __init__(self, cfg: Any | None = None) -> None:
        self.cfg = cfg or cfg_mod.load()

    # -- 安装 ---------------------------------------------------------------
    def install(self, source: Path | str, *, enable: bool = False) -> dict[str, Any]:
        src = Path(str(source)).expanduser()
        if src.is_file():
            src = src.parent
        if not src.is_dir():
            raise SkillError(f"不是有效目录：{src}")

        manifest = load_manifest(src)
        target = paths.skills_dir(manifest.id)

        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(src, target, ignore=_COPY_IGNORE, dirs_exist_ok=True)

        store.upsert_extension(
            ext_id=manifest.id, kind="skill", name=manifest.name, version=manifest.version,
            source="local", origin=str(src),
            manifest_json=json.dumps(manifest.to_dict(), ensure_ascii=False),
            enabled=False,
        )

        result: dict[str, Any] = {
            "ok": True, "id": manifest.id, "manifest": manifest.to_public(),
            "format": manifest.fmt, "path": str(target),
        }
        if enable:
            result.update(self.enable(manifest.id))
            result["ok"] = True
        return result

    def uninstall(self, ext_id: str) -> dict[str, Any]:
        store.delete_extension(ext_id)
        shutil.rmtree(paths.skills_dir(ext_id), ignore_errors=True)
        return {"ok": True, "id": ext_id}

    # -- 启停 ---------------------------------------------------------------
    def enable(self, ext_id: str) -> dict[str, Any]:
        manifest = self.get(ext_id)
        if manifest is None:
            return {"ok": False, "error": f"未安装：{ext_id}"}
        store.set_extension_enabled(ext_id, True, healthy=True, error="")
        return {"ok": True, "id": ext_id, "triggers": list(manifest.triggers)}

    def disable(self, ext_id: str) -> dict[str, Any]:
        store.set_extension_enabled(ext_id, False, healthy=False, error="")
        return {"ok": True, "id": ext_id}

    # -- 查询 ---------------------------------------------------------------
    def get(self, ext_id: str) -> SkillManifest | None:
        row = store.get_extension(ext_id)
        if not row or row["kind"] != "skill":
            return None
        try:
            return SkillManifest.from_dict(json.loads(row["manifest_json"]))
        except (json.JSONDecodeError, SkillError):
            return None

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in store.list_extensions("skill"):
            d = dict(row)
            manifest = self.get(d["id"])
            public = manifest.to_public() if manifest else {}
            out.append({
                "id": d["id"], "kind": "skill",
                "name": d.get("name") or d["id"], "version": d.get("version") or "",
                "description": public.get("description", ""),
                "author": public.get("author", ""),
                "triggers": public.get("triggers", []),
                "targets": public.get("targets", []),
                "declaresTools": public.get("declaresTools", []),
                "expectedWidgets": public.get("expectedWidgets", []),
                "dataSources": public.get("dataSources", []),
                "permissions": public.get("permissions", []),
                "format": public.get("format", ""),
                "promptChars": public.get("promptChars", 0),
                "enabled": bool(d.get("enabled")),
                "error": d.get("error") or "",
                "installedAt": d.get("installed_at"),
            })
        return out

    def inspect(self, ext_id: str) -> dict[str, Any]:
        manifest = self.get(ext_id)
        row = store.get_extension(ext_id)
        if manifest is None or row is None:
            return {"ok": False, "error": f"未安装：{ext_id}"}
        return {
            "ok": True,
            "manifest": manifest.to_dict(),
            "enabled": bool(row["enabled"]),
            "path": str(paths.skills_dir(ext_id)),
            "files": _tree(paths.skills_dir(ext_id)),
        }

    def enabled_manifests(self) -> list[SkillManifest]:
        out: list[SkillManifest] = []
        for row in store.list_extensions("skill"):
            if not row["enabled"]:
                continue
            manifest = self.get(row["id"])
            if manifest is not None:
                out.append(manifest)
        return out

    # -- 校验 ---------------------------------------------------------------
    def validate(self, ext_id: str | None = None, *, path: Path | str | None = None,
                 known_tools: set[str] | None = None) -> dict[str, Any]:
        """返回 ``{"errors": [...], "warnings": [...]}``。空 errors 表示可用。"""
        errors: list[str] = []
        warnings: list[str] = []

        try:
            if path is not None:
                src = Path(str(path)).expanduser()
                manifest = load_manifest(src if src.is_dir() else src.parent)
            elif ext_id:
                manifest = self.get(ext_id)
                if manifest is None:
                    return {"errors": [f"未安装：{ext_id}"], "warnings": []}
            else:
                return {"errors": ["需要提供 ext_id 或 path"], "warnings": []}
        except (SkillError, Exception) as e:  # noqa: BLE001 - 校验失败本身就是结果
            return {"errors": [f"{type(e).__name__}: {e}"], "warnings": []}

        if not manifest.triggers:
            warnings.append("未声明 triggers —— 该 Skill 永远不会被关键词命中，只能手动指定。")
        if not manifest.system_prompt:
            warnings.append("system_prompt 为空 —— 注入后不会改变任何 Agent 的行为。")
        if manifest.requires_lumavest:
            from lumavest import __version__ as core_version
            if not _compatible(core_version, manifest.requires_lumavest):
                errors.append(f"版本不兼容：要求 {manifest.requires_lumavest}，当前 {core_version}")

        if known_tools is not None:
            missing = [t for t in manifest.declares_tools if t not in known_tools]
            if missing:
                errors.append(f"声明了不存在的工具（幽灵工具）：{missing}")

        errors.extend(self._check_data_sources(manifest, known_tools))

        known_widgets = known_widget_types()
        unknown = [w for w in manifest.expected_widgets if w not in known_widgets]
        if unknown:
            warnings.append(f"expected_widgets 里有未注册类型（可能仅前端可用）：{unknown}")

        src_dir = paths.skills_dir(ext_id) if ext_id else Path(str(path))
        if (src_dir / "workflow.py").exists():
            warnings.append("检测到 workflow.py —— 可执行 Skill 属于 T4 阶段，当前不会被执行。")

        return {"errors": errors, "warnings": warnings}

    # -- 数据源绑定校验 -----------------------------------------------------
    def _check_data_sources(
        self, manifest: SkillManifest, known_tools: set[str] | None
    ) -> list[str]:
        """校验 ``[[data_sources]]`` 声明（行情源 + 组合源）。

        Skill 本身不提供数据能力，它只是把 MCP 工具绑成数据源 ——
        所以这里必须确认「被绑的那个工具真的存在」，否则就是**幽灵绑定**：
        用户以为配好了，实际照旧走内建源 / 本地库空着，静默失效比报错更难查。
        """
        if not manifest.data_sources:
            return []

        from lumavest.adapters.providers import (
            ALLOWED_CHART_MAP_KEYS,
            ALLOWED_PORTFOLIO_MAP_KEYS,
            ALLOWED_QUOTE_MAP_KEYS,
            PORTFOLIO_RESOURCES,
            PORTFOLIO_TOOL_KEYS,
            data_source_resource,
            normalize_tool_id,
        )

        if known_tools is None:
            try:
                from lumavest.extensions import build_registry
                known_tools = {s.id for s in build_registry(self.cfg).all_specs()}
            except Exception:  # noqa: BLE001 - 拿不到注册表就不做存在性判断
                known_tools = None

        def _check_tool(tool: str, label: str, errors: list[str], seen: set[str]) -> None:
            if not tool:
                errors.append(f"data_sources 缺少 tool：{label}")
                return
            if tool in seen:
                errors.append(f"data_sources 里的工具重复声明：{tool}")
            seen.add(tool)
            if known_tools is not None and tool not in known_tools:
                errors.append(
                    f"绑定了不存在的工具（幽灵绑定）：{tool}"
                    f" —— 请先安装并启用提供该工具的 MCP server"
                )

        errors: list[str] = []
        seen: set[str] = set()
        for ds in manifest.data_sources:
            resource = data_source_resource(ds)
            if resource in ("", "quote"):
                _check_tool(normalize_tool_id(str(ds.get("tool") or ""), "mcp"), f"行情源 {ds}", errors, seen)
                for key, allowed in (("quote_map", ALLOWED_QUOTE_MAP_KEYS),
                                     ("quoteMap", ALLOWED_QUOTE_MAP_KEYS),
                                     ("chart_map", ALLOWED_CHART_MAP_KEYS),
                                     ("chartMap", ALLOWED_CHART_MAP_KEYS)):
                    mapping = ds.get(key)
                    if isinstance(mapping, dict):
                        unknown = [k for k in mapping if k not in allowed]
                        if unknown:
                            errors.append(f"{key} 里有无法识别的字段：{unknown}（可选 {sorted(allowed)}）")
                continue

            if resource == "portfolio":
                if not str(ds.get("tool") or "").strip():
                    errors.append(f"组合源声明缺少 tool（至少要有持仓工具）：{ds}")
                for res in PORTFOLIO_RESOURCES:
                    for k, slot in PORTFOLIO_TOOL_KEYS.items():
                        if slot != res:
                            continue
                        value = str(ds.get(k) or "").strip()
                        if value:
                            _check_tool(normalize_tool_id(value, "mcp"), f"{res} 工具", errors, seen)
                for res in PORTFOLIO_RESOURCES:
                    for key in (f"{res}_map", f"{res}Map"):
                        mapping = ds.get(key)
                        if isinstance(mapping, dict):
                            allowed = ALLOWED_PORTFOLIO_MAP_KEYS[res]
                            unknown = [k for k in mapping if k not in allowed]
                            if unknown:
                                errors.append(
                                    f"{key} 里有无法识别的字段：{unknown}（可选 {sorted(allowed)}）"
                                )
                continue

            # 单一资源的简写声明：resource = "trades"，tool 就指该资源
            allowed = ALLOWED_PORTFOLIO_MAP_KEYS.get(resource)
            if allowed is None:
                errors.append(f"data_sources 的 resource 无法识别：{ds.get('resource')!r}")
                continue
            _check_tool(normalize_tool_id(str(ds.get("tool") or ""), "mcp"), f"{resource} 工具", errors, seen)
            for key in ("map", "field_map", "fieldMap", f"{resource}_map", f"{resource}Map"):
                mapping = ds.get(key)
                if isinstance(mapping, dict):
                    unknown = [k for k in mapping if k not in allowed]
                    if unknown:
                        errors.append(f"{key} 里有无法识别的字段：{unknown}（可选 {sorted(allowed)}）")
        return errors


def _compatible(current: str, required: str) -> bool:
    """极简版本约束：支持 ``>=0.1.0`` / ``^0.1`` / 精确匹配。"""
    req = required.strip()
    try:
        cur = _ver_tuple(current)
    except ValueError:
        return True
    if req.startswith(">="):
        return cur >= _ver_tuple(req[2:])
    if req.startswith(">"):
        return cur > _ver_tuple(req[1:])
    if req.startswith("^"):
        base = _ver_tuple(req[1:])
        return cur[0] == base[0] and cur >= base
    return cur == _ver_tuple(req)


def _ver_tuple(text: str) -> tuple[int, ...]:
    parts = [p for p in str(text).strip().split(".") if p != ""]
    return tuple(int("".join(ch for ch in p if ch.isdigit()) or 0) for p in parts) or (0,)


def _tree(root: Path, limit: int = 40) -> list[str]:
    if not root.exists():
        return []
    out: list[str] = []
    for p in sorted(root.rglob("*")):
        if len(out) >= limit:
            break
        rel = p.relative_to(root)
        out.append(f"{rel}{'/' if p.is_dir() else ''}")
    return out


__all__ = ["SKILL_MD", "SkillStore", "known_widget_types"]
