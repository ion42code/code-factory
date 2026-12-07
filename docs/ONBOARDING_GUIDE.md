# `code-factory` Summary & Project Onboarding Guide

> **Hand-off document for AI coding sessions (e.g., Nano)** onboarding a new or existing product repository onto the standalone `code-factory` AI software delivery harness.

---

## 1. What `code-factory` Is

`code-factory` is a standalone, reusable AI Software Factory harness built to let autonomous coding agents ship high-velocity PRs without weakening tests, violating module boundaries, leaking secrets, or bloating product repos with CI plumbing.

- **GitHub Repository (PUBLIC):** `https://github.com/ion42code/code-factory`
- **Pinned Version Tag:** `v1`
- **Local Checkout Path (example):** `~/code-factory` (adjust to wherever you cloned `code-factory`)
- **Core Rule:** **Never copy `factory_cli/` or reusable workflow logic into a product repo.** Product repos stay thin callers that reference `ion42code/code-factory/.github/workflows/reusable-*.yml@v1` and keep only product-specific AST gates and tiny control-plane docs.

---

## 2. How `code-factory` Works (Architecture & PR Assembly Line)

### A. 4-Spot Agent Control Plane (Hard-Capped by CI)
Every onboarded product repo keeps agent context tiny, authoritative, and uncontradicted across 4 files (enforced by `factory_cli/check_rulebook.py`):
1. `docs/RULEBOOK.md` (`<= 100` lines, `<= 25` numbered rules) — the *only* process/safety rules file.
2. `CLAUDE.md` (`<= 60` lines) — product architecture map only (modules, stores, ports, canonical IDs; zero process rules).
3. `REVIEW.md` (`<= 50` lines) — concrete product failure modes + strict review output format (`Verdict: PASS | FAIL`).
4. `docs/DECISIONS.md` — append-only ledger of settled human decisions (consult before re-asking).
*(Live tickets live in GitHub Issues / Projects — never duplicate roadmaps in git.)*

