# code-factory

Standalone, reusable AI Software Factory harness built from [ai-software-factory-blueprint.md](ai-software-factory-blueprint.md). Consumed by product repositories via version-pinned reusable GitHub Actions (`workflow_call`) and a zero-dependency Python 3.11+ CLI (`code-factory`).

## Core Architecture

- **`.github/workflows/`**: Reusable GitHub Actions workflows:
  - `reusable-ci.yml` — Base-branch `JUDGING_GLOBS` overlay + SHA-256 verification + scoped PR tests (`--reruns 0` on changed tests) + sharded `main`/nightly runs via `pytest-split`.
  - `reusable-ai-review.yml` — Read-only `BASE_SHA` multi-model AI code review (`pull_request_target`-safe, env-secret hard-fail guard, `GIT_CONFIG_GLOBAL` isolation, cryptographic `pure_revert.py` bypass, fail-closed `Verdict: PASS | FAIL`).
  - `reusable-pr-hygiene.yml` — `Closes #N`, PR size warning, one-module-per-PR, bugfix regression test, 4-spot control-plane caps, workflow security audit, and `gitleaks`.
  - `reusable-auto-revert.yml` — Retries failed `main` runs once, then opens an auto-merge revert PR verified by `pure_revert.py`.
  - `reusable-flaky-tests.yml` — Parses JUnit XML for retry-passed flakes, updates a 14-day flake ledger, and opens a tracking issue at 2 flakes in 14 days.
- **`factory_cli/`**: Stdlib-only Python modules (no mandatory runtime dependencies) exposed via `code-factory <subcommand>` or `python3 -m factory_cli.<module>`.
- **`hooks/`**:
  - `block_pii.py` — `PreToolUse` hook blocking outbound emails, SSNs, phones, secrets, and custom personal identifiers.
  - `pre_push.py` — 2-minute budgeted local pre-push gate (hygiene + lint + changed-file tests only).
- **`runners/`**: Optional Phase 4 isolated Lima `vz` + Docker runner pool (`slots.py`, `probe.py`, `lima.yaml`, `compose.yaml`, `Dockerfile`).
- **`templates/product-repo/`**: Thin caller starter kit (`CLAUDE.md`, `AGENTS.md`, `REVIEW.md`, `docs/RULEBOOK.md`, `gates/`, `conftest.py`, and 4 thin caller workflows).

## Quickstart

### 1. Run self-verification & tests locally

```bash
python3 -m factory_cli.check_rulebook --require-all
python3 -m factory_cli.check_workflow_security
python3 -m unittest discover -s tests -p "test_*.py" -v
```

### 2. Onboard a new product repository (thin caller)

```bash
python3 -m factory_cli.cli init-product /path/to/your-product \
  --factory-repo YOUR_ORG/code-factory \
  --factory-ref v1
```

Then configure GitHub branch protection / rulesets on `main`:
- Required checks: `Tests`, `Pre-commit hygiene & gates`, `Secret scan (gitleaks)`, `AI review (Primary)`, `AI review (Secondary)`
- Require conversation resolution before merging
- Set **strict up-to-date = OFF** and enable **GitHub Auto-Merge**

### 3. CLI Subcommands

```text
code-factory judging-overlay          # Apply & verify base-branch judging file overlay
code-factory pure-revert              # Cryptographically verify single-commit pure revert
code-factory scope-selector           # Map changed files -> scoped test targets
code-factory check-rulebook           # Enforce 4-spot control plane line/rule caps
code-factory check-workflow-security  # Audit .github/workflows/*.yml security
code-factory check-fix-has-test       # Ensure bugfix PRs carry a regression test
code-factory check-pr-hygiene         # Verify Closes #N, size target, single-module scope
code-factory flaky-report             # Parse JUnit XML & track 14-day flake ledger
code-factory audit-repo               # Monthly read-only LOC, churn & slowest test audit
code-factory ai-review                # Read-only BASE_SHA AI reviewer runner
code-factory init-product             # Scaffold thin caller files in a product repo
```
