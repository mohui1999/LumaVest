import unittest

from lumavest.orchestrator.route import route_capability
from lumavest.market_symbols import extract_market_symbols


class _Gateway:
    def __init__(self, decision):
        self.decision = decision
        self.calls = 0
        self.messages = []

    def chat_json(self, *_args, **_kwargs):
        self.calls += 1
        self.messages = _args[0]
        return self.decision


class RouteLayerTests(unittest.TestCase):
    def test_llm_resolves_arbitrary_stock_name_to_symbol(self):
        gateway = _Gateway({
            "capability": "query", "symbols": ["600519.SS"], "confidence": 96,
            "reason": "贵州茅台对应沪市代码 600519",
        })
        decision = route_capability("帮我看看贵州茅台今天的行情", gw=gateway, prefer_llm=True)
        self.assertEqual(decision["symbols"], ["600519.SS"])
        self.assertEqual(gateway.calls, 1)

    def test_exchange_qualified_code_is_not_split_into_exchange_token(self):
        self.assertEqual(extract_market_symbols("分析 0700.HK"), ["0700.HK"])

    def test_high_frequency_regex_skips_llm(self):
        gateway = _Gateway({"capability": "analyze"})
        decision = route_capability("查一下 AAPL 现价", gw=gateway)
        self.assertEqual(decision["capability"], "query")
        self.assertEqual(decision["layer"], "regex")
        self.assertEqual(gateway.calls, 0)

    def test_semantic_router_handles_normal_business_phrase(self):
        gateway = _Gateway({"capability": "query"})
        decision = route_capability("把这笔交易记下来", gw=gateway)
        self.assertEqual(decision["capability"], "ingest")
        self.assertEqual(decision["intent"], "PORTFOLIO_INGEST")
        self.assertEqual(decision["skillId"], "portfolio-entry")
        self.assertEqual(decision["layer"], "semantic")
        self.assertEqual(gateway.calls, 0)

    def test_llm_is_only_used_for_low_confidence_input(self):
        gateway = _Gateway({
            "capability": "clarify",
            "intent": "",
            "symbols": [],
            "reason": "需要更多上下文",
            "confidence": 82,
        })
        decision = route_capability("我想看看最近这个情况", gw=gateway)
        self.assertEqual(decision["layer"], "llm")
        self.assertEqual(decision["capability"], "clarify")
        self.assertEqual(decision["confidence"], 0.82)
        self.assertEqual(gateway.calls, 1)

    def test_fallback_remains_available_without_gateway(self):
        decision = route_capability("随便聊聊", gw=None)
        self.assertEqual(decision["layer"], "fallback")
        self.assertEqual(decision["capability"], "clarify")

    def test_llm_reply_is_returned_for_light_conversation(self):
        gateway = _Gateway({
            "capability": "chat", "reply": "我可以帮你查行情和分析持仓。", "confidence": 96,
        })
        decision = route_capability("除了这些呢", gw=gateway, prefer_llm=True)
        self.assertEqual(decision["capability"], "chat")
        self.assertEqual(decision["reply"], "我可以帮你查行情和分析持仓。")

    def test_preferred_llm_failure_does_not_silently_fallback(self):
        class BrokenGateway:
            def chat_json(self, *_args, **_kwargs):
                raise RuntimeError("provider unavailable")

        with self.assertRaises(RuntimeError):
            route_capability("除了这些呢", gw=BrokenGateway(), prefer_llm=True)

    def test_llm_router_receives_recent_session_context(self):
        gateway = _Gateway({'capability': 'chat', 'reply': '可以。', 'confidence': 95})
        route_capability(
            '除了这些呢', gw=gateway, prefer_llm=True,
            history=[{'role': 'user', 'content': '你会做什么？'},
                     {'role': 'assistant', 'content': '我可以查行情和分析持仓。'}],
        )
        prompt = gateway.messages[0]['content']
        self.assertIn('你会做什么？', prompt)
        self.assertIn('我可以查行情和分析持仓。', prompt)

    def test_greeting_is_chat(self):
        decision = route_capability("你好", gw=None)
        self.assertEqual(decision["capability"], "chat")

    def test_financial_report_uses_financial_report_intent(self):
        decision = route_capability("分析贵州茅台 2025 年报", gw=None)
        self.assertEqual(decision["capability"], "analyze")
        self.assertEqual(decision["intent"], "FINANCIAL_REPORT")

    def test_llm_query_extracts_chinese_index_aliases(self):
        gateway = _Gateway({
            "capability": "query", "symbols": [], "confidence": 96,
        })
        decision = route_capability("今天 A 股大盘的行情", gw=gateway, prefer_llm=True)
        self.assertEqual(decision["symbols"], ["000001.SS", "399001.SZ", "399006.SZ"])

    def test_affirmative_reply_continues_index_clarification(self):
        gateway = _Gateway({"capability": "clarify", "symbols": [], "confidence": 88})
        decision = route_capability(
            "对的", gw=gateway, prefer_llm=True,
            history=[{"role": "assistant", "content": "你是想看今天 A股大盘（上证指数/深证成指/创业板指）的行情吗？"}],
        )
        self.assertEqual(decision["capability"], "query")
        self.assertEqual(decision["symbols"], ["000001.SS", "399001.SZ", "399006.SZ"])

    def test_web_information_request_is_query_without_ticker(self):
        gateway = _Gateway({"capability": "clarify", "symbols": [], "confidence": 88})
        decision = route_capability("帮我看看最新市场资讯", gw=gateway, prefer_llm=True)
        self.assertEqual(decision["capability"], "query")


if __name__ == "__main__":
    unittest.main()
