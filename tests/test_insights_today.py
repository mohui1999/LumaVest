import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumavest.insights.today import build_today_insight


class InsightsTodayTests(unittest.TestCase):
    def test_returns_none_without_holdings(self):
        with patch('lumavest.insights.today.store.latest_holdings', return_value=[]):
            self.assertIsNone(build_today_insight())

    def test_api_fail_closed_without_holdings(self):
        from lumavest.agent_api import router

        app = FastAPI()
        app.include_router(router)
        with patch('lumavest.insights.today.store.latest_holdings', return_value=[]):
            with TestClient(app) as client:
                response = client.get('/api/agent/insights/today')
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json().get('insight'))

    def test_concentration_insight_when_overweight(self):
        rows = [
            {
                'symbol': 'AAPL', 'name': 'Apple', 'market_value': 8000,
                'pnl': 100, 'pnl_pct': 1.2, 'avg_cost': 170, 'qty': 10,
            },
            {
                'symbol': 'MSFT', 'name': 'Microsoft', 'market_value': 2000,
                'pnl': 50, 'pnl_pct': 0.5, 'avg_cost': 300, 'qty': 5,
            },
        ]
        with patch('lumavest.insights.today.store.latest_holdings', side_effect=lambda market: rows if market == 'us' else []), \
             patch('lumavest.insights.today.load') as load_cfg:
            cfg = load_cfg.return_value
            cfg.risk.max_single_position_pct = 25.0
            insight = build_today_insight(markets=('us',))
        self.assertIsNotNone(insight)
        self.assertEqual(insight['kind'], 'concentration')
        self.assertEqual(insight['symbols'], ['AAPL'])
        self.assertTrue(insight['source'])
        self.assertTrue(insight['fetchedAt'])
        self.assertIn('AAPL', insight['deepLinkQuery'])

    def test_drawdown_insight_when_no_breach(self):
        rows = [
            {
                'symbol': 'AAA', 'name': 'Alpha', 'market_value': 5000,
                'pnl': -200, 'pnl_pct': -4.0, 'avg_cost': 10, 'qty': 100,
            },
            {
                'symbol': 'BBB', 'name': 'Beta', 'market_value': 5000,
                'pnl': 50, 'pnl_pct': 1.0, 'avg_cost': 20, 'qty': 50,
            },
        ]
        with patch('lumavest.insights.today.store.latest_holdings', side_effect=lambda market: rows if market == 'us' else []), \
             patch('lumavest.insights.today.load') as load_cfg:
            cfg = load_cfg.return_value
            cfg.risk.max_single_position_pct = 60.0
            insight = build_today_insight(markets=('us',))
        self.assertIsNotNone(insight)
        self.assertEqual(insight['kind'], 'drawdown')
        self.assertEqual(insight['symbols'], ['AAA'])


if __name__ == '__main__':
    unittest.main()
