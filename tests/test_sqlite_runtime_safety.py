import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest.db import store


class SqliteRuntimeSafetyTests(unittest.TestCase):
    def test_desktop_prepares_frozen_worker_before_startup(self):
        from lumavest import desktop

        with patch.object(desktop.multiprocessing, "freeze_support") as freeze_support:
            desktop._prepare_multiprocessing()
        freeze_support.assert_called_once_with()

    def test_database_uses_wal_after_initialization_without_reopening_journal_per_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "lumavest.db"
            store.init_db(db)
            with store.connect(db) as conn:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
                self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")


if __name__ == "__main__":
    unittest.main()