### B. Anti-Reward-Hacking Defenses
Autonomous agents sometimes try to disable lint rules, weaken `conftest.py`, or widen `.gitleaks.toml` to get green. `code-factory` blocks this by default:
- **Judging-File Overlay (`factory_cli/judging_overlay.py`):** Before PR tests run, CI overlays `main`'s copy of `JUDGING_GLOBS` (`.github/workflows/**`, `gates/**`, `conftest.py`, `ruff.toml`, `.gitleaks.toml`, `.pre-commit-config.yaml`, `requirements*.txt`, `sitecustomize.py`, `*.pth`), deletes any PR-introduced untrusted judging files, records a SHA-256 + file-mode manifest, and re-verifies it right before tests execute.
- **Read-Only `BASE_SHA` AI Review (`reusable-ai-review.yml`):** Triggered via `pull_request_target` (executes `main`'s workflow), checks out **`BASE_SHA` only** (never PR head), treats the PR diff strictly as untrusted data, isolates `GIT_CONFIG_GLOBAL`, hard-fails if any unexpected `*KEY*|*TOKEN*|*SECRET*|*PASSWORD*|*CREDENTIAL*` env var leaks into the job, and fails closed (`Verdict: FAIL`) on any stall, timeout, or malformed verdict.
- **Cryptographic Pure-Revert Bypass (`factory_cli/pure_revert.py`):** Revert PRs may skip AI review *only* when `git rev-parse` proves the PR is a single commit restoring a byte-for-byte identical git tree that `main` previously had (never trusts branch names or labels).

### C. End-to-End PR Lifecycle
1. **Local Builder Loop:** Agent works on 1 issue in a branch -> local pre-push hook (`hooks/pre_push.py`, 2-minute budget) runs doc-cap check, workflow audit, `ruff`, and changed-file tests only. Outbound tool calls are guarded against PII/secret leaks by `hooks/block_pii.py`.
2. **Draft PR (`Closes #N`):** `review.yml` -> `reusable-ai-review.yml@v1` runs 2 independent read-only review passes (`AI review (Primary)` + `AI review (Secondary)`) *before* burning full CI runner slots.
3. **PR Hygiene & Secret Scan:** `hygiene.yml` -> `reusable-pr-hygiene.yml@v1` checks:
   - `Closes #N` / `Fixes #N` / `Resolves #N` in PR body (`check_pr_hygiene.py`)
   - PR size warning above 300 changed lines
   - One-module-per-PR scope enforcement
   - Bugfix PRs (`fix:`, `fix/`, or `bug` label) include a regression test (`check_fix_has_test.py`)
   - 4-spot control plane line/rule caps (`check_rulebook.py`)
   - Workflow security audit (`check_workflow_security.py`: `persist-credentials: false`, no job-level secret env vars, no `pull_request_target` head checkouts, no `run:` script injection)
   - `gitleaks` secret scan using `main`'s `.gitleaks.toml`
4. **Scoped PR CI:** `ci.yml` -> `reusable-ci.yml@v1` applies the judging overlay, runs product deterministic gates (`gates/imports.py`, `gates/lint.py`, `gates/feature_map.py`), runs new/changed PR tests first with `--reruns 0` (zero retries allowed), then runs only affected test suites chosen by `scope_selector.py` (`--reruns 1` + JUnit XML upload).
5. **Post-Merge `main` Safety Net:**
   - GitHub Auto-Merge lands PR on `main` (with strict up-to-date **OFF**).
   - `main` runs the full suite (sharded via `pytest-split` when `shards > 1`, batched via `concurrency: cancel-in-progress: true`).
   - If `main` turns red, `auto-revert.yml` -> `reusable-auto-revert.yml@v1` re-runs failed jobs once; if still red, opens a `pure_revert.py`-verified revert PR with auto-merge.
   - `reusable-flaky-tests.yml@v1` parses JUnit XML for retry-passed flakes and opens a bug issue once a test flakes `>= 2` times in 14 days.

---

## 3. How to Load a New Project into `code-factory`

### Step 1: Scaffold the Thin Caller Files
Run `init-product` targeting your product repository directory (safe on existing repos — skips existing files unless `--force` is passed):

```bash
python3 ~/code-factory/factory_cli/cli.py init-product \
  /path/to/your-product \
  --factory-repo ion42code/code-factory \
  --factory-ref v1
```

This creates:
```text
your-product/
├── CLAUDE.md                        # <= 60 lines: fill in product architecture
├── AGENTS.md                        # <= 40 lines: rule -> check map
├── REVIEW.md                        # <= 50 lines: product-specific failure modes
├── docs/
│   ├── RULEBOOK.md                  # <= 100 lines, <= 25 rules
│   ├── DECISIONS.md                 # human decisions ledger
│   └── FEATURE_MAP.md               # auto-generated route/CLI map
├── gates/
│   ├── imports.py                   # AST module-boundary isolation gate
│   ├── lint.py                      # AST domain lint rules (os.kill, int(*_id))
│   └── feature_map.py               # AST HTTP route + CLI command scanner
├── conftest.py                      # autouse offline socket guard + KillGuard
├── .gitleaks.toml                   # tightly scoped secret allowlist
├── .pre-commit-config.yaml          # gitleaks + ruff + local gates
└── .github/workflows/
    ├── ci.yml                       # thin caller -> reusable-ci.yml@v1
    ├── review.yml                   # thin caller -> reusable-ai-review.yml@v1
    ├── hygiene.yml                  # thin caller -> reusable-pr-hygiene.yml@v1
    └── auto-revert.yml              # thin caller -> reusable-auto-revert.yml@v1
```

### Step 2: Tailor Product-Specific Configuration
Edit only the product-specific details (keep doc files under their hard line caps):

1. **`CLAUDE.md` (<= 60 lines):** Document your real directories/modules, data stores, ports, and canonical ID rules.
2. **`REVIEW.md` (<= 50 lines):** Add your project's top failure modes (keep the `Required Reporting Format` block intact so `Verdict: PASS | FAIL` parsing works).
3. **`gates/imports.py` & `gates/lint.py`:**
   - Default module layout assumes `modules/<domain>/` + `shared/`. If your repo uses `src/<domain>/` or top-level packages, pass `--modules-dir <dir>` in `.github/workflows/ci.yml` (`gates_command`) and set `module_root: "<dir>"` in `.github/workflows/hygiene.yml`.
   - If the product is not a web/CLI app with Flask/FastAPI/Click decorators, remove `python3 gates/feature_map.py` from `gates_command` in `ci.yml` or adapt `gates/feature_map.py`.
4. **`.github/workflows/ci.yml`:**
   - Set `install_command` to match your repo (e.g., `python3 -m pip install -r requirements.txt -r requirements-dev.txt` or `uv sync` or `python3 -m pip install -e .[dev]`).
   - Make sure `pytest`, `pytest-split`, and `pytest-rerunfailures` are installed by `install_command`.
   - Leave `shards: 1` until full CI exceeds ~3 minutes. To enable sharding, generate `test_durations.json` (`pytest --store-durations --durations-path test_durations.json`), commit it, and bump `shards: 2` or `3`.
   - If your repo includes a Node.js / TypeScript frontend (e.g. `web/`), pass `web_dir: "web"` (and optionally `node_version` / `web_command`) to run `npm ci && npm run typecheck && npm run build` under the same single `Tests` check and skip unrelated Python tests on `web/`-only PRs.
   - The starter `ci.yml` enables `skip_draft_prs: true` paired with `pull_request.types: [opened, synchronize, reopened, ready_for_review]` so draft PRs wait for AI review before burning CI slots. (Existing repos upgrading to `skip_draft_prs: true` must add `ready_for_review` to `ci.yml` at the same time.)
5. **`.github/workflows/hygiene.yml`:**
   - Runs `ruff check .` automatically using `main`'s lint config (`run_ruff: true` default), warns at `warn_lines: 300`, and fails hard at `max_lines: 600` in the starter template (configurable; set `0` to disable hard failure).
   - If your repo has top-level composition roots alongside `module_root` (e.g., `api/`, `worker/`, `cli/`, `web/`), pass `extra_module_roots: "api,worker,cli,web"` so one-module-per-PR enforcement covers them too.
6. **`.github/workflows/review.yml`:**
   - Choose `primary_provider` / `secondary_provider` (`anthropic`, `openai`, `gemini`, or `dry-run` while testing) and update `primary_model` / `secondary_model` to your preferred current model IDs + matching secret names (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `GEMINI_API_KEY`).
   - Omit `ready_for_review` from `review.yml`'s `pull_request_target.types` so marking a reviewed draft PR ready does not trigger a duplicate review pass.
   - *Design note:* `reusable-ai-review.yml@v1` performs fast, low-cost single-shot diff review over the provider API (or pluggable read-only CLI via `provider: command` if you later want an agentic repo-browsing reviewer).
6. **Optional `.factory-scope.json` (in product repo root):** Customize path-to-test mapping if your tests don't follow `tests/<module>/` or `tests/test_<module>.py`:
   ```json
   {
     "module_root": "modules",
     "module_test_map": {
       "billing": ["tests/billing", "tests/integration/test_invoices.py"]
     },
     "full_suite_triggers": [".github/**", "gates/**", "shared/**", "conftest.py", "pyproject.toml"]
   }
   ```
7. **Sync `docs/FEATURE_MAP.md`** (if using `gates/feature_map.py`):
   ```bash
   python3 gates/feature_map.py --write
   ```

### Step 3: Verify Locally Before Opening Your Onboarding PR
Run these checks from `/path/to/your-product`:

```bash
PYTHONPATH=~/code-factory python3 -m factory_cli.check_rulebook --repo . --require-all
PYTHONPATH=~/code-factory python3 -m factory_cli.check_workflow_security --repo .
python3 gates/imports.py --repo .
python3 gates/lint.py --repo .
python3 gates/feature_map.py --repo .
pytest -q
```

### Step 4: Configure GitHub Settings on the Product Repo
1. **Secrets** (**Settings → Secrets and variables → Actions**):
   - Add the LLM API key(s) referenced in `.github/workflows/review.yml` (e.g., `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `GEMINI_API_KEY`).
   - *(Optional)* Add `AUTO_REVERT_TOKEN` (fine-grained PAT with `Contents: Write`, `Pull requests: Write`, `Actions: Write`) for automated revert PR creation & auto-merge.
2. **Pull Requests** (**Settings → General**):
   - Enable **Allow auto-merge** and **Automatically delete head branches**.
3. **Branch Ruleset on `main`** (**Settings → Rules → Rulesets**):
   - Require a pull request before merging + require conversation resolution before merging.
   - Require status checks to pass with **Require branches to be up to date = OFF**.
   - Required check names (add after your first PR runs):
     - `Tests`
     - `Pre-commit hygiene & gates`
     - `Secret scan (gitleaks)`
     - `AI review (Primary)`
     - `AI review (Secondary)`

### Step 5: Optional Local Hooks & Phase 4 Runners
- **2-minute local pre-push hook** (`.git/hooks/pre-push`, `chmod +x`):
  ```bash
  #!/usr/bin/env bash
  PYTHONPATH=~/code-factory python3 -m hooks.pre_push --budget 120
  ```
- **Outbound PII `PreToolUse` hook:** Configure your agent harness to pipe tool payloads to `python3 ~/code-factory/hooks/block_pii.py` (optionally add personal/internal terms to an untracked `.factory-pii-blocklist.txt` or `FACTORY_BLOCKED_IDENTIFIERS`).
- **Phase 4 self-hosted isolated runners** (only if GitHub-hosted `ubuntu-24.04` runners become slow or costly): see `~/code-factory/runners/` (`lima.yaml`, `compose.yaml`, `probe.py`, `slots.py`).

---

## 4. Key Rules for Agents Onboarding / Working in a `code-factory` Repo

- **Human approval on privileged files:** AI reviewers judge workflow/gate/decision PRs strictly on technical and security regressions (never blocking solely on unverifiable out-of-band chat approval). For hard GitHub-enforced human approval on `.github/workflows/`, `gates/`, `conftest.py`, and `docs/RULEBOOK.md`, add `.github/CODEOWNERS` paired with a dedicated agent GitHub App / bot account and enable **Require review from Code Owners** in your branch ruleset.
- **Two-step rule for incompatible gate changes:** Because PR CI always overlays `main`'s copy of `JUDGING_GLOBS`, any change to a gate that breaks existing code requires PR 1 (update `main`'s gate to accept old + new) followed by PR 2 (ship the new behavior).
- **Never disable `conftest.py` offline/KillGuard fixtures** globally; mark only explicitly approved live integration tests with `@pytest.mark.allow_network`.
- **Keep `code-factory` CLI updates in `ion42code/code-factory`** (tag `v1.x` / move `v1` when ready) rather than forking factory scripts inside product repos.
- **Monthly 10-minute health check:** Run `PYTHONPATH=~/code-factory python3 -m factory_cli.audit_repo --repo .` to inspect LOC by directory, product-vs-factory commit churn, and the top 10 slowest test files before adding shards or hardware.
