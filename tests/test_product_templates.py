from __future__ import annotations

import importlib.util
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

from factory_cli.check_rulebook import check_control_plane
from factory_cli.check_workflow_security import audit_workflows_dir
from factory_cli.cli import init_product_repo

REPO_ROOT = Path(__file__).resolve().parent.parent
TEMPLATE_ROOT = REPO_ROOT / "templates" / "product-repo"


def _load_module(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class TestProductTemplates(unittest.TestCase):
    def test_init_product_scaffolds_valid_thin_caller(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "my-product"
            created = init_product_repo(
                dest, factory_repo="acme/code-factory", factory_ref="v1.0.0"
            )
            self.assertIn("CLAUDE.md", created)
            self.assertIn(".github/workflows/ci.yml", created)
            ci_text = (dest / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
            self.assertIn("acme/code-factory/.github/workflows/reusable-ci.yml@v1.0.0", ci_text)
            self.assertNotIn("__FACTORY_REPO__", ci_text)

            # Scaffolded product repo passes rulebook caps & workflow security out of the box
            rb_errs = [e for r in check_control_plane(dest, require_all=True) for e in r.errors]
            self.assertEqual(rb_errs, [])
            self.assertEqual(audit_workflows_dir(dest), [])

    def test_template_imports_gate_blocks_cross_module_imports(self) -> None:
        imports_gate = _load_module("tpl_imports", TEMPLATE_ROOT / "gates" / "imports.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "modules" / "alpha").mkdir(parents=True)
            (root / "modules" / "beta").mkdir(parents=True)
            (root / "shared").mkdir()
            (root / "modules" / "alpha" / "good.py").write_text(
                "from shared import dto\nfrom modules.alpha import helper\n", encoding="utf-8"
            )
            (root / "modules" / "alpha" / "bad.py").write_text(
                "from modules.beta import secret_internal\n", encoding="utf-8"
            )
            violations = imports_gate.check_module_imports(root)
            self.assertEqual(len(violations), 1)
            self.assertEqual(violations[0].source_module, "alpha")
            self.assertEqual(violations[0].imported_module, "beta")

            # Missing modules dir warns (exit 0) by default and fails (exit 1) under --strict
            empty_root = Path(tmp) / "flat_repo"
            empty_root.mkdir()
            self.assertEqual(imports_gate.main(["--repo", str(empty_root)]), 0)
            self.assertEqual(imports_gate.main(["--repo", str(empty_root), "--strict"]), 1)

    def test_template_lint_gate_blocks_os_kill_and_id_int_coercion(self) -> None:
        lint_gate = _load_module("tpl_lint", TEMPLATE_ROOT / "gates" / "lint.py")
        bad_code = "import os\nos.kill(1234, 9)\nx = int(user_id)\ny = int(count)\n"
        violations = lint_gate.lint_source("modules/a/svc.py", bad_code)
        rules = {v.rule for v in violations}
        self.assertEqual(rules, {"no-os-kill", "no-id-int-coercion"})

    def test_template_feature_map_scans_routes_and_commands(self) -> None:
        fm_gate = _load_module("tpl_fm", TEMPLATE_ROOT / "gates" / "feature_map.py")
        sample = (
            '@app.get("/health")\n'
            "def health():\n"
            "    return {'ok': True}\n\n"
            '@cli.command("sync")\n'
            "def run_sync():\n"
            "    pass\n"
        )
        entries = fm_gate.scan_file("modules/api/routes.py", sample)
        self.assertEqual(len(entries), 2)
        rendered = fm_gate.render_feature_map(entries)
        self.assertIn("/health", rendered)
        self.assertIn("sync", rendered)

    def test_template_conftest_offline_and_kill_guards(self) -> None:
        tpl_conftest = _load_module("tpl_conftest", TEMPLATE_ROOT / "conftest.py")
        with tpl_conftest.offline_socket_guard():
            with self.assertRaises(tpl_conftest.NetworkBlockedError):
                s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                try:
                    s.connect(("1.1.1.1", 80))
                finally:
                    s.close()

        with tpl_conftest.kill_guard():
            with self.assertRaises(tpl_conftest.UnauthorizedKillError):
                os.kill(999999, 0)

        tpl_conftest.assert_synthetic_fixture_text("EXAMPLE_FAKE_TOKEN_1234")
        with self.assertRaises(AssertionError):
            tpl_conftest.assert_synthetic_fixture_text("ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2")


if __name__ == "__main__":
    unittest.main()
