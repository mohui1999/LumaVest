import unittest
from unittest.mock import patch

from lumavest.orchestrator import runtime


class CanonicalEntryTests(unittest.TestCase):
    def test_stream_run_delegates_to_hybrid_entry(self):
        with patch("lumavest.orchestrator.hybrid_entry.stream_hybrid_run", return_value=iter([("run.end", {})])) as hybrid:
            result = list(runtime.stream_run("完成", run_id="run-1"))
        self.assertEqual(result, [("run.end", {})])
        hybrid.assert_called_once()


if __name__ == "__main__":
    unittest.main()
