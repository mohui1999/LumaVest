"""Widget 产出共享工具 —— 编排层与各能力（analyze/query/ingest）共用。

把原来散在 ``__init__.py`` 里的 ``_emit`` / ``_wid`` / ``_emit_note`` 抽出来，
供 ``runtime`` 与 ``capabilities/*`` 复用，避免循环导入。
"""

from __future__ import annotations

from typing import Any, Iterator

from lumavest.db import store
from lumavest.orchestrator import validation


def wid(wtype: str, topic: str) -> str:
    return f"w-{topic}-{wtype}"


def emit_widget(run_id: str, w: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """统一包成 widget.emit 事件，并落库到 agent_widgets 便于回放。

    先 ``prepare_widget`` 规范化 layout/visual，再 ``validate_widget``；
    不合法的降级 ``state=error`` 仍被发出（前端显示空态），绝不静默丢弃
    或让一个坏组件拖垮整次运行。
    """
    w = validation.prepare_widget(w) if isinstance(w, dict) else w
    w.setdefault("version", "1.1")
    w.setdefault("state", "ready")
    w.setdefault("evidence", [])
    w.setdefault("actions", [])
    errors = validation.validate_widget(w)
    if errors:
        w["state"] = "error"
        if not isinstance(w.get("data"), dict):
            w["data"] = {}
        w["data"]["_validationErrors"] = errors
    store.save_widget(run_id, w)
    yield ("widget.emit", {"widget": w})


def emit_note(run_id: str, agent: str, topic: str, text: str, *,
              zone: str = "side", order: int = 80) -> Iterator[tuple[str, dict[str, Any]]]:
    yield from emit_widget(run_id, {
        "id": wid("NoteBlock", topic),
        "type": "NoteBlock",
        "agent": agent,
        "topicKey": topic,
        "title": "提示",
        "layout": {"zone": zone, "span": 12, "order": order},
        "data": {"text": text},
    })


__all__ = ["emit_note", "emit_widget", "wid"]
