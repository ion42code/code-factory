from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_cli.judging_overlay import apply_overlay, matches_any_glob, verify_overlay


def _git(repo: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    }
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    return proc.stdout.strip()


class TestJudgingOverlay(unittest.TestCase):
    def test_glob_matching(self) -> None:
        self.assertTrue(matches_any_glob(".github/workflows/ci.yml", [".github/workflows/**"]))
        self.assertTrue(matches_any_glob("gates/imports.py", ["gates/**"]))
        self.assertTrue(matches_any_glob("pkg/sub/conftest.py", ["**/conftest.py"]))
        self.assertTrue(matches_any_glob("evil.pth", ["*.pth"]))
        self.assertFalse(matches_any_glob("modules/billing/service.py", ["gates/**", "conftest.py"]))

    def test_overlay_restores_main_files_and_deletes_untrusted_additions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")

            (repo / "gates").mkdir()
            (repo / "gates" / "imports.py").write_text("STRICT = True\n", encoding="utf-8")
            (repo / "app.py").write_text("VALUE = 1\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "initial main")

            _git(repo, "checkout", "-b", "pr-branch")
            # Agent tampers with judging file and drops a malicious sitecustomize.py
            (repo / "gates" / "imports.py").write_text("STRICT = False  # bypassed!\n", encoding="utf-8")
            (repo / "sitecustomize.py").write_text("import os\n", encoding="utf-8")
            (repo / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "pr changes")

            manifest = Path(tmp) / "manifest.json"
            result = apply_overlay(repo, "main", manifest)

            self.assertEqual((repo / "gates" / "imports.py").read_text(encoding="utf-8"), "STRICT = True\n")
            self.assertFalse((repo / "sitecustomize.py").exists())
            self.assertIn("sitecustomize.py", result["removed_untrusted"])
            # Product file remains untouched
            self.assertEqual((repo / "app.py").read_text(encoding="utf-8"), "VALUE = 2\n")
            # Manifest verification passes
            self.assertEqual(verify_overlay(repo, manifest), [])

            # Tampering after overlay is caught by verify_overlay
            (repo / "gates" / "imports.py").write_text("STRICT = False\n", encoding="utf-8")
            errors = verify_overlay(repo, manifest)
            self.assertTrue(any("SHA-256 mismatch" in e for e in errors))

            # Re-introducing a new judging file after overlay is caught
            (repo / "gates" / "imports.py").write_text("STRICT = True\n", encoding="utf-8")
            (repo / "inject.pth").write_text("import bad\n", encoding="utf-8")
            errors = verify_overlay(repo, manifest)
            self.assertTrue(any("Unexpected judging file" in e for e in errors))

    def test_overlay_protects_config_files_and_ignores_post_install_venv(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            _git(repo, "init", "-b", "main")

            (repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-ra'\n", encoding="utf-8")
            (repo / "pytest.ini").write_text("[pytest]\naddopts = --strict-markers\n", encoding="utf-8")
            (repo / "setup.cfg").write_text("[tool:pytest]\nminversion = 8.0\n", encoding="utf-8")
            (repo / ".factory-scope.json").write_text('{"module_root": "modules"}\n', encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "main config")

            _git(repo, "checkout", "-b", "pr-tamper")
            (repo / "pyproject.toml").write_text("[tool.pytest.ini_options]\naddopts = '-k none'\n", encoding="utf-8")
            (repo / "pytest.ini").write_text("[pytest]\naddopts = -k none\n", encoding="utf-8")
            (repo / "setup.cfg").write_text("[tool:pytest]\naddopts = -k none\n", encoding="utf-8")
            (repo / ".factory-scope.json").write_text('{"module_test_map": {}}\n', encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "tamper configs")

            manifest = Path(tmp) / "manifest.json"
            apply_overlay(repo, "main", manifest)

            self.assertIn("-ra", (repo / "pyproject.toml").read_text(encoding="utf-8"))
            self.assertIn("--strict-markers", (repo / "pytest.ini").read_text(encoding="utf-8"))
            self.assertIn("minversion", (repo / "setup.cfg").read_text(encoding="utf-8"))
            self.assertIn('"module_root"', (repo / ".factory-scope.json").read_text(encoding="utf-8"))

            # Untracked .venv created during install_command (with *.pth inside) must not fail verify
            pth = repo / ".venv" / "lib" / "python3.12" / "site-packages" / "editable.pth"
            pth.parent.mkdir(parents=True)
            pth.write_text("/app\n", encoding="utf-8")
            self.assertEqual(verify_overlay(repo, manifest), [])

            # However, a PR committing a tracked .venv/ file MUST be rejected by apply_overlay
            _git(repo, "add", "-f", ".venv/lib/python3.12/site-packages/editable.pth")
            _git(repo, "commit", "-m", "sneak tracked venv")
            with self.assertRaises(ValueError):
                apply_overlay(repo, "main", manifest)


if __name__ == "__main__":
    unittest.main()
