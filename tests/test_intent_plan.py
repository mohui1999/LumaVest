import unittest

from lumavest.agent_runtime.intent_plan import make_intent_decider, plan_from_intent
from lumavest.market_symbols import extract_market_symbols


class IntentPlanTests(unittest.TestCase):
    def test_a_share_market_phrase_resolves_indexes(self):
        symbols = extract_market_symbols("看看今天A股实时行情")
        self.assertEqual(symbols, ["000001.SS", "399001.SZ", "399006.SZ"])

    def test_nvidia_chinese_alias_resolves(self):
        self.assertEqual(extract_market_symbols("解读英伟达"), ["NVDA"])

    def test_query_intent_binds_quote_tool(self):
        plan = plan_from_intent(
            {"capability": "query", "symbols": ["000001.SS", "399001.SZ", "399006.SZ"]},
            query="看看今天A股实时行情",
        )
        self.assertEqual(plan["action"]["name"], "builtin:market.quote")
        self.assertEqual(
            plan["action"]["args"]["symbols"],
            ["000001.SS", "399001.SZ", "399006.SZ"],
        )

    def test_analyze_binds_research_workflow(self):
        plan = plan_from_intent({"capability": "analyze", "intent": "STOCK_DEEPDIVE"})
        self.assertEqual(plan["action"], {"kind": "workflow", "name": "research", "args": {}})

    def test_single_stock_trend_binds_chart_and_finishes_after_tool_result(self):
        intent = {"capability": "query", "symbols": ["AAPL"]}
        plan = plan_from_intent(intent, query="查看 AAPL 最近一个月的股价走势")
        self.assertEqual(plan["action"], {
            "kind": "tool", "name": "builtin:market.chart",
            "args": {"symbol": "AAPL", "range": "1mo", "interval": "1d"},
        })
        decide = make_intent_decider(plan)
        next_plan = decide({"state": {
            "intent_decision": intent,
            "last_action": plan["action"],
            "last_action_status": "completed",
            "last_tool_result": {"ok": True},
        }})
        self.assertEqual(next_plan["action"]["kind"], "finish")

    def test_analyze_with_symbols_quotes_first(self):
        plan = plan_from_intent(
            {"capability": "analyze", "intent": "STOCK_DEEPDIVE", "symbols": ["AAPL"]},
            query="分析 AAPL",
        )
        self.assertEqual(plan["action"]["name"], "builtin:market.quote")
        self.assertEqual(plan["action"]["args"]["symbols"], ["AAPL"])

    def test_analyze_nvidia_chinese_quotes_first(self):
        plan = plan_from_intent(
            {"capability": "analyze", "intent": "STOCK_DEEPDIVE"},
            query="解读英伟达",
        )
        self.assertEqual(plan["action"]["name"], "builtin:market.quote")
        self.assertEqual(plan["action"]["args"]["symbols"], ["NVDA"])

    def test_chat_finishes_with_reply(self):
        plan = plan_from_intent({
            "capability": "chat",
            "reply": "你好，我是助手。",
        })
        self.assertEqual(plan["action"]["kind"], "finish")
        self.assertEqual(plan["action"]["args"]["reply"], "你好，我是助手。")

    def test_decider_finishes_after_successful_quote(self):
        decide = make_intent_decider(fixed={
            "action": {"kind": "tool", "name": "builtin:market.quote", "args": {"symbols": ["AAPL"]}},
            "reason": "quote",
        })
        first = decide({"state": {"query": "AAPL"}})
        self.assertEqual(first["action"]["name"], "builtin:market.quote")
        second = decide({"state": {
            "query": "AAPL",
            "last_action": {"kind": "tool", "name": "builtin:market.quote"},
            "last_action_status": "completed",
            "last_tool_result": {"ok": True},
        }})
        self.assertEqual(second["action"]["kind"], "finish")

    def test_decider_enters_research_after_analyze_quote(self):
        decide = make_intent_decider(fixed={
            "action": {"kind": "tool", "name": "builtin:market.quote", "args": {"symbols": ["AAPL"]}},
            "reason": "quote-first",
        })
        next_plan = decide({"state": {
            "query": "分析 AAPL",
            "intent_decision": {"capability": "analyze", "symbols": ["AAPL"]},
            "last_action": {"kind": "tool", "name": "builtin:market.quote"},
            "last_action_status": "completed",
            "last_tool_result": {"ok": True},
        }})
        self.assertEqual(next_plan["action"], {"kind": "workflow", "name": "research", "args": {}})


if __name__ == "__main__":
    unittest.main()
