"""Cross-platform process policy for Agent shell and code tools."""

from __future__ import annotations

import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from lumavest.tools.native_sandbox import (
    NativeSandboxUnavailable, attach_windows_job, prepare_command,
)
from lumavest.policy import PolicyDecision

try:
    import resource
except ImportError:  # Windows
    resource = None  # type: ignore[assignment]


@dataclass(frozen=True)
class ProcessExecutionPolicy:
    """Application-level boundary shared by shell and Python execution.

    This is not an OS sandbox. It provides the common, testable process
    contract while native sandbox adapters are added per platform.
    """

    workspace_root: Path
    max_output_chars: int = 20_000
    max_timeout_sec: int = 300
    sandbox_mode: str = "policy"
    network_mode: str = "inherit"
    memory_limit_mb: int | None = None
    cpu_limit_sec: int | None = None

    def resolve_cwd(self, raw: Any = None) -> str:
        root = self.workspace_root.resolve()
        candidate = (root / str(raw)).resolve() if raw else root
        if candidate != root and root not in candidate.parents:
            raise ValueError("cwd 必须位于当前工作区内")
        if not candidate.is_dir():
            raise ValueError("cwd 不是有效目录")
        return str(candidate)

    def timeout(self, raw: Any, default: int) -> int:
        try:
            requested = int(raw or default)
        except (TypeError, ValueError) as exc:
            raise ValueError("timeoutSec 必须是整数") from exc
        return max(1, min(requested, self.max_timeout_sec))

    @staticmethod
    def environment() -> dict[str, str]:
        """Build a minimal environment without forwarding credentials."""
        allowed = {
            "PATH", "PATHEXT", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP",
            "TMPDIR", "PYTHONIOENCODING",
        }
        env = {key: value for key, value in os.environ.items() if key in allowed}
        env.setdefault("PYTHONIOENCODING", "utf-8")
        return env

    def command(self, command: str) -> list[str]:
        if os.name == "nt":
            return [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/s", "/c", command]
        return ["/bin/sh", "-lc", command]

    def evaluate(self, *, requested_permission: str = "network",
                 credential_access: bool = False,
                 credential_source: str = "none") -> PolicyDecision:
        """Evaluate process controls before execution."""
        if self.sandbox_mode not in {"policy", "native"}:
            return PolicyDecision(False, reason="invalid sandbox mode", policy="execution",
                                  controls={"sandboxMode": self.sandbox_mode})
        if self.network_mode not in {"inherit", "allow", "deny"}:
            return PolicyDecision(False, reason="invalid network mode", policy="execution",
                                  controls={"networkMode": self.network_mode})
        if credential_source not in {"none", "manifest"}:
            return PolicyDecision(False, reason="invalid credential source", policy="execution",
                                  controls=self.execution_metadata(credential_source=credential_source))
        if credential_access and credential_source != "manifest":
            return PolicyDecision(False, reason="process credential access is denied",
                                  policy="execution",
                                  controls=self.execution_metadata(credential_source=credential_source))
        if requested_permission == "network" and self.network_mode == "deny" \
                and self.sandbox_mode != "native":
            return PolicyDecision(False, reason="network deny requires native sandbox",
                                  policy="execution",
                                  controls=self.execution_metadata(credential_source=credential_source))
        return PolicyDecision(
            True, policy="execution",
            controls=self.execution_metadata(credential_source=credential_source),
        )

    def terminate(self, process: subprocess.Popen[Any]) -> None:
        if process.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(
                [os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c", "taskkill",
                 "/PID", str(process.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, check=False,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)

    def run(self, command: str, *, cwd: str, timeout_sec: int,
            input_text: str | None = None) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "cwd": cwd,
            "env": self.environment(),
            "stdin": subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
        }
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
            if self.memory_limit_mb or self.cpu_limit_sec:
                kwargs["preexec_fn"] = self._set_posix_limits
        decision = self.evaluate()
        if not decision.allowed and decision.reason == "invalid sandbox mode":
            raise ValueError("sandbox_mode 必须是 policy 或 native")
        if not decision.allowed and decision.reason == "invalid network mode":
            raise ValueError("network_mode 必须是 inherit、allow 或 deny")
        if not decision.allowed and self.network_mode == "deny" and self.sandbox_mode != "native":
            raise NativeSandboxUnavailable(
                "network_mode=deny 需要原生沙箱；portable policy 不提供网络隔离"
            )
        prepared = None
        argv = self.command(command)
        if self.sandbox_mode == "native":
            prepared = prepare_command(argv, workspace_root=str(self.workspace_root),
                                       network_mode=self.network_mode)
            argv = prepared.argv
        try:
            process = subprocess.Popen(argv, **kwargs)
        except Exception:
            if prepared is not None:
                prepared.cleanup()
            raise
        job_handle = attach_windows_job(
            process, memory_limit_mb=self.memory_limit_mb,
            cpu_limit_sec=self.cpu_limit_sec,
        )
        try:
            try:
                output, _ = process.communicate(
                    input=input_text, timeout=self.timeout(timeout_sec, timeout_sec),
                )
            except subprocess.TimeoutExpired as exc:
                self.terminate(process)
                output, _ = process.communicate()
                raise TimeoutError(f"执行超过 {timeout_sec} 秒，已终止进程") from exc
        finally:
            self.terminate(process)
            if job_handle is not None:
                import ctypes
                ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(job_handle)
            if prepared is not None:
                prepared.cleanup()
        output = (output or "")[-self.max_output_chars:]
        if process.returncode != 0:
            return {"ok": False, "exitCode": process.returncode, "output": output,
                    "execution": {**self.execution_metadata(),
                                   "policyDecision": decision.to_dict()}}
        return {"ok": True, "exitCode": 0, "output": output,
                "execution": {**self.execution_metadata(),
                               "policyDecision": decision.to_dict()}}

    def execution_metadata(self, *, credential_source: str = "none") -> dict[str, Any]:
        """Stable, non-sensitive fields for tool audit/UI diagnostics."""
        return {
            "sandboxMode": self.sandbox_mode,
            "networkMode": self.network_mode,
            "networkEnforcement": (
                "macos_sandbox_exec" if self.network_mode == "deny"
                and self.sandbox_mode == "native" and os.sys.platform == "darwin"
                else "none" if self.network_mode == "deny" else "not_requested"
            ),
            "fileReadEnforcement": (
                "macos_sensitive_path_denies"
                if self.sandbox_mode == "native" and os.sys.platform == "darwin"
                else "none"
            ),
            "memoryLimitMb": self.memory_limit_mb,
            "cpuLimitSec": self.cpu_limit_sec,
            "credentialSource": credential_source,
            "memoryEnforcement": (
                "job_object" if os.name == "nt" and self.sandbox_mode == "native"
                else "rlimit_best_effort" if os.name != "nt" else "none"
            ),
            "platform": "windows" if os.name == "nt" else os.sys.platform,
        }

    def _set_posix_limits(self) -> None:
        if resource is None:
            return
        if self.memory_limit_mb:
            # macOS may reject lowering RLIMIT_AS below the already-reserved
            # interpreter address space.  Do not break exec; report this
            # platform limitation in metadata and retain the CPU hard limit.
            limit = self.memory_limit_mb * 1024 * 1024
            _set_soft_limit(resource.RLIMIT_AS, limit)
        if self.cpu_limit_sec:
            _set_soft_limit(resource.RLIMIT_CPU, self.cpu_limit_sec)


def _set_soft_limit(kind: int, limit: int) -> None:
    """Lower only the soft limit; never reduce the inherited hard ceiling."""
    if resource is None:
        return
    current, hard = resource.getrlimit(kind)
    soft = min(current, limit) if current != resource.RLIM_INFINITY else limit
    try:
        resource.setrlimit(kind, (soft, hard))
    except (OSError, ValueError):
        return


__all__ = ["NativeSandboxUnavailable", "ProcessExecutionPolicy"]
