"""Module-boundary AST gate: forbids cross-module imports except via ``shared/``.

By default expects isolated domain modules under ``modules/<domain>/`` (or a
configurable ``--modules-root``). Module A may import from itself and from
``shared`` (or ``<modules-root>.shared``), but NEVER from sibling Module B.
"""

from __future__ import annotations

import argparse
import ast
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class ImportViolation:
    file: str
    line: int
    source_module: str
    imported_module: str
    target: str


def _iter_imported_names(tree: ast.AST) -> list[tuple[int, str]]:
    imports: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                imports.append((node.lineno, node.module))
    return imports


def check_module_imports(
    repo_root: Path,
    *,
    modules_dir: str = "modules",
    shared_pkg: str = "shared",
) -> list[ImportViolation]:
    """Scan Python files under ``modules_dir`` and flag sibling cross-module imports."""
    repo_root = repo_root.resolve()
    root_path = repo_root / modules_dir
    if not root_path.exists():
        return []

    domains = {
        p.name
        for p in root_path.iterdir()
        if p.is_dir() and not p.name.startswith((".", "_")) and p.name != shared_pkg
    }
    violations: list[ImportViolation] = []

    for domain in sorted(domains):
        domain_dir = root_path / domain
        for py_file in sorted(domain_dir.rglob("*.py")):
            rel = py_file.relative_to(repo_root).as_posix()
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel)
            for lineno, target in _iter_imported_names(tree):
                parts = target.split(".")
                imported_domain: str | None = None
                if parts[0] == modules_dir and len(parts) >= 2 and parts[1] in domains:
                    imported_domain = parts[1]
                elif parts[0] in domains:
                    imported_domain = parts[0]

                if imported_domain and imported_domain != domain:
                    violations.append(
                        ImportViolation(
                            file=rel,
                            line=lineno,
                            source_module=domain,
                            imported_module=imported_domain,
                            target=target,
                        )
                    )
    return violations


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Enforce cross-module import isolation via AST.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--modules-dir", default="modules")
    parser.add_argument("--shared-pkg", default="shared")
    args = parser.parse_args(argv)

    violations = check_module_imports(
        args.repo, modules_dir=args.modules_dir, shared_pkg=args.shared_pkg
    )
    if not violations:
        print("[PASS] Module import boundaries clean (0 violations).")
        return 0
    for v in violations:
        print(
            f"[FAIL] {v.file}:{v.line} module '{v.source_module}' cannot import "
            f"sibling module '{v.imported_module}' ({v.target}); share contracts via '{args.shared_pkg}/'.",
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
