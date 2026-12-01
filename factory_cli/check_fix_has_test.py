"""Ensures bugfix PRs include at least one regression test."""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from factory_cli.scope_selector import get_changed_files_git, is_test_file

FIX_TITLE_RE = re.compile(r"^\s*(fix|bugfix|hotfix)(\([^)]+\))?!?:", re.IGNORECASE)
FIX_BRANCH_RE = re.compile(r"^(fix|bugfix|hotfix)/", re.IGNORECASE)
FIX_LABELS = frozenset({"bug", "fix", "bugfix", "hotfix", "regression"})
EXTRA_TEST_RE = re.compile(r"(^|/)(tests?|__tests__)/|(\.test\.|\.spec\.|_test\.go$)", re.IGNORECASE)


@dataclass(frozen=True)
class FixHasTestResult:
    is_bugfix: bool
    has_test_change: bool
    ok: bool
    matched_test_files: list[str]
    reason: str


def is_bugfix_pr(
    title: str = "",
    labels: Sequence[str] = (),
    branch: str = "",
) -> bool:
    if FIX_TITLE_RE.search(title or ""):
        return True
    if FIX_BRANCH_RE.search(branch or ""):
        return True
    if any(lbl.strip().lower() in FIX_LABELS for lbl in labels):
        return True
    return False


def is_any_test_path(rel_path: str) -> bool:
    norm = rel_path.replace("\\", "/").lstrip("./")
    return is_test_file(norm) or bool(EXTRA_TEST_RE.search(norm))


def check_fix_has_test(
    changed_files: Sequence[str],
    *,
    title: str = "",
    labels: Sequence[str] = (),
    branch: str = "",
) -> FixHasTestResult:
    bugfix = is_bugfix_pr(title=title, labels=labels, branch=branch)
    test_files = sorted(f for f in changed_files if is_any_test_path(f))
    if not bugfix:
        return FixHasTestResult(
            is_bugfix=False,
            has_test_change=bool(test_files),
            ok=True,
            matched_test_files=test_files,
            reason="PR is not classified as a bugfix.",
        )
    if test_files:
        return FixHasTestResult(
            is_bugfix=True,
            has_test_change=True,
            ok=True,
            matched_test_files=test_files,
            reason=f"Bugfix PR includes regression test file(s): {', '.join(test_files[:5])}.",
        )
    return FixHasTestResult(
        is_bugfix=True,
        has_test_change=False,
        ok=False,
        matched_test_files=[],
        reason="Bugfix PR modifies no test files. Add a regression test covering the fix.",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify bugfix PRs include a regression test.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base-ref", default=None)
    parser.add_argument("--head-ref", default="HEAD")
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--title", default="")
    parser.add_argument("--branch", default="")
    parser.add_argument("--label", action="append", default=[])
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    if args.files is not None:
        files = list(args.files)
    elif args.base_ref:
        files = get_changed_files_git(args.repo.resolve(), args.base_ref, args.head_ref)
    else:
        print("ERROR: Provide either --files or --base-ref.", file=sys.stderr)
        return 2

    result = check_fix_has_test(files, title=args.title, labels=args.label, branch=args.branch)
    if args.as_json:
        print(json.dumps(asdict(result), indent=2))
    else:
        status = "PASS" if result.ok else "FAIL"
        stream = sys.stdout if result.ok else sys.stderr
        print(f"[{status}] {result.reason}", file=stream)
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
