"""PR hygiene gate: Closes #N check, PR size warning/limit, and one-module-per-PR."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from factory_cli.scope_selector import (
    DEFAULT_NON_MODULE_PREFIXES,
    extract_module_name,
    get_changed_files_git,
    parse_csv_roots,
)

CLOSES_ISSUE_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#\d+\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PrHygieneResult:
    ok: bool
    has_issue_link: bool
    changed_lines: int
    changed_modules: list[str]
    warnings: list[str]
    errors: list[str]


def get_diff_line_count(repo_root: Path, base_ref: str, head_ref: str = "HEAD") -> int:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--numstat", f"{base_ref}...{head_ref}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff --numstat failed: {proc.stderr.strip()}")
    total = 0
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            total += int(parts[0]) + int(parts[1])
    return total


def check_pr_hygiene(
    *,
    pr_body: str,
    changed_files: Sequence[str],
    changed_lines: int,
    warn_lines: int = 300,
    max_lines: int | None = None,
    enforce_single_module: bool = True,
    require_issue_link: bool = True,
    module_root: str | None = None,
    non_module_prefixes: Sequence[str] = DEFAULT_NON_MODULE_PREFIXES,
    extra_module_roots: Sequence[str] = (),
) -> PrHygieneResult:
    errors: list[str] = []
    warnings: list[str] = []

    has_issue = bool(CLOSES_ISSUE_RE.search(pr_body or ""))
    if require_issue_link and not has_issue:
        errors.append("PR body must reference an issue (e.g. 'Closes #123').")

    if max_lines is not None and changed_lines > max_lines:
        errors.append(
            f"PR diff has {changed_lines} changed lines, exceeding hard cap of {max_lines}."
        )
    elif changed_lines > warn_lines:
        warnings.append(
            f"PR diff has {changed_lines} changed lines (target <= {warn_lines}); consider splitting."
        )

    modules = sorted(
        {
            mod
            for f in changed_files
            if (
                mod := extract_module_name(
                    f,
                    module_root=module_root,
                    non_module_prefixes=non_module_prefixes,
                    extra_module_roots=extra_module_roots,
                )
            )
            is not None
        }
    )
    if enforce_single_module and len(modules) > 1:
        errors.append(
            f"PR modifies {len(modules)} product modules ({', '.join(modules)}); "
            "limit each PR to a single module."
        )

    return PrHygieneResult(
        ok=not errors,
        has_issue_link=has_issue,
        changed_lines=changed_lines,
        changed_modules=modules,
        warnings=warnings,
        errors=errors,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate PR issue link, size, and single-module scope.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base-ref", default=None)
    parser.add_argument("--head-ref", default="HEAD")
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--changed-lines", type=int, default=None)
    parser.add_argument("--pr-body", default="")
    parser.add_argument("--pr-body-file", type=Path, default=None)
    parser.add_argument("--warn-lines", type=int, default=300)
    parser.add_argument("--max-lines", type=int, default=None)
    parser.add_argument("--module-root", default=None)
    parser.add_argument(
        "--extra-module-roots",
        default="",
        help="Optional comma-separated top-level composition roots (e.g. 'api,worker,cli,web').",
    )
    parser.add_argument("--allow-multi-module", action="store_true")
    parser.add_argument("--skip-issue-check", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    body = args.pr_body
    if args.pr_body_file and args.pr_body_file.exists():
        body = args.pr_body_file.read_text(encoding="utf-8")

    repo_root = args.repo.resolve()
    if args.files is not None:
        files = list(args.files)
    elif args.base_ref:
        files = get_changed_files_git(repo_root, args.base_ref, args.head_ref)
    else:
        files = []

    if args.changed_lines is not None:
        lines_changed = args.changed_lines
    elif args.base_ref:
        lines_changed = get_diff_line_count(repo_root, args.base_ref, args.head_ref)
    else:
        lines_changed = 0

    result = check_pr_hygiene(
        pr_body=body,
        changed_files=files,
        changed_lines=lines_changed,
        warn_lines=args.warn_lines,
        max_lines=args.max_lines,
        enforce_single_module=not args.allow_multi_module,
        require_issue_link=not args.skip_issue_check,
        module_root=args.module_root,
        extra_module_roots=parse_csv_roots(args.extra_module_roots),
    )

    if args.as_json:
        print(json.dumps(asdict(result), indent=2))
    else:
        for w in result.warnings:
            print(f"[WARN] {w}")
        for e in result.errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        if result.ok:
            print(
                f"[PASS] PR hygiene ok (lines={result.changed_lines}, "
                f"modules={result.changed_modules or ['none']})."
            )
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
