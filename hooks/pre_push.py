"""2-minute budgeted local pre-push hook: hygiene + lint + changed-file tests only."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from factory_cli.check_rulebook import check_control_plane
from factory_cli.check_workflow_security import audit_workflows_dir
from factory_cli.scope_selector import get_changed_files_git, select_scope


@dataclass(frozen=True)
class StepOutcome:
    name: str
    ok: bool
    elapsed_seconds: float
    message: str


def _run_budgeted(
    cmd: Sequence[str],
    cwd: Path,
    deadline: float,
    label: str,
) -> StepOutcome:
    remaining = deadline - time.monotonic()
    if remaining <= 1.0:
        return StepOutcome(label, False, 0.0, "Pre-push time budget exhausted before step started.")
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=remaining,
            check=False,
        )
    except subprocess.TimeoutExpired:
        elapsed = time.monotonic() - start
        return StepOutcome(label, False, elapsed, f"Timed out after {elapsed:.1f}s (budget exceeded).")
    elapsed = time.monotonic() - start
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip().splitlines()[-1:]
        snippet = detail[0] if detail else f"exit code {proc.returncode}"
        return StepOutcome(label, False, elapsed, snippet)
    return StepOutcome(label, True, elapsed, "ok")


def run_pre_push(
    repo_root: Path,
    *,
    base_ref: str = "origin/main",
    budget_seconds: float = 120.0,
    changed_files: Sequence[str] | None = None,
) -> list[StepOutcome]:
    """Run fast local checks within a strict wall-clock budget."""
    repo_root = repo_root.resolve()
    deadline = time.monotonic() + budget_seconds
    outcomes: list[StepOutcome] = []

    # 1. Control-plane doc caps (if docs/RULEBOOK.md exists)
    if (repo_root / "docs" / "RULEBOOK.md").exists():
        t0 = time.monotonic()
        res = check_control_plane(repo_root)
        errs = [e for r in res for e in r.errors]
        outcomes.append(
            StepOutcome(
                "check-rulebook",
                not errs,
                time.monotonic() - t0,
                "; ".join(errs) if errs else "ok",
            )
        )
        if errs:
            return outcomes

    # 2. Workflow security audit (if .github/workflows exists)
    if (repo_root / ".github" / "workflows").exists():
        t0 = time.monotonic()
        wf_findings = audit_workflows_dir(repo_root)
        outcomes.append(
            StepOutcome(
                "check-workflow-security",
                not wf_findings,
                time.monotonic() - t0,
                f"{len(wf_findings)} security finding(s)" if wf_findings else "ok",
            )
        )
        if wf_findings:
            return outcomes

    # Determine changed files
    if changed_files is not None:
        files = list(changed_files)
    else:
        try:
            files = get_changed_files_git(repo_root, base_ref, "HEAD")
        except RuntimeError:
            files = []

    changed_py = [f for f in files if f.endswith(".py") and (repo_root / f).exists()]

    # 3. Ruff lint on changed Python files (if installed)
    ruff_bin = shutil.which("ruff")
    if ruff_bin and changed_py:
        outcome = _run_budgeted([ruff_bin, "check", *changed_py], repo_root, deadline, "ruff")
        outcomes.append(outcome)
        if not outcome.ok:
            return outcomes

    # 4. Scoped tests for changed files ONLY (never full suite in local pre-push)
    selection = select_scope(files, repo_root)
    targeted_tests = [
        t for t in selection.selected_tests if t != "tests" and (repo_root / t).exists()
    ]
    if not targeted_tests:
        targeted_tests = list(selection.changed_test_files)

    if targeted_tests:
        pytest_bin = shutil.which("pytest")
        if pytest_bin:
            cmd = [pytest_bin, "-q", *targeted_tests]
        else:
            cmd = [sys.executable, "-m", "unittest", *targeted_tests]
        outcome = _run_budgeted(cmd, repo_root, deadline, "scoped-tests")
        outcomes.append(outcome)

    return outcomes


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="2-minute budgeted local pre-push gate.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base-ref", default="origin/main")
    parser.add_argument("--budget", type=float, default=120.0, help="Total time budget in seconds.")
    parser.add_argument("--files", nargs="*", default=None)
    args = parser.parse_args(argv)

    outcomes = run_pre_push(
        args.repo,
        base_ref=args.base_ref,
        budget_seconds=args.budget,
        changed_files=args.files,
    )
    failed = False
    for out in outcomes:
        tag = "PASS" if out.ok else "FAIL"
        stream = sys.stdout if out.ok else sys.stderr
        print(f"[{tag}] {out.name} ({out.elapsed_seconds:.2f}s): {out.message}", file=stream)
        if not out.ok:
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
