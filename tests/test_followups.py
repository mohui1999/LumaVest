import unittest

from lumavest.agent_runtime.followups import (
    build_followups,
    chart_widget_from_tool_result,
    quote_widget_from_tool_result,
)


class FollowupsTests(unittest.TestCase):
    def test_query_with_symbol_builds_contextual_chips(self):
        chips = build_followups(query="查 AAPL", capability="query", symbols=["AAPL"])
        self.assertEqual(len(chips), 3)
        self.assertTrue(all(chip.get("id") and chip.get("label") and chip.get("query") for chip in chips))
        self.assertIn("AAPL", chips[0]["label"])

    def test_a_share_market_query_uses_market_chips(self):
        chips = build_followups(
            query="看看今天A股实时行情",
            capability="query",
            symbols=["000001.SS", "399001.SZ", "399006.SZ"],
        )
        labels = [chip["label"] for chip in chips]
        self.assertIn("解释今日涨跌", labels)
        self.assertIn("对照我的持仓", labels)
        self.assertFalse(any("000001.SS" in chip["label"] for chip in chips))

    def test_nvidia_alias_chips(self):
        chips = build_followups(query="解读英伟达", capability="analyze")
        self.assertTrue(any("NVDA" in chip["label"] or "NVDA" in chip["query"] for chip in chips))

    def test_quote_widget_from_tool_result(self):
        widget = quote_widget_from_tool_result({
            "ok": True,
            "source": "yahoo",
            "data": {
                "rows": [{"symbol": "AAPL", "price": 190.1, "fetchedAt": "2026-03-30T00:00:00Z"}],
                "requested": ["AAPL"],
            },
        })
        self.assertIsNotNone(widget)
        self.assertEqual(widget["type"], "MarketOverview")
        self.assertEqual(widget["data"]["rows"][0]["symbol"], "AAPL")
        self.assertEqual(widget["evidence"]["source"], "yahoo")

    def test_quote_widget_skips_empty_rows(self):
        self.assertIsNone(quote_widget_from_tool_result({"ok": True, "data": {"rows": []}}))
        self.assertIsNone(quote_widget_from_tool_result({"ok": False, "data": {"rows": [{"symbol": "AAPL"}]}}))

    def test_chart_widget_filters_fallback_bars_to_requested_period(self):
        widget = chart_widget_from_tool_result({
            "source": "market-adapter",
            "data": {"symbol": "AAPL", "recent": [
                {"time": "2026-11-30", "close": 202},
                {"time": "2026-10-29", "close": 190},
                {"time": "20261030", "close": 200},
                {"time": "2026-11-25", "close": None},
            ]},
        }, range_="1mo")
        self.assertEqual(widget["type"], "TrendChart")
        self.assertEqual(widget["data"]["series"], [
            {"t": "2026-10-30", "c": 200},
            {"t": "2026-11-30", "c": 202},
        ])

    def test_no_bars_still_emits_empty_trend_widget(self):
        widget = chart_widget_from_tool_result({
            "data": {"symbol": "AAPL", "recent": []},
        }, range_="1mo")
        self.assertEqual(widget["data"]["series"], [])


if __name__ == "__main__":
    unittest.main()
