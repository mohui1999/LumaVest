import unittest

from lumavest.app_server import run_conformance_suite, run_transport_matrix


class AppServerConformanceTests(unittest.TestCase):
    def test_builtin_suite_passes_complete_protocol_trajectory(self):
        report = run_conformance_suite()

        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.passed_count, report.check_count)
        self.assertEqual(report.check_count, 22)
        self.assertEqual(
            [case.name for case in report.cases],
            [
                "initialize_capabilities",
                "command_idempotency",
                "event_order_and_cursor",
                "approval_server_request",
                "session_lifecycle",
                "retained_event_resync",
            ],
        )

    def test_report_is_serializable_for_ci_artifacts(self):
        report = run_conformance_suite()
        payload = report.to_dict()

        self.assertTrue(payload["passed"])
        self.assertEqual(payload["checks"], {"passed": 22, "total": 22})
        self.assertEqual(payload["failures"], [])
        self.assertEqual(len(payload["cases"]), 6)

    def test_transport_matrix_reaches_the_same_lasp_journey(self):
        report = run_transport_matrix()

        self.assertTrue(report.passed, report.failures)
        self.assertEqual(report.passed_count, report.check_count)
        self.assertEqual(
            [row.name for row in report.rows],
            ["in_process", "jsonl", "websocket", "legacy_rest_sse_adapter"],
        )

    def test_transport_matrix_is_serializable_for_ci_artifacts(self):
        payload = run_transport_matrix().to_dict()

        self.assertTrue(payload["passed"])
        self.assertEqual(payload["failures"], [])
        self.assertEqual(len(payload["rows"]), 4)
        self.assertEqual(payload["checks"]["passed"], payload["checks"]["total"])


if __name__ == "__main__":
    unittest.main()
