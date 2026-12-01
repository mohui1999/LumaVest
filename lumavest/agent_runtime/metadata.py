"""Runtime trace/checkpoint 共用的 canonical metadata。"""
from __future__ import annotations

from typing import Any


def canonical_runtime_metadata(raw: dict[str, Any] | None = None) -> dict[str, Any]:
    data = dict(raw or {})
    tool_versions = dict(data.get("toolVersions") or data.get("tools", {}).get("versions") or {})
    skill_versions = dict(data.get("skillVersions") or data.get("skills", {}).get("versions") or {})
    execution = data.get("executionEnvironment") or {}
    if not execution:
        value = str(data.get("executionEnvironmentVersion") or "")
        execution = {"id": value.rsplit("-", 1)[0] if "-" in value else value,
                     "version": value.rsplit("-", 1)[-1] if "-" in value else ""}
    execution = dict(execution)
    execution.setdefault("capabilities", [])
    return {
        "metadataVersion": "1",
        "model": {"providerId": str(data.get("providerId") or ""),
                  "version": str(data.get("modelVersion") or data.get("model", {}).get("version") or "")},
        "prompt": {"version": str(data.get("promptVersion") or data.get("prompt", {}).get("version") or "planner-v1")},
        "tools": {"versions": tool_versions},
        "skills": {"versions": skill_versions},
        "executionEnvironment": execution,
    }


__all__ = ["canonical_runtime_metadata"]
