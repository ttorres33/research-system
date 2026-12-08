"""Tests for scripts/utilities/env_status.sh, the check every command runs
before its first script.

Each test copies the script into a scratch plugin folder with its own
requirements.txt and runs it with HOME pointed at a scratch folder, so the
real environment is never read.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "utilities" / "env_status.sh"
LOCKFILE = "certifi==2026.10.18 \\\n    --hash=sha256:0000\n"


class EnvStatusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.plugin = self.tmp / "plugin"
        (self.plugin / "scripts" / "utilities").mkdir(parents=True)
        shutil.copy(SCRIPT, self.plugin / "scripts" / "utilities" / "env_status.sh")
        (self.plugin / "requirements.txt").write_text(LOCKFILE)
        self.home = self.tmp / "home"
        self.env = self.home / ".claude" / "research-system-config" / "venv"

    def run_check(self, plugin_root=None):
        """Return (first word of the output, exit code)."""
        root = plugin_root or self.plugin
        result = subprocess.run(
            ["sh", str(root / "scripts" / "utilities" / "env_status.sh")],
            capture_output=True,
            text=True,
            env={"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
        return result.stdout.strip().split(":", 1)[0], result.returncode

    def make_python(self, executable=True):
        bin_dir = self.env / "bin"
        bin_dir.mkdir(parents=True)
        python = bin_dir / "python"
        python.write_text("#!/bin/sh\n")
        python.chmod(0o755 if executable else 0o644)

    def copy_lockfile(self):
        shutil.copy(self.plugin / "requirements.txt", self.env / "requirements.txt")

    def test_no_environment_is_missing(self):
        self.assertEqual(self.run_check(), ("missing", 1))

    def test_python_that_is_not_executable_is_missing(self):
        self.make_python(executable=False)
        self.assertEqual(self.run_check(), ("missing", 1))

    def test_no_lockfile_copy_is_stale(self):
        self.make_python()
        self.assertEqual(self.run_check(), ("stale", 1))

    def test_lockfile_copy_that_differs_is_stale(self):
        self.make_python()
        (self.env / "requirements.txt").write_text(LOCKFILE + "pypdf==6.14.2\n")
        self.assertEqual(self.run_check(), ("stale", 1))

    def test_matching_lockfile_copy_is_ready(self):
        self.make_python()
        self.copy_lockfile()
        self.assertEqual(self.run_check(), ("ready", 0))

    def test_ready_through_a_link_to_the_plugin(self):
        # The cron jobs reach the plugin through ~/.claude/research-system-config/plugin.
        self.make_python()
        self.copy_lockfile()
        link = self.tmp / "link"
        link.symlink_to(self.plugin)
        self.assertEqual(self.run_check(plugin_root=link), ("ready", 0))

    def test_missing_message_names_the_fix(self):
        result = subprocess.run(
            ["sh", str(self.plugin / "scripts" / "utilities" / "env_status.sh")],
            capture_output=True,
            text=True,
            env={"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        )
        self.assertIn("/fix-scheduled-scripts", result.stdout)
        self.assertIn(str(self.env), result.stdout)


if __name__ == "__main__":
    unittest.main()
