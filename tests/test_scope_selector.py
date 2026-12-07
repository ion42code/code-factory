from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from factory_cli.scope_selector import load_scope_config_from_git, select_scope


class TestScopeSelector(unittest.TestCase):
    def _build_layout(self, root: Path) -> Path:
        (root / "modules" / "billing").mkdir(parents=True)
        (root / "modules" / "billing" / "invoice.py").write_text("pass\n", encoding="utf-8")
        (root / "modules" / "orders").mkdir(parents=True)
        (root / "modules" / "orders" / "cart.py").write_text("pass\n", encoding="utf-8")
        (root / "tests" / "billing").mkdir(parents=True)
        (root / "tests" / "billing" / "test_invoice.py").write_text("pass\n", encoding="utf-8")
        (root / "tests" / "test_orders.py").write_text("pass\n", encoding="utf-8")
        return root

    def test_single_module_scoped_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_layout(Path(tmp))
            sel = select_scope(
                ["modules/billing/invoice.py", "tests/billing/test_invoice.py"],
                root,
                module_root="modules",
            )
            self.assertFalse(sel.run_full_suite)
            self.assertEqual(sel.changed_modules, ["billing"])
            self.assertIn("tests/billing", sel.selected_tests)
            self.assertEqual(sel.changed_test_files, ["tests/billing/test_invoice.py"])

    def test_shared_or_workflow_change_forces_full_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_layout(Path(tmp))
            sel = select_scope(["shared/contracts.py"], root, module_root="modules")
            self.assertTrue(sel.run_full_suite)
            self.assertEqual(sel.selected_tests, ["tests"])

            sel2 = select_scope([".github/workflows/ci.yml"], root, module_root="modules")
            self.assertTrue(sel2.run_full_suite)

    def test_docs_only_skips_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_layout(Path(tmp))
            sel = select_scope(["docs/DECISIONS.md", "README.md"], root, module_root="modules")
            self.assertFalse(sel.run_full_suite)
            self.assertEqual(sel.selected_tests, [])

    def test_unmapped_code_file_falls_back_to_full_suite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_layout(Path(tmp))
            (root / "modules" / "orphan").mkdir(parents=True)
            (root / "modules" / "orphan" / "logic.py").write_text("pass\n", encoding="utf-8")
            sel = select_scope(["modules/orphan/logic.py"], root, module_root="modules")
            self.assertTrue(sel.run_full_suite)

    def test_scope_config_loads_from_trusted_base_ref_not_pr_head(self) -> None:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init", "-b", "main"], check=True, capture_output=True)
            (repo / ".factory-scope.json").write_text(
                '{"module_root": "modules", "module_test_map": {"billing": ["tests/billing"]}}\n',
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "main scope"],
                check=True,
                capture_output=True,
                env=env,
            )

            subprocess.run(["git", "-C", str(repo), "checkout", "-b", "pr"], check=True, capture_output=True)
            (repo / ".factory-scope.json").write_text(
                '{"module_root": "tampered", "module_test_map": {}}\n',
                encoding="utf-8",
            )
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "tamper scope"],
                check=True,
                capture_output=True,
                env=env,
            )

            cfg = load_scope_config_from_git(repo, "main")
            self.assertEqual(cfg["module_root"], "modules")
            self.assertEqual(cfg["module_test_map"], {"billing": ["tests/billing"]})

    def test_web_dir_scoping_and_extra_module_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = self._build_layout(Path(tmp))
            (root / "web" / "src").mkdir(parents=True)
            (root / "web" / "src" / "App.tsx").write_text("export default () => null;\n", encoding="utf-8")

            # Web-only PR skips Python tests and runs web checks
            web_only = select_scope(
                ["web/src/App.tsx", "docs/NOTES.md"],
                root,
                module_root="modules",
                extra_module_roots=["api", "worker", "cli", "web"],
                web_dir="web",
            )
            self.assertFalse(web_only.run_full_suite)
            self.assertTrue(web_only.run_web)
            self.assertEqual(web_only.selected_tests, [])
            self.assertEqual(web_only.changed_modules, ["web"])

            # Mixed billing + web PR runs scoped billing tests + web checks (not full Python suite)
            mixed = select_scope(
                ["modules/billing/invoice.py", "web/src/App.tsx"],
                root,
                module_root="modules",
                extra_module_roots=["api", "worker", "cli", "web"],
                web_dir="web",
            )
            self.assertFalse(mixed.run_full_suite)
            self.assertTrue(mixed.run_web)
            self.assertEqual(mixed.selected_tests, ["tests/billing"])
            self.assertEqual(mixed.changed_modules, ["billing", "web"])

            # Python-only PR leaves run_web=False
            py_only = select_scope(
                ["modules/billing/invoice.py"],
                root,
                module_root="modules",
                web_dir="web",
            )
            self.assertFalse(py_only.run_web)

            # Workflow change triggers both full Python suite and web checks
            wf_change = select_scope(
                [".github/workflows/ci.yml"],
                root,
                module_root="modules",
                web_dir="web",
            )
            self.assertTrue(wf_change.run_full_suite)
            self.assertTrue(wf_change.run_web)


if __name__ == "__main__":
    unittest.main()
