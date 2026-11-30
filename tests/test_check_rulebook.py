from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from factory_cli.check_rulebook import check_control_plane

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCheckRulebook(unittest.TestCase):
    def test_repo_own_control_plane_passes(self) -> None:
        results = check_control_plane(REPO_ROOT, require_all=True)
        errors = [e for r in results for e in r.errors]
        self.assertEqual(errors, [])

    def test_product_template_control_plane_passes(self) -> None:
        template_root = REPO_ROOT / "templates" / "product-repo"
        results = check_control_plane(template_root, require_all=True)
        errors = [e for r in results for e in r.errors]
        self.assertEqual(errors, [])

    def test_exceeding_line_and_rule_caps_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs").mkdir()
            # 26 rules and 105 lines
            lines = ["# Rulebook"] + [f"{i}. Rule {i}" for i in range(1, 27)] + ["filler"] * 80
            (root / "docs" / "RULEBOOK.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (root / "CLAUDE.md").write_text("\n".join(["line"] * 61) + "\n", encoding="utf-8")

            results = check_control_plane(root)
            errs = [e for r in results for e in r.errors]
            self.assertTrue(any("exceeds cap of 100 lines" in e for e in errs))
            self.assertTrue(any("exceeds cap of 25 rules" in e for e in errs))
            self.assertTrue(any("CLAUDE.md: 61 lines exceeds cap of 60" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
