import unittest
from unittest.mock import patch

from lumavest.observability_smoke import build_parser, run_smoke, validate_smoke_result


class ObservabilitySmokeTests(unittest.TestCase):
    def test_smoke_requires_at_least_one_endpoint(self):
        args = build_parser().parse_args([])
        status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("endpoint is required", payload["error"])

    def test_smoke_requires_all_declared_targets_before_any_external_write(self):
        args = build_parser().parse_args([
            "--remote-write-endpoint", "https://metrics.example/api/v1/write",
            "--require-target", "remote_write",
            "--require-target", "alertmanager",
            "--require-target", "worm",
            "--confirm-external-write",
        ])
        with patch("lumavest.observability_smoke.PrometheusRemoteWriteHTTPTransport") as transport:
            status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("alertmanager, worm", payload["error"])
        self.assertEqual(payload["checks"], [])
        transport.assert_not_called()

    def test_smoke_requires_explicit_external_write_confirmation(self):
        args = build_parser().parse_args([
            "--remote-write-endpoint", "https://metrics.example/api/v1/write",
        ])
        status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("confirm-external-write", payload["error"])

    def test_smoke_rejects_invalid_retry_configuration_without_network(self):
        args = build_parser().parse_args([
            "--remote-write-endpoint", "https://metrics.example/api/v1/write",
            "--confirm-external-write",
            "--max-attempts", "0",
        ])
        status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("max-attempts", payload["error"])

    def test_smoke_rejects_insecure_endpoint_by_default(self):
        args = build_parser().parse_args([
            "--remote-write-endpoint", "http://metrics.example/api/v1/write",
            "--confirm-external-write",
        ])
        status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("must use https", payload["error"])

    def test_smoke_rejects_credentials_embedded_in_endpoint(self):
        args = build_parser().parse_args([
            "--alertmanager-endpoint", "https://user:secret@alerts.example",
            "--confirm-external-write",
        ])
        status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("URL credentials", payload["error"])

    def test_smoke_can_require_bearer_tokens_before_network(self):
        args = build_parser().parse_args([
            "--remote-write-endpoint", "https://metrics.example/api/v1/write",
            "--require-token",
            "--confirm-external-write",
        ])
        with patch.dict(
            "os.environ",
            {"LUMAVEST_OBSERVABILITY__REMOTE_WRITE_BEARER_TOKEN": ""},
            clear=False,
        ):
            status, payload = run_smoke(args)
        self.assertEqual(status, 2)
        self.assertIn("REMOTE_WRITE_BEARER_TOKEN", payload["error"])

    def test_smoke_result_validator_rejects_duplicate_targets(self):
        with self.assertRaises(ValueError):
            validate_smoke_result({
                "schemaVersion": 1,
                "ok": True,
                "checks": [
                    {"target": "remote_write", "ok": True},
                    {"target": "remote_write", "ok": True},
                ],
            })

    def test_smoke_result_validator_rejects_unknown_target(self):
        with self.assertRaisesRegex(ValueError, "unknown target"):
            validate_smoke_result({
                "schemaVersion": 1,
                "ok": True,
                "checks": [{"target": "another_sink", "ok": True}],
            })

    def test_smoke_result_validator_requires_full_acceptance_targets(self):
        with self.assertRaisesRegex(ValueError, "alertmanager, worm"):
            validate_smoke_result({
                "schemaVersion": 1,
                "ok": True,
                "checks": [{"target": "remote_write", "ok": True}],
            }, required_targets={"remote_write", "alertmanager", "worm"})

    def test_smoke_preflight_result_has_versioned_envelope(self):
        args = build_parser().parse_args([])
        _status, payload = run_smoke(args)
        self.assertEqual(payload["schemaVersion"], 1)
        self.assertIs(validate_smoke_result(payload), payload)


if __name__ == "__main__":
    unittest.main()
