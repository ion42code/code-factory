"""Read-only monthly bloat & CI speed audit.

Implements the blueprint's 3-part monthly audit:
(a) LOC by top-level directory
(b) Commit churn: product paths vs. factory/CI paths over the last N days
(c) Top 10 slowest test files from ``test_durations.json`` / ``.test_durations``
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

FACTORY_PATH_PREFIXES: tuple[str, ...] = (
    ".github/",
    "gates/",
    "factory_cli/",
    "hooks/",
    "runners/",
    ".pre-commit-config.yaml",
    ".gitleaks.toml",
)

IGNORED_DIRS = frozenset(
    {
        ".git",
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        ".pytest_cache",
        ".ruff_cache",
        "dist",
        "build",
    }
)

TEXT_EXTENSIONS = frozenset(
    {
        ".py",
        ".yml",
        ".yaml",
        ".toml",
        ".json",
        ".md",
        ".sh",
        ".js",
        ".ts",
        ".tsx",
        ".jsx",
        ".sql",
        ".txt",
        ".cfg",
        ".ini",
    }
)


@dataclass(frozen=True)
class AuditReport:
    loc_by_dir: dict[str, int]
    total_loc: int
    churn_days: int
    product_commits: int
    factory_commits: int
    mixed_commits: int
    slowest_test_files: list[dict[str, object]]


def _iter_repo_files(repo_root: Path) -> list[Path]:
    """Return tracked files via ``git ls-files -z`` when in a git repo, else walk workspace."""
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z"],
        capture_output=True,
        check=False,
    )
    if proc.returncode == 0:
        paths: list[Path] = []
        for raw in proc.stdout.split(b"\x00"):
            if not raw:
                continue
            rel = raw.decode("utf-8", errors="surrogateescape")
            candidate = repo_root / rel
            if candidate.is_file():
                paths.append(candidate)
        return paths

    found: list[Path] = []
    for root, dirs, files in os.walk(repo_root):
        dirs[:] = [
            d for d in dirs if d not in IGNORED_DIRS and not d.endswith(".egg-info")
        ]
        for name in files:
            found.append(Path(root) / name)
    return found


def count_loc_by_dir(repo_root: Path) -> tuple[dict[str, int], int]:
    counts: dict[str, int] = defaultdict(int)
    for path in _iter_repo_files(repo_root):
        rel = path.relative_to(repo_root)
        bucket = rel.parts[0] if len(rel.parts) > 1 else "<root>"
        if path.suffix.lower() not in TEXT_EXTENSIONS and path.name != "Dockerfile":
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        non_blank = sum(1 for line in text.splitlines() if line.strip())
        counts[bucket] += non_blank
    sorted_counts = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return sorted_counts, sum(sorted_counts.values())


def measure_commit_churn(repo_root: Path, days: int = 30) -> tuple[int, int, int]:
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "log",
            f"--since={days} days ago",
            "--name-only",
            "--format=COMMIT:%H",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return (0, 0, 0)

    commits: list[list[str]] = []
    current: list[str] | None = None
    for line in proc.stdout.splitlines():
        if line.startswith("COMMIT:"):
            if current is not None:
                commits.append(current)
            current = []
        elif line.strip() and current is not None:
            current.append(line.strip())
    if current is not None:
        commits.append(current)

    product_only = 0
    factory_only = 0
    mixed = 0
    for files in commits:
        if not files:
            continue
        has_factory = any(
            any(f == p or f.startswith(p) for p in FACTORY_PATH_PREFIXES) for f in files
        )
        has_product = any(
            not any(f == p or f.startswith(p) for p in FACTORY_PATH_PREFIXES) for f in files
        )
        if has_factory and has_product:
            mixed += 1
        elif has_factory:
            factory_only += 1
        elif has_product:
            product_only += 1
    return (product_only, factory_only, mixed)


def top_slowest_test_files(durations_path: Path | None, top_n: int = 10) -> list[dict[str, object]]:
    if durations_path is None or not durations_path.exists():
        return []
    raw = json.loads(durations_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return []
    by_file: dict[str, float] = defaultdict(float)
    test_counts: dict[str, int] = defaultdict(int)
    for nodeid, seconds in raw.items():
        try:
            dur = float(seconds)
        except (TypeError, ValueError):
            continue
        file_part = str(nodeid).split("::", 1)[0]
        by_file[file_part] += dur
        test_counts[file_part] += 1

    ranked = sorted(by_file.items(), key=lambda kv: (-kv[1], kv[0]))[:top_n]
    return [
        {"file": path, "seconds": round(sec, 3), "tests": test_counts[path]}
        for path, sec in ranked
    ]


def run_audit(
    repo_root: Path,
    *,
    days: int = 30,
    durations_path: Path | None = None,
    top_n: int = 10,
) -> AuditReport:
    repo_root = repo_root.resolve()
    loc_by_dir, total_loc = count_loc_by_dir(repo_root)
    product_c, factory_c, mixed_c = measure_commit_churn(repo_root, days=days)

    dur_file = durations_path
    if dur_file is None:
        for cand in (repo_root / "test_durations.json", repo_root / ".test_durations"):
            if cand.exists():
                dur_file = cand
                break
    slowest = top_slowest_test_files(dur_file, top_n=top_n)
    return AuditReport(
        loc_by_dir=loc_by_dir,
        total_loc=total_loc,
        churn_days=days,
        product_commits=product_c,
        factory_commits=factory_c,
        mixed_commits=mixed_c,
        slowest_test_files=slowest,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Monthly read-only LOC, churn, and test speed audit.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--days", type=int, default=30)
    parser.add_argument("--durations", type=Path, default=None)
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    report = run_audit(args.repo, days=args.days, durations_path=args.durations, top_n=args.top)
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(f"Total non-blank LOC: {report.total_loc}")
        for d, n in report.loc_by_dir.items():
            print(f"  {d}: {n}")
        print(
            f"Commit churn (last {report.churn_days}d): "
            f"product={report.product_commits}, factory={report.factory_commits}, mixed={report.mixed_commits}"
        )
        if report.slowest_test_files:
            print("Top slowest test files:")
            for item in report.slowest_test_files:
                print(f"  {item['file']}: {item['seconds']}s ({item['tests']} tests)")
        else:
            print("No test_durations.json found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
