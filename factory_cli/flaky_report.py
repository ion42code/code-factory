"""Parses JUnit XML for retry-passed flaky tests and maintains a 14-day flake ledger.

Supports:
- Duplicate ``<testcase classname="..." name="...">`` entries produced by
  ``pytest-rerunfailures`` where an earlier attempt has ``<failure>`` / ``<error>``
  and a later attempt passes.
- ``<flakyFailure>`` / ``<flakyError>`` / ``<rerunFailure>`` child elements.

Flags any test reaching ``>= threshold`` (default 2) flakes within
``window_days`` (default 14) so CI can automatically open a bug issue.
"""

from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET  # noqa: S314 - parses trusted local CI JUnit XML
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


@dataclass(frozen=True)
class FlakeEvent:
    test_id: str
    timestamp: str
    commit_sha: str
    run_url: str


@dataclass(frozen=True)
class FlakeReport:
    detected_this_run: list[str]
    offenders: dict[str, int]
    window_days: int
    threshold: int
    ledger_total: int


def parse_junit_flakes(xml_paths: Sequence[Path]) -> list[str]:
    """Return sorted test IDs that failed at least once and passed on retry."""
    flaky: set[str] = set()

    for xml_path in xml_paths:
        if not xml_path.exists():
            continue
        tree = ET.parse(xml_path)  # noqa: S314 - parses trusted local CI JUnit XML
        root = tree.getroot()

        outcomes: dict[str, list[bool]] = {}
        for tc in root.iter("testcase"):
            classname = tc.attrib.get("classname", "").strip()
            name = tc.attrib.get("name", "").strip()
            test_id = f"{classname}::{name}" if classname else name

            has_flaky_child = any(
                child.tag in {"flakyFailure", "flakyError", "rerunFailure", "rerunError"}
                for child in tc
            )
            has_failure = any(child.tag in {"failure", "error"} for child in tc)
            has_skipped = any(child.tag == "skipped" for child in tc)

            if has_flaky_child and not has_failure:
                flaky.add(test_id)
            if not has_skipped:
                outcomes.setdefault(test_id, []).append(not has_failure)

        for test_id, passes in outcomes.items():
            if len(passes) >= 2 and (False in passes) and passes[-1] is True:
                flaky.add(test_id)

    return sorted(flaky)


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def update_flake_ledger(
    ledger_path: Path,
    detected_flakes: Sequence[str],
    *,
    commit_sha: str = "",
    run_url: str = "",
    now: datetime | None = None,
    window_days: int = 14,
    threshold: int = 2,
) -> FlakeReport:
    """Append newly detected flakes, prune entries older than window_days, and find offenders."""
    current_time = now or datetime.now(UTC)
    cutoff = current_time - timedelta(days=window_days)

    entries: list[dict[str, str]] = []
    if ledger_path.exists():
        raw = json.loads(ledger_path.read_text(encoding="utf-8"))
        entries = list(raw.get("events", []))

    kept: list[dict[str, str]] = []
    for ev in entries:
        try:
            ev_dt = _parse_iso(ev["timestamp"])
        except (KeyError, ValueError):
            continue
        if ev_dt >= cutoff:
            kept.append(ev)

    iso_now = current_time.astimezone(UTC).isoformat().replace("+00:00", "Z")
    for test_id in detected_flakes:
        kept.append(
            asdict(
                FlakeEvent(
                    test_id=test_id,
                    timestamp=iso_now,
                    commit_sha=commit_sha,
                    run_url=run_url,
                )
            )
        )

    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text(
        json.dumps({"window_days": window_days, "events": kept}, indent=2) + "\n",
        encoding="utf-8",
    )

    counts: dict[str, int] = {}
    for ev in kept:
        tid = ev["test_id"]
        counts[tid] = counts.get(tid, 0) + 1

    offenders = {
        tid: count for tid, count in sorted(counts.items()) if count >= threshold
    }
    return FlakeReport(
        detected_this_run=list(detected_flakes),
        offenders=offenders,
        window_days=window_days,
        threshold=threshold,
        ledger_total=len(kept),
    )


def format_issue_markdown(report: FlakeReport) -> str:
    lines = [
        "## Flaky Tests Detected",
        "",
        f"The following tests flaked at least **{report.threshold} times** in the past **{report.window_days} days**:",
        "",
        "| Test ID | Flake Count |",
        "|---|---:|",
    ]
    for tid, count in report.offenders.items():
        lines.append(f"| `{tid}` | {count} |")
    lines.append("")
    lines.append("Please diagnose and stabilize or quarantine these tests.")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analyze JUnit XML for flaky tests and update ledger.")
    parser.add_argument("--junit", type=Path, action="append", required=True, help="JUnit XML file path(s).")
    parser.add_argument("--ledger", type=Path, required=True, help="Path to flake_ledger.json.")
    parser.add_argument("--commit-sha", default="")
    parser.add_argument("--run-url", default="")
    parser.add_argument("--window-days", type=int, default=14)
    parser.add_argument("--threshold", type=int, default=2)
    parser.add_argument("--issue-body-out", type=Path, default=None)
    parser.add_argument("--github-output", type=Path, default=None)
    args = parser.parse_args(argv)

    detected = parse_junit_flakes(args.junit)
    report = update_flake_ledger(
        args.ledger,
        detected,
        commit_sha=args.commit_sha,
        run_url=args.run_url,
        window_days=args.window_days,
        threshold=args.threshold,
    )

    if args.issue_body_out and report.offenders:
        args.issue_body_out.parent.mkdir(parents=True, exist_ok=True)
        args.issue_body_out.write_text(format_issue_markdown(report), encoding="utf-8")

    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"flakes_found={len(report.detected_this_run)}\n")
            fh.write(f"offender_count={len(report.offenders)}\n")
            fh.write(f"has_offenders={'true' if report.offenders else 'false'}\n")

    print(json.dumps(asdict(report), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
