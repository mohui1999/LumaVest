import unittest
from unittest.mock import patch

from lumavest.agent_runtime import (build_lumavest_runtime, ExecutionEnvironmentRegistry,
                                    NodeExecutor, NodePolicy, NodeResult, RunState)
from lumavest.agent_runtime import InMemoryAsyncExecutionEnvironment, WorkerExecutionEnvironment
from lumavest.config import Config
from lumavest.tools import ToolRegistry, ToolSpec
from lumavest.agent_runtime import build_execution_environment
from lumavest.worker import build_worker_operation_registry


class ConfiguredRuntimeTests(unittest.TestCase):
    def test_configured_async_node_is_promoted_to_durable_queue_operation(self):
        cfg = Config()
        cfg.context.async_execution_environment = "durable-queue"
        cfg.context.async_nodes = ["research.context_builder"]
        runtime = build_lumavest_runtime(
            cfg=cfg,
            planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
        )
        self.assertTrue(callable(runtime.workflows["research"].nodes["context_builder"].async_handler))
        operations = build_worker_operation_registry(cfg)
        self.assertEqual(operations.registered_operations, (("research", "context_builder"),))

    def test_worker_registry_rejects_unknown_or_unconfigured_async_nodes(self):
        cfg = Config()
        cfg.context.async_execution_environment = "durable-queue"
        with self.assertRaisesRegex(ValueError, "no configured async_nodes"):
            build_worker_operation_registry(cfg)
        cfg.context.async_nodes = ["research.not-a-node"]
        with self.assertRaisesRegex(ValueError, "unknown async workflow node"):
            build_worker_operation_registry(cfg)

    def test_execution_environment_factory_supports_local_and_isolated(self):
        local = build_execution_environment("local")
        isolated = build_execution_environment("isolated-process")
        self.assertEqual(local.id, "local-process")
        self.assertIn("timeout-observe", local.capabilities)
        self.assertEqual(isolated.id, "isolated-process")
        self.assertIn("hard-timeout", isolated.capabilities)
        self.assertIn("hard-cancel", isolated.capabilities)
        self.assertIn("process-isolation", isolated.capabilities)
        with self.assertRaises(ValueError):
            build_execution_environment("remote-worker")

    def test_configured_registry_becomes_runtime_tool_executor(self):
        registry = ToolRegistry()
        registry.register(ToolSpec("market.quote", "mcp", "quote", "quote"), lambda args, ctx: {"price": 1})
        fake_skills = []
        with patch("lumavest.extensions.build_registry", return_value=registry), \
             patch("lumavest.extensions.enabled_skills", return_value=fake_skills):
            runtime = build_lumavest_runtime(
                cfg=object(),
                planner_decide=lambda envelope: {"action": {"kind": "tool", "name": "market.quote"}},
            )
        self.assertIn("market.quote", runtime.planner.guard.tools)
        self.assertEqual(runtime.runtime_metadata["tools"]["versions"]["market.quote"], "")
        result = runtime.execute_tool(
            __import__("lumavest.agent_runtime", fromlist=["Action"]).Action("tool", "market.quote"),
            __import__("lumavest.agent_runtime", fromlist=["RunState"]).RunState(values={"run_id": "r"}),
        )
        self.assertTrue(result.state_patch["last_tool_result"]["ok"])

    def test_approval_policy_is_loaded_from_extensions_config(self):
        cfg = Config()
        cfg.extensions.approval_timeout_sec = 37
        cfg.extensions.deny_trade = False
        registry = ToolRegistry()
        registry.register(ToolSpec("market.quote", "mcp", "quote", "quote"), lambda args, ctx: {"price": 1})
        with patch("lumavest.extensions.build_registry", return_value=registry), \
             patch("lumavest.extensions.enabled_skills", return_value=[]):
            runtime = build_lumavest_runtime(
                cfg=cfg,
                planner_decide=lambda envelope: {"action": {"kind": "finish", "name": "finish"}},
            )
        self.assertEqual(runtime.execute_tool.approval_policy.approval_timeout_sec, 37)
        self.assertFalse(runtime.execute_tool.approval_policy.deny_trade)

    def test_execution_environment_registry_is_injectable_at_node_boundary(self):
        class RemoteFixture:
            id = "remote-fixture"
            version = "test-v1"
            capabilities = ("hard-timeout", "hard-cancel")

            def run(self, handler, state, timeout_sec):
                return handler(state)

        environments = ExecutionEnvironmentRegistry({"remote": RemoteFixture})
        executor = NodeExecutor(environment_registry=environments)
        result, attempt = executor.execute(
            lambda _state: NodeResult({"environment": "remote"}), RunState(),
            NodePolicy(execution_environment="remote", requires_hard_timeout=True),
        )
        self.assertEqual(result.state_patch["environment"], "remote")
        self.assertEqual(attempt, 1)

    def test_configured_node_retry_backoff_reaches_runtime_policy(self):
        cfg = Config()
        cfg.context.node_policies["research.context_builder"] = {
            "max_attempts": 2,
            "retryable_errors": ["ValueError"],
            "retry_backoff_sec": 0.25,
        }
        runtime = build_lumavest_runtime(
            cfg=cfg,
            planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
        )
        policy = runtime.workflow_runtime.policies["context_builder"]
        self.assertEqual(policy.retryable_errors, ("ValueError",))
        self.assertEqual(policy.retry_backoff_sec, 0.25)

    def test_configured_hard_cancel_policy_wires_isolated_process(self):
        cfg = Config()
        cfg.context.node_policies["research.context_builder"] = {
            "requires_hard_cancel": True,
            "requires_hard_timeout": True,
        }
        runtime = build_lumavest_runtime(
            cfg=cfg,
            planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
        )
        policy = runtime.workflow_runtime.policies["context_builder"]
        self.assertTrue(policy.requires_hard_cancel)
        self.assertEqual(policy.execution_environment, "isolated-process")

    def test_worker_environment_adapts_async_backend_to_node_run_contract(self):
        backend = InMemoryAsyncExecutionEnvironment()
        environment = WorkerExecutionEnvironment(backend, poll_interval_sec=0.001)
        result = environment.run(
            lambda _state: NodeResult({"worker": "ok"}), RunState(), timeout_sec=1,
        )
        self.assertEqual(result.state_patch["worker"], "ok")


if __name__ == "__main__":
    unittest.main()
