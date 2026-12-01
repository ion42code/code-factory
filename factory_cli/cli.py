"""Unified `code-factory` CLI entrypoint."""

from __future__ import annotations

import argparse
import shutil
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from factory_cli import (
    audit_repo,
    check_fix_has_test,
    check_pr_hygiene,
    check_rulebook,
    check_workflow_security,
    flaky_report,
    judging_overlay,
    pure_revert,
    scope_selector,
)
from factory_cli.ai_review import runner as ai_review_runner

SUBCOMMANDS: dict[str, Callable[[Sequence[str] | None], int]] = {
    "judging-overlay": judging_overlay.main,
    "pure-revert": pure_revert.main,
    "scope-selector": scope_selector.main,
    "check-rulebook": check_rulebook.main,
    "check-workflow-security": check_workflow_security.main,
    "check-fix-has-test": check_fix_has_test.main,
    "check-pr-hygiene": check_pr_hygiene.main,
    "flaky-report": flaky_report.main,
    "audit-repo": audit_repo.main,
    "ai-review": ai_review_runner.main,
}


def init_product_repo(
    target_dir: Path,
    *,
    factory_repo: str = "ORG/code-factory",
    factory_ref: str = "v1",
    force: bool = False,
) -> list[str]:
    """Copy the thin product-repo starter kit into ``target_dir``."""
    template_root = Path(__file__).resolve().parent.parent / "templates" / "product-repo"
    if not template_root.exists():
        raise FileNotFoundError(f"Product template directory not found: {template_root}")

    target_dir = target_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    created: list[str] = []

    for src in sorted(template_root.rglob("*")):
        if src.is_dir():
            continue
        rel = src.relative_to(template_root)
        dest = target_dir / rel
        if dest.exists() and not force:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            text = src.read_text(encoding="utf-8")
            text = text.replace("__FACTORY_REPO__", factory_repo).replace(
                "__FACTORY_REF__", factory_ref
            )
            dest.write_text(text, encoding="utf-8")
        except UnicodeDecodeError:
            shutil.copy2(src, dest)
        created.append(rel.as_posix())
    return created


def _cmd_init_product(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scaffold thin code-factory caller files in a product repo.")
    parser.add_argument("target", type=Path, help="Target product repository directory.")
    parser.add_argument("--factory-repo", default="ORG/code-factory", help="GitHub org/repo of code-factory.")
    parser.add_argument("--factory-ref", default="v1", help="Pinned tag or SHA of code-factory.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing files.")
    args = parser.parse_args(argv)

    created = init_product_repo(
        args.target,
        factory_repo=args.factory_repo,
        factory_ref=args.factory_ref,
        force=args.force,
    )
    print(f"Scaffolded {len(created)} file(s) into {args.target.resolve()}:")
    for rel in created:
        print(f"  + {rel}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    all_cmds = {**SUBCOMMANDS, "init-product": _cmd_init_product}
    if not args or args[0] in {"-h", "--help"}:
        print("usage: code-factory <subcommand> [args...]")
        print("\nAvailable subcommands:")
        for name in sorted(all_cmds):
            print(f"  {name}")
        return 0

    cmd, rest = args[0], args[1:]
    handler = all_cmds.get(cmd)
    if handler is None:
        print(f"Unknown subcommand: {cmd}", file=sys.stderr)
        return 2
    return handler(rest)


if __name__ == "__main__":
    raise SystemExit(main())
