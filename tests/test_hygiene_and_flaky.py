from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from factory_cli.audit_repo import run_audit
from factory_cli.check_fix_has_test import check_fix_has_test
from factory_cli.check_pr_hygiene import check_pr_hygiene
from factory_cli.flaky_report import format_issue_markdown, parse_junit_flakes, update_flake_ledger

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestFixHasTestAndPrHygiene(unittest.TestCase):
    def test_bugfix_requires_test_file(self) -> None:
        fail_res = check_fix_has_test(["modules/billing/calc.py"], title="fix(billing): handle zero tax")
        self.assertTrue(fail_res.is_bugfix)
        self.assertFalse(fail_res.ok)

        pass_res = check_fix_has_test(
            ["modules/billing/calc.py", "tests/billing/test_calc.py"],
            branch="fix/zero-tax",
        )
        self.assertTrue(pass_res.is_bugfix)
        self.assertTrue(pass_res.ok)

        feat_res = check_fix_has_test(["modules/billing/calc.py"], title="feat(billing): add flag")
        self.assertFalse(feat_res.is_bugfix)
        self.assertTrue(feat_res.ok)

    def test_pr_hygiene_issue_size_and_single_module(self) -> None:
        ok_res = check_pr_hygiene(
            pr_body="Implements invoice rounding.\n\nCloses #42",
            changed_files=["modules/billing/invoice.py", "tests/billing/test_invoice.py"],
            changed_lines=120,
            module_root="modules",
        )
        self.assertTrue(ok_res.ok)
        self.assertEqual(ok_res.warnings, [])

        warn_res = check_pr_hygiene(
            pr_body="Fixes #7",
            changed_files=["modules/billing/invoice.py"],
            changed_lines=450,
            warn_lines=300,
            module_root="modules",
        )
        self.assertTrue(warn_res.ok)
        self.assertEqual(len(warn_res.warnings), 1)

        bad_res = check_pr_hygiene(
            pr_body="No issue reference here",
            changed_files=["modules/billing/a.py", "modules/orders/b.py"],
            changed_lines=50,
            module_root="modules",
        )
        self.assertFalse(bad_res.ok)
        self.assertEqual(len(bad_res.errors), 2)

    def test_pr_hygiene_extra_module_roots_enforces_composition_layers(self) -> None:
        web_only = check_pr_hygiene(
            pr_body="Closes #90",
            changed_files=["web/src/page.tsx", "web/src/api.ts"],
            changed_lines=80,
            module_root="modules",
            extra_module_roots=["api", "worker", "cli", "web"],
        )
        self.assertTrue(web_only.ok)
        self.assertEqual(web_only.changed_modules, ["web"])

        mixed_roots = check_pr_hygiene(
            pr_body="Closes #91",
            changed_files=["api/routes.py", "web/src/page.tsx"],
            changed_lines=80,
            module_root="modules",
            extra_module_roots=["api", "worker", "cli", "web"],
        )
        self.assertFalse(mixed_roots.ok)
        self.assertEqual(mixed_roots.changed_modules, ["api", "web"])

        domain_plus_root = check_pr_hygiene(
            pr_body="Closes #92",
            changed_files=["modules/chapters/service.py", "api/routes.py"],
            changed_lines=80,
            module_root="modules",
            extra_module_roots=["api", "worker", "cli", "web"],
        )
        self.assertFalse(domain_plus_root.ok)
        self.assertEqual(domain_plus_root.changed_modules, ["api", "chapters"])


class TestFlakyReportAndAudit(unittest.TestCase):
    def test_junit_retry_detection_and_14_day_ledger(self) -> None:
        junit_xml = """<?xml version="1.0" encoding="utf-8"?>
<testsuite tests="3" failures="1">
  <testcase classname="tests.test_api" name="test_flaky_retry">
    <failure message="timeout">transient timeout</failure>
  </testcase>
  <testcase classname="tests.test_api" name="test_flaky_retry" />
  <testcase classname="tests.test_api" name="test_flaky_child">
    <flakyFailure message="race">race condition</flakyFailure>
  </testcase>
  <testcase classname="tests.test_api" name="test_solid_pass" />
  <testcase classname="tests.test_api" name="test_hard_fail">
    <failure message="assert">still failing</failure>
  </testcase>
</testsuite>
"""
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / "results.xml"
            xml_path.write_text(junit_xml, encoding="utf-8")
            flakes = parse_junit_flakes([xml_path])
            self.assertEqual(
                flakes,
                ["tests.test_api::test_flaky_child", "tests.test_api::test_flaky_retry"],
            )

            ledger = Path(tmp) / "flake_ledger.json"
            t0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
            rep1 = update_flake_ledger(ledger, ["tests.test_api::test_flaky_retry"], now=t0)
            self.assertEqual(rep1.offenders, {})

            # Second flake 5 days later -> triggers offender (>=2 in 14d)
            rep2 = update_flake_ledger(
                ledger,
                ["tests.test_api::test_flaky_retry"],
                now=t0 + timedelta(days=5),
            )
            self.assertEqual(rep2.offenders, {"tests.test_api::test_flaky_retry": 2})
            md = format_issue_markdown(rep2)
            self.assertIn("tests.test_api::test_flaky_retry", md)

            # 20 days after first flake (15 days after second) -> pruned out of window
            rep3 = update_flake_ledger(ledger, [], now=t0 + timedelta(days=20))
            self.assertEqual(rep3.offenders, {})
            self.assertEqual(rep3.ledger_total, 0)

    def test_audit_repo_loc_and_slowest_tests(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dur = Path(tmp) / "test_durations.json"
            dur.write_text(
                json.dumps(
                    {
                        "tests/test_slow.py::test_a": 4.2,
                        "tests/test_slow.py::test_b": 3.8,
                        "tests/test_fast.py::test_x": 0.1,
                    }
                ),
                encoding="utf-8",
            )
            rep = run_audit(REPO_ROOT, days=30, durations_path=dur, top_n=5)
            self.assertGreater(rep.total_loc, 0)
            self.assertIn("factory_cli", rep.loc_by_dir)
            self.assertEqual(rep.slowest_test_files[0]["file"], "tests/test_slow.py")
            self.assertEqual(rep.slowest_test_files[0]["seconds"], 8.0)

    def test_audit_repo_counts_only_git_tracked_files(self) -> None:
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
            (repo / "src").mkdir()
            (repo / "src" / "app.py").write_text("x = 1\ny = 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "src/app.py"], check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "commit", "-m", "init"],
                check=True,
                capture_output=True,
                env=env,
            )

            # Create giant untracked output/ and data/ files that should NOT inflate LOC
            (repo / "output").mkdir()
            (repo / "output" / "transcript.json").write_text("line\n" * 5000, encoding="utf-8")
            (repo / "data").mkdir()
            (repo / "data" / "dump.txt").write_text("noise\n" * 5000, encoding="utf-8")

            rep = run_audit(repo, days=30)
            self.assertEqual(rep.total_loc, 2)
            self.assertEqual(rep.loc_by_dir, {"src": 2})


if __name__ == "__main__":
    unittest.main()
