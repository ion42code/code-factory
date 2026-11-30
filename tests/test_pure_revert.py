from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_cli.pure_revert import verify_pure_revert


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


class TestPureRevert(unittest.TestCase):
    def _make_repo(self, root: Path) -> Path:
        repo = root / "repo"
        repo.mkdir()
        _git(repo, "init", "-b", "main")
        (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "good commit A")

        (repo / "app.py").write_text("x = 999  # broken\n", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", "bad commit B")
        return repo

    def test_genuine_single_commit_revert_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            bad_sha = _git(repo, "rev-parse", "HEAD")
            _git(repo, "checkout", "-b", "revert/bad")
            _git(repo, "revert", "--no-edit", bad_sha)

            res = verify_pure_revert(repo, "main", "HEAD")
            self.assertTrue(res.is_pure_revert)
            self.assertEqual(res.commits_ahead, 1)
            self.assertIsNotNone(res.matched_ancestor_sha)

    def test_spoofed_revert_with_extra_edit_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            _git(repo, "checkout", "-b", "revert/spoofed")
            (repo / "app.py").write_text("x = 1\n# sneaked backdoor\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", 'Revert "bad commit B"')

            res = verify_pure_revert(repo, "main", "HEAD")
            self.assertFalse(res.is_pure_revert)
            self.assertIn("did not match", res.reason)

    def test_two_commits_ahead_fails_even_if_tree_matches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            _git(repo, "checkout", "-b", "revert/two-commits")
            (repo / "tmp.txt").write_text("temp\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "step 1")
            (repo / "tmp.txt").unlink()
            (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
            _git(repo, "add", "-A")
            _git(repo, "commit", "-m", "step 2")

            res = verify_pure_revert(repo, "main", "HEAD")
            self.assertFalse(res.is_pure_revert)
            self.assertEqual(res.commits_ahead, 2)

    def test_noop_commit_matching_base_tree_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = self._make_repo(Path(tmp))
            _git(repo, "checkout", "-b", "revert/empty")
            _git(repo, "commit", "--allow-empty", "-m", "Revert nothing")

            res = verify_pure_revert(repo, "main", "HEAD")
            self.assertFalse(res.is_pure_revert)
            self.assertIn("no-op", res.reason)


if __name__ == "__main__":
    unittest.main()
