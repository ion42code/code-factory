# Code Review Checklist

## High-Cost Failure Modes
- **Judging bypass:** PR weakens `JUDGING_GLOBS`, skips overlay verification, or trusts PR-head scripts during `pull_request_target`.
- **Secret / credential leak:** Workflow exposes `*KEY*|*TOKEN*|*SECRET*|*PASSWORD*|*CREDENTIAL*` in job env, omits `persist-credentials: false`, or widens `.gitleaks.toml` broadly.
- **Unverified revert bypass:** Allowing AI review skip on branch name or label without `pure_revert.py` git tree proof.
- **Runner escape:** Changes to `runners/lima.yaml`, `runners/compose.yaml`, or `runners/probe.py` enabling `hostLoopback`, host mounts, privileged caps, swap, or PAT inside the VM.
- **Harness bloat:** Adding historical `ci.yml` test snapshots, giant Bash scripts, third-party runtime dependencies in `factory_cli`, or product-specific code.
- **Silent failure:** AI review timeout/parse error defaulting to `PASS` instead of `FAIL`, or flaky tests hidden instead of recorded.

## Required Reporting Format
1. Open with exact counts: `<N> Important, <M> Nit.` or `0 findings. Nothing to fix.`
2. Tag every finding `Important`, `Nit` (maximum 3 Nits), or `Pre-existing`.
3. Include `path:line` and observed behavior or command output for every finding.
4. End with exactly one line: `Verdict: PASS` (zero `Important` findings) or `Verdict: FAIL` (any `Important` finding).
