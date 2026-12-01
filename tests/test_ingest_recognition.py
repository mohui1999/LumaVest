import unittest
from contextlib import nullcontext
from unittest.mock import patch

from lumavest.agent_runtime import recognize_preview


class FakeGateway:
    def chat(self, *_args, **_kwargs):
        return '{"resource":"holdings","market":"us","snapshotDate":"2026-09-15","rows":[]}'


class IngestRecognitionTests(unittest.TestCase):
    def test_recognition_creates_preview_from_structured_model_output(self):
        class Connection:
            def execute(self, *_args):
                return None

        preview = {"id": "p1", "status": "pending", "revision": 0}
        with patch("lumavest.agent_runtime.ingest_recognition.store.new_id", return_value="p1"), \
             patch("lumavest.agent_runtime.ingest_recognition.store.connect", return_value=nullcontext(Connection())), \
             patch("lumavest.agent_runtime.ingest_recognition.agent_store.preview", return_value=preview):
            result = recognize_preview(FakeGateway(), "录入持仓", [], "run-1", "session-1")
        self.assertEqual(result["id"], "p1")
        self.assertEqual(result["status"], "pending")


if __name__ == "__main__":
    unittest.main()
