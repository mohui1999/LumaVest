import unittest

from lumavest.agent_runtime import ApprovalPolicy, PolicyDecision, normalize_permission
from lumavest.tools import ToolSpec


class ApprovalPolicyTests(unittest.TestCase):
    def test_permission_aliases_are_canonicalized(self):
        self.assertEqual(normalize_permission('read_only'), 'read')
        self.assertEqual(normalize_permission('external_network'), 'network')
        self.assertEqual(normalize_permission('database_write'), 'write')
        self.assertIsNone(normalize_permission('unknown'))

    def test_write_requires_approval(self):
        spec = ToolSpec('write', 'builtin', 'write', 'write', permission='write')
        result = ApprovalPolicy(max_permission='write').evaluate(spec, {})
        self.assertTrue(result.allowed)
        self.assertTrue(result.requires_approval)
        self.assertIsInstance(result, PolicyDecision)
        self.assertEqual(result.policy, "approval")

    def test_policy_decisions_combine_fail_closed(self):
        result = PolicyDecision.combine([
            PolicyDecision(True, policy="approval"),
            PolicyDecision(False, reason="network denied", policy="execution"),
        ])
        self.assertFalse(result.allowed)
        self.assertFalse(result.requires_approval)
        self.assertEqual(result.reason, "network denied")
        self.assertEqual(result.policy, "composite")

    def test_composite_decision_is_bound_to_action_and_keeps_contributors(self):
        result = PolicyDecision.combine([
            PolicyDecision(True, policy="financial"),
            PolicyDecision(True, requires_approval=True, policy="approval"),
        ], action={"kind": "tool", "name": "portfolio.write", "actionId": "a1"},
           policy_version="policy-v2")
        payload = result.to_dict()
        self.assertTrue(result.requires_approval)
        self.assertTrue(result.decision_id.startswith("pd_"))
        self.assertEqual(result.action["actionId"], "a1")
        self.assertEqual(result.policy_version, "policy-v2")
        self.assertEqual([item["policy"] for item in payload["contributors"]],
                         ["financial", "approval"])
        self.assertEqual(payload["decisionId"], result.decision_id)

    def test_approved_write_is_allowed(self):
        spec = ToolSpec('write', 'builtin', 'write', 'write', permission='write')
        result = ApprovalPolicy(max_permission='network').evaluate(spec, {'approved_tools': ['write']})
        self.assertTrue(result.allowed)
        self.assertFalse(result.requires_approval)

    def test_trade_is_always_denied(self):
        spec = ToolSpec('trade', 'mcp', 'trade', 'trade', permission='trade')
        self.assertFalse(ApprovalPolicy(max_permission='trade').evaluate(spec, {}).allowed)

    def test_read_only_skill_cannot_escalate_tool(self):
        spec = ToolSpec('mcp:broker.write', 'mcp', 'write', 'write', permission='write')
        state = {'skill_constraints': [{'tools': ['mcp:broker.write'], 'permissions': ['read_only']}]}
        result = ApprovalPolicy(max_permission='write').evaluate(spec, state)
        self.assertFalse(result.allowed)

    def test_skill_permission_set_allows_highest_declared_capability(self):
        spec = ToolSpec('builtin:market.quote', 'builtin', 'quote', 'quote', permission='network')
        state = {'skill_constraints': [{
            'tools': ['builtin:market.quote'], 'permissions': ['read_only', 'network'],
        }]}
        result = ApprovalPolicy(max_permission='network').evaluate(spec, state)
        self.assertTrue(result.allowed)

    def test_multiple_matching_skills_intersect_permissions(self):
        spec = ToolSpec('mcp:broker.quote', 'mcp', 'quote', 'quote', permission='network')
        state = {'skill_constraints': [
            {'id': 'market', 'tools': ['mcp:broker.quote'], 'permissions': ['network']},
            {'id': 'restricted', 'tools': ['mcp:broker.quote'], 'permissions': ['read_only']},
        ]}
        result = ApprovalPolicy(max_permission='network').evaluate(spec, state)
        self.assertFalse(result.allowed)
        self.assertEqual(result.permission_context['skillCeiling'], 'read')
        self.assertEqual(result.permission_context['matchedSkillIds'], ['market', 'restricted'])

    def test_approval_context_explains_all_permission_layers(self):
        spec = ToolSpec('portfolio.write', 'builtin', 'write', 'write', permission='write')
        result = ApprovalPolicy(max_permission='network').evaluate(spec, {
            'active_node_permission_ceiling': 'write',
            'skill_constraints': [{
                'id': 'portfolio', 'tools': ['portfolio.write'], 'permissions': ['write'],
            }],
        })
        self.assertTrue(result.allowed)
        self.assertTrue(result.requires_approval)
        self.assertEqual(result.permission_context['runtimeCeiling'], 'network')
        self.assertEqual(result.permission_context['nodeCeiling'], 'write')
        self.assertEqual(result.permission_context['skillCeiling'], 'write')
        self.assertEqual(result.permission_context['effectiveCeiling'], 'network')

    def test_node_policy_can_only_reduce_runtime_ceiling(self):
        spec = ToolSpec('network', 'builtin', 'network', 'network', permission='network')
        result = ApprovalPolicy(max_permission='network').evaluate(
            spec, {'active_node_permission_ceiling': 'read'}
        )
        self.assertFalse(result.allowed)

    def test_node_policy_cannot_elevate_runtime_ceiling(self):
        spec = ToolSpec('network', 'builtin', 'network', 'network', permission='network')
        result = ApprovalPolicy(max_permission='read').evaluate(
            spec, {'active_node_permission_ceiling': 'write'}
        )
        self.assertFalse(result.allowed)


if __name__ == '__main__':
    unittest.main()
