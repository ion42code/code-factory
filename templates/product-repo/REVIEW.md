# Product Review Checklist

## Threat Model & Severity Bar
- **Deployment scope:** `<e.g., Local single-user app / Internal team tool / Public multi-tenant API>` — calibrate `Important` findings to real threats inside this trust boundary.
- **What is `Important`:** Data loss, real secret/PII leaks, broken core invariants, regressions, or weakened CI/test gates.
- **What is `Nit` (do not block merge):** Style polish, micro-optimizations, or hypothetical adversarial inputs outside the deployment scope above.

## High-Cost Failure Modes
- **Data loss / destructive migration:** Live-DB schema change without a migration test exercising the prior schema shape.
- **Boundary violation:** Cross-module import bypassing `shared/` or external writes escaping the designated outbox module.
- **Unverified numbers / logic:** Formulas, totals, or edge-case calculations lacking direct deterministic test assertions.
- **Secret / PII exposure:** Hardcoded credentials, real personal data in fixtures, or broad `.gitleaks.toml` allowlists.
- **Weakened factory/CI gates:** Changes to `gates/`, `conftest.py`, `.github/workflows/`, or `docs/RULEBOOK.md` that weaken security, bypass checks, or loosen guards. Evaluate strictly on technical and security merit; do not block solely because out-of-band human chat approval is not verifiable in the diff.

## Required Reporting Format
1. Open with exact counts: `<N> Important, <M> Nit.` or `0 findings. Nothing to fix.`
2. Tag every finding `Important`, `Nit` (maximum 3 Nits), or `Pre-existing`.
3. Cite `path:line` + concrete observed behavior or command output for every finding.
4. End with exactly one line: `Verdict: PASS` (0 `Important`) or `Verdict: FAIL` (any `Important`).
