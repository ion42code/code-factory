# Agent Rule-to-Check Map

| Rule Area | Automated Check | Location |
|---|---|---|
| Control-plane doc caps | `check-rulebook` | `factory_cli/check_rulebook.py` |
| Workflow security & secrets | `check-workflow-security` | `factory_cli/check_workflow_security.py` |
| Anti-reward-hacking overlay | `judging-overlay` | `factory_cli/judging_overlay.py` |
| Revert tree proof | `pure-revert` | `factory_cli/pure_revert.py` |
| Bugfix regression test | `check-fix-has-test` | `factory_cli/check_fix_has_test.py` |
| PR issue link, size, scope | `check-pr-hygiene` | `factory_cli/check_pr_hygiene.py` |
| Flaky test ledger | `flaky-report` | `factory_cli/flaky_report.py` |
| Secret scanning | `gitleaks` | `.gitleaks.toml` / `reusable-pr-hygiene.yml` |
| Outbound PII guard | `block_pii.py` | `hooks/block_pii.py` |
| Local pre-push budget (2m) | `pre_push.py` | `hooks/pre_push.py` |
| Offline + PID isolation | `conftest.py` | `tests/conftest.py` |
| Lint & formatting | `ruff` | `pyproject.toml` |
