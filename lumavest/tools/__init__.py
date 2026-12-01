"""工具内核 —— 让 Agent 能在推理中「按调用」拿数据。

三类来源共用同一个契约（``ToolSpec``），上层编排不需要知道工具从哪来：

========  ==============================================  ====================
source    含义                                            注册方式
========  ==============================================  ====================
builtin   随包内置（持仓 / 行情 / 规则 / 只读 SQL）          ``tools.builtin``
mcp       外部 MCP server 通过 JSON-RPC 暴露的工具          ``extensions.mcp``
skill     声明式技能：不新增 handler，只改编排参数            ``extensions.skills``
========  ==============================================  ====================

安全边界（红线，逐条对齐项目既有约定）
--------------------------------------
1. **默认只读**：``read`` 默认放行；``network`` 需显式开启；``write`` 默认拒绝；
   ``trade`` **全局永久禁用** —— LumaVest 禁止自动下单。
2. **工具结果永不直接进前端** —— 它只是 Agent 的推理素材，最终仍必须产出 ``WidgetSpec``。
3. **参数只存摘要** —— 审计表里写 ``sha256(args)``，绝不存原文，防密钥/敏感参数入库。
4. **结果脱敏** —— 递归扫键名（api_key/token/secret…）与内容模式（``sk-``/``Bearer``），命中即打码。
5. **失败必须显式** —— 返回结构化错误，Agent 应声明「数据不可用」，**禁止伪造结果**。
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any, Callable

Handler = Callable[[dict[str, Any], "ToolContext"], Any]


# ---------------------------------------------------------------------------
# 权限
# ---------------------------------------------------------------------------
#: 数值越大越危险。``trade`` 刻意不在表内 —— 它永不被放行。
PERMISSION_LEVEL: dict[str, int] = {"read": 0, "network": 1, "write": 2}
TRADE_PERMISSION = "trade"

DEFAULT_MAX_PERMISSION = "network"


class ToolError(RuntimeError):
    """工具调用失败。``code`` 会结构化回传给 Agent 供其调整策略。"""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------
_SECRET_KEY_HINTS = (
    "api_key", "apikey", "api-key", "token", "secret", "password", "passwd",
    "authorization", "cookie", "session", "private_key", "access_key",
)
_SECRET_VALUE_PATTERNS = ("sk-", "Bearer ", "api_key=", "token=", "ghp_", "AKIA", "xoxb-")


def sanitize(value: Any, _depth: int = 0) -> Any:
    """递归脱敏：键名命中即整体打码，字符串内容命中模式则截断替换。"""
    if _depth > 8:
        return "[truncated]"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            key = str(k).lower()
            if any(h in key for h in _SECRET_KEY_HINTS):
                out[k] = "***"
            else:
                out[k] = sanitize(v, _depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [sanitize(v, _depth + 1) for v in value[:500]]
    if isinstance(value, str):
        s = value
        for pat in _SECRET_VALUE_PATTERNS:
            if pat in s:
                s = s.split(pat)[0] + "[REDACTED]"
        return s
    return value


def args_digest(args: dict[str, Any]) -> str:
    """参数摘要 —— 审计表只存这个，永不存原文。"""
    try:
        blob = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:  # noqa: BLE001 - 兜底，绝不因摘要失败阻断调用
        blob = repr(args)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


# ---------------------------------------------------------------------------
# 契约
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolSpec:
    """统一工具契约。三类来源（builtin / mcp / skill）共用同一种结构。"""

    id: str                                  # 全局唯一，带命名空间：mcp:server.tool
    source: str                              # builtin | mcp | skill
    name: str                                # 人类可读名
    description: str                         # 给 LLM 看的能力描述
    parameters: dict[str, Any] = field(default_factory=dict)
    permission: str = "read"                 # read | network | write | trade
    server_id: str = ""                      # source=mcp 时的 server id
    requires_confirm: bool = False
    timeout_sec: int = 20
    version: str = ""                        # 来源版本（MCP manifest / builtin）
    #: cooperative = ThreadPool stop-wait only; process = handler/subprocess hard-stops.
    #: Empty derives from ``source`` (mcp → process).
    timeout_mode: str = ""

    def openai_name(self) -> str:
        """LLM 侧函数名 —— 仅允许 [A-Za-z0-9_-]，故把 ``:`` ``.`` 归一为 ``_``。"""
        return re.sub(r"[^A-Za-z0-9_-]", "_", self.id)

    def to_openai_tool(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.openai_name(),
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }

    def to_public(self) -> dict[str, Any]:
        """给前端/CLI 展示（不含任何敏感信息）。"""
        return {
            "id": self.id, "source": self.source, "name": self.name,
            "description": self.description, "permission": self.permission,
            "serverId": self.server_id, "requiresConfirm": self.requires_confirm,
            "timeoutSec": self.timeout_sec, "openaiName": self.openai_name(),
            "timeoutMode": resolved_timeout_mode(self),
        }


@dataclass
class ToolContext:
    """一次调用的上下文 —— 谁在什么 run 里调的。"""

    run_id: str = ""
    agent: str = ""
    market: str = ""
    session_id: str = ""
    confirmed: set[str] = field(default_factory=set)
    max_permission: str = DEFAULT_MAX_PERMISSION
    audit: bool = True
    #: 角色级 allowlist。``None`` = 不限制；非空集合 = 只允许这些工具 id。
    #: 这一层专防「模型幻觉出别的角色才有的工具名」然后被真的执行。
    allow: set[str] | None = None
    #: 当前装配好的注册表。行情类内建工具靠它复用**已启动的 MCP 会话**
    #: 去调用用户自建行情源，避免每次取价都重起子进程。
    registry: Any = None
    events: list[dict[str, Any]] = field(default_factory=list)   # 供编排层转 SSE

    def confirm(self, tool_id: str) -> None:
        self.confirmed.add(tool_id)


#: 轻量 JSON Schema 类型表
_TYPE_MAP: dict[str, Any] = {
    "string": str, "number": (int, float), "integer": int,
    "boolean": bool, "array": list, "object": dict,
}


def validate_args(schema: dict[str, Any] | None, args: dict[str, Any]) -> str | None:
    """极简参数校验：只查 required / type / enum。返回问题描述或 None。"""
    if not isinstance(args, dict):
        return "参数必须是 JSON 对象"
    if not schema:
        return None
    for req in schema.get("required", []):
        if req not in args:
            return f"缺少必填参数：{req}"
    props = schema.get("properties") or {}
    for k, v in args.items():
        piece = props.get(k)
        if not isinstance(piece, dict) or v is None:
            continue
        want = piece.get("type")
        py = _TYPE_MAP.get(want)
        if py and not isinstance(v, py) and not (want == "number" and isinstance(v, int)):
            return f"参数 {k} 类型应为 {want}"
        choices = piece.get("enum")
        if choices and v not in choices:
            return f"参数 {k} 必须是 {choices} 之一"
    return None


# ---------------------------------------------------------------------------
# 注册表
# ---------------------------------------------------------------------------
class ToolRegistry:
    """三类 Provider 的唯一出口。Agent 只看到自己 allowlist 内的工具。"""

    def __init__(self, *, max_permission: str = DEFAULT_MAX_PERMISSION) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, Handler] = {}
        self._index: dict[str, str] = {}          # openai_name → tool_id
        self.max_permission = max_permission

    # -- 注册 ---------------------------------------------------------------
    def register(self, spec: ToolSpec, handler: Handler) -> None:
        name = spec.openai_name()
        existed = self._index.get(name)
        if existed and existed != spec.id:
            raise ToolError("tool_name_conflict", f"{name} 已被 {existed} 占用")
        self._specs[spec.id] = spec
        self._handlers[spec.id] = handler
        self._index[name] = spec.id

    def register_many(self, items: list[tuple[ToolSpec, Handler]]) -> None:
        for spec, handler in items:
            self.register(spec, handler)

    def unregister(self, tool_id: str) -> None:
        spec = self._specs.pop(tool_id, None)
        self._handlers.pop(tool_id, None)
        if spec:
            self._index.pop(spec.openai_name(), None)

    # -- 查询 ---------------------------------------------------------------
    def get(self, tool_id: str) -> ToolSpec | None:
        return self._specs.get(tool_id)

    def resolve(self, openai_name: str) -> ToolSpec | None:
        tool_id = self._index.get(openai_name)
        return self._specs.get(tool_id) if tool_id else None

    def _allowed(self, spec: ToolSpec, max_permission: str | None = None) -> bool:
        if spec.permission == TRADE_PERMISSION:
            return False                     # 永久禁用
        ceiling = max_permission or self.max_permission
        return PERMISSION_LEVEL.get(spec.permission, 99) <= PERMISSION_LEVEL.get(ceiling, 0)

    def collect(self, allow: list[str] | None = None, *, max_permission: str | None = None) -> list[ToolSpec]:
        """按 allowlist + 权限上限过滤，产出可交给 LLM 的工具清单。

        ``allow`` 为空表示「全部放行（仍受权限上限约束）」；非空时**严格**只取列出的 id。
        """
        if allow is not None and not allow:
            return []
        out = []
        for spec in self._specs.values():
            if allow and spec.id not in allow:
                continue
            if not self._allowed(spec, max_permission) and not (
                spec.requires_confirm and spec.permission == "write"
            ):
                continue
            out.append(spec)
        return sorted(out, key=lambda s: s.id)

    def to_openai_tools(self, allow: list[str] | None = None, *, max_permission: str | None = None) -> list[dict[str, Any]]:
        return [s.to_openai_tool() for s in self.collect(allow, max_permission=max_permission)]

    def describe(self, allow: list[str] | None = None, *, max_permission: str | None = None) -> list[dict[str, Any]]:
        return [s.to_public() for s in self.collect(allow, max_permission=max_permission)]

    def all_specs(self) -> list[ToolSpec]:
        return sorted(self._specs.values(), key=lambda s: s.id)

    # -- 调用 ---------------------------------------------------------------
    def invoke(self, openai_name: str, args: dict[str, Any], *, ctx: ToolContext | None = None) -> dict[str, Any]:
        """唯一调用管线：白名单 → 权限门 → schema 校验 → 执行(超时) → 审计 → 脱敏。"""
        ctx = ctx or ToolContext()
        spec = self.resolve(openai_name)
        if spec is None:
            return _err("tool_not_allowed", f"未注册或不在白名单：{openai_name}")

        # 角色级 allowlist：模型可能幻觉出「别的角色才有的工具名」，必须挡在这里
        if ctx.allow is not None and spec.id not in ctx.allow:
            self._audit(ctx, spec, args, status="denied", ms=0, source="")
            return _err("tool_not_allowed", f"该工具不在当前角色的允许清单内：{spec.id}")

        permission_allowed = self._allowed(spec, ctx.max_permission)
        approval_pending = spec.requires_confirm and spec.permission == "write" \
            and spec.id not in ctx.confirmed
        if not permission_allowed and not approval_pending:
            self._audit(ctx, spec, args, status="denied", ms=0, source="")
            return _err("permission_denied", f"权限不足：{spec.permission}")

        if spec.requires_confirm and spec.id not in ctx.confirmed:
            self._audit(ctx, spec, args, status="denied", ms=0, source="")
            return _err("need_confirm", f"该工具需要用户显式确认：{spec.id}")

        problem = validate_args(spec.parameters, args if isinstance(args, dict) else {})
        if problem:
            self._audit(ctx, spec, args, status="error", ms=0, source="")
            return _err("invalid_args", problem)

        handler = self._handlers.get(spec.id)
        if handler is None:
            return _err("tool_not_allowed", f"工具无实现：{spec.id}")

        started = time.perf_counter()
        mode = resolved_timeout_mode(spec)
        try:
            # MCP/subprocess tools already hard-stop their own child; do not wrap
            # them in a cooperative ThreadPool that cannot kill the worker.
            # Cooperative timeouts only stop waiting — side-effecting tools must
            # surface unknown-outcome instead of a clean failure that can retry.
            if mode == "process":
                raw = handler(args, ctx)
            else:
                raw = _call_with_timeout(handler, args, ctx, spec.timeout_sec)
        except FutureTimeout:
            ms = int((time.perf_counter() - started) * 1000)
            self._audit(ctx, spec, args, status="timeout", ms=ms, source="")
            if _is_side_effecting(spec):
                return _unknown_timeout(spec, mode=mode, ms=ms)
            return {
                **_err("timeout", f"工具超时（>{spec.timeout_sec}s）：{spec.id}"),
                "timeoutMode": mode,
                "safeToRetry": True,
            }
        except ToolError as e:
            ms = int((time.perf_counter() - started) * 1000)
            self._audit(ctx, spec, args, status="error" if e.code != "timeout" else "timeout",
                        ms=ms, source="")
            if e.code == "timeout" and _is_side_effecting(spec):
                # Even after a hard process kill, a write may have partially
                # committed — surface unknown-outcome and never auto-retry.
                return _unknown_timeout(spec, mode=mode, ms=ms, message=e.message)
            return _err(e.code, e.message)
        except Exception as e:  # noqa: BLE001 - 任何异常都必须转结构化错误，不许炸整个 run
            ms = int((time.perf_counter() - started) * 1000)
            self._audit(ctx, spec, args, status="error", ms=ms, source="")
            return _err("tool_error", f"{type(e).__name__}: {e}")

        ms = int((time.perf_counter() - started) * 1000)
        data, source = _split_meta(raw)
        self._audit(ctx, spec, args, status="ok", ms=ms, source=source)
        return _ok(data, tool=spec.id, ms=ms, source=source)

    def invoke_by_id(self, tool_id: str, args: dict[str, Any], *, ctx: ToolContext | None = None) -> dict[str, Any]:
        spec = self.get(tool_id)
        if spec is None:
            return _err("tool_not_allowed", f"未注册：{tool_id}")
        return self.invoke(spec.openai_name(), args, ctx=ctx)

    # -- 内部 ---------------------------------------------------------------
    def _audit(self, ctx: ToolContext, spec: ToolSpec, args: dict[str, Any],
               *, status: str, ms: int, source: str) -> None:
        if not ctx.audit:
            return
        try:
            from lumavest.db import store
            store.record_tool_audit(
                run_id=ctx.run_id, agent=ctx.agent, source=spec.source, tool_id=spec.id,
                args_digest=args_digest(args if isinstance(args, dict) else {}),
                status=status, ms=ms, result_source=source,
            )
        except Exception:  # noqa: BLE001 - 审计失败不能影响调用
            pass


# ---------------------------------------------------------------------------
# 结果封装
# ---------------------------------------------------------------------------
def _ok(data: Any, *, tool: str, ms: int, source: str) -> dict[str, Any]:
    return {"ok": True, "data": sanitize(data), "_meta": {"tool": tool, "ms": ms, "source": source}}


def _err(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": code, "message": message}


def resolved_timeout_mode(spec: ToolSpec) -> str:
    """Return ``process`` or ``cooperative`` timeout semantics for a tool."""
    explicit = str(spec.timeout_mode or "").strip().lower()
    if explicit in {"process", "cooperative"}:
        return explicit
    if spec.source == "mcp":
        return "process"
    return "cooperative"


def _is_side_effecting(spec: ToolSpec) -> bool:
    """Write tools are non-idempotent; timeout must not auto-retry as a clean fail."""
    return spec.permission == "write"


def _unknown_timeout(spec: ToolSpec, *, mode: str, ms: int,
                     message: str | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "error": "tool_execution_unknown",
        "message": message or (
            f"工具超时（>{spec.timeout_sec}s），副作用结果未知，禁止自动重试：{spec.id}"
        ),
        "timeoutMode": mode,
        "outcome": "unknown",
        "safeToRetry": False,
        "_meta": {"tool": spec.id, "ms": ms, "source": ""},
    }


def _split_meta(raw: Any) -> tuple[Any, str]:
    """handler 可返回 ``{"data": ..., "source": ...}`` 以显式声明数据来源。"""
    if isinstance(raw, dict) and "data" in raw and "source" in raw and len(raw) <= 3:
        return raw["data"], str(raw.get("source") or "")
    if isinstance(raw, dict):
        return raw, str(raw.get("source") or "")
    return raw, ""


def _call_with_timeout(fn: Handler, args: dict[str, Any], ctx: ToolContext, timeout: int) -> Any:
    """Cooperative thread timeout: stops waiting only; the worker may keep running."""
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tool")
    try:
        future = pool.submit(fn, args, ctx)
        return future.result(timeout=max(1, int(timeout)))
    finally:
        # Python threads cannot be hard-killed; callers must treat side-effecting
        # timeouts as unknown-outcome rather than clean failures.
        pool.shutdown(wait=False)


# ---------------------------------------------------------------------------
# 默认装配
# ---------------------------------------------------------------------------
def default_registry(*, max_permission: str = DEFAULT_MAX_PERMISSION) -> ToolRegistry:
    """只装内建工具 —— 不读配置、不启子进程，供离线/测试与非扩展场景使用。"""
    from lumavest.tools import builtin
    reg = ToolRegistry(max_permission=max_permission)
    builtin.register_all(reg)
    return reg


__all__ = [
    "DEFAULT_MAX_PERMISSION",
    "PERMISSION_LEVEL",
    "TRADE_PERMISSION",
    "Handler",
    "ToolContext",
    "ToolError",
    "ToolRegistry",
    "ToolSpec",
    "args_digest",
    "default_registry",
    "resolved_timeout_mode",
    "sanitize",
    "validate_args",
]
