"""Agent runtime composition boundary checks."""
from __future__ import annotations

import ast
from pathlib import Path

from .graph_lint import lint_canonical_graph


_CONSTRUCTION_ALLOWLIST = {
    "ToolRegistry": {
        Path("lumavest/tools/__init__.py"),
        Path("lumavest/extensions/__init__.py"),
    },
    "WorkflowRuntime": {
        Path("lumavest/agent_runtime/hybrid.py"),
        Path("lumavest/agent_runtime/lumavest.py"),
    },
    "ApprovalPolicy": {
        Path("lumavest/agent_runtime/tool_adapter.py"),
        Path("lumavest/agent_runtime/lumavest.py"),
    },
}

_VIEW_IMPLEMENTATION_FILES = {
    Path("lumavest/agent_runtime/replay.py"),
    Path("lumavest/agent_runtime/eval.py"),
    Path("lumavest/agent_runtime/run_view.py"),
}


def lint_agent_architecture(root: Path | str) -> list[str]:
    """Return production violations of the canonical runtime boundaries."""
    root = Path(root)
    violations = list(lint_canonical_graph(root))
    source_root = root / "lumavest"
    for path in sorted(source_root.rglob("*.py")):
        relative = path.relative_to(root)
        if relative == Path("lumavest/agent_runtime/architecture_lint.py"):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "replay_execution" and relative not in _VIEW_IMPLEMENTATION_FILES:
                    violations.append(
                        f"{relative}:{node.lineno}: direct replay_execution call; use RunView"
                    )
                if node.func.id == "asdict":
                    for argument in node.args:
                        if isinstance(argument, ast.Call) and isinstance(argument.func, ast.Name) \
                                and argument.func.id == "replay_execution" \
                                and relative not in _VIEW_IMPLEMENTATION_FILES:
                            violations.append(
                                f"{relative}:{node.lineno}: direct execution replay projection; use RunView"
                            )
            if isinstance(node, ast.Constant) and node.value == "executionReplay" \
                    and relative not in _VIEW_IMPLEMENTATION_FILES:
                violations.append(
                    f"{relative}:{node.lineno}: direct executionReplay field; use RunView"
                )
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
                continue
            allowed = _CONSTRUCTION_ALLOWLIST.get(node.func.id)
            if allowed is not None and relative not in allowed:
                violations.append(
                    f"{relative}:{node.lineno}: direct {node.func.id} construction; "
                    "use the canonical composition root"
                )
    return violations


__all__ = ["lint_agent_architecture"]
