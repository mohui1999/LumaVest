"""Agent 输出边界校验。"""

from __future__ import annotations

from typing import Any

from lumavest.agents.widget_grid import VALID_SPANS, VALID_ZONES, normalize_widget

VALID_STATES = {"skeleton", "partial", "ready", "stale", "empty", "error"}


def validate_widget(widget: dict[str, Any]) -> list[str]:
    """返回问题列表；空列表表示可以发送给 Renderer。"""
    errors: list[str] = []
    for key in ("id", "type", "version", "agent", "topicKey", "title", "data"):
        if key not in widget:
            errors.append(f"missing:{key}")
    if widget.get("version") not in {"1.0", "1.1"}:
        errors.append("invalid:version")
    if widget.get("state", "ready") not in VALID_STATES:
        errors.append("invalid:state")
    layout = widget.get("layout") or {}
    if layout.get("zone", "main") not in VALID_ZONES:
        errors.append("invalid:layout.zone")
    if layout.get("span", 6) not in VALID_SPANS:
        errors.append("invalid:layout.span")
    if not isinstance(widget.get("data"), dict):
        errors.append("invalid:data")
    return errors


def prepare_widget(widget: dict[str, Any]) -> dict[str, Any]:
    """normalize layout/visual 后再校验；供 emit 管线使用。"""
    return normalize_widget(widget)


def validate_widgets(widgets: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """分离合法组件与错误记录，不让一个坏组件阻塞整次运行。"""
    valid, invalid = [], []
    for widget in widgets:
        prepared = prepare_widget(widget) if isinstance(widget, dict) else widget
        errors = validate_widget(prepared) if isinstance(prepared, dict) else ["invalid:widget"]
        if errors:
            invalid.append({"id": prepared.get("id") if isinstance(prepared, dict) else None, "errors": errors})
        else:
            valid.append(prepared)
    return valid, invalid


__all__ = ["prepare_widget", "validate_widget", "validate_widgets", "VALID_STATES", "VALID_ZONES", "VALID_SPANS"]
