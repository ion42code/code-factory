"""Audits GitHub Actions workflows for anti-reward-hacking & secret hygiene.

Checks enforced across ``.github/workflows/*.yml`` / ``*.yaml``:
1. Every ``actions/checkout`` step sets ``persist-credentials: false``.
2. Workflow-level and job-level ``env:`` blocks never expose secret-like
   variables (``*KEY*``, ``*TOKEN*``, ``*SECRET*``, ``*PASSWORD*``, ``*CREDENTIAL*``)
   or ``${{ secrets.* }}`` values (secrets belong only on individual steps).
3. Workflows using ``pull_request_target`` never check out untrusted PR head refs
   (``head.sha``, ``head.ref``, ``github.head_ref``).
4. ``permissions: write-all`` is forbidden.
5. Untrusted GitHub context fields (PR title/body, issue title/body, comment body,
   ``github.head_ref``) are never interpolated directly into ``run:`` shell blocks.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

SECRET_ENV_NAME_RE = re.compile(
    r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE
)
SECRETS_EXPR_RE = re.compile(r"\$\{\{\s*secrets\.", re.IGNORECASE)
UNTRUSTED_HEAD_REF_RE = re.compile(
    r"github\.event\.pull_request\.head\.(sha|ref)|github\.head_ref",
    re.IGNORECASE,
)
UNTRUSTED_RUN_EXPR_RE = re.compile(
    r"\$\{\{\s*("
    r"github\.event\.pull_request\.(title|body|head\.ref|head\.label)|"
    r"github\.event\.issue\.(title|body)|"
    r"github\.event\.comment\.body|"
    r"github\.head_ref"
    r")\s*\}\}",
    re.IGNORECASE,
)
CHECKOUT_USES_RE = re.compile(r"^\s*-?\s*uses:\s*actions/checkout@", re.IGNORECASE)


@dataclass(frozen=True)
class WorkflowFinding:
    path: str
    line: int
    rule: str
    message: str


def _indent_of(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            return line[:idx]
    return line


def audit_workflow_text(rel_path: str, text: str) -> list[WorkflowFinding]:
    """Audit a single GitHub Actions workflow YAML document."""
    lines = text.splitlines()
    findings: list[WorkflowFinding] = []

    uses_pull_request_target = any(
        re.match(r"^\s*pull_request_target\s*:", _strip_comment(line))
        or re.search(r"^\s*on:\s*\[.*pull_request_target.*\]", _strip_comment(line))
        or re.match(r"^\s*on:\s*pull_request_target\s*$", _strip_comment(line))
        for line in lines
    )

    # 1. Check permissions: write-all
    for idx, raw in enumerate(lines, start=1):
        code = _strip_comment(raw).strip()
        if re.match(r"^permissions:\s*write-all\s*$", code):
            findings.append(
                WorkflowFinding(
                    path=rel_path,
                    line=idx,
                    rule="least-privilege-permissions",
                    message="Workflow must not use 'permissions: write-all'.",
                )
            )

    # 2. Check every actions/checkout step for persist-credentials: false and PR-head checkout
    i = 0
    while i < len(lines):
        raw = lines[i]
        code = _strip_comment(raw)
        if CHECKOUT_USES_RE.match(code):
            step_line = i + 1
            stripped = code.lstrip(" ")
            step_indent = _indent_of(code)
            if stripped.startswith("- "):
                # Step keys under `- uses:` align at step_indent + 2
                body_min_indent = step_indent + 1
            else:
                # `- name:` was on an earlier line; keys align at step_indent
                body_min_indent = step_indent

            # Scan backward to start of this step (in case `with:` appeared before `uses:`, rare)
            j = i + 1
            has_persist_false = False
            checkout_ref_line: int | None = None
            checkout_ref_val = ""
            in_with = False
            with_indent = -1

            while j < len(lines):
                nxt = _strip_comment(lines[j])
                if not nxt.strip():
                    j += 1
                    continue
                ind = _indent_of(nxt)
                nxt_stripped = nxt.strip()
                # New step starts when we see `- ` at or left of step_indent, or indent < body_min_indent
                if nxt_stripped.startswith("- ") and ind <= step_indent:
                    break
                if ind < body_min_indent:
                    break

                if re.match(r"^with:\s*$", nxt_stripped):
                    in_with = True
                    with_indent = ind
                elif in_with and ind <= with_indent:
                    in_with = False

                if in_with:
                    if re.match(r"^persist-credentials:\s*(false|'false'|\"false\")\s*$", nxt_stripped):
                        has_persist_false = True
                    m_ref = re.match(r"^ref:\s*(.+)$", nxt_stripped)
                    if m_ref:
                        checkout_ref_line = j + 1
                        checkout_ref_val = m_ref.group(1).strip()
                j += 1

            if not has_persist_false:
                findings.append(
                    WorkflowFinding(
                        path=rel_path,
                        line=step_line,
                        rule="checkout-persist-credentials",
                        message="actions/checkout must set 'persist-credentials: false'.",
                    )
                )

            if (
                uses_pull_request_target
                and checkout_ref_line is not None
                and UNTRUSTED_HEAD_REF_RE.search(checkout_ref_val)
            ):
                findings.append(
                    WorkflowFinding(
                        path=rel_path,
                        line=checkout_ref_line,
                        rule="pull-request-target-head-checkout",
                        message=(
                            "pull_request_target workflow must never check out untrusted PR head ref "
                            f"({checkout_ref_val})."
                        ),
                    )
                )
        i += 1

    # 3. Check workflow-level and job-level env: blocks for secret-like keys or secrets.*
    in_steps_indent: int | None = None
    in_env_block = False
    env_indent = -1
    env_is_step_scoped = False

    for idx, raw in enumerate(lines, start=1):
        code = _strip_comment(raw)
        if not code.strip():
            continue
        ind = _indent_of(code)
        stripped = code.strip()

        if in_steps_indent is not None and ind <= in_steps_indent and not stripped.startswith("- "):
            in_steps_indent = None

        if re.match(r"^steps:\s*$", stripped):
            in_steps_indent = ind
            in_env_block = False
            continue

        if in_env_block and ind <= env_indent:
            in_env_block = False

        if re.match(r"^env:\s*$", stripped):
            in_env_block = True
            env_indent = ind
            env_is_step_scoped = in_steps_indent is not None and ind > in_steps_indent
            continue

        if in_env_block and not env_is_step_scoped:
            m_kv = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", stripped)
            if m_kv:
                key, val = m_kv.group(1), m_kv.group(2)
                if SECRET_ENV_NAME_RE.search(key) or SECRETS_EXPR_RE.search(val):
                    findings.append(
                        WorkflowFinding(
                            path=rel_path,
                            line=idx,
                            rule="no-job-level-env-secrets",
                            message=(
                                f"Secret-like env var '{key}' declared at workflow/job level; "
                                "pass secrets only at the individual step's env:/with:."
                            ),
                        )
                    )

    # 4. Check untrusted expressions inside `run:` blocks (script injection)
    in_run_block = False
    run_indent = -1
    for idx, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if not stripped:
            continue
        ind = _indent_of(raw)

        if in_run_block and ind <= run_indent:
            in_run_block = False

        m_run = re.match(r"^-?\s*run:\s*(.*)$", stripped)
        if m_run:
            rest = m_run.group(1).strip()
            if rest in ("|", "|-", "|+", ">", ">-", ">+"):
                in_run_block = True
                run_indent = ind
            elif UNTRUSTED_RUN_EXPR_RE.search(rest):
                findings.append(
                    WorkflowFinding(
                        path=rel_path,
                        line=idx,
                        rule="no-run-script-injection",
                        message="Untrusted GitHub event expression interpolated directly into 'run:'.",
                    )
                )
            continue

        if in_run_block and UNTRUSTED_RUN_EXPR_RE.search(raw):
            findings.append(
                WorkflowFinding(
                    path=rel_path,
                    line=idx,
                    rule="no-run-script-injection",
                    message="Untrusted GitHub event expression interpolated directly into 'run:' block.",
                )
            )

    return findings


def audit_workflows_dir(repo_root: Path, workflows_dir: Path | None = None) -> list[WorkflowFinding]:
    repo_root = repo_root.resolve()
    target_dir = workflows_dir.resolve() if workflows_dir else (repo_root / ".github" / "workflows")
    if not target_dir.exists():
        return []
    findings: list[WorkflowFinding] = []
    files = sorted(
        p for p in target_dir.iterdir() if p.is_file() and p.suffix in {".yml", ".yaml"}
    )
    for wf in files:
        try:
            rel = wf.relative_to(repo_root).as_posix()
        except ValueError:
            rel = wf.name
        findings.extend(audit_workflow_text(rel, wf.read_text(encoding="utf-8")))
    return findings


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Audit GitHub Actions workflows for security issues.")
    parser.add_argument("--repo", type=Path, default=Path("."))
    parser.add_argument("--workflows-dir", type=Path, default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    findings = audit_workflows_dir(args.repo, args.workflows_dir)
    if args.as_json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        if not findings:
            print("[PASS] Workflow security audit: 0 findings.")
        else:
            for f in findings:
                print(f"[FAIL] {f.path}:{f.line} [{f.rule}] {f.message}", file=sys.stderr)
    return 0 if not findings else 1


if __name__ == "__main__":
    raise SystemExit(main())
