"""Skill manifest —— **双读**：权威 ``skill.toml`` + 兼容 ``SKILL.md`` + YAML frontmatter。

为什么双读
----------
1. ``skill.toml`` 结构强、好校验、能表达 ``targets`` / ``declares_tools`` 这类编排信息；
2. 但用户（以及 WorkBuddy / Claude 生态）手上已有大量 ``SKILL.md`` 资产，
   强行要求重写等于把资产扔掉。

所以：目录里两者都有时以 ``skill.toml`` 为权威结构，``SKILL.md`` 正文兜底为
``system_prompt``；只有 ``SKILL.md`` 时自动把它转成同样的结构再校验。

Skill 与 MCP 的本质区别
-----------------------
MCP 是「**加能力**」（往 ToolRegistry 注册 handler）；Skill 是「**教怎么用**」
（不改注册表，只改编排参数：注入 prompt、合并 allowlist、约束输出组件）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lumavest import paths
from lumavest.adapters.providers import normalize_tool_id

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py3.10
    import tomli as tomllib  # type: ignore[no-redef]


class SkillError(ValueError):
    """Skill 定义不合法。"""


_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
MANIFEST_FILES = ("skill.toml", "skill.json")
SKILL_MD = "SKILL.md"


def slugify(text: str, *, fallback: str = "skill") -> str:
    out = _SLUG_RE.sub("-", str(text)).strip("-._").lower()
    return (out[:64] or fallback)


def _frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """切出 ``---`` 之间的 YAML frontmatter 与正文。

    只支持一小撮 YAML 子集（``key: value``、行内数组、``- item`` 列表），
    刻意不引入 pyyaml：技能清单不需要完整 YAML 表达力。
    """
    src = text.lstrip("\ufeff")
    if not src.startswith("---"):
        return {}, src
    end = src.find("\n---", 3)
    if end < 0:
        return {}, src
    head = src[3:end]
    body = src[end + 4:].lstrip("\n")
    return _simple_yaml(head), body


def _simple_yaml(block: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    current: str | None = None
    for raw in block.splitlines():
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.lstrip().startswith("- ") and current:
            data.setdefault(current, [])
            if isinstance(data[current], list):
                data[current].append(_scalar(line.lstrip()[2:]))
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip().strip('"').strip("'")
        value = value.strip()
        current = key
        if not value:
            data[key] = []
            continue
        if value.startswith("[") and value.endswith("]"):
            inner = value[1:-1].strip()
            data[key] = [_scalar(x) for x in inner.split(",") if x.strip()] if inner else []
        else:
            data[key] = _scalar(value)
    return data


def _scalar(value: str) -> str:
    v = value.strip().strip('"').strip("'")
    return v


def _as_tuple(data: dict[str, Any], *keys: str) -> tuple[str, ...]:
    for k in keys:
        v = data.get(k)
        if v is None:
            continue
        if isinstance(v, str):
            return tuple(x.strip() for x in v.replace("，", ",").split(",") if x.strip())
        if isinstance(v, (list, tuple)):
            return tuple(str(x).strip() for x in v if str(x).strip())
    return ()


def _data_sources(data: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    """归一化 Skill 的**数据源声明**。

    Skill **不提供能力**，它只是把某个 MCP 工具**绑定**成数据源。
    三种写法都认 —— TOML 用第一种，``SKILL.md`` frontmatter 用后两种：

    .. code-block:: toml

        [[data_sources]]                    # 1) 完整声明（可带字段映射）
        id = "my-feed"
        tool = "mcp:my-market-server.quote"
        priority = 10
        [data_sources.quote_map]
        rows = "data.list"
        price = "last"

        [[data_sources]]                    # 组合数据源：把持仓取进本地库
        resource = "portfolio"              # holdings | trades | dividends | brokers | securities
        id = "my-broker"
        tool = "mcp:my-broker.holdings"
        trades_tool = "mcp:my-broker.trades"
        [data_sources.holdings_map]
        symbol = "code"
        quantity = "qty"

    .. code-block:: yaml

        data_sources: mcp:my-market-server.quote     # 2) 一行一个工具 id（默认=行情源）
        data_sources:                                # 3) 列表形式
          - mcp:my-market-server.quote

    ``resource`` 缺省视为 ``quote``（行情）—— 老 Skill 继续可用。
    """
    raw = data.get("data_sources")
    if raw is None:
        raw = data.get("dataSources")
    if raw is None:
        raw = data.get("quote_sources") or data.get("quoteSources")
    if raw is None:
        return ()

    if isinstance(raw, str):
        raw = [x.strip() for x in raw.replace("，", ",").split(",") if x.strip()]
    if not isinstance(raw, (list, tuple)):
        return ()

    out: list[dict[str, Any]] = []
    for item in raw:
        if isinstance(item, dict):
            out.append({str(k): v for k, v in item.items()})
        elif isinstance(item, str) and item.strip():
            out.append({"tool": item.strip()})       # id 由 extensions 层按 skill 派生
    return tuple(out)


@dataclass(frozen=True)
class SkillManifest:
    """一个声明式技能。``system_prompt`` 会在命中触发词时注入指定 Agent。"""

    id: str
    name: str
    version: str = "0.0.0"
    description: str = ""
    author: str = ""
    triggers: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()            # 空 = 全部参战的分析师
    system_prompt: str = ""
    declares_tools: tuple[str, ...] = ()
    expected_widgets: tuple[str, ...] = ()
    data_sources: tuple[dict[str, Any], ...] = ()   # ★ 声明式绑定数据源（行情 / 组合）
    requires_lumavest: str = ""
    permissions: tuple[str, ...] = ("read_only",)
    fmt: str = "toml"                        # toml | json | skillmd

    # -- 构造 ---------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any], *, fmt: str = "toml", directory: Path | None = None) -> SkillManifest:
        name = str(data.get("name") or "").strip()
        if not name:
            raise SkillError("skill 缺少 name")
        fallback = directory.name if directory is not None else "skill"
        ext_id = str(data.get("id") or "").strip() or slugify(name, fallback=slugify(fallback))

        perms = data.get("permissions") or ["read_only"]
        if isinstance(perms, str):
            perms = [perms]
        for p in perms:
            if p in ("trade",):
                raise SkillError("Skill 不允许申请 trade 权限（禁止自动下单）")

        # 键名兼容：外部手写用 snake_case；``to_dict()`` 落库/给前端用 camelCase。
        # 两种都要认，否则「存库 → 读回」会把 systemPrompt / declaresTools 丢掉。
        return cls(
            id=slugify(ext_id, fallback=slugify(fallback)),
            name=name,
            version=str(data.get("version") or "0.0.0"),
            description=str(data.get("description") or "").strip(),
            author=str(data.get("author") or ""),
            triggers=_as_tuple(data, "triggers", "trigger", "keywords"),
            targets=_as_tuple(data, "targets", "agents"),
            system_prompt=str(
                data.get("system_prompt") or data.get("systemPrompt") or data.get("prompt") or ""
            ).strip(),
            declares_tools=tuple(
                normalize_tool_id(tool, "mcp")
                if ":" not in tool else tool
                for tool in _as_tuple(data, "declares_tools", "declaresTools", "tools")
            ),
            expected_widgets=_as_tuple(data, "expected_widgets", "expectedWidgets", "widgets"),
            data_sources=_data_sources(data),
            requires_lumavest=str(data.get("requires_lumavest") or data.get("requiresLumavest") or ""),
            permissions=tuple(str(p) for p in perms),
            fmt=str(data.get("format") or fmt),
        )

    @classmethod
    def from_skill_md(cls, path: Path) -> SkillManifest:
        """把 ``SKILL.md``（YAML frontmatter + 正文）转成统一结构。"""
        text = paths.read_text(path)
        fm, body = _frontmatter(text)
        directory = path.parent

        if not fm.get("name"):
            # 没有 frontmatter 的 SKILL.md：用一级标题或目录名兜底
            heading = ""
            for line in body.splitlines():
                if line.startswith("# "):
                    heading = line[2:].strip()
                    break
            fm["name"] = heading or directory.name

        # 正文就是操作指令 —— 直接作为 system_prompt
        fm.setdefault("system_prompt", body.strip())
        if not fm.get("description"):
            fm["description"] = _first_paragraph(body)

        return cls.from_dict(fm, fmt="skillmd", directory=directory)

    @classmethod
    def from_json(cls, path: Path) -> SkillManifest:
        return cls.from_dict(json.loads(paths.read_text(path)), fmt="json", directory=path.parent)

    # -- 派生 ---------------------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "version": self.version,
            "description": self.description, "author": self.author,
            "triggers": list(self.triggers), "targets": list(self.targets),
            "systemPrompt": self.system_prompt, "declaresTools": list(self.declares_tools),
            "expectedWidgets": list(self.expected_widgets),
            "dataSources": [dict(d) for d in self.data_sources],
            "requiresLumavest": self.requires_lumavest,
            "permissions": list(self.permissions), "format": self.fmt,
        }

    def to_public(self) -> dict[str, Any]:
        """列表展示用：不含 system_prompt 全文（可能很长）。"""
        d = self.to_dict()
        d["promptChars"] = len(self.system_prompt)
        d.pop("systemPrompt", None)
        return d

    def matches(self, query: str) -> bool:
        if not self.triggers:
            return False
        q = (query or "").lower()
        return any(t.lower() in q for t in self.triggers)


def _first_paragraph(body: str) -> str:
    for block in body.split("\n\n"):
        text = " ".join(line.strip() for line in block.splitlines() if line.strip())
        if text and not text.startswith("#"):
            return text[:120]
    return ""


def load_manifest(directory: Path) -> SkillManifest:
    """双读入口：优先 ``skill.toml`` / ``skill.json``，否则 ``SKILL.md``。"""
    directory = Path(directory)
    if not directory.is_dir():
        raise SkillError(f"不是有效目录：{directory}")

    for name in MANIFEST_FILES:
        candidate = directory / name
        if candidate.exists():
            if name.endswith(".toml"):
                data = tomllib.loads(paths.read_text(candidate))
                manifest = SkillManifest.from_dict(data, fmt="toml", directory=directory)
                # toml 未给 system_prompt 时，补 SKILL.md 正文
                if not manifest.system_prompt and (directory / SKILL_MD).exists():
                    _, body = _frontmatter(paths.read_text(directory / SKILL_MD))
                    manifest = SkillManifest.from_dict(
                        {**data, "system_prompt": body.strip()}, fmt="toml", directory=directory)
                return manifest
            return SkillManifest.from_json(candidate)

    md = directory / SKILL_MD
    if md.exists():
        return SkillManifest.from_skill_md(md)

    raise SkillError(f"目录里找不到 {MANIFEST_FILES[0]} / {MANIFEST_FILES[1]} / {SKILL_MD}：{directory}")


__all__ = ["MANIFEST_FILES", "SKILL_MD", "SkillError", "SkillManifest", "load_manifest", "slugify"]
