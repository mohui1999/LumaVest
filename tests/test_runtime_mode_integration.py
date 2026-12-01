import unittest
from unittest.mock import patch
from lumavest.orchestrator import runtime

class CanonicalRuntimeIntegrationTests(unittest.TestCase):
    def test_stream_path_is_canonical_hybrid(self):
        with patch("lumavest.orchestrator.hybrid_entry.stream_hybrid_run", return_value=iter([("run.end", {"status": "done"})])):
            self.assertEqual(list(runtime.stream_run("x")), [("run.end", {"status": "done"})])

if __name__ == "__main__": unittest.main()
