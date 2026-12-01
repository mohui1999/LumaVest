import unittest
from contextlib import nullcontext
from unittest.mock import patch

from lumavest.agent_runtime import edit_preview


class IngestPreviewTests(unittest.TestCase):
    def test_edit_preserves_image_refs_and_increments_revision(self):
        class Connection:
            def execute(self, *_args):
                return None

        current = {"status": "pending", "revision": 2, "payload": {"imageRefs": ["image-1"]}}
        updated = {"status": "pending", "revision": 3}
        payload = {"resource": "holdings", "market": "us", "snapshotDate": "2026-09-15",
                   "rows": [{"symbol": "AAPL", "quantity": 1, "avgCost": 100,
                              "currency": "USD", "brokerName": "Demo"}]}
        with patch("lumavest.agent_runtime.ingest_preview.store.atomic", return_value=nullcontext(Connection())), \
             patch("lumavest.agent_runtime.ingest_preview.agent_store.preview", side_effect=[current, updated]):
            result = edit_preview("p1", payload, 2)
        self.assertEqual(result["revision"], 3)

    def test_stale_revision_is_rejected(self):
        current = {"status": "pending", "revision": 4, "payload": {}}
        payload = {"resource": "holdings", "market": "us", "snapshotDate": "2026-09-15",
                   "rows": [{"symbol": "AAPL", "quantity": 1, "avgCost": 100,
                              "currency": "USD", "brokerName": "Demo"}]}
        with patch("lumavest.agent_runtime.ingest_preview.store.atomic", return_value=nullcontext(object())), \
             patch("lumavest.agent_runtime.ingest_preview.agent_store.preview", return_value=current):
            with self.assertRaises(ValueError):
                edit_preview("p1", payload, 3)


if __name__ == "__main__":
    unittest.main()
