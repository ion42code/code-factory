from __future__ import annotations

import unittest
from pathlib import Path

from factory_cli.check_workflow_security import audit_workflow_text, audit_workflows_dir

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestCheckWorkflowSecurity(unittest.TestCase):
    def test_current_repo_workflows_pass_security_audit(self) -> None:
        findings = audit_workflows_dir(REPO_ROOT)
        self.assertEqual(findings, [], msg=f"Unexpected security findings: {findings}")

    def test_reusable_workflows_have_live_github_runner_fixes(self) -> None:
        ai_wf = (REPO_ROOT / ".github" / "workflows" / "reusable-ai-review.yml").read_text(encoding="utf-8")
        self.assertIn("ACTIONS_RUNTIME_TOKEN|ACTIONS_ID_TOKEN_REQUEST_TOKEN|ACTIONS_ID_TOKEN_REQUEST_URL", ai_wf)
        self.assertIn("credential.helper=!gh auth git-credential", ai_wf)
        self.assertIn('mv _factory "$RUNNER_TEMP/_factory"', ai_wf)
        self.assertIn("if: github.event.pull_request.state == 'open'", ai_wf)
        self.assertNotIn("PYTHONPATH=_factory", ai_wf)

        ci_wf = (REPO_ROOT / ".github/workflows/reusable-ci.yml").read_text(encoding="utf-8")
        self.assertIn('mv _factory "$RUNNER_TEMP/_factory"', ci_wf)
        self.assertIn('--config-ref "$BASE_SHA"', ci_wf)
        self.assertIn("needs: [plan, test-shard, web-checks]", ci_wf)
        self.assertIn("name: Tests", ci_wf)
        self.assertIn("web-checks:", ci_wf)
        self.assertIn("web_dir:", ci_wf)
        self.assertIn("skip_draft_prs", ci_wf)
        self.assertIn("!cancelled()", ci_wf)
        self.assertNotIn("PYTHONPATH=_factory", ci_wf)

        hygiene_wf = (REPO_ROOT / ".github" / "workflows" / "reusable-pr-hygiene.yml").read_text(encoding="utf-8")
        self.assertIn("ruff check .", hygiene_wf)
        self.assertIn("max_lines:", hygiene_wf)
        self.assertIn("--max-lines", hygiene_wf)
        self.assertIn("extra_module_roots:", hygiene_wf)
        self.assertIn("--extra-module-roots", hygiene_wf)

        tpl_review_md = (REPO_ROOT / "templates" / "product-repo" / "REVIEW.md").read_text(encoding="utf-8")
        self.assertIn("## Threat Model & Severity Bar", tpl_review_md)

        revert_wf = (REPO_ROOT / ".github" / "workflows" / "reusable-auto-revert.yml").read_text(encoding="utf-8")
        self.assertIn("::warning::AUTO_REVERT_TOKEN is not configured", revert_wf)

        tpl_ci = (REPO_ROOT / "templates" / "product-repo" / ".github" / "workflows" / "ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("ready_for_review", tpl_ci)
        self.assertIn("skip_draft_prs: true", tpl_ci)

        tpl_review = (
            REPO_ROOT / "templates" / "product-repo" / ".github" / "workflows" / "review.yml"
        ).read_text(encoding="utf-8")
        self.assertNotIn("ready_for_review", tpl_review)

        tpl_hygiene = (
            REPO_ROOT / "templates" / "product-repo" / ".github" / "workflows" / "hygiene.yml"
        ).read_text(encoding="utf-8")
        self.assertIn("max_lines: 600", tpl_hygiene)

    def test_product_template_workflows_pass_security_audit(self) -> None:
        tpl_root = REPO_ROOT / "templates" / "product-repo"
        findings = audit_workflows_dir(tpl_root)
        self.assertEqual(findings, [], msg=f"Unexpected template workflow findings: {findings}")

    def test_missing_persist_credentials_flagged(self) -> None:
        wf = """
name: Bad
on: pull_request
jobs:
  test:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
"""
        findings = audit_workflow_text("bad.yml", wf)
        self.assertTrue(any(f.rule == "checkout-persist-credentials" for f in findings))

    def test_job_level_secret_env_flagged_while_step_level_allowed(self) -> None:
        wf = """
name: EnvTest
on: pull_request
jobs:
  bad:
    runs-on: ubuntu-24.04
    env:
      API_KEY: ${{ secrets.MY_KEY }}
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - name: StepScoped
        env:
          STEP_TOKEN: ${{ secrets.GITHUB_TOKEN }}
        run: echo ok
"""
        findings = audit_workflow_text("env.yml", wf)
        rules = [f.rule for f in findings]
        self.assertEqual(rules, ["no-job-level-env-secrets"])

    def test_pull_request_target_head_checkout_and_script_injection_flagged(self) -> None:
        wf = """
name: UnsafeTarget
on:
  pull_request_target:
permissions: write-all
jobs:
  review:
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@v4
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          persist-credentials: false
      - name: Inject
        run: |
          echo "${{ github.event.pull_request.title }}"
"""
        findings = audit_workflow_text("unsafe.yml", wf)
        rules = {f.rule for f in findings}
        self.assertIn("least-privilege-permissions", rules)
        self.assertIn("pull-request-target-head-checkout", rules)
        self.assertIn("no-run-script-injection", rules)


if __name__ == "__main__":
    unittest.main()
