# Architectural Decisions Ledger

Append-only record of human architectural and policy decisions. Check prior entries before proposing changes or re-asking settled questions.

## DEC-001 — Standalone Factory Repository (2026-11-30)
- **Decision:** Keep the AI Software Factory in its own standalone `code-factory` repository consumed by product repositories via version-pinned reusable workflows (`workflow_call`) and the `code-factory` Python package.
- **Rationale:** Prevents factory plumbing from bloating product repos and allows one hardened delivery harness to serve multiple projects.

## DEC-002 — Python Standard Library Core CLI (2026-11-30)
- **Decision:** Implement `factory_cli/`, `hooks/`, and `runners/` using Python 3.11+ standard library only for runtime execution (no mandatory third-party packages).
- **Rationale:** Zero install overhead in CI and pre-push hooks, faster startup, and minimal supply-chain surface.

## DEC-003 — Anti-Reward-Hacking Defaults (2026-11-30)
- **Decision:** All PR CI jobs overlay `main`'s copy of `JUDGING_GLOBS` with SHA-256 + mode verification; AI reviews execute from `BASE_SHA` on `pull_request_target` with hard-fail env-secret checks; auto-revert skips AI review only when `pure_revert.py` cryptographically proves tree equality with a prior `main` commit.
- **Rationale:** Eliminates check-gaming by autonomous agents and prevents prompt-injection or workflow-injection privilege escalation.

## DEC-004 — CI Ruff Enforcement, Open-PR Review Guard, Opt-In Draft Skip & Repo Protection (2026-12-01)
- **Decision:** Enforce `ruff check .` (using `BASE_SHA` config) in `reusable-pr-hygiene.yml` by default; guard `reusable-ai-review.yml` jobs with `github.event.pull_request.state == 'open'`; add opt-in `skip_draft_prs` (`false` default for caller compatibility, `true` in starter template with `ready_for_review` trigger) and optional `max_lines` (`0` default, `600` in starter template); protect `ion42code/code-factory` `main` and `v*` tags via GitHub Rulesets.
- **Rationale:** Closes real-world enforcement gaps observed across live product repos while keeping backwards compatibility for callers pinned to `@v1`.

## DEC-005 — Opt-In Frontend CI Gate, Composition-Root Hygiene & Review Threat-Model Calibration (2026-12-07)
- **Decision:** Add opt-in `web_dir` / `node_version` / `web_command` support to `reusable-ci.yml` + `scope_selector.py` (rolled into the single `Tests` aggregator check), add opt-in `extra_module_roots` to `reusable-pr-hygiene.yml` + `check_pr_hygiene.py`, and add a `## Threat Model & Severity Bar` section to `templates/product-repo/REVIEW.md`. Publish as immutable `v1.2.0` before moving floating tag `v1`.
- **Rationale:** Covers full-stack Next.js/TypeScript repos and top-level composition roots (`api/`, `worker/`, `cli/`, `web/`) without adding boilerplate or breaking Python-only callers, and prevents out-of-scope AI review loops on new repos.
