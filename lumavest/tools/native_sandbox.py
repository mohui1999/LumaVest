"""Small native process-boundary adapters for shell and code tools.

The adapters are deliberately opt-in.  The application policy remains the
portable default; this module only reports a capability as enforced when the
operating system actually provides that boundary.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class NativeSandboxUnavailable(RuntimeError):
    """Raised when a requested native boundary is not available."""


@dataclass
class PreparedNativeCommand:
    argv: list[str]
    cleanup: Callable[[], None]


def capabilities() -> dict[str, bool | str]:
    if os.name == "nt":
        return {
            "platform": "windows",
            "process_isolation": True,
            "network_deny": False,
            "resource_limits": True,
        }
    if sys_platform() == "darwin":
        return {
            "platform": "macos",
            "process_isolation": bool(shutil.which("sandbox-exec")),
            "network_deny": bool(shutil.which("sandbox-exec")),
            "resource_limits": False,
        }
    return {"platform": sys_platform(), "process_isolation": False,
            "network_deny": False, "resource_limits": False}


def sys_platform() -> str:
    # Isolated to make platform capability tests deterministic without
    # mutating os.name, which is used by subprocess itself.
    import sys
    return sys.platform


def prepare_command(argv: list[str], *, workspace_root: str,
                    network_mode: str) -> PreparedNativeCommand:
    """Wrap argv with the native boundary and return its cleanup callback."""
    if sys_platform() == "darwin":
        sandbox = shutil.which("sandbox-exec")
        if not sandbox:
            raise NativeSandboxUnavailable("macOS sandbox-exec 不可用")
        profile = _macos_profile(Path(workspace_root).resolve(), network_mode)
        handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".sb",
                                             delete=False)
        try:
            handle.write(profile)
            path = handle.name
        finally:
            handle.close()
        return PreparedNativeCommand(
            [sandbox, "-f", path, *argv],
            lambda: _unlink(path),
        )
    if os.name == "nt":
        if network_mode == "deny":
            raise NativeSandboxUnavailable("Windows Job Object 不提供网络隔离")
        return PreparedNativeCommand(argv, lambda: None)
    raise NativeSandboxUnavailable(f"当前平台没有原生进程沙箱：{sys_platform()}")


def _macos_profile(root: Path, network_mode: str) -> str:
    escaped = str(root).replace("\\", "\\\\").replace('"', '\\"')
    home = str(Path.home()).replace("\\", "\\\\").replace('"', '\\"')
    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process*)",
        "(allow file-read*)",
        "(allow file-write* (subpath \"%s\"))" % escaped,
        "(allow file-write* (subpath \"/tmp\"))",
        "(allow sysctl-read)",
    ]
    for sensitive_path in (".ssh", ".aws", ".config/lumavest", ".config/gcloud"):
        lines.append('(deny file-read* (subpath "%s/%s"))' % (home, sensitive_path))
    # Inherit means the caller accepts the host network boundary.  Only deny
    # is advertised as an enforced native network policy.
    if network_mode in {"inherit", "allow"}:
        lines.append("(allow network*)")
    return "\n".join(lines) + "\n"


def attach_windows_job(process: object, *, memory_limit_mb: int | None = None,
                       cpu_limit_sec: int | None = None) -> object | None:
    """Attach a Windows process to a kill-on-close Job Object.

    Kept behind ``os.name`` so importing the module is harmless on macOS/Linux.
    The returned handle must be closed after the process exits.
    """
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    limit = _JobObjectExtendedLimitInformation()
    limit.BasicLimitInformation.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE
    if cpu_limit_sec:
        limit.BasicLimitInformation.PerProcessUserTimeLimit.QuadPart = int(cpu_limit_sec * 10_000_000)
        limit.BasicLimitInformation.LimitFlags |= 0x2  # PROCESS_TIME
    if memory_limit_mb:
        limit.ProcessMemoryLimit = int(memory_limit_mb) * 1024 * 1024
        limit.BasicLimitInformation.LimitFlags |= 0x100  # PROCESS_MEMORY
    if not kernel.SetInformationJobObject(
        handle, 9, ctypes.byref(limit), ctypes.sizeof(limit)
    ):
        kernel.CloseHandle(handle)
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    access = 0x0200 | 0x0100 | 0x0400  # SET_QUOTA | TERMINATE | QUERY
    process_handle = kernel.OpenProcess(access, False, int(process.pid))
    if not process_handle or not kernel.AssignProcessToJobObject(handle, process_handle):
        if process_handle:
            kernel.CloseHandle(process_handle)
        kernel.CloseHandle(handle)
        raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
    kernel.CloseHandle(process_handle)
    return handle


class _LargeInteger(ctypes.Structure):
    _fields_ = [("QuadPart", ctypes.c_longlong)]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in
                ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                 "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", _LargeInteger),
                ("PerJobUserTimeLimit", _LargeInteger),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _JobObjectExtendedLimitInformation(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _BasicLimitInformation),
                ("IoInfo", _IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


__all__ = ["NativeSandboxUnavailable", "PreparedNativeCommand", "attach_windows_job",
           "capabilities", "prepare_command"]
