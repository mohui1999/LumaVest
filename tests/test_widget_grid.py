"""Widget 栅格样式规范与预制配方回归。"""

from __future__ import annotations

import unittest

from lumavest.agents.widget_grid import (
    GRID_RECIPES,
    REGISTERED_WIDGET_TYPES,
    materialize_recipe,
    normalize_visual,
    normalize_widget,
    prompt_catalog,
    resolve_span,
)
from lumavest.agent_runtime.research_service import result_widgets
from lumavest.orchestrator.validation import prepare_widget, validate_widget


class WidgetGridSpecTests(unittest.TestCase):
    def test_span_aliases(self):
        self.assertEqual(resolve_span("half"), 6)
        self.assertEqual(resolve_span("full"), 12)
        self.assertEqual(resolve_span(99), 6)

    def test_visual_normalize_falls_back(self):
        visual = normalize_visual({"size": "huge", "tone": "bull", "chrome": "neon"})
        self.assertEqual(visual["size"], "medium")
        self.assertEqual(visual["tone"], "bull")
        self.assertEqual(visual["chrome"], "glass")

    def test_all_recipes_materialize_valid_widgets(self):
        for recipe_id in GRID_RECIPES:
            widgets = materialize_recipe(recipe_id, {})
            self.assertGreaterEqual(len(widgets), 2, recipe_id)
            for widget in widgets:
                errors = validate_widget(prepare_widget(widget))
                self.assertEqual(errors, [], f"{recipe_id}:{widget.get('type')}:{errors}")
                self.assertIn(widget["type"], REGISTERED_WIDGET_TYPES)

    def test_long_markdown_promoted_to_detail(self):
        widget = normalize_widget({
            "id": "s1", "type": "MarkdownSummary", "version": "1.1",
            "agent": "host", "topicKey": "summary", "title": "概要",
            "layout": {"zone": "hero", "span": 12, "order": 1},
            "data": {"markdown": "x" * 241},
        })
        self.assertEqual(widget["type"], "MarkdownDetail")

    def test_prompt_catalog_mentions_recipes_and_tokens(self):
        text = prompt_catalog()
        self.assertIn("research-board", text)
        self.assertIn("visual.size", text)
        self.assertIn("VerdictCard", text)

    def test_research_board_projection_unchanged_shape(self):
        widgets = result_widgets(
            {"positions": 1, "totalMarketValue": 100, "totalPnl": 5, "top3Pct": 100,
             "rows": [{"symbol": "AAPL", "weightPct": 100}]},
            {"verdict": "HOLD", "confidence": 60, "divergenceScore": 0,
             "tally": {"bull": 0, "bear": 0, "neutral": 1}, "summary": "保持观察"},
        )
        self.assertEqual(
            [w["type"] for w in widgets],
            ["VerdictCard", "MarkdownSummary", "MetricTile", "PercentageChart"],
        )
        self.assertEqual(widgets[0]["visual"]["size"], "hero")
        self.assertIn("emphasis", widgets[0]["visual"])


if __name__ == "__main__":
    unittest.main()
