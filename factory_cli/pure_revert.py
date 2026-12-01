"""Cryptographic proof that a PR head is a pure revert of a prior base-branch tree.

Never trusts branch names, PR titles, or labels alone. Proves via git object
hashes that:
1. ``head_ref`` is exactly 1 non-merge commit directly on top of ``base_ref``.
2. ``head_ref^{tree}`` is byte-for-byte identical to the tree hash of an earlier
   first-parent ancestor commit on ``base_ref`` (and differs from ``base_ref^{tree}``).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class PureRevertResult:
    is_pure_revert: bool
    base_sha: str
    head_sha: str
    head_tree: str
    base_tree: str
    matched_ancestor_sha: str | None
    commits_ahead: int
    reason: str


def _git(repo_root: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def verify_pure_revert(
    repo_root: Path,
    base_ref: str,
    head_ref: str = "HEAD",
    max_depth: int = 50,
) -> PureRevertResult:
    """Prove whether ``head_ref`` is a single pure-revert commit restoring a prior ``base_ref`` tree."""
    repo_root = repo_root.resolve()
    base_sha = _git(repo_root, "rev-parse", f"{base_ref}^{{commit}}")
    head_sha = _git(repo_root, "rev-parse", f"{head_ref}^{{commit}}")
    base_tree = _git(repo_root, "rev-parse", f"{base_sha}^{{tree}}")
    head_tree = _git(repo_root, "rev-parse", f"{head_sha}^{{tree}}")

    commits_ahead_str = _git(repo_root, "rev-list", "--count", f"{base_sha}..{head_sha}")
    commits_ahead = int(commits_ahead_str)
    if commits_ahead != 1:
        return PureRevertResult(
            is_pure_revert=False,
            base_sha=base_sha,
            head_sha=head_sha,
            head_tree=head_tree,
            base_tree=base_tree,
            matched_ancestor_sha=None,
            commits_ahead=commits_ahead,
            reason=f"Expected exactly 1 commit ahead of base, found {commits_ahead}.",
        )

    parents_line = _git(repo_root, "rev-list", "--parents", "-n", "1", head_sha)
    parts = parents_line.split()
    parents = parts[1:]
    if len(parents) != 1 or parents[0] != base_sha:
        return PureRevertResult(
            is_pure_revert=False,
            base_sha=base_sha,
            head_sha=head_sha,
            head_tree=head_tree,
            base_tree=base_tree,
            matched_ancestor_sha=None,
            commits_ahead=commits_ahead,
            reason="Head commit must be a single-parent commit whose direct parent is base_sha.",
        )

    if head_tree == base_tree:
        return PureRevertResult(
            is_pure_revert=False,
            base_sha=base_sha,
            head_sha=head_sha,
            head_tree=head_tree,
            base_tree=base_tree,
            matched_ancestor_sha=None,
            commits_ahead=commits_ahead,
            reason="Head tree is identical to base tree (no-op commit, not a revert).",
        )

    # Walk first-parent ancestors of base_sha (skipping base_sha itself).
    history_lines = _git(
        repo_root,
        "log",
        "--first-parent",
        "--format=%H %T",
        "-n",
        str(max_depth + 1),
        base_sha,
    ).splitlines()

    for line in history_lines[1:]:
        ancestor_sha, ancestor_tree = line.split(" ", 1)
        if ancestor_tree == head_tree:
            return PureRevertResult(
                is_pure_revert=True,
                base_sha=base_sha,
                head_sha=head_sha,
                head_tree=head_tree,
                base_tree=base_tree,
                matched_ancestor_sha=ancestor_sha,
                commits_ahead=commits_ahead,
                reason=f"Head tree {head_tree} matches prior main commit {ancestor_sha}.",
            )

    return PureRevertResult(
        is_pure_revert=False,
        base_sha=base_sha,
        head_sha=head_sha,
        head_tree=head_tree,
        base_tree=base_tree,
        matched_ancestor_sha=None,
        commits_ahead=commits_ahead,
        reason=f"Head tree {head_tree} did not match any prior main commit within depth {max_depth}.",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify PR head is a cryptographic pure revert.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--base-ref", required=True, help="Trusted base branch ref or SHA.")
    parser.add_argument("--head-ref", default="HEAD", help="PR head ref or SHA.")
    parser.add_argument("--max-depth", type=int, default=50, help="Max first-parent history depth.")
    args = parser.parse_args(argv)

    try:
        result = verify_pure_revert(args.repo, args.base_ref, args.head_ref, max_depth=args.max_depth)
    except RuntimeError as exc:
        print(json.dumps({"is_pure_revert": False, "reason": str(exc)}))
        return 1

    print(json.dumps(asdict(result), indent=2))
    return 0 if result.is_pure_revert else 1


if __name__ == "__main__":
    raise SystemExit(main())
