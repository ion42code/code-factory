"""PreToolUse hook blocking outbound PII, personal identifiers, and credentials.

Reads a Claude Code / agent PreToolUse JSON payload from stdin (or inspects
``--text``) and exits with code 2 to block the tool call if PII, secret tokens,
or configured personal identifiers are found in outbound tool arguments.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

OUTBOUND_TOOL_NAMES = frozenset(
    {
        "WebFetch",
        "WebSearch",
        "web_fetch",
        "web_search",
        "search_web",
        "fetch_url",
        "http_request",
        "curl",
    }
)

SAFE_EMAIL_DOMAINS = frozenset(
    {"example.com", "example.org", "example.net", "test.invalid", "localhost"}
)

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
SSN_RE = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
PHONE_RE = re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}(?!\d)")

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("github_pat", re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("openai_or_anthropic_key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
)


@dataclass(frozen=True)
class PiiFinding:
    category: str
    snippet: str


def load_custom_identifiers(
    blocklist_file: Path | None = None,
    env_var: str = "FACTORY_BLOCKED_IDENTIFIERS",
) -> list[str]:
    """Load extra personal/internal identifiers from env var or local untracked file."""
    terms: list[str] = []
    env_val = os.environ.get(env_var, "")
    for item in env_val.split(","):
        cleaned = item.strip()
        if len(cleaned) >= 3:
            terms.append(cleaned)

    path = blocklist_file or Path(".factory-pii-blocklist.txt")
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            cleaned = line.strip()
            if cleaned and not cleaned.startswith("#") and len(cleaned) >= 3:
                terms.append(cleaned)
    return sorted(set(terms))


def _redact(value: str) -> str:
    if len(value) <= 6:
        return "***"
    return f"{value[:3]}...{value[-2:]}"


def scan_text_for_pii(
    text: str,
    custom_identifiers: Iterable[str] = (),
) -> list[PiiFinding]:
    """Scan text for emails, SSNs, phone numbers, secrets, and custom identifiers."""
    findings: list[PiiFinding] = []
    if not text:
        return findings

    for match in EMAIL_RE.finditer(text):
        domain = match.group(1).lower()
        if domain not in SAFE_EMAIL_DOMAINS:
            findings.append(PiiFinding(category="email", snippet=_redact(match.group(0))))

    for _match in SSN_RE.finditer(text):
        findings.append(PiiFinding(category="ssn", snippet="***-**-****"))

    for match in PHONE_RE.finditer(text):
        findings.append(PiiFinding(category="phone", snippet=_redact(match.group(0))))

    for label, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            findings.append(PiiFinding(category=label, snippet=_redact(match.group(0))))

    lower_text = text.lower()
    for term in custom_identifiers:
        if term.lower() in lower_text:
            findings.append(PiiFinding(category="custom_identifier", snippet=_redact(term)))

    return findings


def evaluate_tool_payload(
    payload: dict[str, object],
    custom_identifiers: Iterable[str] = (),
) -> list[PiiFinding]:
    """Inspect a PreToolUse hook payload; only scans outbound network/shell tools."""
    tool_name = str(payload.get("tool_name", "") or payload.get("name", ""))
    tool_input = payload.get("tool_input", payload.get("input", {}))
    serialized = json.dumps(tool_input, ensure_ascii=False)

    # Scan outbound tools always; for Bash/run_command only scan if outbound network command present.
    if tool_name in OUTBOUND_TOOL_NAMES:
        return scan_text_for_pii(serialized, custom_identifiers=custom_identifiers)

    if tool_name.lower() in {"bash", "run_command", "shell"}:
        if re.search(r"\b(curl|wget|http|gh\s+api|fetch)\b", serialized, re.IGNORECASE):
            return scan_text_for_pii(serialized, custom_identifiers=custom_identifiers)
        return []

    # Default: if caller did not specify a tool_name (e.g. generic invocation), scan serialized payload.
    if not tool_name:
        return scan_text_for_pii(serialized, custom_identifiers=custom_identifiers)
    return []


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Block outbound PII/secrets in agent tool calls.")
    parser.add_argument("--text", default=None, help="Scan literal text instead of stdin JSON.")
    parser.add_argument("--blocklist", type=Path, default=None, help="Custom blocklist file.")
    args = parser.parse_args(argv)

    custom = load_custom_identifiers(args.blocklist)
    if args.text is not None:
        findings = scan_text_for_pii(args.text, custom_identifiers=custom)
    else:
        raw = sys.stdin.read().strip()
        if not raw:
            return 0
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            findings = scan_text_for_pii(raw, custom_identifiers=custom)
        else:
            findings = evaluate_tool_payload(payload, custom_identifiers=custom)

    if findings:
        cats = sorted({f.category for f in findings})
        print(
            f"BLOCKED outbound PII/secret detected ({', '.join(cats)}): "
            + json.dumps([asdict(f) for f in findings]),
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
