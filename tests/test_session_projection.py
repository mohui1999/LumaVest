"""Session list / rename / close projection over Protocol Store + legacy."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from lumavest.app_server import AppServer, InMemoryProtocolStore, SqliteProtocolStore
from lumavest.app_server.session_projection import (
    close_projected_session,
    project_session_list,
    rename_projected_session,
)
from lumavest.db import store


class SessionProjectionUnitTests(unittest.TestCase):
    def test_lasp_only_session_lists_with_task_metadata(self):
        protocol = InMemoryProtocolStore()
        session = protocol.create_session(title="新投研任务")
        task = protocol.create_task(session.session_id, {
            "text": "分析 NVDA 的景气度",
            "runId": "run-lasp-only-1",
        })
        protocol.update_task_status(task.task_id, "completed")

        rows = project_session_list(
            protocol_store=protocol,
            legacy_rows=[],
            limit=20,
        )

        self.assertEqual(len(rows), 1)
        item = rows[0]
        self.assertEqual(item["id"], session.session_id)
        self.assertEqual(item["title"], "分析 NVDA 的景气度")
        self.assertEqual(item["run_count"], 1)
        self.assertEqual(item["latest_run_id"], "run-lasp-only-1")
        self.assertEqual(item["latest_run_status"], "done")
        self.assertEqual(item["source"], "lasp")
        self.assertFalse(item["running"])
        self.assertEqual(item["progress_pct"], 100)
        self.assertEqual(item["progress_label"], "已完成")

    def test_running_task_exposes_sidebar_progress(self):
        protocol = InMemoryProtocolStore()
        session = protocol.create_session(title="长研究")
        task = protocol.create_task(session.session_id, {
            "text": "本周持仓复盘",
            "runId": "run-live-1",
        })
        protocol.update_task_status(task.task_id, "running")

        rows = project_session_list(
            protocol_store=protocol,
            legacy_rows=[],
            active_session_ids={session.session_id},
            limit=20,
        )
        item = rows[0]
        self.assertTrue(item["running"])
        self.assertEqual(item["progress_label"], "分析中")
        self.assertEqual(item["progress_pct"], 55)

    def test_merge_prefers_lasp_and_keeps_legacy_only_rows(self):
        protocol = InMemoryProtocolStore()
        lasp = protocol.create_session(title="LASP 会话", session_id="session-shared")
        protocol.create_task(lasp.session_id, {"text": "native query", "runId": "run-native"})

        legacy_rows = [
            {
                "id": "session-shared",
                "title": "should not win",
                "status": "active",
                "created_at": "2000-01-01 00:00:00",
                "updated_at": "2000-01-01 00:00:00",
                "message_count": 3,
                "run_count": 2,
                "latest_run_id": "run-legacy",
                "latest_run_status": "done",
            },
            {
                "id": "sess_legacy_only",
                "title": "历史会话",
                "status": "active",
                "created_at": "2001-01-01 00:00:00",
                "updated_at": "2001-01-01 00:00:00",
                "message_count": 1,
                "run_count": 1,
                "latest_run_id": "run-old",
                "latest_run_status": "failed",
            },
        ]

        rows = project_session_list(
            protocol_store=protocol,
            legacy_rows=legacy_rows,
            limit=20,
        )
        by_id = {item["id"]: item for item in rows}

        self.assertEqual(set(by_id), {"session-shared", "sess_legacy_only"})
        shared = by_id["session-shared"]
        self.assertEqual(shared["source"], "lasp")
        self.assertEqual(shared["title"], "LASP 会话")
        self.assertEqual(shared["run_count"], 2)  # max(lasp=1, legacy=2)
        self.assertEqual(shared["message_count"], 3)
        self.assertEqual(shared["latest_run_id"], "run-native")

        legacy = by_id["sess_legacy_only"]
        self.assertEqual(legacy["source"], "legacy")
        self.assertEqual(legacy["title"], "历史会话")

    def test_search_filters_merged_titles(self):
        protocol = InMemoryProtocolStore()
        protocol.create_session(title="芯片研究")
        protocol.create_session(title="宏观研究")
        rows = project_session_list(protocol_store=protocol, query="芯片", limit=10)
        self.assertEqual([item["title"] for item in rows], ["芯片研究"])

    def test_rename_and_close_update_protocol_store(self):
        protocol = InMemoryProtocolStore()
        session = protocol.create_session(title="旧标题")
        legacy = {}

        def legacy_get(session_id: str):
            return legacy.get(session_id)

        def legacy_rename(session_id: str, title: str) -> None:
            legacy[session_id] = {"id": session_id, "title": title}

        def legacy_close(session_id: str) -> None:
            legacy[session_id] = {**legacy.get(session_id, {}), "status": "closed"}

        title = rename_projected_session(
            session.session_id,
            "新标题",
            protocol_store=protocol,
            legacy_rename=legacy_rename,
            legacy_get=legacy_get,
        )
        self.assertEqual(title, "新标题")
        self.assertEqual(protocol.get_session(session.session_id).title, "新标题")

        close_projected_session(
            session.session_id,
            protocol_store=protocol,
            legacy_close=legacy_close,
            legacy_get=legacy_get,
        )
        self.assertEqual(protocol.get_session(session.session_id).status, "closed")


class SessionProjectionApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = Path(self.tmp.name) / "session-projection.db"
        path_patch = patch("lumavest.paths.db_path", return_value=self.db_path)
        path_patch.start()
        self.addCleanup(path_patch.stop)
        store.init_db()

        from lumavest.agent_api import router

        self.protocol = SqliteProtocolStore(self.db_path)
        self.server = AppServer(self.protocol)
        self.app = FastAPI()
        self.app.include_router(router)

    def test_api_lists_lasp_only_session_without_agent_store_runs(self):
        session = self.protocol.create_session(title="新投研任务")
        task = self.protocol.create_task(session.session_id, {
            "text": "只存在于 LASP 的任务",
            "runId": "run-api-lasp-only",
        })
        self.protocol.update_task_status(task.task_id, "completed")

        with patch("lumavest.agent_api._lasp_server", return_value=self.server), \
             TestClient(self.app) as client:
            response = client.get("/api/agent/sessions?limit=40")

        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["sessions"]
        match = next(item for item in rows if item["id"] == session.session_id)
        self.assertEqual(match["title"], "只存在于 LASP 的任务")
        self.assertEqual(match["run_count"], 1)
        self.assertEqual(match["latest_run_id"], "run-api-lasp-only")
        self.assertEqual(match["latest_run_status"], "done")
        self.assertEqual(match["source"], "lasp")

    def test_api_merges_and_dedupes_shared_session_id(self):
        legacy_id = store.create_session("legacy title")
        # Shared SQLite sessions table: Protocol Store sees the same row.
        self.protocol.create_task(legacy_id, {
            "text": "native enrichment",
            "runId": "run-shared-native",
        })
        store.create_run("legacy run query", session_id=legacy_id)

        with patch("lumavest.agent_api._lasp_server", return_value=self.server), \
             TestClient(self.app) as client:
            response = client.get("/api/agent/sessions?limit=40")

        self.assertEqual(response.status_code, 200, response.text)
        rows = [item for item in response.json()["sessions"] if item["id"] == legacy_id]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source"], "lasp")
        self.assertGreaterEqual(rows[0]["run_count"], 1)

    def test_api_replays_native_prompts_in_submission_order(self):
        session = self.protocol.create_session(title="Replay")
        first = self.protocol.create_task(session.session_id, {
            "query": "Show a stock chart", "runId": "run-z",
        }, task_id="task-z")
        second = self.protocol.create_task(session.session_id, {
            "text": "Get the current stock price", "runId": "run-a",
        }, task_id="task-a")
        with store.connect() as conn:
            conn.execute(
                "UPDATE lasp_tasks SET created_at = ? WHERE task_id IN (?, ?)",
                ("2026-01-05 09:00:00", first.task_id, second.task_id),
            )

        with (
            patch("lumavest.agent_api._lasp_server", return_value=self.server),
            TestClient(self.app) as client,
        ):
            response = client.get(f"/api/agent/sessions/{session.session_id}/replay")

        self.assertEqual(response.status_code, 200, response.text)
        runs = response.json()["runs"]
        self.assertEqual([turn["query"] for turn in runs], [
            "Show a stock chart", "Get the current stock price",
        ])

    def test_api_rename_and_close_update_protocol_store(self):
        session = self.protocol.create_session(title="待改名")
        with patch("lumavest.agent_api._lasp_server", return_value=self.server), \
             TestClient(self.app) as client:
            renamed = client.put(
                f"/api/agent/sessions/{session.session_id}",
                json={"title": "协议改名"},
            )
            self.assertEqual(renamed.status_code, 200, renamed.text)
            self.assertEqual(renamed.json()["title"], "协议改名")
            closed = client.post(f"/api/agent/sessions/{session.session_id}/close")
            self.assertEqual(closed.status_code, 200, closed.text)

        refreshed = self.protocol.get_session(session.session_id)
        self.assertIsNotNone(refreshed)
        self.assertEqual(refreshed.title, "协议改名")
        self.assertEqual(refreshed.status, "closed")

        with patch("lumavest.agent_api._lasp_server", return_value=self.server), \
             TestClient(self.app) as client:
            listed = client.get("/api/agent/sessions?limit=40").json()["sessions"]
        self.assertFalse(any(item["id"] == session.session_id for item in listed))


if __name__ == "__main__":
    unittest.main()
