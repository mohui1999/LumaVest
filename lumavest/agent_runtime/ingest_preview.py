"""Canonical preview editing with optimistic revision control."""

from __future__ import annotations

import json
from typing import Any

from lumavest.db import agent_store, store

from .ingest_validation import validate_payload


def edit_preview(preview_id: str, payload: dict[str, Any], revision: int) -> dict[str, Any]:
    clean = validate_payload(payload)
    with store.atomic() as conn:
        current = agent_store.preview(preview_id)
        if current["status"] != "pending" or current["revision"] != revision:
            raise ValueError("预览已更新或已确认，请刷新")
        clean["imageRefs"] = current["payload"].get("imageRefs", [])
        conn.execute(
            "UPDATE agent_previews SET payload_json=?, revision=revision+1 WHERE id=?",
            (json.dumps(clean, ensure_ascii=False), preview_id),
        )
    return agent_store.preview(preview_id)


__all__ = ["edit_preview"]
