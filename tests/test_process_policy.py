import os
import tempfile
import unittest
from pathlib import Path

from lumavest.tools.process_policy import ProcessExecutionPolicy
from lumavest.tools.native_sandbox import NativeSandboxUnavailable


class ProcessExecutionPolicyTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.policy = ProcessExecutionPolicy(self.root)

    def test_cwd_is_confined_and_environment_is_minimal(self):
        self.assertEqual(self.policy.resolve_cwd(), str(self.root.resolve()))
        with self.assertRaises(ValueError):
            self.policy.resolve_cwd("..")
        self.assertNotIn("OPENAI_API_KEY", self.policy.environment())

    def test_timeout_is_bounded(self):
        self.assertEqual(self.policy.timeout(9999, 30), 300)
        self.assertEqual(self.policy.timeout(None, 60), 60)
        with self.assertRaises(ValueError):
            self.policy.timeout("bad", 30)

    def test_process_runs_with_platform_command(self):
        command = "echo policy-ok" if os.name == "nt" else "printf policy-ok"
        result = self.policy.run(command, cwd=str(self.root), timeout_sec=5)
        self.assertTrue(result["ok"], result)
        self.assertIn("policy-ok", result["output"])
        self.assertEqual(result["execution"]["sandboxMode"], "policy")

    def test_invalid_network_mode_is_rejected(self):
        policy = ProcessExecutionPolicy(self.root, network_mode="blocked")
        with self.assertRaises(ValueError):
            policy.run("printf x", cwd=str(self.root), timeout_sec=2)

    def test_network_deny_fails_closed_without_native_sandbox(self):
        policy = ProcessExecutionPolicy(self.root, network_mode="deny")
        with self.assertRaises(NativeSandboxUnavailable):
            policy.run("printf x", cwd=str(self.root), timeout_sec=2)

    def test_process_policy_exposes_shared_decision_contract(self):
        decision = self.policy.evaluate()
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.policy, "execution")
        self.assertEqual(decision.controls["sandboxMode"], "policy")

    def test_network_deny_decision_is_fail_closed(self):
        decision = ProcessExecutionPolicy(self.root, network_mode="deny").evaluate()
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.policy, "execution")

    def test_host_credential_access_is_denied(self):
        decision = self.policy.evaluate(credential_access=True)
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "process credential access is denied")

    def test_declared_manifest_credentials_are_auditable(self):
        decision = self.policy.evaluate(credential_access=True, credential_source="manifest")
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.controls["credentialSource"], "manifest")


if __name__ == "__main__":
    unittest.main()
