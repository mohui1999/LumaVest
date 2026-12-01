#!/usr/bin/env python3
"""Fail when production code bypasses the canonical Agent graph factory."""
from pathlib import Path
import sys

from lumavest.agent_runtime.architecture_lint import lint_agent_architecture


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    violations = lint_agent_architecture(root)
    if violations:
        print("Agent graph lint failed:", file=sys.stderr)
        print("\n".join(violations), file=sys.stderr)
        return 1
    print("Agent graph lint passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
