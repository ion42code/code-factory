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
