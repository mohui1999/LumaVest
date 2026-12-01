import unittest

from lumavest.agent_runtime.evidence_guard import (
    allowed_numbers_from_metrics,
    audit_point,
    guard_reports,
)


def _metrics() -> dict:
    return {
        "totalMarketValue": 1000,
        "totalPnl": 50,
        "positions": 1,
        "top1Pct": 100.0,
        "top3Pct": 100.0,
        "winners": 1,
        "losers": 0,
        "rows": [{
            "symbol": "AAPL", "name": "Apple", "qty": 10,
            "avgCost": 100, "currentPrice": 150, "marketValue": 1000,
            "pnl": 50, "pnlPct": 50, "weightPct": 100.0,
        }],
    }


class EvidenceGuardTests(unittest.TestCase):
    def test_allowed_numbers_include_row_facts(self):
        allowed = allowed_numbers_from_metrics(_metrics())
        self.assertTrue(any(x.startswith("1000") or x == "1000" for x in allowed))
        self.assertIn("50", allowed)

    def test_fabricated_number_is_scrubbed(self):
        audited = audit_point(
            {"text": "目标市值应到 999999 元", "evidence": "我猜的"},
            allowed_numbers_from_metrics(_metrics()),
        )
        self.assertEqual(audited["status"], "scrubbed")
        self.assertIn("[数据不可用]", audited["text"])
        self.assertTrue(audited["removedNumbers"])

    def test_provenance_backed_point_verifies(self):
        audited = audit_point(
            {
                "text": "组合浮盈亏 50",
                "evidence": "totalPnl=50 · source=sqlite:holdings",
            },
            allowed_numbers_from_metrics(_metrics()),
        )
        self.assertEqual(audited["status"], "verified")

    def test_guard_reports_penalizes_confidence(self):
        reports, items, summary = guard_reports(
            [{
                "agent": "bull",
                "stance": "ADD",
                "confidence": 80,
                "summary": "看多",
                "points": [
                    {"text": "市值到了 777777", "evidence": "编造"},
                    {"text": "浮盈 50", "evidence": "totalPnl=50 · source=sqlite:holdings"},
                ],
                "source": "llm",
            }],
            _metrics(),
        )
        self.assertEqual(summary["scrubbed"], 1)
        self.assertEqual(summary["verified"], 1)
        self.assertLess(reports[0]["confidence"], 80)
        self.assertTrue(any(i.get("status") == "scrubbed" for i in items))


if __name__ == "__main__":
    unittest.main()
