import unittest

from lumavest.agent_runtime.research_service import result_widgets


class ResultWidgetTests(unittest.TestCase):
    def test_result_is_always_projected_to_compact_widgets(self):
        widgets = result_widgets(
            {"positions": 1, "totalMarketValue": 100, "totalPnl": 5, "top3Pct": 100,
             "rows": [{"symbol": "AAPL", "weightPct": 100}]},
            {"verdict": "HOLD", "confidence": 60, "divergenceScore": 0,
             "tally": {"bull": 0, "bear": 0, "neutral": 1}, "summary": "保持观察"},
        )
        self.assertEqual([w["type"] for w in widgets], ["VerdictCard", "MarkdownSummary", "MetricTile", "PercentageChart"])
        self.assertEqual(widgets[1]["type"], "MarkdownSummary")
        self.assertEqual(widgets[-1]["data"]["items"][0]["value"], 100)

    def test_long_summary_uses_expandable_markdown_widget(self):
        widgets = result_widgets({"positions": 0, "rows": []}, {"summary": "x" * 241})
        self.assertEqual(widgets[1]["type"], "MarkdownDetail")
        self.assertEqual(len(widgets[1]["data"]["markdown"]), 241)


if __name__ == "__main__":
    unittest.main()
