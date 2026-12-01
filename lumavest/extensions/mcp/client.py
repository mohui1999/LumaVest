"""MCP 客户端 —— 本地 stdio + 远程 Streamable HTTP / 遗留 SSE。

为什么自研而不是直接用官方 ``mcp`` SDK
---------------------------------------
* **零新依赖**：stdio 只靠标准库；远程复用已有 ``httpx``。
* **可控**：超时、进程回收、环境隔离、凭据注入都能精确控制。
* 协议面很小（``initialize`` / ``tools/list`` / ``tools/call`` + 通知）。

隔离要点（stdio）
----------------
1. **环境不继承**：只注入 manifest 声明的键 + 最小运行变量。
2. **HOME 指向沙箱目录**：子进程读不到 ``config/credentials.toml``。
3. **cwd 固定为安装目录**。

远程要点（http / sse）
----------------------
1. 请求头键名在 manifest，值在 ``credentials.toml`` 的 ``headers`` 表。
2. ``http`` = Streamable HTTP（单端点 POST，可返回 JSON 或 SSE）。
3. ``sse`` = 遗留 HTTP+SSE（GET 拿 endpoint 事件，再 POST 消息）。
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from lumavest import paths
from lumavest.extensions.mcp.manifest import MCPManifest, env_values, header_values
from lumavest.policy import PolicyDecision
from lumavest.tools.native_sandbox import NativeSandboxUnavailable, prepare_command
from lumavest.tools.process_policy import ProcessExecutionPolicy

PROTOCOL_VERSION = "2024-11-05"
HTTP_PROTOCOL_VERSION = "2025-03-26"
CLIENT_INFO = {"name": "lumavest", "version": "0.1.0"}


class MCPError(RuntimeError):
    """MCP 交互失败（已脱敏）。"""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code
        self.message = message or code


def _sandbox_env(server_id: str) -> dict[str, str]:
    """构造子进程环境：白名单继承 + 凭据注入。"""
    passthrough = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "COMSPEC", "PATHEXT")
    env: dict[str, str] = {k: os.environ[k] for k in passthrough if os.environ.get(k)}
    env.update({
        "HOME": str(paths.extension_cache_dir() / "home" / server_id),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUNBUFFERED": "1",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "NO_PROXY": "127.0.0.1,localhost",
    })
    env.update(env_values(server_id))
    home = Path(env["HOME"])
    home.mkdir(parents=True, exist_ok=True)
    return env


def _flatten_content(result: Any) -> Any:
    """把 ``tools/call`` 的 content 数组压成可读结构；text 是 JSON 就解析出来。"""
    if not isinstance(result, dict):
        return result
    content = result.get("content")
    if isinstance(content, list):
        texts: list[str] = []
        for piece in content:
            if isinstance(piece, dict):
                if piece.get("type") == "text":
                    texts.append(str(piece.get("text") or ""))
                else:
                    texts.append(json.dumps(piece, ensure_ascii=False, default=str))
            else:
                texts.append(str(piece))
        joined = "\n".join(t for t in texts if t)
        try:
            return json.loads(joined)
        except (json.JSONDecodeError, ValueError):
            out: dict[str, Any] = {"text": joined}
            if result.get("isError"):
                out["isError"] = True
            return out
    if isinstance(content, dict):
        return content
    return result


def _parse_sse_blocks(text: str) -> list[dict[str, str]]:
    """把 SSE 文本切成事件块（event/data/id）。"""
    blocks: list[dict[str, str]] = []
    current: dict[str, str] = {"event": "message", "data": ""}
    for raw_line in text.splitlines():
        line = raw_line.rstrip("\r")
        if line == "":
            if current.get("data"):
                blocks.append(current)
            current = {"event": "message", "data": ""}
            continue
        if line.startswith(":"):
            continue
        if line.startswith("event:"):
            current["event"] = line[6:].strip() or "message"
        elif line.startswith("data:"):
            chunk = line[5:].lstrip()
            current["data"] = f"{current['data']}\n{chunk}" if current["data"] else chunk
        elif line.startswith("id:"):
            current["id"] = line[3:].strip()
    if current.get("data"):
        blocks.append(current)
    return blocks


def _json_from_sse(text: str) -> Any:
    """从 SSE 流里取出与 JSON-RPC 响应相关的 result；忽略通知。"""
    last_error: dict[str, Any] | None = None
    for block in _parse_sse_blocks(text):
        data = block.get("data") or ""
        if not data.strip():
            continue
        try:
            msg = json.loads(data)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        if "error" in msg:
            last_error = msg.get("error") if isinstance(msg.get("error"), dict) else {"message": str(msg.get("error"))}
            continue
        if "result" in msg:
            return msg.get("result")
    if last_error is not None:
        raise MCPError(
            str(last_error.get("code") or "rpc_error"),
            _safe(str(last_error.get("message") or "MCP 返回错误")),
        )
    raise MCPError("empty_response", "远程 MCP 未返回 JSON-RPC result")


class MCPSession:
    """一个已启动的 MCP server 会话（本地子进程或远程 HTTP）。"""

    def __init__(self, manifest: MCPManifest, *, log_path: Path | None = None,
                 sandbox_mode: str = "policy", network_mode: str = "inherit") -> None:
        self.manifest = manifest
        self.log_path = log_path
        self.sandbox_mode = sandbox_mode
        self.network_mode = network_mode
        credential_access = bool(manifest.env or manifest.headers)
        self.policy_decision: PolicyDecision = ProcessExecutionPolicy(
            Path.cwd(), sandbox_mode=sandbox_mode,
            network_mode=network_mode,
        ).evaluate(
            requested_permission="network",
            credential_access=credential_access,
            credential_source="manifest" if credential_access else "none",
        )
        self.tools: list[dict[str, Any]] = []
        self.server_info: dict[str, Any] = {}
        self._proc: subprocess.Popen[str] | None = None
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._lock = threading.Lock()
        self._next_id = 0
        self._prepared_cleanup = None
        self._http: httpx.Client | None = None
        self._remote_ready = False
        self._session_id = ""
        self._message_url = ""
        self._sse_thread: threading.Thread | None = None
        self._sse_stop = threading.Event()
        self._pending: dict[int, queue.Queue[Any]] = {}

    # -- 生命周期 -----------------------------------------------------------
    @property
    def alive(self) -> bool:
        if self.manifest.is_remote:
            return self._remote_ready and self._http is not None
        return self._proc is not None and self._proc.poll() is None

    def start(self, *, timeout: int | None = None) -> None:
        if not self.policy_decision.allowed:
            raise MCPError("policy_denied", self.policy_decision.reason)
        wait = timeout or self.manifest.timeout_sec
        if self.manifest.transport == "stdio":
            self._start_stdio(wait)
        elif self.manifest.transport == "http":
            self._start_http(wait)
        elif self.manifest.transport == "sse":
            self._start_sse(wait)
        else:
            raise MCPError(
                "unsupported_transport",
                f"不支持的传输：{self.manifest.transport}",
            )

    def _start_stdio(self, wait: int) -> None:
        cwd = paths.mcp_dir(self.manifest.id)
        cmd = [self.manifest.command, *self.manifest.args]
        argv = cmd
        if self.sandbox_mode == "native":
            try:
                prepared = prepare_command(
                    cmd, workspace_root=str(cwd), network_mode=self.network_mode,
                )
            except NativeSandboxUnavailable as exc:
                raise MCPError("sandbox_unavailable", str(exc)) from exc
            argv = prepared.argv
            self._prepared_cleanup = prepared.cleanup

        try:
            self._proc = subprocess.Popen(  # noqa: S603 - command 来自用户 manifest
                argv,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                cwd=str(cwd), env=_sandbox_env(self.manifest.id),
                text=True, encoding="utf-8", errors="replace", bufsize=1,
            )
        except FileNotFoundError as e:
            self._cleanup_prepared()
            raise MCPError("command_not_found", f"找不到可执行文件：{cmd[0]}") from e
        except OSError as e:
            self._cleanup_prepared()
            raise MCPError("spawn_failed", f"启动失败：{e}") from e

        threading.Thread(target=self._pump_stdout, daemon=True, name="mcp-out").start()
        threading.Thread(target=self._pump_stderr, daemon=True, name="mcp-err").start()

        self.server_info = self._initialize_stdio(wait)
        self.tools = self._list_tools_stdio(wait)

    def _auth_headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            "MCP-Protocol-Version": HTTP_PROTOCOL_VERSION,
        }
        headers.update(header_values(self.manifest.id))
        # 兼容：有些用户把 token 写在 env.MCP_AUTH_TOKEN
        env = env_values(self.manifest.id)
        if "Authorization" not in headers:
            token = env.get("MCP_AUTH_TOKEN") or env.get("API_TOKEN") or env.get("TOKEN")
            if token:
                if not token.lower().startswith("bearer "):
                    token = f"Bearer {token}"
                headers["Authorization"] = token
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        return headers

    def _open_http_client(self, wait: int) -> httpx.Client:
        return httpx.Client(
            timeout=httpx.Timeout(wait, connect=min(15, wait)),
            follow_redirects=True,
            headers=self._auth_headers(),
        )

    def _start_http(self, wait: int) -> None:
        self._http = self._open_http_client(wait)
        self._message_url = self.manifest.url
        try:
            result = self._http_request(
                "initialize",
                {
                    "protocolVersion": HTTP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": CLIENT_INFO,
                },
                wait,
            )
            self._http_notify("notifications/initialized", {})
            self.server_info = result if isinstance(result, dict) else {}
            tools_res = self._http_request("tools/list", {}, wait)
            tools = (tools_res or {}).get("tools") if isinstance(tools_res, dict) else None
            self.tools = [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []
            self._remote_ready = True
        except Exception:
            self.close()
            raise

    def _start_sse(self, wait: int) -> None:
        self._http = self._open_http_client(wait)
        self._sse_stop.clear()
        endpoint = self._discover_sse_endpoint(wait)
        self._message_url = endpoint
        self._sse_thread = threading.Thread(
            target=self._pump_sse_events, daemon=True, name="mcp-sse",
        )
        self._sse_thread.start()
        try:
            result = self._sse_request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": CLIENT_INFO,
                },
                wait,
            )
            self._sse_notify("notifications/initialized", {})
            self.server_info = result if isinstance(result, dict) else {}
            tools_res = self._sse_request("tools/list", {}, wait)
            tools = (tools_res or {}).get("tools") if isinstance(tools_res, dict) else None
            self.tools = [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []
            self._remote_ready = True
        except Exception:
            self.close()
            raise

    def _discover_sse_endpoint(self, wait: int) -> str:
        assert self._http is not None
        try:
            with self._http.stream(
                "GET", self.manifest.url,
                headers={**self._auth_headers(), "Accept": "text/event-stream"},
                timeout=wait,
            ) as response:
                if response.status_code >= 400:
                    raise MCPError(
                        "http_error",
                        f"SSE 握手失败 HTTP {response.status_code}",
                    )
                deadline = time.monotonic() + max(1, int(wait))
                buf = ""
                for chunk in response.iter_text():
                    if time.monotonic() > deadline:
                        break
                    buf += chunk
                    for block in _parse_sse_blocks(buf):
                        if block.get("event") == "endpoint" and block.get("data"):
                            return self._resolve_endpoint(block["data"].strip())
                    # 只保留最后一个不完整块
                    if "\n\n" in buf:
                        buf = buf.rsplit("\n\n", 1)[-1]
        except MCPError:
            raise
        except httpx.HTTPError as exc:
            raise MCPError("network_error", _safe(str(exc))) from exc
        raise MCPError("sse_endpoint_missing", "遗留 SSE 传输未收到 endpoint 事件")

    def _resolve_endpoint(self, endpoint: str) -> str:
        if endpoint.startswith("http://") or endpoint.startswith("https://"):
            return endpoint
        base = self.manifest.url
        return urljoin(base if base.endswith("/") else base + "/", endpoint.lstrip("/"))

    def _cleanup_prepared(self) -> None:
        cleanup = self._prepared_cleanup
        self._prepared_cleanup = None
        if callable(cleanup):
            cleanup()

    def close(self) -> None:
        self._remote_ready = False
        self._sse_stop.set()
        http = self._http
        self._http = None
        if http is not None:
            try:
                http.close()
            except Exception:  # noqa: BLE001
                pass

        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
            self._flush_log()
        self._cleanup_prepared()
        for q in list(self._pending.values()):
            try:
                q.put_nowait(MCPError("closed", "会话已关闭"))
            except Exception:  # noqa: BLE001
                pass
        self._pending.clear()

    def restart(self, *, timeout: int | None = None) -> None:
        self.close()
        self.start(timeout=timeout)

    # -- 协议（stdio） ------------------------------------------------------
    def _initialize_stdio(self, timeout: int) -> dict[str, Any]:
        res = self._stdio_request("initialize", {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": CLIENT_INFO,
        }, timeout)
        self._stdio_notify("notifications/initialized", {})
        return res if isinstance(res, dict) else {}

    def _list_tools_stdio(self, timeout: int) -> list[dict[str, Any]]:
        res = self._stdio_request("tools/list", {}, timeout)
        tools = (res or {}).get("tools") if isinstance(res, dict) else None
        return [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []

    def call_tool(self, name: str, arguments: dict[str, Any], *, timeout: int | None = None) -> Any:
        wait = timeout or self.manifest.timeout_sec
        if self.manifest.transport == "stdio":
            res = self._stdio_request("tools/call", {"name": name, "arguments": arguments or {}}, wait)
        elif self.manifest.transport == "http":
            res = self._http_request("tools/call", {"name": name, "arguments": arguments or {}}, wait)
        else:
            res = self._sse_request("tools/call", {"name": name, "arguments": arguments or {}}, wait)
        return _flatten_content(res)

    # -- stdio 内部 ---------------------------------------------------------
    def _pump_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            self._queue.put(None)
            return
        try:
            for line in proc.stdout:
                self._queue.put(line)
        finally:
            self._queue.put(None)

    def _pump_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        try:
            for line in proc.stderr:
                if len(self._stderr) < 200:
                    self._stderr.append(line.rstrip("\n"))
        except (ValueError, OSError):
            pass

    def _flush_log(self) -> None:
        if not self._stderr:
            return
        try:
            log = paths.extension_logs_dir() / f"mcp-{self.manifest.id}.log"
            body = "\n".join(self._stderr[-200:])
            paths.write_text(log, (_read(log) + body + "\n")[-200_000:])
        except Exception:  # noqa: BLE001 - 写日志失败无所谓
            pass
        self._stderr = []

    def _stdio_send(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.poll() is not None:
            raise MCPError("not_running", f"MCP server 未运行：{self.manifest.id}")
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError, ValueError) as e:
            raise MCPError("pipe_closed", f"与 MCP server 的管道已关闭：{e}") from e

    def _stdio_notify(self, method: str, params: dict[str, Any]) -> None:
        self._stdio_send({"jsonrpc": "2.0", "method": method, "params": params})

    def _stdio_request(self, method: str, params: dict[str, Any], timeout: int) -> Any:
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            self._stdio_send({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})

            deadline = time.monotonic() + max(1, int(timeout))
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise MCPError("timeout", f"{method} 超时（>{timeout}s）")
                try:
                    line = self._queue.get(timeout=remaining)
                except queue.Empty:
                    raise MCPError("timeout", f"{method} 超时（>{timeout}s）") from None
                if line is None:
                    raise MCPError("server_exited",
                                   f"MCP server 已退出（{self.manifest.id}）"
                                   + (f"：{self._stderr[-1]}" if self._stderr else ""))
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict) or msg.get("id") != req_id:
                    continue
                if "error" in msg:
                    err = msg.get("error") or {}
                    raise MCPError(str(err.get("code") or "rpc_error"),
                                   _safe(str(err.get("message") or "MCP 返回错误")))
                return msg.get("result")

    # -- Streamable HTTP ----------------------------------------------------
    def _http_notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._http is not None
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        try:
            response = self._http.post(
                self._message_url or self.manifest.url,
                content=json.dumps(payload),
                headers=self._auth_headers(),
            )
        except httpx.HTTPError as exc:
            raise MCPError("network_error", _safe(str(exc))) from exc
        if response.status_code not in (200, 202, 204):
            raise MCPError("http_error", f"通知失败 HTTP {response.status_code}")

    def _http_request(self, method: str, params: dict[str, Any], timeout: int) -> Any:
        assert self._http is not None
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            try:
                response = self._http.post(
                    self._message_url or self.manifest.url,
                    content=json.dumps(payload),
                    headers=self._auth_headers(),
                    timeout=timeout,
                )
            except httpx.TimeoutException as exc:
                raise MCPError("timeout", f"{method} 超时（>{timeout}s）") from exc
            except httpx.HTTPError as exc:
                raise MCPError("network_error", _safe(str(exc))) from exc

            session_id = response.headers.get("mcp-session-id") or response.headers.get("Mcp-Session-Id")
            if session_id:
                self._session_id = session_id

            if response.status_code >= 400:
                raise MCPError(
                    "http_error",
                    _safe(f"HTTP {response.status_code}: {response.text[:200]}"),
                )

            content_type = (response.headers.get("content-type") or "").lower()
            body = response.text or ""
            if "text/event-stream" in content_type:
                return _json_from_sse(body)

            if not body.strip():
                if response.status_code in (202, 204):
                    return {}
                raise MCPError("empty_response", f"{method} 返回空响应")

            try:
                msg = response.json()
            except ValueError as exc:
                raise MCPError("bad_json", _safe(f"响应不是 JSON：{body[:120]}")) from exc

            if not isinstance(msg, dict):
                raise MCPError("bad_json", "远程 MCP 响应格式错误")
            if "error" in msg:
                err = msg.get("error") or {}
                raise MCPError(
                    str(err.get("code") or "rpc_error"),
                    _safe(str(err.get("message") or "MCP 返回错误")),
                )
            if msg.get("id") not in (None, req_id):
                # 宽松：部分实现不回显 id
                pass
            return msg.get("result")

    # -- 遗留 SSE -----------------------------------------------------------
    def _pump_sse_events(self) -> None:
        """后台维持 SSE，把带 id 的 JSON-RPC 响应分发给等待队列。"""
        assert self._http is not None
        url = self.manifest.url
        while not self._sse_stop.is_set():
            try:
                with self._http.stream(
                    "GET", url,
                    headers={**self._auth_headers(), "Accept": "text/event-stream"},
                    timeout=None,
                ) as response:
                    if response.status_code >= 400:
                        time.sleep(1)
                        continue
                    buf = ""
                    for chunk in response.iter_text():
                        if self._sse_stop.is_set():
                            return
                        buf += chunk
                        while "\n\n" in buf:
                            raw, buf = buf.split("\n\n", 1)
                            for block in _parse_sse_blocks(raw + "\n\n"):
                                self._dispatch_sse_block(block)
            except Exception:  # noqa: BLE001 - 后台泵失败后短暂重试
                if self._sse_stop.is_set():
                    return
                time.sleep(1)

    def _dispatch_sse_block(self, block: dict[str, str]) -> None:
        data = block.get("data") or ""
        if not data.strip():
            return
        if block.get("event") == "endpoint":
            try:
                self._message_url = self._resolve_endpoint(data.strip())
            except Exception:  # noqa: BLE001
                pass
            return
        try:
            msg = json.loads(data)
        except json.JSONDecodeError:
            return
        if not isinstance(msg, dict):
            return
        req_id = msg.get("id")
        if req_id is None:
            return
        try:
            key = int(req_id)
        except (TypeError, ValueError):
            return
        waiter = self._pending.get(key)
        if waiter is None:
            return
        if "error" in msg:
            err = msg.get("error") or {}
            waiter.put(MCPError(
                str(err.get("code") or "rpc_error"),
                _safe(str(err.get("message") or "MCP 返回错误")),
            ))
        else:
            waiter.put(msg.get("result"))

    def _sse_notify(self, method: str, params: dict[str, Any]) -> None:
        assert self._http is not None
        if not self._message_url:
            raise MCPError("not_running", "SSE message endpoint 尚未就绪")
        payload = {"jsonrpc": "2.0", "method": method, "params": params}
        try:
            response = self._http.post(
                self._message_url,
                content=json.dumps(payload),
                headers=self._auth_headers(),
            )
        except httpx.HTTPError as exc:
            raise MCPError("network_error", _safe(str(exc))) from exc
        if response.status_code >= 400:
            raise MCPError("http_error", f"通知失败 HTTP {response.status_code}")

    def _sse_request(self, method: str, params: dict[str, Any], timeout: int) -> Any:
        assert self._http is not None
        if not self._message_url:
            raise MCPError("not_running", "SSE message endpoint 尚未就绪")
        with self._lock:
            self._next_id += 1
            req_id = self._next_id
            waiter: queue.Queue[Any] = queue.Queue(maxsize=1)
            self._pending[req_id] = waiter
            payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            try:
                response = self._http.post(
                    self._message_url,
                    content=json.dumps(payload),
                    headers=self._auth_headers(),
                    timeout=timeout,
                )
            except httpx.TimeoutException as exc:
                self._pending.pop(req_id, None)
                raise MCPError("timeout", f"{method} 超时（>{timeout}s）") from exc
            except httpx.HTTPError as exc:
                self._pending.pop(req_id, None)
                raise MCPError("network_error", _safe(str(exc))) from exc

            # 有的实现把结果直接放在 POST 响应里
            content_type = (response.headers.get("content-type") or "").lower()
            if response.status_code < 400 and response.text:
                if "application/json" in content_type:
                    try:
                        msg = response.json()
                        if isinstance(msg, dict) and ("result" in msg or "error" in msg):
                            self._pending.pop(req_id, None)
                            if "error" in msg:
                                err = msg.get("error") or {}
                                raise MCPError(
                                    str(err.get("code") or "rpc_error"),
                                    _safe(str(err.get("message") or "MCP 返回错误")),
                                )
                            return msg.get("result")
                    except MCPError:
                        raise
                    except Exception:  # noqa: BLE001
                        pass
                elif "text/event-stream" in content_type:
                    self._pending.pop(req_id, None)
                    return _json_from_sse(response.text)

            if response.status_code >= 400:
                self._pending.pop(req_id, None)
                raise MCPError(
                    "http_error",
                    _safe(f"HTTP {response.status_code}: {response.text[:200]}"),
                )

            try:
                result = waiter.get(timeout=max(1, int(timeout)))
            except queue.Empty as exc:
                self._pending.pop(req_id, None)
                raise MCPError("timeout", f"{method} 超时（>{timeout}s）") from exc
            finally:
                self._pending.pop(req_id, None)

            if isinstance(result, MCPError):
                raise result
            return result


def _read(path: Path) -> str:
    try:
        return paths.read_text(path)
    except Exception:  # noqa: BLE001
        return ""


def _safe(text: str, limit: int = 300) -> str:
    """错误信息脱敏，防止 server 把密钥回显出来。"""
    for pat in ("sk-", "Bearer ", "api_key=", "token="):
        if pat in text:
            text = text.split(pat)[0] + "[REDACTED]"
    return text[:limit]


# 保留兼容：旧代码可能引用 urlparse
_ = urlparse

__all__ = [
    "CLIENT_INFO",
    "HTTP_PROTOCOL_VERSION",
    "PROTOCOL_VERSION",
    "MCPError",
    "MCPSession",
]
