"""Maps changed files to affected test suites and detects touched product modules.

Enables fast scoped PR CI (running only suites impacted by the changed module)
while falling back safely to the full test suite whenever shared/core/CI/config
files change. Also identifies newly added or modified test files so CI can run
them with zero retries allowed.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

DEFAULT_FULL_SUITE_TRIGGERS: tuple[str, ...] = (
    ".github/**",
    "gates/**",
    "shared/**",
    "conftest.py",
    "**/conftest.py",
    "pyproject.toml",
    "pytest.ini",
    "setup.py",
    "setup.cfg",
    "requirements*.txt",
    "ruff.toml",
    ".factory-scope.json",
    ".factory-judging.json",
)

DEFAULT_NON_MODULE_PREFIXES: tuple[str, ...] = (
    ".github",
    "docs",
    "tests",
    "shared",
    "gates",
    "scripts",
)


@dataclass(frozen=True)
class ScopeSelection:
    run_full_suite: bool
    reason: str
    changed_files: list[str]
    changed_modules: list[str]
    selected_tests: list[str]
    changed_test_files: list[str]
    run_web: bool = False


def _normalize_rel_path(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm.lstrip("/")


def is_test_file(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    name = Path(norm).name
    if norm.startswith("tests/") and name.endswith(".py") and name != "conftest.py":
        return True
    if name.startswith("test_") and name.endswith(".py"):
        return True
    if name.endswith("_test.py"):
        return True
    return False


def _matches_pattern(rel_path: str, pattern: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    pat = _normalize_rel_path(pattern)
    if pat.endswith("/**"):
        prefix = pat[:-3].rstrip("/")
        if norm == prefix or norm.startswith(prefix + "/"):
            return True
    if pat.startswith("**/"):
        sub = pat[3:]
        if fnmatch.fnmatch(norm, sub) or fnmatch.fnmatch(Path(norm).name, sub):
            return True
    return fnmatch.fnmatch(norm, pat)


def parse_csv_roots(raw: str | Sequence[str] | None) -> list[str]:
    """Normalize a comma-separated string or sequence of module root names."""
    if not raw:
        return []
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = list(raw)
    return [item.strip().strip("/") for item in items if item and item.strip().strip("/")]


def extract_module_name(
    rel_path: str,
    module_root: str | None = None,
    non_module_prefixes: Sequence[str] = DEFAULT_NON_MODULE_PREFIXES,
    extra_module_roots: Sequence[str] = (),
) -> str | None:
    """Return the product module name for a source path, or None for shared/docs/tests."""
    norm = _normalize_rel_path(rel_path)
    parts = norm.split("/")
    if not parts:
        return None
    extra_roots = set(parse_csv_roots(extra_module_roots))

    if module_root:
        root_parts = module_root.strip("/").split("/")
        if parts[: len(root_parts)] == root_parts and len(parts) > len(root_parts):
            candidate = parts[len(root_parts)]
            if candidate in non_module_prefixes or candidate.startswith("."):
                return None
            return Path(candidate).stem if len(parts) == len(root_parts) + 1 else candidate
        if len(parts) >= 2 and parts[0] in extra_roots:
            return parts[0]
        return None

    if len(parts) < 2:
        return None
    top = parts[0]
    if top in extra_roots:
        return top
    if top in non_module_prefixes or top.startswith("."):
        return None
    return top


def get_changed_files_git(repo_root: Path, base_ref: str, head_ref: str = "HEAD") -> list[str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "diff", "--name-only", f"{base_ref}...{head_ref}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git diff failed: {proc.stderr.strip()}")
    return sorted(line.strip() for line in proc.stdout.splitlines() if line.strip())


def _is_in_web_dir(rel_path: str, web_dir_norm: str) -> bool:
    if not web_dir_norm:
        return False
    return rel_path == web_dir_norm or rel_path.startswith(web_dir_norm + "/")


def select_scope(
    changed_files: Sequence[str],
    repo_root: Path,
    *,
    module_test_map: dict[str, list[str]] | None = None,
    full_suite_triggers: Sequence[str] = DEFAULT_FULL_SUITE_TRIGGERS,
    module_root: str | None = None,
    non_module_prefixes: Sequence[str] = DEFAULT_NON_MODULE_PREFIXES,
    extra_module_roots: Sequence[str] = (),
    web_dir: str | None = None,
) -> ScopeSelection:
    """Determine whether to run the full suite or a scoped set of tests."""
    normalized = sorted({_normalize_rel_path(f) for f in changed_files if f.strip()})
    changed_test_files = [
        f for f in normalized if is_test_file(f) and (repo_root / f).exists()
    ]
    web_dir_norm = (web_dir or "").replace("\\", "/").strip("/")
    has_web_change = bool(web_dir_norm) and any(
        _is_in_web_dir(f, web_dir_norm) for f in normalized
    )

    if not normalized:
        return ScopeSelection(
            run_full_suite=False,
            reason="No changed files detected.",
            changed_files=[],
            changed_modules=[],
            selected_tests=[],
            changed_test_files=[],
            run_web=False,
        )

    modules_set: set[str] = set()
    for f in normalized:
        mod = extract_module_name(
            f,
            module_root=module_root,
            non_module_prefixes=non_module_prefixes,
            extra_module_roots=extra_module_roots,
        )
        if mod:
            modules_set.add(mod)
    changed_modules = sorted(modules_set)

    # Check full-suite triggers first.
    for f in normalized:
        for trig in full_suite_triggers:
            if _matches_pattern(f, trig):
                workflow_changed = any(p.startswith(".github/") for p in normalized)
                return ScopeSelection(
                    run_full_suite=True,
                    reason=f"Triggered full suite via '{f}' matching '{trig}'.",
                    changed_files=normalized,
                    changed_modules=changed_modules,
                    selected_tests=["tests"],
                    changed_test_files=changed_test_files,
                    run_web=bool(web_dir_norm) and (has_web_change or workflow_changed),
                )

    # Docs-only changes need no Python or web test run.
    if all(f.startswith("docs/") or f.endswith(".md") for f in normalized):
        return ScopeSelection(
            run_full_suite=False,
            reason="Documentation-only change; no Python tests affected.",
            changed_files=normalized,
            changed_modules=changed_modules,
            selected_tests=[],
            changed_test_files=[],
            run_web=False,
        )

    # Frontend-only (web_dir + optional docs) changes run web checks without burning Python tests.
    if web_dir_norm and all(
        _is_in_web_dir(f, web_dir_norm) or f.startswith("docs/") or f.endswith(".md")
        for f in normalized
    ):
        return ScopeSelection(
            run_full_suite=False,
            reason=f"Frontend-only change under '{web_dir_norm}/'; running web checks only.",
            changed_files=normalized,
            changed_modules=changed_modules,
            selected_tests=[],
            changed_test_files=[],
            run_web=True,
        )

    selected: set[str] = set(changed_test_files)
    mapping = module_test_map or {}
    unmapped_code_files: list[str] = []

    for f in normalized:
        if (
            is_test_file(f)
            or f.startswith("docs/")
            or f.endswith(".md")
            or _is_in_web_dir(f, web_dir_norm)
        ):
            continue
        mod = extract_module_name(
            f,
            module_root=module_root,
            non_module_prefixes=non_module_prefixes,
            extra_module_roots=extra_module_roots,
        )
        matched_any = False

        if mod and mod in mapping:
            for test_target in mapping[mod]:
                if (repo_root / test_target).exists():
                    selected.add(test_target)
                    matched_any = True

        # Auto-discover convention-based tests: tests/<mod>/ or tests/test_<mod>.py or tests/test_<stem>.py
        candidates: list[str] = []
        stem = Path(f).stem
        if mod:
            candidates.extend(
                [
                    f"tests/{mod}",
                    f"tests/test_{mod}.py",
                    f"tests/test_{mod}_{stem}.py",
                ]
            )
        candidates.append(f"tests/test_{stem}.py")

        for cand in candidates:
            if (repo_root / cand).exists():
                selected.add(cand)
                matched_any = True

        if not matched_any:
            unmapped_code_files.append(f)

    if unmapped_code_files:
        return ScopeSelection(
            run_full_suite=True,
            reason=f"Unmapped code file(s) changed ({', '.join(unmapped_code_files[:3])}); falling back to full suite.",
            changed_files=normalized,
            changed_modules=changed_modules,
            selected_tests=["tests"],
            changed_test_files=changed_test_files,
            run_web=has_web_change,
        )

    return ScopeSelection(
        run_full_suite=False,
        reason="Scoped test selection matched all changed files.",
        changed_files=normalized,
        changed_modules=changed_modules,
        selected_tests=sorted(selected),
        changed_test_files=changed_test_files,
        run_web=has_web_change,
    )


def load_scope_config_from_git(
    repo_root: Path,
    ref: str,
    rel_path: str = ".factory-scope.json",
) -> dict[str, object]:
    """Load scope configuration strictly from a trusted git ref (e.g., BASE_SHA)."""
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "show", f"{ref}:{rel_path}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return {}
    return json.loads(proc.stdout)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Select affected test suites for changed files.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base-ref", default=None, help="Git base ref for diff.")
    parser.add_argument("--head-ref", default="HEAD", help="Git head ref for diff.")
    parser.add_argument("--files", nargs="*", default=None, help="Explicit changed file paths.")
    parser.add_argument("--config", type=Path, default=None, help="Optional JSON scope config file.")
    parser.add_argument(
        "--config-ref",
        default=None,
        help="Trusted git ref to read .factory-scope.json from (defaults to --base-ref when set).",
    )
    parser.add_argument(
        "--web-dir",
        default=None,
        help="Optional frontend directory (e.g. 'web') whose changes trigger web checks instead of Python tests.",
    )
    parser.add_argument(
        "--extra-module-roots",
        default=None,
        help="Optional comma-separated top-level composition roots (e.g. 'api,worker,cli,web').",
    )
    parser.add_argument("--github-output", type=Path, default=None, help="Write GitHub Actions outputs.")
    args = parser.parse_args(argv)

    repo_root = args.repo.resolve()
    cfg: dict[str, object] = {}
    if args.config is not None:
        if args.config.exists():
            cfg = json.loads(args.config.read_text(encoding="utf-8"))
    elif args.config_ref or args.base_ref:
        trusted_ref = args.config_ref or args.base_ref
        assert trusted_ref is not None
        cfg = load_scope_config_from_git(repo_root, trusted_ref)
    else:
        default_cfg = repo_root / ".factory-scope.json"
        if default_cfg.exists():
            cfg = json.loads(default_cfg.read_text(encoding="utf-8"))

    if args.files is not None:
        changed = list(args.files)
    elif args.base_ref:
        changed = get_changed_files_git(repo_root, args.base_ref, args.head_ref)
    else:
        print("ERROR: Provide either --files or --base-ref.", file=sys.stderr)
        return 2

    effective_web_dir = args.web_dir if args.web_dir is not None else cfg.get("web_dir")
    effective_extra_roots = parse_csv_roots(
        args.extra_module_roots
        if args.extra_module_roots is not None
        else cfg.get("extra_module_roots")  # type: ignore[arg-type]
    )

    selection = select_scope(
        changed,
        repo_root,
        module_test_map=cfg.get("module_test_map"),  # type: ignore[arg-type]
        full_suite_triggers=cfg.get("full_suite_triggers", DEFAULT_FULL_SUITE_TRIGGERS),  # type: ignore[arg-type]
        module_root=cfg.get("module_root"),  # type: ignore[arg-type]
        non_module_prefixes=cfg.get("non_module_prefixes", DEFAULT_NON_MODULE_PREFIXES),  # type: ignore[arg-type]
        extra_module_roots=effective_extra_roots,
        web_dir=str(effective_web_dir) if effective_web_dir else None,
    )

    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"run_full_suite={'true' if selection.run_full_suite else 'false'}\n")
            fh.write(f"selected_tests={' '.join(selection.selected_tests)}\n")
            fh.write(f"changed_test_files={' '.join(selection.changed_test_files)}\n")
            fh.write(f"changed_modules={','.join(selection.changed_modules)}\n")
            fh.write(f"run_web={'true' if selection.run_web else 'false'}\n")

    print(json.dumps(asdict(selection), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
