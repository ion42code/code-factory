"""Enforces hard line and rule caps on the 4-spot agent control plane.

Default blueprint limits:
- docs/RULEBOOK.md: <= 100 lines, <= 25 numbered rules
- CLAUDE.md:        <= 60 lines
- AGENTS.md:        <= 40 lines
- REVIEW.md:        <= 50 lines
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

RULE_LINE_RE = re.compile(r"^\s*\d+\.\s+\S")

DEFAULT_LIMITS: dict[str, tuple[int, int | None]] = {
    "docs/RULEBOOK.md": (100, 25),
    "CLAUDE.md": (60, None),
    "AGENTS.md": (40, None),
    "REVIEW.md": (50, None),
}


@dataclass(frozen=True)
class DocCheckResult:
    path: str
    exists: bool
    line_count: int
    max_lines: int
    rule_count: int | None
    max_rules: int | None
    ok: bool
    errors: list[str]


def check_control_plane(
    repo_root: Path,
    *,
    limits: dict[str, tuple[int, int | None]] | None = None,
    require_all: bool = False,
) -> list[DocCheckResult]:
    repo_root = repo_root.resolve()
    active_limits = limits or DEFAULT_LIMITS
    results: list[DocCheckResult] = []

    for rel_path, (max_lines, max_rules) in active_limits.items():
        full = repo_root / rel_path
        if not full.exists():
            must_exist = require_all or rel_path == "docs/RULEBOOK.md"
            errors = [f"Missing required control-plane file: {rel_path}"] if must_exist else []
            results.append(
                DocCheckResult(
                    path=rel_path,
                    exists=False,
                    line_count=0,
                    max_lines=max_lines,
                    rule_count=0 if max_rules is not None else None,
                    max_rules=max_rules,
                    ok=not errors,
                    errors=errors,
                )
            )
            continue

        lines = full.read_text(encoding="utf-8").splitlines()
        line_count = len(lines)
        errors: list[str] = []
        if line_count > max_lines:
            errors.append(f"{rel_path}: {line_count} lines exceeds cap of {max_lines} lines.")

        rule_count: int | None = None
        if max_rules is not None:
            rule_count = sum(1 for line in lines if RULE_LINE_RE.match(line))
            if rule_count > max_rules:
                errors.append(f"{rel_path}: {rule_count} rules exceeds cap of {max_rules} rules.")
            if rule_count == 0:
                errors.append(f"{rel_path}: contains 0 numbered rules (expected 1..{max_rules}).")

        results.append(
            DocCheckResult(
                path=rel_path,
                exists=True,
                line_count=line_count,
                max_lines=max_lines,
                rule_count=rule_count,
                max_rules=max_rules,
                ok=not errors,
                errors=errors,
            )
        )

    return results


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enforce 4-spot agent control plane caps.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--require-all", action="store_true", help="Fail if any of the 4 docs is missing.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON summary.")
    args = parser.parse_args(argv)

    results = check_control_plane(args.repo, require_all=args.require_all)
    all_errors = [err for res in results for err in res.errors]

    if args.as_json:
        print(json.dumps([asdict(r) for r in results], indent=2))
    else:
        for r in results:
            status = "PASS" if r.ok else "FAIL"
            extra = f", {r.rule_count}/{r.max_rules} rules" if r.max_rules is not None else ""
            if r.exists:
                print(f"[{status}] {r.path}: {r.line_count}/{r.max_lines} lines{extra}")
            else:
                print(f"[{status}] {r.path}: not present")
        for err in all_errors:
            print(f"ERROR: {err}", file=sys.stderr)

    return 0 if not all_errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
