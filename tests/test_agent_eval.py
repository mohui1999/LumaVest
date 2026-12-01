"""Deterministic P4 regression gate for routing, prompts and token cost."""
import json
import unittest
from pathlib import Path
from lumavest.agent_runtime import make_planner_decider, plan_from_intent
from lumavest.orchestrator.route import _ROUTE_PROMPT

CASES = json.loads((Path(__file__).parent/'evals/agent_cases.json').read_text())
COST_BASELINE = json.loads((Path(__file__).parent/'evals/token_cost_baseline.json').read_text())

class AgentEval(unittest.TestCase):
    def test_planner_action_contract_for_regression_set(self):
        result = make_planner_decider()({'state': {
            'query': '分析 AAPL',
            'intent_decision': {'capability': 'analyze', 'intent': 'STOCK_DEEPDIVE'},
        }})
        self.assertEqual(result['action']['name'], 'builtin:market.quote')

    def test_intent_route_prompt_contains_scope_rules(self):
        self.assertIn('analyze|query|ingest|clarify|chat', _ROUTE_PROMPT)
        self.assertIn('A股行情', _ROUTE_PROMPT)
        plan = plan_from_intent({'capability': 'query', 'symbols': ['AAPL']}, query='AAPL')
        self.assertEqual(plan['action']['name'], 'builtin:market.quote')

    def test_agent_picker_policy_cases(self):
        # Mirrors the UI's intentionally small policy: only analysis asks open the picker.
        keywords = ('分析','研究','基本面','估值','风险','盈亏','回撤','股息','分红','宏观','技术面','怎么看','是否值得','看看')
        for case in CASES:
            analysis = any(k in case.get('query', '') for k in keywords)
            ingest_only = case.get('image') and any(k in case.get('query', '') for k in ('识别','录入','导入','抄录')) and not analysis
            actual = analysis and not ingest_only
            self.assertEqual(actual, case.get('agents', False), case.get('query', case.get('workflow', 'case')))

    def test_token_cost_regression_baseline(self):
        from lumavest.llm import estimate_tokens
        for case in COST_BASELINE:
            with self.subTest(case=case['name']):
                self.assertEqual(estimate_tokens(case['text']), case['estimated_tokens'])

if __name__ == '__main__': unittest.main()
