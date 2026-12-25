"""Tests for install.py (Antigravity & Codex installation, isolation, uninstall)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTALLER = REPO_ROOT / "install.py"


def run_installer(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(INSTALLER), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestInstaller(unittest.TestCase):
    def test_copy_install_status_and_uninstall_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            # Pre-seed global rules and ~/.claude to guarantee they remain untouched
            (home / ".gemini").mkdir(parents=True)
            gemini_md = home / ".gemini" / "GEMINI.md"
            gemini_md.write_text("# Keep unchanged\n")
            (home / ".codex").mkdir(parents=True)
            agents_md = home / ".codex" / "AGENTS.md"
            agents_md.write_text("# Keep unchanged\n")

            proc = run_installer("--home", str(home), "--mode", "copy")
            self.assertEqual(proc.returncode, 0, proc.stderr)

            agy = home / ".gemini" / "config" / "skills" / "dont-trust-claude-md"
            codex = home / ".codex" / "skills" / "dont-trust-claude-md"
            self.assertTrue((agy / "SKILL.md").is_file())
            self.assertTrue((agy / "references" / "sabotage-patterns.md").is_file())
            self.assertTrue((codex / "SKILL.md").is_file())
            self.assertTrue((codex / "agents" / "openai.yaml").is_file())

            # Script must be executable in copied install
            script_mode = (agy / "scripts" / "audit_claude_claims.py").stat().st_mode
            self.assertTrue(bool(script_mode & stat.S_IXUSR))

            # Claude dir never created, global rules untouched
            self.assertFalse((home / ".claude").exists())
            self.assertEqual(gemini_md.read_text(), "# Keep unchanged\n")
            self.assertEqual(agents_md.read_text(), "# Keep unchanged\n")

            status = run_installer("--home", str(home), "--status")
            self.assertEqual(status.returncode, 0)
            self.assertIn("antigravity: installed", status.stdout)
            self.assertIn("codex: installed", status.stdout)

            uninstall = run_installer("--home", str(home), "--uninstall")
            self.assertEqual(uninstall.returncode, 0)
            self.assertFalse(agy.exists())
            self.assertFalse(codex.exists())

    def test_symlink_install_and_single_target(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proc = run_installer(
                "--home", str(home), "--target", "codex", "--mode", "symlink"
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)

            agy = home / ".gemini" / "config" / "skills" / "dont-trust-claude-md"
            codex = home / ".codex" / "skills" / "dont-trust-claude-md"
            self.assertFalse(agy.exists())
            self.assertTrue(codex.is_symlink())
            self.assertEqual(
                Path(os.readlink(codex)),
                REPO_ROOT / "skills" / "dont-trust-claude-md",
            )

            status = run_installer("--home", str(home), "--status")
            self.assertIn("antigravity: not installed", status.stdout)
            self.assertIn("codex: symlink", status.stdout)

    def test_dry_run_makes_no_changes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            proc = run_installer("--home", str(home), "--dry-run")
            self.assertEqual(proc.returncode, 0)
            self.assertIn("[dry-run]", proc.stdout)
            self.assertFalse((home / ".gemini").exists())
            self.assertFalse((home / ".codex").exists())


if __name__ == "__main__":
    unittest.main()
