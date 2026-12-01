import contextlib
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest.app_server import legacy_drain

_SENTINEL = "DO_NOT_PRINT_legacy_drain_test_secret"


def _create_database(path: Path, *, optional_tables: bool = True) -> None:
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE agent_execution_tasks (
                task_id TEXT PRIMARY KEY, status TEXT, run_id TEXT,
                worker_id TEXT, result_json TEXT, error TEXT
            );
            CREATE TABLE lasp_tasks (
                task_id TEXT PRIMARY KEY, run_id TEXT, status TEXT, input_json TEXT
            );
            CREATE TABLE run_checkpoints (
                run_id TEXT PRIMARY KEY, step TEXT, state_json TEXT
            );
            """
        )
        if optional_tables:
            connection.executescript(
                """
                CREATE TABLE agent_runs (run_id TEXT PRIMARY KEY, status TEXT, query TEXT);
                CREATE TABLE lasp_run_attempts (
                    run_id TEXT PRIMARY KEY, task_id TEXT, status TEXT
                );
                """
            )
        connection.executemany(
            "INSERT INTO lasp_tasks(task_id,run_id,status,input_json) VALUES(?,?,?,?)",
            [
                ("lasp-native", "run-native", "running", _SENTINEL),
                ("lasp-duplicate-a", "run-duplicate", "completed", _SENTINEL),
                ("lasp-duplicate-b", "run-duplicate", "failed", _SENTINEL),
                ("lasp-terminal", "run-terminal", "completed", _SENTINEL),
            ],
        )
        connection.executemany(
            """INSERT INTO agent_execution_tasks
               (task_id,status,run_id,worker_id,result_json,error) VALUES(?,?,?,?,?,?)""",
            [
                ("exec-native", "running", "run-native", _SENTINEL, _SENTINEL, _SENTINEL),
                ("exec-unmapped", "pending", "run-old", _SENTINEL, _SENTINEL, _SENTINEL),
                ("exec-terminal", "completed", "run-terminal", _SENTINEL, _SENTINEL, _SENTINEL),
                ("exec-no-run", "running", None, _SENTINEL, _SENTINEL, _SENTINEL),
                ("exec-future-status", "future_status", "run-future", _SENTINEL, _SENTINEL, _SENTINEL),
            ],
        )
        connection.executemany(
            "INSERT INTO run_checkpoints(run_id,step,state_json) VALUES(?,?,?)",
            [
                ("run-old", "awaiting_execution", _SENTINEL),
                ("run-gone", "failed", _SENTINEL),
                ("run-native", "failed", _SENTINEL),
                ("run-terminal", "done", _SENTINEL),
                ("run-still-running", "running", _SENTINEL),
                ("run-awaiting-confirmation", "awaiting_confirmation", _SENTINEL),
                ("run-cancelled", "cancelled", _SENTINEL),
                ("run-timeout", "timeout", _SENTINEL),
                ("run-future-status", "future_status", _SENTINEL),
            ],
        )
        if optional_tables:
            connection.executemany(
                "INSERT INTO agent_runs(run_id,status,query) VALUES(?,?,?)",
                [
                    ("run-old", "running", _SENTINEL),
                    ("run-native", "failed", _SENTINEL),
                    ("run-no-checkpoint", "running", _SENTINEL),
                    ("run-cancelled", "cancelled", _SENTINEL),
                    ("run-timeout", "timeout", _SENTINEL),
                    ("run-future-status", "future_status", _SENTINEL),
                ],
            )
            connection.executemany(
                "INSERT INTO lasp_run_attempts(run_id,task_id,status) VALUES(?,?,?)",
                [("run-native", "lasp-native", "running")],
            )


def _snapshot(path: Path) -> str:
    with sqlite3.connect(path) as connection:
        schema = connection.execute(
            "SELECT type,name,sql FROM sqlite_master ORDER BY type,name"
        ).fetchall()
        tables = [row[1] for row in schema if row[0] == "table"]
        data = {
            table: connection.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
            for table in tables
        }
    return hashlib.sha256(repr((schema, data)).encode()).hexdigest()


class LegacyDrainInventoryTests(unittest.TestCase):
    def test_reports_only_aggregates_and_hides_payloads_and_identifiers(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "inventory.db"
            _create_database(database)
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                exit_code = legacy_drain.main(["--database", str(database)])

        self.assertEqual(exit_code, 0)
        output = stdout.getvalue()
        result = json.loads(output)
        self.assertEqual(result["schemaVersion"], 3)
        self.assertEqual(result["unmappedExecutionTasks"], 3)
        self.assertEqual(
            result["unmappedExecutionTaskStatusCounts"]["pending"], 1
        )
        self.assertEqual(
            result["unmappedExecutionTaskStatusCounts"]["running"], 1
        )
        self.assertEqual(
            result["unmappedExecutionTaskStatusCounts"]["other"], 1
        )
        self.assertEqual(
            sum(result["unmappedExecutionTaskStatusCounts"].values()),
            result["unmappedExecutionTasks"],
        )
        self.assertEqual(result["unmappedActiveExecutionTasks"], 2)
        self.assertEqual(result["duplicateRunMappings"], 1)
        self.assertEqual(result["legacyRecoverableCheckpoints"], 7)
        self.assertEqual(result["legacyNonterminalRuns"], 8)
        self.assertEqual(result["statusCounts"]["agent_execution_tasks"]["running"], 2)
        self.assertEqual(result["statusCounts"]["agent_execution_tasks"]["pending"], 1)
        self.assertEqual(result["statusCounts"]["agent_execution_tasks"]["completed"], 1)
        self.assertEqual(result["statusCounts"]["agent_execution_tasks"]["other"], 1)
        self.assertEqual(result["statusCounts"]["run_checkpoints"]["running"], 1)
        self.assertEqual(result["statusCounts"]["run_checkpoints"]["awaiting_confirmation"], 1)
        self.assertEqual(result["statusCounts"]["run_checkpoints"]["other"], 3)
        self.assertEqual(result["statusCounts"]["lasp_tasks"]["completed"], 2)
        self.assertEqual(result["statusCounts"]["lasp_tasks"]["failed"], 1)
        for forbidden in (
            _SENTINEL,
            "run-native",
            "run-old",
            "exec-unmapped",
            "exec-no-run",
            "exec-future-status",
            "lasp-native",
            "worker_id",
            "query",
            "input_json",
            "state_json",
            "result_json",
            "error",
        ):
            self.assertNotIn(forbidden, output)

    def test_opens_database_with_ro_uri_and_leaves_schema_and_data_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "inventory.db"
            _create_database(database)
            before = _snapshot(database)
            stdout = io.StringIO()
            connect = sqlite3.connect
            with patch.object(
                legacy_drain.sqlite3, "connect", wraps=connect
            ) as connect_spy, contextlib.redirect_stdout(stdout):
                self.assertEqual(legacy_drain.main(["--database", str(database)]), 0)

            uri, = connect_spy.call_args.args
            self.assertTrue(uri.endswith("?mode=ro"))
            self.assertTrue(connect_spy.call_args.kwargs["uri"])
            self.assertEqual(_snapshot(database), before)

            read_only_uri = f"{database.resolve().as_uri()}?mode=ro"
            with (
                sqlite3.connect(read_only_uri, uri=True) as connection,
                self.assertRaises(sqlite3.OperationalError),
            ):
                connection.execute("UPDATE lasp_tasks SET status='changed'")

    def test_missing_optional_tables_are_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "minimal.db"
            _create_database(database, optional_tables=False)
            result = legacy_drain.inventory(database)

        self.assertNotIn("agent_runs", result["statusCounts"])
        self.assertNotIn("lasp_run_attempts", result["statusCounts"])
        self.assertEqual(result["legacyNonterminalRuns"], 7)

    def test_uses_one_read_transaction_for_schema_and_all_aggregates(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "snapshot.db"
            _create_database(database)
            validate_schema = legacy_drain._validate_schema

            def assert_snapshot_transaction(connection):
                self.assertTrue(connection.in_transaction)
                return validate_schema(connection)

            with patch.object(
                legacy_drain, "_validate_schema", side_effect=assert_snapshot_transaction
            ):
                result = legacy_drain.inventory(database)

        self.assertEqual(result["legacyNonterminalRuns"], 8)

    def test_accepts_database_created_by_real_schema_and_migrations(self):
        from lumavest.app_server import SqliteProtocolStore
        from lumavest.db.store import init_db

        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "initialized.sqlite"
            init_db(database)
            SqliteProtocolStore(database)

            result = legacy_drain.inventory(database)

        self.assertEqual(result["unmappedExecutionTasks"], 0)
        self.assertEqual(result["legacyRecoverableCheckpoints"], 0)
        self.assertEqual(result["legacyNonterminalRuns"], 0)

    def test_missing_required_table_fails_closed_without_json_output(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "incomplete.db"
            with sqlite3.connect(database) as connection:
                connection.execute("CREATE TABLE lasp_tasks (task_id TEXT)")
            stdout = io.StringIO()
            stderr = io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                exit_code = legacy_drain.main(["--database", str(database)])

        self.assertEqual(exit_code, 2)
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("required table is missing", stderr.getvalue())
        self.assertIn("agent_execution_tasks", stderr.getvalue())

    def test_missing_required_column_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "bad-columns.db"
            with sqlite3.connect(database) as connection:
                connection.executescript(
                    """
                    CREATE TABLE agent_execution_tasks (status TEXT);
                    CREATE TABLE lasp_tasks (task_id TEXT, run_id TEXT, status TEXT);
                    CREATE TABLE run_checkpoints (run_id TEXT, step TEXT);
                    """
                )
            with self.assertRaisesRegex(legacy_drain.InventoryError, "agent_execution_tasks"):
                legacy_drain.inventory(database)

    def test_database_argument_is_required(self):
        with self.assertRaises(SystemExit) as raised:
            legacy_drain.main([])

        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
