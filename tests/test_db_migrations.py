import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest.db import store
from lumavest.db.migrations import MIGRATIONS_DIR, SchemaInvariantError
from lumavest.server import initialize_local_service


class DatabaseMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database = Path(self.temp_dir.name) / "lumavest.db"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_init_db_validates_current_schema_and_is_idempotent(self):
        first_path = store.init_db(self.database)
        second_path = store.init_db(self.database)

        self.assertEqual(first_path, self.database)
        self.assertEqual(second_path, self.database)
        with store.connect(self.database) as conn:
            version = int(conn.execute(
                "SELECT value FROM schema_meta WHERE key='schema_version'"
            ).fetchone()[0])
            latest_migration = max(
                int(path.name[:3])
                for path in MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql")
            )
            self.assertEqual(version, latest_migration)

    def test_init_db_repairs_legacy_duplicate_version_migrations(self):
        store.init_db(self.database)
        with store.connect(self.database) as conn:
            conn.execute("DROP INDEX idx_memories_project_scope")
            for column in ("agent_id", "task_id", "project_id", "workspace_id"):
                conn.execute(f'ALTER TABLE memories DROP COLUMN "{column}"')
            conn.execute("DROP TABLE memory_conflicts")
            conn.execute(
                "UPDATE schema_meta SET value='18' WHERE key='schema_version'"
            )

        store.init_db(self.database)

        with store.connect(self.database) as conn:
            memory_columns = {
                row["name"] for row in conn.execute("PRAGMA table_info(memories)")
            }
            self.assertTrue({"workspace_id", "project_id", "task_id", "agent_id"} <= memory_columns)
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_conflicts'"
            ).fetchone())
            self.assertIsNotNone(conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name='idx_memories_project_scope'"
            ).fetchone())

    def test_init_db_fails_closed_when_latest_schema_is_missing_a_required_column(self):
        store.init_db(self.database)
        with store.connect(self.database) as conn:
            conn.execute("DROP INDEX idx_memories_project_scope")
            conn.execute('ALTER TABLE memories DROP COLUMN "project_id"')

        with self.assertRaisesRegex(SchemaInvariantError, r"memories\.project_id"):
            store.init_db(self.database)

    def test_init_db_fails_closed_when_required_index_definition_is_wrong(self):
        store.init_db(self.database)
        with store.connect(self.database) as conn:
            conn.execute("DROP INDEX idx_memories_project_scope")
            conn.execute(
                "CREATE INDEX idx_memories_project_scope ON memories(type)"
            )

        with self.assertRaisesRegex(SchemaInvariantError, "index definitions differ"):
            store.init_db(self.database)

    def test_init_db_does_not_recreate_a_missing_existing_schema_version(self):
        store.init_db(self.database)
        with store.connect(self.database) as conn:
            conn.execute("DELETE FROM schema_meta WHERE key='schema_version'")

        with self.assertRaisesRegex(SchemaInvariantError, "schema_version is missing"):
            store.init_db(self.database)

    def test_service_startup_propagates_schema_invariant_failure(self):
        store.init_db(self.database)
        with store.connect(self.database) as conn:
            conn.execute("DROP INDEX idx_memories_project_scope")
            conn.execute('ALTER TABLE memories DROP COLUMN "project_id"')

        with (
            patch("lumavest.paths.db_path", return_value=self.database),
            patch("lumavest.server._configure_logging"),
            patch("lumavest.server.cfg_mod.load", return_value=object()),
            patch("lumavest.server.cfg_mod.validate_runtime_config"),
            self.assertRaisesRegex(SchemaInvariantError, r"memories\.project_id"),
        ):
            asyncio.run(initialize_local_service())


if __name__ == "__main__":
    unittest.main()
