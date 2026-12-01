"""MCP manifest —— 对齐 ``FINAGENT-DESIGN.md`` §10.2，补运行时所需字段。

红线
----
1. manifest 里**只有环境变量 / 请求头的键名**（``env`` / ``headers``），
   值一律走 ``credentials.toml``(0600) —— 与 ``[llm.provider_keys.{id}]`` 同构。
2. 本文件不出现任何真实域名 / IP / Token；``command`` / ``url`` 全部由用户填写。
3. 传输支持本地 ``stdio`` 与远程 ``http``（Streamable HTTP）/ ``sse``（遗留 HTTP+SSE）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lumavest import paths
from lumavest.tools import ToolSpec

try:  # tomllib 在 3.11+ 内置
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - py3.10
    import tomli as tomllib  # type: ignore[no-redef]


class MCPManifestError(ValueError):
    """manifest 不合法。"""


_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{1,63}$")

#: 本地子进程 + 远程 Streamable HTTP + 遗留 HTTP+SSE
TRANSPORTS = ("stdio", "http", "sse")

#: 业务能力标签 —— 决定 UI 分类与后续行情/持仓绑定提示
CAPABILITIES = (
    "portfolio",  # 持仓 / 交易 / 股息
    "market",     # 行情 / K 线
    "research",   # 投研 / 基本面 / 研报
    "quant",      # 量化 / 因子 / 回测
    "news",       # 新闻 / 舆情
    "general",    # 通用工具
)

CAPABILITY_LABELS: dict[str, str] = {
    "portfolio": "持仓",
    "market": "行情",
    "research": "投研",
    "quant": "量化",
    "news": "资讯",
    "general": "通用",
}

#: manifest permissions → 工具内核权限
PERMISSION_MAP: dict[str, str] = {
    "read_only": "read", "read": "read",
    "network": "network",
    "write": "write",
    "trade": "trade",
}

#: 这些权限安装时必须经用户显式确认
SENSITIVE_PERMISSIONS = frozenset({"write", "trade"})


def _clean_schema(schema: Any) -> dict[str, Any]:
    """只保留 OpenAI tools 能接受的部分，避免 $schema / 额外键导致端点报错。"""
    if not isinstance(schema, dict):
        return {"type": "object", "properties": {}}
    out: dict[str, Any] = {"type": schema.get("type") or "object"}
    props = schema.get("properties")
    out["properties"] = props if isinstance(props, dict) else {}
    req = schema.get("required")
    if isinstance(req, list) and req:
        out["required"] = [str(x) for x in req]
    return out


def _normalize_capabilities(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ("general",)
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise MCPManifestError("capabilities 必须是字符串或字符串数组")
    out: list[str] = []
    seen: set[str] = set()
    for item in items:
        cap = str(item or "").strip().lower()
        if not cap:
            continue
        if cap not in CAPABILITIES:
            raise MCPManifestError(
                f"未知 capabilities：{cap}（可选 {', '.join(CAPABILITIES)}）"
            )
        if cap not in seen:
            seen.add(cap)
            out.append(cap)
    return tuple(out) or ("general",)


@dataclass(frozen=True)
class MCPManifest:
    """一个 MCP server 的安装清单。"""

    id: str
    name: str
    version: str = "0.0.0"
    transport: str = "stdio"
    command: str = ""
    args: tuple[str, ...] = ()
    url: str = ""
    env: tuple[str, ...] = ()                 # ★ 只有键名（stdio 环境变量）
    headers: tuple[str, ...] = ()             # ★ 只有键名（远程请求头）
    capabilities: tuple[str, ...] = ("general",)
    permissions: tuple[str, ...] = ("read_only",)
    allow_tools: tuple[str, ...] = ()
    homepage: str = ""
    checksum: str = ""
    timeout_sec: int = 20

    # -- 构造 ---------------------------------------------------------------
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MCPManifest:
        if not isinstance(data, dict):
            raise MCPManifestError("manifest 必须是 JSON/TOML 对象")

        ext_id = str(data.get("id") or "").strip()
        if not ext_id:
            raise MCPManifestError("manifest 缺少 id")
        if not _ID_RE.match(ext_id):
            raise MCPManifestError("id 只允许字母数字与 . _ -（2-64 位，且不以符号开头）")

        transport = str(data.get("transport") or "stdio").strip().lower()
        # 兼容旧称 / Cursor 习惯
        if transport in ("streamable-http", "streamable_http"):
            transport = "http"
        elif transport in ("http+sse", "http_sse"):
            transport = "sse"
        if transport not in TRANSPORTS:
            raise MCPManifestError(f"transport 必须是 {TRANSPORTS} 之一")

        command = str(data.get("command") or "").strip()
        url = str(data.get("url") or "").strip()
        if transport == "stdio" and not command:
            raise MCPManifestError("stdio 传输必须提供 command")
        if transport != "stdio" and not url:
            raise MCPManifestError("远程传输必须提供 url")
        if transport != "stdio" and not (
            url.startswith("http://") or url.startswith("https://")
        ):
            raise MCPManifestError("远程 url 必须以 http:// 或 https:// 开头")

        perms = data.get("permissions") or ["read_only"]
        if isinstance(perms, str):
            perms = [perms]
        perms = tuple(str(p) for p in perms)
        for p in perms:
            if p not in PERMISSION_MAP:
                raise MCPManifestError(f"未知权限：{p}（可选 {sorted(PERMISSION_MAP)}）")

        # 远程 MCP 至少需要 network（连外网）
        if transport != "stdio" and "network" not in perms and "write" not in perms and "trade" not in perms:
            perms = tuple([*perms, "network"]) if perms != ("read_only",) else ("read_only", "network")

        header_keys = data.get("headers") or data.get("headerKeys") or ()
        if isinstance(header_keys, str):
            header_keys = [header_keys]
        header_keys = tuple(str(h).strip() for h in header_keys if str(h).strip())

        env_keys = data.get("env") or data.get("envKeys") or ()
        if isinstance(env_keys, str):
            env_keys = [env_keys]
        env_keys = tuple(str(k).strip() for k in env_keys if str(k).strip())

        # 远程常见：只给一个 token，默认落到 Authorization 头键名
        if transport != "stdio" and not header_keys and (
            data.get("auth") in ("bearer", "token", True) or data.get("needsAuth")
        ):
            header_keys = ("Authorization",)

        return cls(
            id=ext_id,
            name=str(data.get("name") or ext_id),
            version=str(data.get("version") or "0.0.0"),
            transport=transport,
            command=command,
            args=tuple(str(a) for a in (data.get("args") or ())),
            url=url,
            env=env_keys,
            headers=header_keys,
            capabilities=_normalize_capabilities(data.get("capabilities") or data.get("category")),
            permissions=perms,  # type: ignore[arg-type]
            allow_tools=tuple(str(t) for t in (data.get("allow_tools") or data.get("allowTools") or ())),
            homepage=str(data.get("homepage") or ""),
            checksum=str(data.get("checksum") or ""),
            timeout_sec=int(data.get("timeout_sec") or data.get("timeoutSec") or 20),
        )

    @classmethod
    def load(cls, path: Path | str) -> MCPManifest:
        """从 ``manifest.json`` / ``manifest.toml`` 读取。"""
        p = Path(path)
        if not p.exists():
            raise MCPManifestError(f"manifest 不存在：{p}")
        text = paths.read_text(p)
        if p.suffix.lower() == ".toml":
            return cls.from_dict(tomllib.loads(text))
        return cls.from_dict(json.loads(text))

    # -- 派生 ---------------------------------------------------------------
    @property
    def is_remote(self) -> bool:
        return self.transport in ("http", "sse")

    def permission_map(self) -> str:
        """把 manifest 权限收敛成单个工具权限（取最严的那个）。"""
        order = {"read": 0, "network": 1, "write": 2, "trade": 3}
        worst = "read"
        for p in self.permissions:
            mapped = PERMISSION_MAP.get(p, "read")
            if order.get(mapped, 0) > order.get(worst, 0):
                worst = mapped
        return worst

    def needs_confirm(self) -> bool:
        return any(p in SENSITIVE_PERMISSIONS for p in self.permissions)

    def to_specs(self, tools: list[dict[str, Any]]) -> list[ToolSpec]:
        """把 ``tools/list`` 的返回转成统一 ``ToolSpec``。"""
        allow = set(self.allow_tools)
        perm = self.permission_map()
        specs: list[ToolSpec] = []
        for t in tools or []:
            if not isinstance(t, dict):
                continue
            raw_name = str(t.get("name") or "").strip()
            if not raw_name:
                continue
            if allow and raw_name not in allow:
                continue
            specs.append(ToolSpec(
                id=f"mcp:{self.id}.{raw_name}",
                source="mcp",
                name=f"{self.name} · {raw_name}",
                description=str(t.get("description") or f"{self.name} 提供的工具 {raw_name}"),
                parameters=_clean_schema(t.get("inputSchema")),
                permission=perm,
                server_id=self.id,
                requires_confirm=perm in ("write", "trade"),
                timeout_sec=self.timeout_sec,
                version=self.version,
                timeout_mode="process" if self.transport == "stdio" else "cooperative",
            ))
        return specs

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "version": self.version,
            "transport": self.transport, "command": self.command, "args": list(self.args),
            "url": self.url, "env": list(self.env), "headers": list(self.headers),
            "capabilities": list(self.capabilities),
            "permissions": list(self.permissions), "allowTools": list(self.allow_tools),
            "homepage": self.homepage, "checksum": self.checksum,
            "timeoutSec": self.timeout_sec,
        }

    def to_public(self) -> dict[str, Any]:
        """给前端展示：env/headers 只显示键名，绝不显示值。"""
        d = self.to_dict()
        d["envKeys"] = list(self.env)
        d["headerKeys"] = list(self.headers)
        d["capabilityLabels"] = [
            CAPABILITY_LABELS.get(c, c) for c in self.capabilities
        ]
        d.pop("env", None)
        d.pop("headers", None)
        return d


def env_values(server_id: str) -> dict[str, str]:
    """从 credentials.toml 读该 server 的环境变量值（0600 文件，永不入 manifest）。"""
    node = _credential_node(server_id)
    env = node.get("env") if isinstance(node, dict) else None
    if not isinstance(env, dict):
        return {}
    return {str(k): str(v) for k, v in env.items() if str(v)}


def header_values(server_id: str) -> dict[str, str]:
    """从 credentials.toml 读该 server 的远程请求头值。"""
    node = _credential_node(server_id)
    headers = node.get("headers") if isinstance(node, dict) else None
    if not isinstance(headers, dict):
        return {}
    return {str(k): str(v) for k, v in headers.items() if str(v)}


def _credential_node(server_id: str) -> dict[str, Any]:
    p = paths.credentials_path()
    if not p.exists():
        return {}
    try:
        data = tomllib.loads(paths.read_text(p))
    except Exception:  # noqa: BLE001 - 凭据文件损坏不应让扩展功能整体崩掉
        return {}
    node = ((data.get("extensions") or {}).get("mcp") or {}).get(server_id) or {}
    return node if isinstance(node, dict) else {}


def _fmt_toml_str(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def save_mcp_credentials(
    server_id: str,
    *,
    env: dict[str, str] | None = None,
    headers: dict[str, str] | None = None,
    token: str | None = None,
) -> Path:
    """把 MCP 密钥合并写入 credentials.toml，不覆盖其它区段。

    ``token`` 是远程快捷写法：自动写入 ``headers.Authorization = Bearer …``
    （若已是 ``Bearer `` 前缀则原样保存）。
    """
    if not _ID_RE.match(server_id):
        raise MCPManifestError("非法 server id，拒绝写入凭据")

    env = {str(k): str(v) for k, v in (env or {}).items() if str(k).strip() and str(v)}
    headers = {str(k): str(v) for k, v in (headers or {}).items() if str(k).strip() and str(v)}

    # 与已有凭据合并，避免只更新 token 时抹掉 env
    merged_env = {**env_values(server_id), **env}
    merged_headers = {**header_values(server_id), **headers}
    if token and str(token).strip():
        raw = str(token).strip()
        if not raw.lower().startswith("bearer "):
            raw = f"Bearer {raw}"
        merged_headers["Authorization"] = raw

    if not merged_env and not merged_headers:
        return paths.credentials_path()

    path = paths.credentials_path()
    existing = ""
    if path.exists():
        try:
            existing = paths.read_text(path)
        except Exception:  # noqa: BLE001
            existing = ""

    # 去掉旧的同 id 块，再追加新块，避免整文件重写抹掉 llm keys
    block_header = f'[extensions.mcp."{server_id}"'
    lines = existing.splitlines(keepends=True)
    kept: list[str] = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(block_header) and stripped.endswith("]"):
            # [extensions.mcp."id"] / [extensions.mcp."id".env] / .headers
            skipping = True
            continue
        if skipping:
            if stripped.startswith("[") and stripped.endswith("]"):
                skipping = False
                kept.append(line)
            continue
        kept.append(line)

    body = "".join(kept).rstrip() + ("\n\n" if kept else "")
    if not body.startswith("#") and not body.strip():
        body = "# LumaVest 凭据文件 — 权限 0600，切勿提交到 git\n\n"

    chunks = [body]
    if merged_env:
        chunks.append(f'[extensions.mcp."{server_id}".env]\n')
        for key, value in merged_env.items():
            chunks.append(f"{key} = {_fmt_toml_str(value)}\n")
        chunks.append("\n")
    if merged_headers:
        chunks.append(f'[extensions.mcp."{server_id}".headers]\n')
        for key, value in merged_headers.items():
            chunks.append(f"{key} = {_fmt_toml_str(value)}\n")
        chunks.append("\n")

    paths.write_text(path, "".join(chunks))
    return path


__all__ = [
    "CAPABILITIES",
    "CAPABILITY_LABELS",
    "PERMISSION_MAP",
    "SENSITIVE_PERMISSIONS",
    "TRANSPORTS",
    "MCPManifest",
    "MCPManifestError",
    "env_values",
    "header_values",
    "save_mcp_credentials",
]
