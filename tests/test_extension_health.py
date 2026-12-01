"""Extension health summary — honest MCP/Skill visibility (no secrets)."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from lumavest.config import Config, ExtensionsConfig
from lumavest.extensions import health_summary


class ExtensionHealthSummaryTests(unittest.TestCase):
    def test_reports_disabled_degraded_missing_and_healthy(self):
        cfg = Config(extensions=ExtensionsConfig(
            enabled=True,
            enabled_mcp=["ghost-mcp"],
            enabled_skills=["ghost-skill"],
        ))
        manager = MagicMock()
        manager.list.return_value = [
            {
                "id": "ok-mcp", "kind": "mcp", "name": "OK", "enabled": True,
                "healthy": True, "running": True, "toolCount": 2, "error": "",
            },
            {
                "id": "bad-mcp", "kind": "mcp", "name": "Bad", "enabled": True,
                "healthy": False, "running": False, "toolCount": 0,
                "error": "spawn_failed: command not found",
            },
            {
                "id": "off-mcp", "kind": "mcp", "name": "Off", "enabled": False,
                "healthy": False, "running": False, "toolCount": 0, "error": "",
            },
        ]
        skill_store = MagicMock()
        skill_store.list.return_value = [
            {
                "id": "research", "kind": "skill", "name": "Research",
                "enabled": True, "declaresTools": [], "error": "",
            },
        ]

        with patch("lumavest.extensions.get_mcp_manager", return_value=manager), \
             patch("lumavest.extensions.skill_store", return_value=skill_store), \
             patch("lumavest.extensions.builtin_skills", return_value=[]), \
             patch("lumavest.db.store.list_extensions", return_value=[
                 {"id": "ok-mcp", "updated_at": "2026-01-01T00:00:00"},
                 {"id": "bad-mcp", "updated_at": "2026-01-02T00:00:00"},
                 {"id": "off-mcp", "updated_at": None},
                 {"id": "research", "updated_at": "2026-01-03T00:00:00"},
             ]):
            result = health_summary(cfg)

        by_id = {row["id"]: row for row in [*result["mcp"], *result["skills"]]}
        self.assertEqual(by_id["ok-mcp"]["status"], "healthy")
        self.assertEqual(by_id["ok-mcp"]["lastChecked"], "2026-01-01T00:00:00")
        self.assertEqual(by_id["bad-mcp"]["status"], "degraded")
        self.assertIn("spawn_failed", by_id["bad-mcp"]["reason"])
        self.assertEqual(by_id["off-mcp"]["status"], "disabled")
        self.assertEqual(by_id["ghost-mcp"]["status"], "missing")
        self.assertEqual(by_id["ghost-skill"]["status"], "missing")
        self.assertEqual(by_id["research"]["status"], "healthy")
        self.assertNotIn("api_key", str(result).lower())
        self.assertNotIn("token", str(result).lower())
        self.assertEqual(result["summary"]["healthy"], 2)
        self.assertEqual(result["summary"]["degraded"], 1)
        self.assertEqual(result["summary"]["missing"], 2)
        self.assertEqual(result["summary"]["disabled"], 1)

    def test_global_switch_marks_everything_disabled(self):
        cfg = Config(extensions=ExtensionsConfig(enabled=False))
        manager = MagicMock()
        manager.list.return_value = [
            {
                "id": "any-mcp", "kind": "mcp", "name": "Any", "enabled": True,
                "healthy": True, "running": True, "toolCount": 1, "error": "",
            },
        ]
        skill_store = MagicMock()
        skill_store.list.return_value = []
        with patch("lumavest.extensions.get_mcp_manager", return_value=manager), \
             patch("lumavest.extensions.skill_store", return_value=skill_store), \
             patch("lumavest.extensions.builtin_skills", return_value=[]), \
             patch("lumavest.db.store.list_extensions", return_value=[]):
            result = health_summary(cfg)
        self.assertFalse(result["enabled"])
        self.assertEqual(result["mcp"][0]["status"], "disabled")
        self.assertIn("总开关", result["mcp"][0]["reason"])


if __name__ == "__main__":
    unittest.main()
