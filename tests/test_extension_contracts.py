import unittest

from lumavest.extensions.mcp.manifest import MCPManifest, MCPManifestError
from lumavest.extensions.skills.manifest import SkillManifest


class ExtensionContractTests(unittest.TestCase):
    def test_skill_short_tool_names_are_normalized_to_mcp_ids(self):
        skill = SkillManifest.from_dict({
            "name": "Market research",
            "declares_tools": ["demo.quote", "builtin:market.quote"],
        })
        self.assertEqual(
            skill.declares_tools,
            ("mcp:demo.quote", "builtin:market.quote"),
        )

    def test_unknown_transport_is_rejected_at_manifest_boundary(self):
        with self.assertRaises(MCPManifestError):
            MCPManifest.from_dict({
                "id": "remote-feed",
                "name": "Remote feed",
                "transport": "websocket",
                "url": "wss://example.invalid/mcp",
            })

    def test_streamable_http_alias_is_accepted(self):
        manifest = MCPManifest.from_dict({
            "id": "remote-feed",
            "name": "Remote feed",
            "transport": "streamable-http",
            "url": "https://example.invalid/mcp",
            "capabilities": ["market"],
        })
        self.assertEqual(manifest.transport, "http")
        self.assertTrue(manifest.is_remote)


if __name__ == "__main__":
    unittest.main()
