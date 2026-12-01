import unittest

from lumavest.agent_runtime import (
    FinancialOpClass,
    RuntimeDependencies,
    RunState,
    default_financial_audit_gate,
    make_ingest_nodes,
)


def _seal_ladder(state: RunState, *, preview_id: str = "p1", revision: str = "1") -> None:
    gate = default_financial_audit_gate()
    state.values.setdefault("run_id", "run-1")
    state.values["preview_id"] = preview_id
    state.values["preview_revision"] = revision
    gate.seal(
        state.values, op_class=FinancialOpClass.DISCLOSE, actor="agent:ingest",
        preview_id=preview_id, revision=revision,
    )
    gate.seal(
        state.values, op_class=FinancialOpClass.CONFIRM, actor="user",
        preview_id=preview_id, revision=revision,
    )


class IngestNodeTests(unittest.TestCase):
    def test_nodes_pause_before_commit_until_confirmation(self):
        deps = RuntimeDependencies(
            recognize_preview=lambda *args: {"id": "p1", "payload": {"rows": []}},
            validate_payload=lambda payload: payload,
            commit_preview=lambda *args: {"ok": True},
        )
        nodes = make_ingest_nodes(deps)
        state = RunState(values={"query": "录入", "images": []})
        self.assertEqual(nodes["recognize_image"](state).state_patch["preview"]["id"], "p1")
        state.patch({"preview": {"id": "p1", "payload": {"rows": []}}})
        self.assertEqual(nodes["normalize_positions"](state).state_patch["normalized_payload"], {"rows": []})
        paused = nodes["approval_required"](state)
        self.assertEqual(paused.status, "awaiting_confirmation")
        self.assertEqual(paused.events[0].event, "ingest.preview.ready")
        self.assertEqual(paused.events[0].payload["previewId"], "p1")
        state.values["confirmed"] = True
        # 仅设 confirmed 不够：金融门控要求人类 confirm seal
        self.assertEqual(nodes["approval_required"](state).status, "awaiting_confirmation")
        _seal_ladder(state)
        self.assertEqual(nodes["approval_required"](state).status, "completed")

    def test_commit_persists_unknown_side_effect_when_sink_fails(self):
        def fail_commit(*_args):
            raise TimeoutError("broker timeout")

        deps = RuntimeDependencies(commit_preview=fail_commit)
        nodes = make_ingest_nodes(deps)
        state = RunState(values={
            "run_id": "run-1", "preview": {"id": "p1"},
            "validated_payload": {"resource": "holdings", "rows": []},
            "policy_decision": {"decisionId": "pd-1", "allowed": True,
                                 "action": {"actionId": "action-1"}},
        })
        _seal_ladder(state)
        result = nodes["commit"](state)
        self.assertEqual(result.status, "tool_error")
        self.assertEqual(result.state_patch["side_effect"]["status"], "unknown")
        self.assertEqual([event.event for event in result.events],
                         ["side_effect.started", "side_effect.failed"])

    def test_commit_records_side_effect_lifecycle_in_runtime_store(self):
        effects = []
        deps = RuntimeDependencies(commit_preview=lambda *_args: {"ok": True})
        nodes = make_ingest_nodes(deps)
        state = RunState(values={
            "run_id": "run-effect",
            "preview": {"id": "p1"},
            "validated_payload": {"resource": "holdings", "rows": []},
            "policy_decision": {"decisionId": "pd-1", "allowed": True,
                                 "action": {"actionId": "action-1"}},
            "record_side_effect": lambda *args: effects.append(args),
        })
        _seal_ladder(state, preview_id="p1", revision="1")

        result = nodes["commit"](state)

        self.assertEqual(result.state_patch["side_effect"]["status"], "succeeded")
        self.assertEqual([entry[2] for entry in effects], ["started", "succeeded"])
        self.assertEqual(effects[0][0:2], effects[1][0:2])

    def test_commit_denied_without_financial_ladder(self):
        deps = RuntimeDependencies(commit_preview=lambda *_args: {"ok": True})
        nodes = make_ingest_nodes(deps)
        state = RunState(values={
            "run_id": "run-denied",
            "preview": {"id": "p1"},
            "validated_payload": {"resource": "holdings", "rows": []},
            "policy_decision": {"decisionId": "pd-1", "allowed": True,
                                 "action": {"actionId": "action-1"}},
        })
        result = nodes["commit"](state)
        self.assertEqual(result.status, "tool_error")
        self.assertEqual(result.state_patch["side_effect"]["status"], "denied")


if __name__ == "__main__":
    unittest.main()
