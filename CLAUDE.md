# code-factory Architecture Map

Standalone, reusable AI Software Factory harness consumed by product repos via version-pinned reusable GitHub Actions (`workflow_call`) and the `code-factory` Python CLI.

## Package Layout

- `.github/workflows/`: Reusable GitHub Actions (`reusable-ci.yml`, `reusable-ai-review.yml`, `reusable-pr-hygiene.yml`, `reusable-auto-revert.yml`, `reusable-flaky-tests.yml`) and self-CI (`ci.yml`).
- `factory_cli/`: Stdlib-only Python verification and orchestration modules:
  - `judging_overlay.py`: Overlays `main`'s `JUDGING_GLOBS` with SHA-256 + mode verification.
  - `pure_revert.py`: Proves a revert PR restores an exact prior `main` git tree.
  - `scope_selector.py`: Maps changed paths to affected test suites and enforces single-module PR scope.
  - `check_rulebook.py`: Enforces line/rule caps on `docs/RULEBOOK.md`, `CLAUDE.md`, `AGENTS.md`, `REVIEW.md`.
  - `check_workflow_security.py`: Audits workflows for credential persistence, env secret leakage, and `pull_request_target` safety.
  - `check_fix_has_test.py`: Verifies bugfix PRs include a regression test.
  - `check_pr_hygiene.py`: Checks `Closes #N`, PR size thresholds, and single-module boundaries.
  - `flaky_report.py`: Parses JUnit XML for retry-passed flakes and updates the 14-day flake ledger.
  - `audit_repo.py`: Read-only audit of LOC by directory, commit churn, and slowest test files.
  - `ai_review/`: Read-only `BASE_SHA` diff reviewer with strict `Verdict: PASS | FAIL` parsing.
- `hooks/`: Local `block_pii.py` (`PreToolUse`) and 2-minute budgeted `pre_push.py`.
- `runners/`: Optional Phase 4 Lima `vz` + Docker isolated self-hosted runner manager (`slots.py`, `probe.py`, `lima.yaml`, `compose.yaml`, `Dockerfile`).
- `templates/product-repo/`: Thin caller starter kit for onboarding product repositories.
- `tests/`: Fast unit tests (<2 min total; zero historical `ci.yml` snapshots).

## Invariants

- Core `factory_cli/`, `hooks/`, and `runners/` modules use Python 3.11+ standard library only (zero mandatory third-party runtime dependencies).
- No product-specific business logic or credentials belong in this repository.
- All security-critical checks operate on `BASE_SHA` / `main` copies of judging files, never PR copies.
