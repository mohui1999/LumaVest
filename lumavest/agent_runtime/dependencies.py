"""业务节点依赖端口。

新 runtime 只依赖这些窄接口，不依赖 orchestrator 旧模块或旧生成器。
具体实现由应用装配层注入；这样 workflow 可以独立测试，并保持业务端口与
runtime 执行拓扑解耦。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(frozen=True)
class RuntimeDependencies:
    """由应用层提供给 canonical workflow node 的业务端口。"""

    recognize_preview: Callable[..., Any] | None = None
    validate_payload: Callable[..., Any] | None = None
    commit_preview: Callable[..., Any] | None = None
    run_analysis: Callable[..., Any] | None = None
    load_research_context: Callable[..., Any] | None = None

    def require(self, name: str) -> Callable[..., Any]:
        value = getattr(self, name)
        if value is None:
            raise RuntimeError(f"runtime dependency is not configured: {name}")
        return value


__all__ = ["RuntimeDependencies"]
