import unittest

from lumavest.agent_runtime import validate_payload


class IngestValidationTests(unittest.TestCase):
    def test_holdings_are_normalized(self):
        result = validate_payload({
            "resource": "holdings", "market": "us", "snapshotDate": "2026-09-15",
            "rows": [{"symbol": "aapl", "quantity": 2, "avgCost": 100,
                       "currency": "USD", "brokerName": "Demo"}],
        })
        self.assertEqual(result["rows"][0]["symbol"], "AAPL")

    def test_duplicate_holdings_are_rejected(self):
        row = {"symbol": "AAPL", "quantity": 2, "avgCost": 100,
               "currency": "USD", "brokerName": "Demo"}
        with self.assertRaises(ValueError):
            validate_payload({"market": "us", "snapshotDate": "2026-09-15", "rows": [row, row]})

    def test_trades_require_core_fields(self):
        with self.assertRaises(ValueError):
            validate_payload({
                "resource": "trades", "market": "us",
                "rows": [{"symbol": "AAPL", "action": "BUY", "quantity": 1,
                           "currency": "USD", "brokerName": "Demo"}],
            })

    def test_trades_reject_fabricated_accounting_fields(self):
        with self.assertRaisesRegex(ValueError, "会计字段"):
            validate_payload({
                "resource": "trades", "market": "us",
                "rows": [{"symbol": "AAPL", "tradeDate": "2026-09-15", "action": "BUY",
                           "quantity": 2, "price": 10, "currency": "USD",
                           "brokerName": "Demo", "avgCost": 9, "pnl": 2}],
            })

    def test_trades_derive_amount_identity_only(self):
        result = validate_payload({
            "resource": "trades", "market": "us",
            "rows": [{"symbol": "AAPL", "tradeDate": "2026-09-15", "action": "BUY",
                       "quantity": 2, "price": 10.5, "currency": "USD", "brokerName": "Demo"}],
        })
        row = result["rows"][0]
        self.assertEqual(row["amount"], 21.0)
        self.assertEqual(row["derivedFields"], ["amount"])
        self.assertNotIn("avgCost", row)
        self.assertNotIn("pnl", row)

    def test_dividends_require_amount_and_market(self):
        with self.assertRaises(ValueError):
            validate_payload({
                "resource": "dividends",
                "rows": [{"symbol": "AAPL", "date": "2026-09-15", "currency": "USD"}],
            })
        with self.assertRaises(ValueError):
            validate_payload({
                "resource": "dividends", "market": "us",
                "rows": [{"symbol": "AAPL", "date": "2026-09-15", "currency": "USD"}],
            })

    def test_dividends_reject_fabricated_fields_and_normalize(self):
        with self.assertRaisesRegex(ValueError, "会计字段"):
            validate_payload({
                "resource": "dividends", "market": "us",
                "rows": [{"symbol": "AAPL", "date": "2026-09-15", "amount": 1.5,
                           "currency": "USD", "pnl": 1}],
            })
        result = validate_payload({
            "resource": "dividends", "market": "us",
            "rows": [{"symbol": "aapl", "date": "2026-09-15", "amount": 1.5,
                       "currency": "USD"}],
        })
        self.assertEqual(result["resource"], "dividends")
        self.assertEqual(result["rows"][0]["symbol"], "AAPL")
        self.assertEqual(result["rows"][0]["market"], "us")


if __name__ == "__main__":
    unittest.main()
