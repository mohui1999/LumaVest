import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest import agent_logging


class AgentLoggingTests(unittest.TestCase):
    def test_event_is_json_and_prompt_is_summarized(self):
        with tempfile.TemporaryDirectory() as directory:
            log_dir = Path(directory) / "logs"
            with patch("lumavest.paths.data_dir", return_value=Path(directory)):
                agent_logging.write_agent_event(
                    "run-test", "planner.action",
                    {"query": "我的完整私密问题", "tool": "market.quote", "apiKey": "do-not-log"},
                    session_id="sess-test", sequence=3,
                )
            for handler in agent_logging._LOGGER.handlers:
                handler.flush()
            record = json.loads((log_dir / "agent.log").read_text(encoding="utf-8").strip())
            self.assertEqual(record["event"], "planner.action")
            self.assertEqual(record["payload"]["query"]["chars"], 8)
            self.assertEqual(record["payload"]["apiKey"], "[REDACTED]")


if __name__ == "__main__":
    unittest.main()
