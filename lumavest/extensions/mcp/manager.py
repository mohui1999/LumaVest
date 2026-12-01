"""MCP 管理器 —— 安装 / 启用 / 停用 / 卸载 / 体检，并把工具注册进 ``ToolRegistry``。

生命周期
--------
``install`` → 落 manifest 快照 + 入库（**不启动**；write/trade 权限需显式确认）
``enable``  → 起子进程 → ``initialize`` → ``tools/list``
              ├─ 成功：注册工具、标记 healthy
              └─ 失败：标记 unhealthy，**不向 Agent 注入任何工具**
                （Agent 看不到工具，而不是看到一堆报错）
``disable`` → 停子进程、注销工具
调用期      → 每次 ``tools/call`` 受 ``timeout_sec`` 约束；连续 3 次失败自动降级 unhealthy
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from lumavest import config as cfg_mod
from lumavest import paths
from lumavest.db import store
from lumavest.extensions.mcp.client import MCPError, MCPSession
from lumavest.extensions.mcp.manifest import (
    CAPABILITY_LABELS,
    MCPManifest,
    MCPManifestError,
    save_mcp_credentials,
)
from lumavest.tools import ToolRegistry, ToolSpec

#: 连续失败多少次后自动降级
FAILURE_THRESHOLD = 3
RECOVERABLE_CALL_ERRORS = frozenset({
    "not_running", "pipe_closed", "server_exited", "timeout",
    "network_error", "http_error", "closed",
})


def _safe(text: str, limit: int = 300) -> str:
    for pat in ("sk-", "Bearer ", "api_key=", "token="):
        if pat in text:
            text = text.split(pat)[0] + "[REDACTED]"
    return text[:limit]


def resolve_manifest(source: Any) -> MCPManifest:
    """把多种安装来源统一解析成 manifest。

    支持：
    * ``dict``                —— 直接给清单（本地 stdio 或远程 http/sse）
    * JSON 文本（``{...}``）   —— 粘贴即可
    * 本地目录 / 文件          —— 含 ``manifest.json`` 或 ``manifest.toml``
    * git 仓库 URL            —— ``git clone --depth 1`` 到缓存后再解析
    * 远程 MCP URL            —— ``https://…/mcp``（需 dict 里补齐 id；纯 URL 会自动生成）
    """
    if isinstance(source, MCPManifest):
        return source
    if isinstance(source, dict):
        return MCPManifest.from_dict(source)

    text = str(source).strip()
    if text.startswith("{"):
        return MCPManifest.from_dict(json.loads(text))

    if text.startswith(("http://", "https://", "git@", "ssh://")) and text.endswith(".git"):
        return MCPManifest.load(_clone(text))

    # 纯远程 MCP 端点：自动生成最小清单（用户随后可在 UI 里改名/分类）
    if text.startswith(("http://", "https://")):
        host = text.split("//", 1)[-1].split("/", 1)[0].split(":")[0]
        slug = "".join(ch if ch.isalnum() or ch in ".-_" else "-" for ch in host)[:40] or "remote"
        return MCPManifest.from_dict({
            "id": f"remote.{slug}",
            "name": host or "Remote MCP",
            "transport": "http",
            "url": text,
            "capabilities": ["general"],
            "permissions": ["read_only", "network"],
            "headers": ["Authorization"],
            "auth": "bearer",
        })

    p = Path(text).expanduser()
    if p.is_dir():
        for name in ("manifest.json", "manifest.toml", "mcp.json", "mcp.toml"):
            candidate = p / name
            if candidate.exists():
                return MCPManifest.load(candidate)
        raise MCPManifestError(f"目录里找不到 manifest.json / manifest.toml：{p}")
    return MCPManifest.load(p)


def _clone(url: str) -> Path:
    """浅克隆到扩展缓存目录，返回仓库根。"""
    if not shutil.which("git"):
        raise MCPManifestError("未找到 git，无法从 URL 安装；请改为提供本地目录或 JSON 清单")
    target = paths.extension_cache_dir() / "repos" / _repo_name(url)
    if target.exists():
        shutil.rmtree(target, ignore_errors=True)
    try:
        subprocess.run(  # noqa: S603 - url 由用户提供
            ["git", "clone", "--depth", "1", url, str(target)],  # noqa: S607
            check=True, capture_output=True, timeout=120,
        )
    except subprocess.CalledProcessError as e:
        raise MCPManifestError(f"git clone 失败：{_safe((e.stderr or b'').decode('utf-8', 'replace'))}") from e
    except subprocess.TimeoutExpired as e:
        raise MCPManifestError("git clone 超时") from e
    return target


def _repo_name(url: str) -> str:
    tail = url.rstrip("/").split("/")[-1]
    return tail[:-4] if tail.endswith(".git") else tail


class MCPManager:
    """MCP 扩展的安装与运行管理。"""

    def __init__(self, cfg: Any | None = None) -> None:
        self.cfg = cfg or cfg_mod.load()
        self._sessions: dict[str, MCPSession] = {}
        self._failures: dict[str, int] = {}

    # -- 安装 / 卸载 --------------------------------------------------------
    def install(
        self,
        source: Any,
        *,
        enable: bool = False,
        confirm: bool = False,
        credentials: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        manifest = resolve_manifest(source)

        if manifest.needs_confirm() and not confirm:
            return {
                "ok": False, "needConfirm": True, "id": manifest.id,
                "permissions": list(manifest.permissions),
                "message": "该 MCP 申请 write/trade 权限。默认拒绝；确认后才会安装并启用。",
            }

        # 凭据只写 credentials.toml；绝不进入 manifest / DB
        if credentials:
            env = credentials.get("env") if isinstance(credentials.get("env"), dict) else {}
            headers = credentials.get("headers") if isinstance(credentials.get("headers"), dict) else {}
            token = credentials.get("token") or credentials.get("apiKey") or credentials.get("api_key")
            save_mcp_credentials(
                manifest.id,
                env={str(k): str(v) for k, v in (env or {}).items()},
                headers={str(k): str(v) for k, v in (headers or {}).items()},
                token=str(token) if token else None,
            )

        payload = json.dumps(manifest.to_dict(), ensure_ascii=False)
        target = paths.mcp_dir(manifest.id) / "manifest.json"
        paths.write_text(target, json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2))

        origin = "inline" if isinstance(source, dict) else _safe(str(source))
        store.upsert_extension(
            ext_id=manifest.id, kind="mcp", name=manifest.name, version=manifest.version,
            source="remote" if manifest.is_remote else "local",
            origin=origin,
            manifest_json=payload, checksum=manifest.checksum, enabled=False, healthy=False,
        )

        result: dict[str, Any] = {
            "ok": True, "id": manifest.id, "manifest": manifest.to_public(),
            "permissions": list(manifest.permissions),
            "health": "installed", "toolCount": 0, "tools": [],
        }
        if enable:
            info = self.enable(manifest.id)
            result.update({
                "healthy": bool(info.get("healthy")),
                "health": "healthy" if info.get("healthy") else "unhealthy",
                "toolCount": info.get("toolCount", 0),
                "tools": info.get("tools", []),
            })
            if info.get("error"):
                result["error"] = info["error"]
        return result

    def uninstall(self, ext_id: str) -> dict[str, Any]:
        self.disable(ext_id)
        store.delete_extension(ext_id)
        shutil.rmtree(paths.mcp_dir(ext_id), ignore_errors=True)
        return {"ok": True, "id": ext_id}

    # -- 启用 / 停用 --------------------------------------------------------
    def enable(self, ext_id: str) -> dict[str, Any]:
        manifest = self.manifest_of(ext_id)
        if manifest is None:
            return {"ok": False, "healthy": False, "toolCount": 0,
                    "error": f"未安装：{ext_id}"}

        context = getattr(self.cfg, "context", None)
        session = MCPSession(
            manifest,
            sandbox_mode=str(getattr(context, "execution_sandbox", "policy")),
            network_mode=str(getattr(context, "execution_network", "inherit")),
        )
        try:
            session.start(timeout=self.cfg.extensions.tool_timeout_sec)
        except MCPError as e:
            session.close()
            store.set_extension_enabled(ext_id, False, healthy=False, error=f"{e.code}: {e.message}")
            return {"ok": False, "healthy": False, "toolCount": 0,
                    "error": f"{e.code}: {e.message}"}

        specs = manifest.to_specs(session.tools)
        if not specs:
            session.close()
            store.set_extension_enabled(ext_id, False, healthy=False,
                                        error="server 未暴露任何可用工具（检查 allow_tools）")
            return {"ok": False, "healthy": False, "toolCount": 0,
                    "error": "server 未暴露任何可用工具"}

        self._sessions[ext_id] = session
        self._failures[ext_id] = 0
        store.set_extension_enabled(ext_id, True, healthy=True, error="")
        return {"ok": True, "healthy": True, "toolCount": len(specs),
                "tools": [s.to_public() for s in specs]}

    def disable(self, ext_id: str) -> dict[str, Any]:
        session = self._sessions.pop(ext_id, None)
        if session is not None:
            session.close()
        self._failures.pop(ext_id, None)
        store.set_extension_enabled(ext_id, False, healthy=False, error="")
        return {"ok": True, "id": ext_id}

    # -- 查询 ---------------------------------------------------------------
    def manifest_of(self, ext_id: str) -> MCPManifest | None:
        row = store.get_extension(ext_id)
        if not row or row["kind"] != "mcp":
            return None
        try:
            return MCPManifest.from_dict(json.loads(row["manifest_json"]))
        except (json.JSONDecodeError, MCPManifestError):
            return None

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for row in store.list_extensions("mcp"):
            d = dict(row)
            session = self._sessions.get(d["id"])
            spec_count = len(session.tools) if session is not None else 0
            manifest = self.manifest_of(d["id"])
            caps = list(manifest.capabilities) if manifest else []
            out.append({
                "id": d["id"], "kind": "mcp",
                "name": d.get("name") or d["id"], "version": d.get("version") or "",
                "transport": manifest.transport if manifest else "",
                "remote": bool(manifest.is_remote) if manifest else False,
                "url": (manifest.url if manifest and manifest.is_remote else ""),
                "capabilities": caps,
                "capabilityLabels": [CAPABILITY_LABELS.get(c, c) for c in caps],
                "permissions": list(manifest.permissions) if manifest else [],
                "enabled": bool(d.get("enabled")), "healthy": bool(d.get("healthy")),
                "running": bool(session and session.alive),
                "toolCount": spec_count,
                "error": d.get("error") or "",
                "installedAt": d.get("installed_at"),
            })
        return out

    def inspect(self, ext_id: str) -> dict[str, Any]:
        manifest = self.manifest_of(ext_id)
        if manifest is None:
            return {"ok": False, "error": f"未安装：{ext_id}"}
        live = self._live_tools(ext_id)
        session = self._sessions.get(ext_id)
        return {
            "ok": True, "manifest": manifest.to_public(),
            "running": bool(session and session.alive),
            "serverInfo": (session.server_info if session else {}),
            "tools": [s.to_public() for s in manifest.to_specs(live)],
            "rawTools": [{"name": t.get("name"), "description": t.get("description")} for t in live],
        }

    def tools(self, ext_id: str) -> list[dict[str, Any]]:
        manifest = self.manifest_of(ext_id)
        if manifest is None:
            return []
        return [s.to_public() for s in manifest.to_specs(self._live_tools(ext_id))]

    def _live_tools(self, ext_id: str) -> list[dict[str, Any]]:
        """取该 server 的工具清单，必要时**按需启动**一次。

        会话是**进程内**的：``lumavest mcp tools <id>`` 是一个全新进程，
        ``_sessions`` 必然是空的。若只看 ``_sessions``，这条命令对任何 server
        都只会显示「未启用」—— 而 server 其实是好的，用户会误判成坏了。
        所以这里在「已启用但没有活会话」时按需拉起；拉不起来就老实返回空。
        """
        session = self._sessions.get(ext_id)
        if session is not None and session.alive:
            return session.tools
        row = next((dict(r) for r in store.list_extensions("mcp") if r["id"] == ext_id), None)
        if not row or not row.get("enabled"):
            return []
        try:
            return self._ensure(ext_id).tools
        except Exception:  # noqa: BLE001 - 起不来就当作没有工具，不该抛给 CLI
            return []

    def logs(self, ext_id: str, limit: int = 80) -> list[str]:
        log = paths.extension_logs_dir() / f"mcp-{ext_id}.log"
        if not log.exists():
            return []
        try:
            lines = paths.read_text(log).splitlines()
        except Exception:  # noqa: BLE001
            return []
        return lines[-limit:]

    # -- 注入 Agent ---------------------------------------------------------
    def register_into(self, registry: ToolRegistry) -> int:
        """把「已启用」的 MCP 工具注册进注册表。任何一个失败都不影响其它。"""
        count = 0
        for row in store.list_extensions("mcp"):
            ext_id = row["id"]
            if not row["enabled"]:
                continue
            try:
                session = self._ensure(ext_id)
                manifest = self.manifest_of(ext_id)
                if manifest is None:
                    continue
                for spec in manifest.to_specs(session.tools):
                    registry.register(spec, self._handler(ext_id, spec))
                    count += 1
            except Exception as e:  # noqa: BLE001 - 单个 server 坏掉不能拖垮整体
                store.set_extension_enabled(ext_id, True, healthy=False, error=_safe(str(e)))
        return count

    def healthy_ids(self) -> list[str]:
        return [r["id"] for r in store.list_extensions("mcp") if r["enabled"] and r["healthy"] and r["id"] in self._sessions]

    def close_all(self) -> None:
        for ext_id in list(self._sessions):
            session = self._sessions.pop(ext_id, None)
            if session is not None:
                session.close()

    # -- 内部 ---------------------------------------------------------------
    def _ensure(self, ext_id: str) -> MCPSession:
        session = self._sessions.get(ext_id)
        if session is not None and session.alive:
            return session
        if session is not None:
            # 远程会话可能 stale（_remote_ready=False）
            try:
                session.close()
            except Exception:  # noqa: BLE001
                pass
            self._sessions.pop(ext_id, None)
        manifest = self.manifest_of(ext_id)
        if manifest is None:
            raise MCPError("not_installed", ext_id)
        context = getattr(self.cfg, "context", None)
        session = MCPSession(
            manifest,
            sandbox_mode=str(getattr(context, "execution_sandbox", "policy")),
            network_mode=str(getattr(context, "execution_network", "inherit")),
        )
        session.start(timeout=self.cfg.extensions.tool_timeout_sec)
        self._sessions[ext_id] = session
        self._failures[ext_id] = 0
        return session

    def _handler(self, server_id: str, spec: ToolSpec):
        tool_name = spec.id[len(f"mcp:{server_id}."):]
        # MCP already runs in a subprocess. Never auto-retry write timeouts —
        # the side effect may have committed before the RPC deadline.
        recoverable = set(RECOVERABLE_CALL_ERRORS)
        if spec.permission == "write":
            recoverable.discard("timeout")

        def run(args: dict[str, Any], ctx: Any) -> dict[str, Any]:
            last_error: MCPError | None = None
            for attempt in range(2):
                try:
                    session = self._ensure(server_id)
                    data = session.call_tool(tool_name, args or {}, timeout=spec.timeout_sec)
                    self._failures[server_id] = 0
                    return {"data": data, "source": f"mcp:{server_id}",
                            "serverVersion": self.manifest_of(server_id).version if self.manifest_of(server_id) else "",
                            "policyDecision": session.policy_decision.to_dict()}
                except MCPError as error:
                    last_error = error
                    self._note_failure(server_id, error)
                    if error.code == "timeout" and spec.permission == "write":
                        from lumavest.tools import ToolError
                        raise ToolError(
                            "timeout",
                            f"MCP 写工具超时，副作用结果未知：{spec.id}",
                        ) from error
                    if attempt == 0 and error.code in recoverable:
                        stale = self._sessions.pop(server_id, None)
                        if stale is not None:
                            stale.close()
                        continue
                    raise
            raise last_error or MCPError("call_failed", "MCP 工具调用失败")

        return run

    def _note_failure(self, server_id: str, err: MCPError) -> None:
        n = self._failures.get(server_id, 0) + 1
        self._failures[server_id] = n
        if n < FAILURE_THRESHOLD:
            return
        session = self._sessions.pop(server_id, None)
        if session is not None:
            session.close()
        store.set_extension_enabled(server_id, True, healthy=False,
                                    error=f"连续 {n} 次失败，已降级：{err.code}")


__all__ = ["FAILURE_THRESHOLD", "MCPManager", "resolve_manifest"]
