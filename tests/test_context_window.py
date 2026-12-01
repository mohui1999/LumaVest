import unittest
from unittest.mock import patch


class ContextWindowIntegrationTests(unittest.TestCase):
    def test_hybrid_entry_injects_bounded_context(self):
        from lumavest.orchestrator.hybrid_entry import stream_hybrid_run

        registry_obj = type("Registry", (), {"tool_registry": None, "skills": [], "workflows": {}})()
        with patch("lumavest.orchestrator.hybrid_entry.build_configured_registry", return_value=registry_obj), \
             patch("lumavest.orchestrator.hybrid_entry.build_lumavest_runtime") as build, \
             patch("lumavest.orchestrator.hybrid_entry.assemble_session_context", return_value={
                 "messages": [{"role": "user", "content": "旧问题"}],
                 "digest": {"references": []}, "token_est": 20, "truncated": False,
             }), \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]), \
             patch("lumavest.orchestrator.hybrid_entry.ensure_session_user_message"):
            runtime = build.return_value
            runtime.run_until_pause_stream.return_value = []
            list(stream_hybrid_run("新的问题", session_id="session-context-test", run_id="run-context-test"))
            state = runtime.run_until_pause_stream.call_args.args[0]
            self.assertIn("session_context", state.values)
            self.assertIn("user_preferences", state.values)
            self.assertLessEqual(state.values["session_context"]["token_est"], 8400)


if __name__ == "__main__":
    unittest.main()
