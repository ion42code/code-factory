"""Domain-specific AST lint rules targeting high-cost product bugs.

Starter rules (customize per product):
1. ``no-os-kill``: Forbids direct ``os.kill(...)`` calls (prevents rogue PID kills).
2. ``no-id-int-coercion``: Forbids blind ``int(foo_id)`` coercion on string ID variables.
"""

from __future__ import annotations

import argparse
import ast
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

IGNORED_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", "tests", "gates"})


@dataclass(frozen=True)
class LintViolation:
    file: str
    line: int
    rule: str
    message: str


def lint_source(rel_path: str, source: str) -> list[LintViolation]:
    tree = ast.parse(source, filename=rel_path)
    violations: list[LintViolation] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        # Rule 1: forbid os.kill(...)
        if (
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "kill"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "os"
        ):
            violations.append(
                LintViolation(
                    file=rel_path,
                    line=node.lineno,
                    rule="no-os-kill",
                    message="Direct os.kill() is forbidden; manage child processes via Popen.terminate().",
                )
            )

        # Rule 2: forbid int(x_id) coercion on *_id variables or attributes
        if isinstance(node.func, ast.Name) and node.func.id == "int" and len(node.args) == 1:
            arg = node.args[0]
            arg_name = ""
            if isinstance(arg, ast.Name):
                arg_name = arg.id
            elif isinstance(arg, ast.Attribute):
                arg_name = arg.attr
            if arg_name == "id" or arg_name.endswith("_id"):
                violations.append(
                    LintViolation(
                        file=rel_path,
                        line=node.lineno,
                        rule="no-id-int-coercion",
                        message=f"Blind int({arg_name}) coercion is forbidden; treat IDs as opaque strings.",
                    )
                )

    return violations


def lint_repo(repo_root: Path) -> list[LintViolation]:
    repo_root = repo_root.resolve()
    violations: list[LintViolation] = []
    for py_file in sorted(repo_root.rglob("*.py")):
        rel = py_file.relative_to(repo_root)
        if any(part in IGNORED_DIRS for part in rel.parts):
            continue
        if py_file.name == "conftest.py":
            continue
        violations.extend(lint_source(rel.as_posix(), py_file.read_text(encoding="utf-8")))
    return violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run product-specific domain AST lint rules.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    args = parser.parse_args(argv)

    violations = lint_repo(args.repo)
    if not violations:
        print("[PASS] Domain AST lint clean (0 violations).")
        return 0
    for v in violations:
        print(f"[FAIL] {v.file}:{v.line} [{v.rule}] {v.message}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
