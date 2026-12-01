"""Static architecture checks for the canonical Agent graph."""
from __future__ import annotations

import ast
from pathlib import Path

_FACTORY = Path("lumavest/agent_runtime/workflows.py")
_BUILDER_NAMES = {"build_ingest_workflow", "build_research_workflow"}


def lint_canonical_graph(root: Path | str) -> list[str]:
    """Return production source violations that can bypass the graph factory."""
    root = Path(root)
    violations: list[str] = []
    source_root = root / "lumavest"
    for path in sorted(source_root.rglob("*.py")):
        relative = path.relative_to(root)
        if relative == _FACTORY or path.name in {"graph_lint.py", "__init__.py"}:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as error:
            violations.append(f"{relative}: cannot parse ({error})")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in {"Workflow", "WorkflowNode"}:
                    violations.append(
                        f"{relative}:{node.lineno}: direct {node.func.id} construction; "
                        "use build_canonical_workflows()"
                    )
            if isinstance(node, ast.ImportFrom) and node.module and node.module.endswith("workflows"):
                for alias in node.names:
                    if alias.name in _BUILDER_NAMES:
                        violations.append(
                            f"{relative}:{node.lineno}: bypass import {alias.name}; "
                            "use build_canonical_workflows()"
                        )
    return violations


__all__ = ["lint_canonical_graph"]
