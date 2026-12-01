import unittest

from lumavest.agent_runtime import make_planner_decider


class PlannerAdapterTests(unittest.TestCase):
    """``make_planner_decider`` is now an intent-bound shim (no planner LLM)."""

    def test_offline_decider_selects_quote_tool(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "查一下 AAPL 现价",
            "intent_decision": {"capability": "query", "symbols": ["AAPL"]},
        }})
        self.assertEqual(result["action"]["name"], "builtin:market.quote")
        self.assertEqual(result["action"]["args"]["symbols"], ["AAPL"])

    def test_analyze_intent_enters_research_not_ingest(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "根据我的持仓来做一个持仓风险判断",
            "intent_decision": {"capability": "analyze", "intent": "RISK_AUDIT"},
        }})
        self.assertEqual(result["action"]["kind"], "workflow")
        self.assertEqual(result["action"]["name"], "research")

    def test_gateway_argument_is_ignored(self):
        class Gateway:
            def chat_json(self, *_args, **_kwargs):
                raise AssertionError("planner LLM must not be called")

        result = make_planner_decider(Gateway())({"state": {
            "query": "你好",
            "intent_decision": {"capability": "chat", "reply": "你好"},
        }})
        self.assertEqual(result["action"]["kind"], "finish")
        self.assertEqual(result["action"]["args"]["reply"], "你好")

    def test_frozen_plan_decision_is_honoured(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "任意",
            "plan_decision": {
                "action": {"kind": "tool", "name": "builtin:market.quote",
                           "args": {"symbols": ["0700.HK"]}},
                "reason": "frozen",
            },
        }})
        self.assertEqual(result["action"]["args"]["symbols"], ["0700.HK"])

    def test_query_intent_maps_chinese_indexes_to_quote_tool(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "今天 A 股大盘（上证指数/深证成指/创业板指）的行情",
            "intent_decision": {"capability": "query", "symbols": []},
        }})
        self.assertEqual(result["action"]["name"], "builtin:market.quote")
        self.assertEqual(result["action"]["args"]["symbols"],
                         ["000001.SS", "399001.SZ", "399006.SZ"])

    def test_completed_quote_turn_finishes_instead_of_repeating(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "大盘指数",
            "intent_decision": {"capability": "query", "symbols": ["000001.SS"]},
            "last_action": {"kind": "tool", "name": "builtin:market.quote"},
            "last_action_status": "completed",
            "last_tool_result": {"ok": True},
        }})
        self.assertEqual(result["action"]["kind"], "finish")

    def test_latest_price_still_selects_quote_tool(self):
        result = make_planner_decider()({"state": {
            "query": "搜索 AAPL 的最新股价",
            "intent_decision": {"capability": "query", "symbols": ["AAPL"]},
        }})
        self.assertEqual(result["action"]["name"], "builtin:market.quote")

    def test_news_query_selects_web_search_tool(self):
        decide = make_planner_decider()
        result = decide({"state": {
            "query": "帮我搜索腾讯今天的最新消息",
            "intent_decision": {"capability": "query", "symbols": []},
        }})
        self.assertEqual(result["action"]["name"], "builtin:web.search")
        self.assertEqual(result["action"]["args"]["query"], "帮我搜索腾讯今天的最新消息")


if __name__ == "__main__":
    unittest.main()
