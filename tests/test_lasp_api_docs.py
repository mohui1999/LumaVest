import subprocess
import sys
import unittest
from pathlib import Path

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
OUTPUT = ROOT / "docs" / "api" / "LASP-V1.md"


class LaspApiDocsTests(unittest.TestCase):
    def test_server_and_public_api_surface_share_capability_lists(self):
        self.assertEqual(SERVER_CAPABILITIES_FROM_SERVER, SERVER_CAPABILITIES)
        self.assertEqual(SERVER_CAPABILITIES["commands"], [name for name, _ in COMMANDS])
        self.assertEqual(SERVER_CAPABILITIES["events"], [name for name, _ in EVENTS])
        self.assertEqual(SERVER_CAPABILITIES["serverRequests"], [name for name, _ in SERVER_REQUESTS])
        self.assertEqual(SERVER_CAPABILITIES["transports"], [name for name, _ in TRANSPORTS])

    def test_generated_api_docs_are_up_to_date(self):
        result = subprocess.run(
            [sys.executable, str(GENERATOR), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(OUTPUT.exists())


if __name__ == "__main__":
    unittest.main()
