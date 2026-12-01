import unittest

from lumavest.extensions.mcp.client import MCPError, MCPSession
from lumavest.extensions.mcp.manifest import MCPManifest


class MCPPolicyTests(unittest.TestCase):
    def setUp(self):
        self.manifest = MCPManifest(
            id="demo", name="Demo", command="demo-server",
        )

    def test_network_deny_fails_closed_without_native_sandbox(self):
        session = MCPSession(self.manifest, network_mode="deny")
        self.assertFalse(session.policy_decision.allowed)
        with self.assertRaises(MCPError) as raised:
            session.start()
        self.assertEqual(raised.exception.code, "policy_denied")

    def test_inherit_policy_is_auditable_before_start(self):
        session = MCPSession(self.manifest)
        self.assertTrue(session.policy_decision.allowed)
        self.assertEqual(session.policy_decision.policy, "execution")
        self.assertEqual(session.policy_decision.controls["networkMode"], "inherit")

    def test_manifest_credentials_are_explicitly_scoped(self):
        manifest = MCPManifest(
            id="demo", name="Demo", command="demo-server", env=("DEMO_TOKEN",),
        )
        session = MCPSession(manifest)
        self.assertTrue(session.policy_decision.allowed)
        self.assertEqual(session.policy_decision.controls["credentialSource"], "manifest")


if __name__ == "__main__":
    unittest.main()
