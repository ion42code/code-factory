"""Anti-reward-hacking judging-file overlay with SHA-256 + mode verification.

Overlays ``base_ref`` (typically ``main``)'s copy of all judging files onto the
PR working tree before CI runs, removes any PR-introduced files matching
``JUDGING_GLOBS`` that do not exist in ``base_ref``, records a cryptographic
manifest, and verifies the manifest before tests execute.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import json
import os
import stat
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

DEFAULT_JUDGING_GLOBS: tuple[str, ...] = (
    ".github/workflows/**",
    "gates/**",
    "factory_cli/**",
    "conftest.py",
    "**/conftest.py",
    "pyproject.toml",
    "pytest.ini",
    "setup.cfg",
    "ruff.toml",
    ".gitleaks.toml",
    ".pre-commit-config.yaml",
    ".factory-scope.json",
    ".factory-judging.json",
    "requirements*.txt",
    "sitecustomize.py",
    "**/sitecustomize.py",
    "usercustomize.py",
    "**/usercustomize.py",
    "*.pth",
    "**/*.pth",
)

IGNORED_WORKSPACE_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        ".tox",
        ".nox",
        "__pycache__",
        "node_modules",
        ".pytest_cache",
        ".ruff_cache",
    }
)


@dataclass(frozen=True)
class FileFingerprint:
    path: str
    sha256: str
    mode: int
    size: int


def matches_any_glob(rel_path: str, globs: Sequence[str]) -> bool:
    """Return True if POSIX relative path matches any judging glob."""
    normalized = rel_path.replace("\\", "/").lstrip("./")
    posix = PurePosixPath(normalized)
    for pattern in globs:
        pat = pattern.replace("\\", "/").lstrip("./")
        if pat.endswith("/**"):
            prefix = pat[:-3].rstrip("/")
            if normalized == prefix or normalized.startswith(prefix + "/"):
                return True
        if pat.startswith("**/"):
            subpat = pat[3:]
            if fnmatch.fnmatch(normalized, subpat) or fnmatch.fnmatch(posix.name, subpat):
                return True
            if any(
                fnmatch.fnmatch("/".join(posix.parts[i:]), subpat)
                for i in range(len(posix.parts))
            ):
                return True
        if fnmatch.fnmatch(normalized, pat):
            return True
    return False


def _git(repo_root: Path, *args: str, binary: bool = False) -> bytes | str:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} failed: {err}")
    return proc.stdout if binary else proc.stdout.decode("utf-8", errors="replace")


def _list_ref_tree(repo_root: Path, ref: str) -> dict[str, str]:
    """Return mapping of {rel_path: git_mode} for blobs in ``ref``."""
    out = _git(repo_root, "ls-tree", "-r", ref)
    assert isinstance(out, str)
    entries: dict[str, str] = {}
    for line in out.splitlines():
        if not line.strip():
            continue
        meta, path = line.split("\t", 1)
        mode, obj_type, _sha = meta.split(" ", 2)
        if obj_type == "blob":
            entries[path] = mode
    return entries


def _list_workspace_files(repo_root: Path) -> list[str]:
    """Walk workspace excluding .git and virtualenv/cache dirs; return sorted POSIX paths."""
    found: list[str] = []
    for root, dirs, files in os.walk(repo_root, followlinks=False):
        dirs[:] = [d for d in dirs if d not in IGNORED_WORKSPACE_DIRS]
        rel_root = Path(root).relative_to(repo_root)
        for name in files:
            rel = (rel_root / name).as_posix()
            found.append(rel)
    found.sort()
    return found


def _fingerprint_file(repo_root: Path, rel_path: str) -> FileFingerprint:
    full = repo_root / rel_path
    st = full.lstat()
    if stat.S_ISLNK(st.st_mode):
        raise ValueError(f"Judging file must not be a symlink: {rel_path}")
    data = full.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    mode = stat.S_IMODE(st.st_mode) & 0o777
    return FileFingerprint(path=rel_path, sha256=digest, mode=mode, size=len(data))


def apply_overlay(
    repo_root: Path,
    base_ref: str,
    manifest_path: Path,
    globs: Sequence[str] = DEFAULT_JUDGING_GLOBS,
) -> dict[str, object]:
    """Overlay ``base_ref``'s judging files into ``repo_root`` and write manifest."""
    repo_root = repo_root.resolve()
    tracked_venvs = str(_git(repo_root, "ls-files", ".venv", "venv")).strip()
    if tracked_venvs:
        raise ValueError(
            "Repository must not track .venv/ or venv/ files (anti-reward-hacking guard): "
            + tracked_venvs.splitlines()[0]
        )
    base_sha = str(_git(repo_root, "rev-parse", f"{base_ref}^{{commit}}")).strip()
    ref_tree = _list_ref_tree(repo_root, base_sha)

    expected_paths = sorted(p for p in ref_tree if matches_any_glob(p, globs))
    expected_set = set(expected_paths)

    removed: list[str] = []
    for ws_rel in _list_workspace_files(repo_root):
        if matches_any_glob(ws_rel, globs) and ws_rel not in expected_set:
            target = repo_root / ws_rel
            target.unlink()
            removed.append(ws_rel)

    overlaid: list[FileFingerprint] = []
    for rel_path in expected_paths:
        git_mode = ref_tree[rel_path]
        if git_mode == "120000":
            raise ValueError(f"Base ref judging path is a symlink (forbidden): {rel_path}")
        blob = _git(repo_root, "show", f"{base_sha}:{rel_path}", binary=True)
        assert isinstance(blob, bytes)
        dest = repo_root / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.is_symlink():
            dest.unlink()
        dest.write_bytes(blob)
        perm = 0o755 if git_mode == "100755" else 0o644
        os.chmod(dest, perm)  # noqa: S103 - restores exact git tree blob mode (0644/0755)
        overlaid.append(_fingerprint_file(repo_root, rel_path))

    manifest: dict[str, object] = {
        "base_ref": base_ref,
        "base_sha": base_sha,
        "globs": list(globs),
        "removed_untrusted": removed,
        "files": {fp.path: asdict(fp) for fp in overlaid},
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def verify_overlay(repo_root: Path, manifest_path: Path) -> list[str]:
    """Verify workspace judging files still match the recorded manifest.

    Returns a list of error strings (empty list means verification passed).
    """
    repo_root = repo_root.resolve()
    if not manifest_path.exists():
        return [f"Judging manifest missing: {manifest_path}"]

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    globs: list[str] = list(manifest.get("globs", DEFAULT_JUDGING_GLOBS))
    expected_files: dict[str, dict[str, object]] = manifest.get("files", {})

    errors: list[str] = []

    current_matching = {
        ws_rel for ws_rel in _list_workspace_files(repo_root) if matches_any_glob(ws_rel, globs)
    }
    expected_set = set(expected_files.keys())

    unexpected = sorted(current_matching - expected_set)
    for rel in unexpected:
        errors.append(f"Unexpected judging file appeared after overlay: {rel}")

    missing = sorted(expected_set - current_matching)
    for rel in missing:
        errors.append(f"Judging file missing after overlay: {rel}")

    for rel in sorted(expected_set & current_matching):
        exp = expected_files[rel]
        try:
            actual = _fingerprint_file(repo_root, rel)
        except (OSError, ValueError) as exc:
            errors.append(f"Failed to fingerprint {rel}: {exc}")
            continue
        if actual.sha256 != exp["sha256"]:
            errors.append(
                f"SHA-256 mismatch for {rel}: expected {exp['sha256']}, got {actual.sha256}"
            )
        if actual.mode != exp["mode"]:
            errors.append(
                f"Permission mismatch for {rel}: expected {oct(int(exp['mode']))}, "
                f"got {oct(actual.mode)}"
            )
        if actual.size != exp["size"]:
            errors.append(
                f"Size mismatch for {rel}: expected {exp['size']}, got {actual.size}"
            )

    return errors


def load_globs(extra_globs: Iterable[str], config_path: Path | None) -> list[str]:
    globs = list(DEFAULT_JUDGING_GLOBS)
    if config_path and config_path.exists():
        cfg = json.loads(config_path.read_text(encoding="utf-8"))
        for g in cfg.get("judging_globs", []):
            if g not in globs:
                globs.append(str(g))
    for g in extra_globs:
        if g not in globs:
            globs.append(g)
    return globs


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Overlay and verify base-branch judging files.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_apply = sub.add_parser("apply", help="Overlay judging files from base ref and write manifest.")
    p_apply.add_argument("--repo", type=Path, default=Path("."))
    p_apply.add_argument("--base-ref", required=True, help="Trusted base ref or SHA (e.g. origin/main).")
    p_apply.add_argument("--manifest", type=Path, required=True, help="Output manifest JSON path.")
    p_apply.add_argument("--config", type=Path, default=None, help="Optional JSON config with judging_globs.")
    p_apply.add_argument("--extra-glob", action="append", default=[], help="Additional judging glob.")

    p_verify = sub.add_parser("verify", help="Verify workspace matches recorded judging manifest.")
    p_verify.add_argument("--repo", type=Path, default=Path("."))
    p_verify.add_argument("--manifest", type=Path, required=True, help="Manifest JSON path.")

    args = parser.parse_args(argv)
    if args.command == "apply":
        globs = load_globs(args.extra_glob, args.config)
        manifest = apply_overlay(args.repo, args.base_ref, args.manifest, globs=globs)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "base_sha": manifest["base_sha"],
                    "overlaid_count": len(manifest["files"]),  # type: ignore[arg-type]
                    "removed_untrusted": manifest["removed_untrusted"],
                }
            )
        )
        return 0

    errors = verify_overlay(args.repo, args.manifest)
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    print(json.dumps({"status": "verified", "manifest": str(args.manifest)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
