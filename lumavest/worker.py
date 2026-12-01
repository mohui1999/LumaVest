"""Remote durable-worker process entry point.

The worker rebuilds the local canonical graph, registers only configured async
nodes, and consumes declarative tasks from the control plane.  It never loads
or executes a Python callable supplied by HTTP or a checkpoint.
"""
from __future__ import annotations

import argparse
import logging
import signal
import threading
from typing import Any, Sequence

from lumavest import config
from lumavest.agent_runtime import HttpDurableTaskWorker, HttpWorkerRunner
from lumavest.agent_runtime import WorkerOperationRegistry, build_lumavest_runtime


def build_worker_operation_registry(cfg: Any) -> WorkerOperationRegistry:
    """Build the local-only allowlist used by the durable worker process."""
    context = getattr(cfg, "context", None)
    if getattr(context, "async_execution_environment", "local") != "durable-queue":
        raise ValueError("remote worker requires async_execution_environment=durable-queue")
    runtime = build_lumavest_runtime(
        cfg=cfg,
        planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
    )
    operations = WorkerOperationRegistry()
    if not operations.register_async_workflows(runtime.workflows):
        raise ValueError("remote worker has no configured async_nodes")
    return operations


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run a LumaVest durable remote worker")
    parser.add_argument("--controller-url", required=True,
                        help="Agent control-plane base URL, ending in /api/agent")
    parser.add_argument("--worker-id", default=None)
    parser.add_argument("--idle-sleep-sec", type=float, default=1.0)
    parser.add_argument("--once", action="store_true", help="process at most one queued task")
    args = parser.parse_args(argv)
    cfg = config.validate_runtime_config(config.load(reload=True))
    token = getattr(cfg.worker, "api_token", None)
    bearer_token = token.get_secret_value() if token else None
    if not bearer_token:
        parser.error("LUMAVEST_WORKER__API_TOKEN is required for a remote worker")
    operations = build_worker_operation_registry(cfg)
    worker = HttpDurableTaskWorker(
        args.controller_url, worker_id=args.worker_id,
        timeout=cfg.worker.request_timeout_sec, bearer_token=bearer_token,
    )
    runner = HttpWorkerRunner(worker, operations)
    if args.once:
        runner.run_once()
        return

    stop = threading.Event()
    def request_stop(_signum: int, _frame: object) -> None:
        stop.set()
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    runner.run_forever(
        stop_requested=stop.is_set, idle_sleep_sec=args.idle_sleep_sec,
        on_error=lambda error: logging.exception("durable worker task failed: %s", error),
    )


if __name__ == "__main__":  # pragma: no cover - package script entry point
    main()
