import json
import subprocess
import sys
import unittest
from pathlib import Path

from lumavest.app_server.protocol import LASP_VERSION, MESSAGE_TYPES


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "schemas" / "lasp" / "v1" / "envelope.schema.json"
GENERATOR = ROOT / "scripts" / "generate_lasp_types.py"


class LaspSchemaTests(unittest.TestCase):
    def test_schema_matches_protocol_version_and_message_types(self):
        schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["protocolVersion"]["const"], LASP_VERSION)
        self.assertEqual(
            set(schema["properties"]["messageType"]["enum"]), set(MESSAGE_TYPES),
        )
        self.assertEqual(
            schema["required"], ["messageType", "messageId", "protocolVersion", "payload"],
        )

    def test_generated_types_are_up_to_date(self):
        result = subprocess.run(
            [sys.executable, str(GENERATOR), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
