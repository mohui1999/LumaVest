import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from lumavest.app_server.api_spec import (
    COMMANDS,
    EVENTS,
    SERVER_CAPABILITIES,
    SERVER_REQUESTS,
    TRANSPORTS,
)
from lumavest.app_server.server import SERVER_CAPABILITIES as SERVER_CAPABILITIES_FROM_SERVER

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts" / "generate_lasp_api_docs.py"


class LaspApiDocsTests(unittest.TestCase):
    def test_server_and_public_api_surface_share_capability_lists(self):
        self.assertEqual(SERVER_CAPABILITIES_FROM_SERVER, SERVER_CAPABILITIES)
        self.assertEqual(SERVER_CAPABILITIES["commands"], [name for name, _ in COMMANDS])
        self.assertEqual(SERVER_CAPABILITIES["events"], [name for name, _ in EVENTS])
        self.assertEqual(SERVER_CAPABILITIES["serverRequests"], [name for name, _ in SERVER_REQUESTS])
        self.assertEqual(SERVER_CAPABILITIES["transports"], [name for name, _ in TRANSPORTS])

    def test_generator_writes_and_detects_stale_api_docs(self):
        with TemporaryDirectory() as directory:
            output = Path(directory) / "LASP-V1.md"
            command = [sys.executable, str(GENERATOR), "--output", str(output)]
            for args in (command, [*command, "--check"]):
                result = subprocess.run(args, cwd=ROOT, capture_output=True, text=True, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            content = output.read_text(encoding="utf-8")
            for group in (COMMANDS, EVENTS, SERVER_REQUESTS, TRANSPORTS):
                for name, _ in group:
                    self.assertIn(f"| `{name}` |", content)
            output.write_text("stale reference", encoding="utf-8")
            result = subprocess.run(
                [*command, "--check"], cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn("stale generated LASP API docs", result.stdout)


if __name__ == "__main__":
    unittest.main()
