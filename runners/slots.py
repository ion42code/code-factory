"""Clean Python manager for ephemeral isolated GitHub Actions runner slots.

Replaces 1,400+ lines of fragile Bash slot scripts with a concise, testable
Python module:
- Always runs ``runners.probe.run_isolation_probe`` before launching any slot.
- Mints short-lived (1h) GitHub runner registration tokens on the HOST so the
  long-lived PAT never enters the Lima VM or container.
- Launches throwaway ephemeral containers via ``docker compose`` inside Lima.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from runners.probe import IsolationProbeReport, VmExecFn, run_isolation_probe


@dataclass(frozen=True)
class SlotConfig:
    vm_name: str = "code-factory-runners"
    repo: str = ""  # "owner/repo" or "" when using org
    org: str = ""
    slot_count: int = 4
    labels: str = "self-hosted,linux,factory-isolated"
    compose_file: Path = Path(__file__).resolve().parent / "compose.yaml"
    min_free_gib: float = 10.0


def mint_registration_token(
    *,
    pat: str,
    repo: str = "",
    org: str = "",
    api_base: str = "https://api.github.com",
) -> str:
    """Mint a short-lived (1 hour) GitHub Actions runner registration token on the host."""
    if not pat.strip():
        raise ValueError("Host GitHub token (GITHUB_RUNNER_PAT) is required to mint registration tokens.")
    if repo:
        url = f"{api_base.rstrip('/')}/repos/{repo}/actions/runners/registration-token"
    elif org:
        url = f"{api_base.rstrip('/')}/orgs/{org}/actions/runners/registration-token"
    else:
        raise ValueError("Provide either repo ('owner/repo') or org.")

    if not url.startswith(("https://", "http://")):
        raise ValueError(f"Unsupported GitHub API URL scheme: {url}")
    req = urllib.request.Request(  # noqa: S310 - scheme validated above
        url,
        data=b"{}",
        headers={
            "Authorization": f"Bearer {pat}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:  # noqa: S310 - scheme validated above
        payload = json.loads(resp.read().decode("utf-8"))
    token = str(payload.get("token", "")).strip()
    if not token:
        raise RuntimeError("GitHub API returned empty registration token.")
    return token


def _default_vm_exec(vm_name: str) -> VmExecFn:
    def _run(cmd: Sequence[str]) -> tuple[int, str, str]:
        proc = subprocess.run(
            ["limactl", "shell", vm_name, "--", *cmd],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    return _run


def start_slots(
    cfg: SlotConfig,
    *,
    token_minter: Callable[[], str],
    vm_exec: VmExecFn | None = None,
    probe_fn: Callable[[], IsolationProbeReport] | None = None,
) -> dict[str, object]:
    """Probe VM isolation, mint short-lived tokens on host, and launch ephemeral slots."""
    exec_fn = vm_exec or _default_vm_exec(cfg.vm_name)
    probe = (
        probe_fn()
        if probe_fn is not None
        else run_isolation_probe(cfg.vm_name, min_free_gib=cfg.min_free_gib, vm_exec=exec_fn)
    )
    if not probe.ok:
        failed = [c.name for c in probe.checks if not c.ok]
        raise RuntimeError(f"Refusing to start runner slots; isolation probe failed: {failed}")

    target_url = (
        f"https://github.com/{cfg.repo}" if cfg.repo else f"https://github.com/{cfg.org}"
    )
    started: list[str] = []
    for slot_idx in range(1, cfg.slot_count + 1):
        slot_name = f"factory-slot-{slot_idx}"
        reg_token = token_minter()
        cmd = [
            "env",
            f"RUNNER_NAME={slot_name}",
            f"RUNNER_URL={target_url}",
            f"RUNNER_TOKEN={reg_token}",
            f"RUNNER_LABELS={cfg.labels}",
            "docker",
            "compose",
            "-p",
            slot_name,
            "-f",
            "/etc/code-factory/compose.yaml",
            "up",
            "-d",
            "--force-recreate",
            "runner",
        ]
        rc, _out, err = exec_fn(cmd)
        if rc != 0:
            raise RuntimeError(f"Failed to start {slot_name}: {err.strip()}")
        started.append(slot_name)

    return {"status": "started", "slots": started, "probe_ok": True}


def stop_slots(cfg: SlotConfig, *, vm_exec: VmExecFn | None = None) -> dict[str, object]:
    exec_fn = vm_exec or _default_vm_exec(cfg.vm_name)
    stopped: list[str] = []
    for slot_idx in range(1, cfg.slot_count + 1):
        slot_name = f"factory-slot-{slot_idx}"
        rc, _out, err = exec_fn(
            ["docker", "compose", "-p", slot_name, "-f", "/etc/code-factory/compose.yaml", "down", "-v"]
        )
        if rc != 0:
            raise RuntimeError(f"Failed to stop {slot_name}: {err.strip()}")
        stopped.append(slot_name)
    return {"status": "stopped", "slots": stopped}


def status_slots(cfg: SlotConfig, *, vm_exec: VmExecFn | None = None) -> dict[str, object]:
    exec_fn = vm_exec or _default_vm_exec(cfg.vm_name)
    rc, out, err = exec_fn(
        ["docker", "ps", "--filter", "name=factory-slot-", "--format", "{{.Names}}\t{{.Status}}"]
    )
    if rc != 0:
        raise RuntimeError(f"Failed to query runner status: {err.strip()}")
    running = []
    for line in out.splitlines():
        if "\t" in line:
            name, st = line.split("\t", 1)
            running.append({"name": name, "status": st})
    return {"vm_name": cfg.vm_name, "running": running, "configured_slots": cfg.slot_count}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage isolated Lima/Docker CI runner slots.")
    parser.add_argument("action", choices=["probe", "start", "stop", "status"])
    parser.add_argument("--vm", default="code-factory-runners")
    parser.add_argument("--repo", default="")
    parser.add_argument("--org", default="")
    parser.add_argument("--slots", type=int, default=4)
    parser.add_argument("--labels", default="self-hosted,linux,factory-isolated")
    parser.add_argument("--min-free-gib", type=float, default=10.0)
    args = parser.parse_args(argv)

    cfg = SlotConfig(
        vm_name=args.vm,
        repo=args.repo,
        org=args.org,
        slot_count=args.slots,
        labels=args.labels,
        min_free_gib=args.min_free_gib,
    )

    try:
        if args.action == "probe":
            report = run_isolation_probe(cfg.vm_name, min_free_gib=cfg.min_free_gib)
            print(json.dumps(asdict(report), indent=2))
            return 0 if report.ok else 1
        if args.action == "start":
            pat = os.environ.get("GITHUB_RUNNER_PAT", "")
            result = start_slots(
                cfg,
                token_minter=lambda: mint_registration_token(pat=pat, repo=cfg.repo, org=cfg.org),
            )
            print(json.dumps(result, indent=2))
            return 0
        if args.action == "stop":
            print(json.dumps(stop_slots(cfg), indent=2))
            return 0
        print(json.dumps(status_slots(cfg), indent=2))
        return 0
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
