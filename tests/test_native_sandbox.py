import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lumavest.tools.native_sandbox import (
    NativeSandboxUnavailable, capabilities, prepare_command,
)
from lumavest.tools.process_policy import ProcessExecutionPolicy


class NativeSandboxTests(unittest.TestCase):
    def test_capabilities_do_not_claim_network_on_windows(self):
        with patch("lumavest.tools.native_sandbox.os.name", "nt"), \
             patch("lumavest.tools.native_sandbox.sys_platform", return_value="win32"):
            caps = capabilities()
        self.assertFalse(caps["network_deny"])
        self.assertTrue(caps["resource_limits"])

    @unittest.skipUnless(os.sys.platform == "darwin", "macOS adapter test")
    def test_macos_profile_confines_writes_and_network_is_explicit(self):
        root = Path(tempfile.mkdtemp())
        prepared = prepare_command(["/bin/sh", "-lc", "printf native"],
                                    workspace_root=str(root), network_mode="deny")
        try:
            self.assertEqual(prepared.argv[0], "/usr/bin/sandbox-exec")
            profile = Path(prepared.argv[2]).read_text(encoding="utf-8")
            self.assertIn(str(root), profile)
            self.assertNotIn("(allow network*)", profile)
            self.assertIn("(deny file-read*", profile)
            self.assertIn(str(Path.home() / ".ssh"), profile)
        finally:
            prepared.cleanup()
        self.assertFalse(Path(prepared.argv[2]).exists())

    def test_native_mode_fails_closed_when_adapter_missing(self):
        policy = ProcessExecutionPolicy(Path(tempfile.mkdtemp()), sandbox_mode="native")
        with patch("lumavest.tools.native_sandbox.shutil.which", return_value=None):
            with self.assertRaises(NativeSandboxUnavailable):
                policy.run("printf x", cwd=str(policy.workspace_root), timeout_sec=2)

    def test_execution_metadata_is_non_sensitive(self):
        policy = ProcessExecutionPolicy(self.root if hasattr(self, "root") else Path(tempfile.mkdtemp()),
                                        memory_limit_mb=128, cpu_limit_sec=3)
        metadata = policy.execution_metadata()
        self.assertEqual(metadata["memoryLimitMb"], 128)
        self.assertEqual(metadata["networkEnforcement"], "not_requested")
        self.assertEqual(metadata["fileReadEnforcement"], "none")
        self.assertNotIn("PATH", metadata)


if __name__ == "__main__":
    unittest.main()
