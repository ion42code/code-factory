"""Read-only BASE_SHA AI code reviewer with fail-closed verdict parsing & env guard.

Security invariants:
- Hard-fails if unexpected secret-like environment variables exist in the process env.
- Never executes PR code; reads only trusted ``BASE_SHA`` docs + untrusted diff text.
- Timeout defaults to 900s (15 min) with at most 1 automatic retry.
- Stall, timeout, HTTP error, or unparseable output ALWAYS yields ``Verdict: FAIL`` (never ``PASS``).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from factory_cli.ai_review.prompts import build_review_prompt, load_base_context

SECRET_VAR_RE = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)", re.IGNORECASE)
VERDICT_RE = re.compile(r"^\s*Verdict:\s*(PASS|FAIL)\s*$", re.MULTILINE)
SUMMARY_COUNT_RE = re.compile(
    r"^\s*(?:\*\*)?(?:(?P<important>\d+)\s+Important,\s*\d+\s+Nits?\b|"
    r"(?P<zero>0)\s+findings\.\s+Nothing to fix\.)",
    re.IGNORECASE | re.MULTILINE,
)
IMPORTANT_COUNT_RE = re.compile(r"(\d+)\s+Important\b", re.IGNORECASE)
IMPORTANT_TAG_RE = re.compile(r"(?:^|\s)[-*]?\s*(?:\*\*)?\[?Important\]?(?:\*\*)?[:\s]", re.IGNORECASE | re.MULTILINE)

PROVIDER_ALLOWED_ENV: dict[str, tuple[str, ...]] = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openai": ("OPENAI_API_KEY",),
    "gemini": ("GEMINI_API_KEY",),
    "command": (),
    "dry-run": (),
}

# Built-in GitHub Actions runner plumbing variables injected automatically by GitHub.
GITHUB_RUNNER_BUILTIN_ENV: frozenset[str] = frozenset(
    {
        "ACTIONS_RUNTIME_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_TOKEN",
        "ACTIONS_ID_TOKEN_REQUEST_URL",
    }
)


@dataclass(frozen=True)
class ParsedReview:
    verdict: str  # "PASS" or "FAIL"
    important_count: int
    raw_output: str
    reason: str


def check_env_secret_leak(
    env: Mapping[str, str] | None = None,
    allowed_keys: Sequence[str] = (),
    *,
    allow_github_runner_builtins: bool = True,
) -> list[str]:
    """Return sorted secret-like env var names that are NOT in ``allowed_keys``."""
    target = env if env is not None else os.environ
    allowed_set = set(allowed_keys)
    if allow_github_runner_builtins:
        allowed_set |= GITHUB_RUNNER_BUILTIN_ENV
    leaked = [
        name
        for name, val in target.items()
        if val and name not in allowed_set and SECRET_VAR_RE.search(name)
    ]
    return sorted(leaked)


def parse_review_output(raw_text: str) -> ParsedReview:
    """Fail-closed parser for reviewer output."""
    text = (raw_text or "").strip()
    if not text:
        return ParsedReview(
            verdict="FAIL",
            important_count=0,
            raw_output="",
            reason="Empty reviewer output; failing closed.",
        )

    matches = VERDICT_RE.findall(text)
    if not matches:
        return ParsedReview(
            verdict="FAIL",
            important_count=0,
            raw_output=text,
            reason="Missing explicit 'Verdict: PASS' or 'Verdict: FAIL' line; failing closed.",
        )

    declared_verdict = matches[-1].upper()

    summary_matches = list(SUMMARY_COUNT_RE.finditer(text))
    if summary_matches:
        last_summary = summary_matches[-1]
        important_count = int(last_summary.group("important") or last_summary.group("zero"))
    else:
        count_match = IMPORTANT_COUNT_RE.search(text.splitlines()[0])
        if count_match:
            important_count = int(count_match.group(1))
        else:
            important_count = len(IMPORTANT_TAG_RE.findall(text))

    if declared_verdict == "PASS" and important_count > 0:
        return ParsedReview(
            verdict="FAIL",
            important_count=important_count,
            raw_output=text,
            reason=(
                f"Reviewer reported {important_count} Important finding(s) alongside 'Verdict: PASS'; "
                "overriding to FAIL."
            ),
        )

    return ParsedReview(
        verdict=declared_verdict,
        important_count=important_count,
        raw_output=text,
        reason="Parsed explicit verdict.",
    )


def _http_post_json(url: str, headers: dict[str, str], payload: dict[str, object], timeout: int) -> dict[str, object]:
    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Unsupported API URL scheme: {url}")
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")  # noqa: S310 - scheme validated above
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - scheme validated above
        data = resp.read().decode("utf-8")
    return json.loads(data)


def _call_anthropic(system_prompt: str, user_prompt: str, model: str, timeout: int) -> str:
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set.")
    data = _http_post_json(
        url=os.environ.get("ANTHROPIC_API_URL", "https://api.anthropic.com/v1/messages"),
        headers={
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        },
        payload={
            "model": model,
            "max_tokens": 16384,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        },
        timeout=timeout,
    )
    content = data.get("content", [])
    parts = [
        block.get("text", "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    text = "\n".join(parts).strip()
    if not text and data.get("stop_reason") == "max_tokens":
        raise RuntimeError("Anthropic response hit max_tokens before emitting text.")
    return text


def _call_openai(system_prompt: str, user_prompt: str, model: str, timeout: int) -> str:
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")
    data = _http_post_json(
        url=os.environ.get("OPENAI_API_URL", "https://api.openai.com/v1/chat/completions"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        payload={
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        },
        timeout=timeout,
    )
    choices = data.get("choices", [])
    if not choices or not isinstance(choices[0], dict):
        return ""
    msg = choices[0].get("message", {})
    return str(msg.get("content", "")).strip()


def _call_gemini(system_prompt: str, user_prompt: str, model: str, timeout: int) -> str:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set.")
    base_url = os.environ.get(
        "GEMINI_API_URL", "https://generativelanguage.googleapis.com/v1beta/models"
    ).rstrip("/")
    url = f"{base_url}/{model}:generateContent"
    data = _http_post_json(
        url=url,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        payload={
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        },
        timeout=timeout,
    )
    candidates = data.get("candidates", [])
    if not candidates or not isinstance(candidates[0], dict):
        return ""
    parts = candidates[0].get("content", {}).get("parts", [])
    return "\n".join(str(p.get("text", "")) for p in parts if isinstance(p, dict)).strip()


def _call_command(system_prompt: str, user_prompt: str, cmd: Sequence[str], timeout: int) -> str:
    combined = f"{system_prompt}\n\n---\n\n{user_prompt}\n"
    proc = subprocess.run(
        list(cmd),
        input=combined,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Reviewer command failed ({proc.returncode}): {proc.stderr.strip()}")
    return proc.stdout.strip()


ProviderFn = Callable[[str, str, str, int], str]


def run_review(
    *,
    provider: str,
    model: str,
    role: str,
    diff_text: str,
    base_repo: Path,
    pr_title: str = "",
    pr_number: str = "",
    timeout_seconds: int = 900,
    max_retries: int = 1,
    allowed_env: Sequence[str] | None = None,
    command: Sequence[str] = (),
    provider_fn: ProviderFn | None = None,
    env: Mapping[str, str] | None = None,
) -> ParsedReview:
    """Run a single read-only AI review pass with env-secret guard and fail-closed retries."""
    default_allowed = PROVIDER_ALLOWED_ENV.get(provider, ())
    effective_allowed = tuple(allowed_env) if allowed_env is not None else default_allowed
    leaked = check_env_secret_leak(env=env, allowed_keys=effective_allowed)
    if leaked:
        return ParsedReview(
            verdict="FAIL",
            important_count=0,
            raw_output="",
            reason=f"ENV_SECRET_LEAK: unexpected secret variable(s) in environment: {', '.join(leaked)}",
        )

    review_md, claude_md, decisions_md = load_base_context(base_repo)
    system_prompt, user_prompt = build_review_prompt(
        role=role,
        diff_text=diff_text,
        review_md=review_md,
        claude_md=claude_md,
        decisions_md=decisions_md,
        pr_title=pr_title,
        pr_number=pr_number,
    )

    if provider == "dry-run":
        return ParsedReview(
            verdict="PASS",
            important_count=0,
            raw_output="0 findings. Nothing to fix.\n\nVerdict: PASS",
            reason="Dry-run completed with clean environment and prompt generation.",
        )

    dispatch: dict[str, ProviderFn] = {
        "anthropic": _call_anthropic,
        "openai": _call_openai,
        "gemini": _call_gemini,
    }

    last_error = ""
    attempts = 1 + max(0, max_retries)
    for attempt in range(1, attempts + 1):
        try:
            if provider_fn is not None:
                raw = provider_fn(system_prompt, user_prompt, model, timeout_seconds)
            elif provider == "command":
                if not command:
                    raise RuntimeError("provider='command' requires --command arguments.")
                raw = _call_command(system_prompt, user_prompt, command, timeout_seconds)
            elif provider in dispatch:
                raw = dispatch[provider](system_prompt, user_prompt, model, timeout_seconds)
            else:
                raise RuntimeError(f"Unsupported provider: {provider}")

            parsed = parse_review_output(raw)
            if parsed.verdict in {"PASS", "FAIL"} and parsed.raw_output:
                return parsed
            last_error = parsed.reason
        except (TimeoutError, subprocess.TimeoutExpired, urllib.error.URLError, RuntimeError, OSError) as exc:
            last_error = f"Attempt {attempt}/{attempts} failed: {exc}"

    return ParsedReview(
        verdict="FAIL",
        important_count=0,
        raw_output="",
        reason=f"Reviewer stalled or failed after {attempts} attempt(s): {last_error}",
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run read-only BASE_SHA AI code review.")
    parser.add_argument("--provider", choices=["anthropic", "openai", "gemini", "command", "dry-run"], required=True)
    parser.add_argument("--model", default="default")
    parser.add_argument("--role", choices=["primary", "secondary"], default="primary")
    parser.add_argument("--base-repo", type=Path, default=Path("."), help="Trusted BASE_SHA checkout path.")
    parser.add_argument("--diff-file", type=Path, required=True, help="Path to unified PR diff file.")
    parser.add_argument("--pr-title", default="")
    parser.add_argument("--pr-number", default="")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--max-retries", type=int, default=1)
    parser.add_argument("--allow-env", action="append", default=None, help="Explicitly permitted secret env var.")
    parser.add_argument("--output-markdown", type=Path, default=None)
    parser.add_argument("--github-output", type=Path, default=None)
    parser.add_argument("--command", nargs="*", default=[], help="Command tokens when provider=command.")
    args = parser.parse_args(argv)

    diff_text = args.diff_file.read_text(encoding="utf-8", errors="replace")
    result = run_review(
        provider=args.provider,
        model=args.model,
        role=args.role,
        diff_text=diff_text,
        base_repo=args.base_repo.resolve(),
        pr_title=args.pr_title,
        pr_number=args.pr_number,
        timeout_seconds=args.timeout,
        max_retries=args.max_retries,
        allowed_env=args.allow_env,
        command=args.command,
    )

    if args.output_markdown:
        args.output_markdown.parent.mkdir(parents=True, exist_ok=True)
        body = result.raw_output or f"AI Review failed closed: {result.reason}\n\nVerdict: FAIL"
        args.output_markdown.write_text(body + "\n", encoding="utf-8")

    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"verdict={result.verdict}\n")
            fh.write(f"important_count={result.important_count}\n")

    print(json.dumps(asdict(result), indent=2))
    return 0 if result.verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
