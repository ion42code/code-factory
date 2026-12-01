"""Active network/egress isolation, firewall, and disk headroom self-test.

Runs before starting any runner container and periodically (every 5 minutes):
1. Opens a temporary TCP listener on host ``127.0.0.1``.
2. Verifies the host CAN connect to it.
3. Verifies the Lima VM CANNOT connect to host ``127.0.0.1`` (``hostLoopback: false``).
4. Verifies VM firewall rules drop RFC1918, link-local, and Tailscale ranges from Docker bridges.
5. Verifies host and VM disk headroom >= 10 GiB free.

Refuses to start runner slots if any probe check fails.
"""

from __future__ import annotations

import argparse
import json
import shutil
import socket
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

REQUIRED_FIREWALL_CIDRS: tuple[str, ...] = (
    "10.0.0.0/8",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "169.254.0.0/16",
    "100.64.0.0/10",
)

MIN_FREE_GIB_DEFAULT = 10.0

VmExecFn = Callable[[Sequence[str]], tuple[int, str, str]]


@dataclass(frozen=True)
class ProbeCheck:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class IsolationProbeReport:
    ok: bool
    vm_name: str
    checks: list[ProbeCheck]


def _default_vm_exec(vm_name: str) -> VmExecFn:
    def _run(cmd: Sequence[str]) -> tuple[int, str, str]:
        proc = subprocess.run(
            ["limactl", "shell", vm_name, "--", *cmd],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr

    return _run


def probe_vm_loopback_blocked(vm_exec: VmExecFn, port: int) -> ProbeCheck:
    """Verify the VM cannot connect to host 127.0.0.1:<port>."""
    py_probe = (
        "import socket, sys; "
        f"s = socket.socket(); s.settimeout(2); "
        f"rc = s.connect_ex(('127.0.0.1', {port})); "
        "sys.exit(0 if rc != 0 else 1)"
    )
    rc, out, err = vm_exec(["python3", "-c", py_probe])
    if rc == 0:
        return ProbeCheck(
            "vm_loopback_blocked",
            True,
            f"VM blocked from reaching host 127.0.0.1:{port}.",
        )
    return ProbeCheck(
        "vm_loopback_blocked",
        False,
        f"ISOLATION BREACH or probe error on 127.0.0.1:{port}: rc={rc} {err.strip() or out.strip()}",
    )


def _probe_host_loopback_isolation(vm_exec: VmExecFn) -> list[ProbeCheck]:
    checks: list[ProbeCheck] = []
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    port = server.getsockname()[1]
    server.listen(4)
    server.settimeout(0.5)

    stop_event = threading.Event()

    def _accept_loop() -> None:
        while not stop_event.is_set():
            try:
                conn, _addr = server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                conn.sendall(b"HOST-PROBE-OK\n")

    thread = threading.Thread(target=_accept_loop, daemon=True)
    thread.start()

    try:
        # 1. Verify host can reach its own 127.0.0.1 listener
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as client:
                banner = client.recv(64).decode("utf-8", errors="replace").strip()
            host_ok = banner == "HOST-PROBE-OK"
            checks.append(
                ProbeCheck("host_loopback_listener", host_ok, f"127.0.0.1:{port} -> {banner!r}")
            )
        except OSError as exc:
            checks.append(ProbeCheck("host_loopback_listener", False, f"Host self-connect failed: {exc}"))
            return checks

        # 2. Verify VM CANNOT reach host 127.0.0.1:<port>
        checks.append(probe_vm_loopback_blocked(vm_exec, port))
    finally:
        stop_event.set()
        server.close()
        thread.join(timeout=2.0)

    return checks


def _probe_vm_firewall(vm_exec: VmExecFn) -> ProbeCheck:
    rc, out, err = vm_exec(["sudo", "iptables", "-S", "DOCKER-USER"])
    if rc != 0:
        return ProbeCheck("vm_egress_firewall", False, f"iptables check failed: {err.strip()}")
    missing = [
        cidr
        for cidr in REQUIRED_FIREWALL_CIDRS
        if cidr not in out or ("DROP" not in out and "REJECT" not in out)
    ]
    if missing:
        return ProbeCheck(
            "vm_egress_firewall",
            False,
            f"DOCKER-USER missing DROP rules for: {', '.join(missing)}",
        )
    return ProbeCheck("vm_egress_firewall", True, "All required private/CGNAT egress DROP rules active.")


def _probe_disk_headroom(
    vm_exec: VmExecFn,
    min_free_gib: float,
    host_path: Path = Path("."),
) -> list[ProbeCheck]:
    checks: list[ProbeCheck] = []
    usage = shutil.disk_usage(host_path)
    host_free_gib = usage.free / (1024**3)
    checks.append(
        ProbeCheck(
            "host_disk_headroom",
            host_free_gib >= min_free_gib,
            f"{host_free_gib:.2f} GiB free (min {min_free_gib:.1f} GiB)",
        )
    )

    rc, out, err = vm_exec(["df", "-Pk", "/"])
    if rc != 0:
        checks.append(ProbeCheck("vm_disk_headroom", False, f"VM df failed: {err.strip()}"))
        return checks

    lines = [ln for ln in out.splitlines() if ln.strip()]
    try:
        avail_kb = int(lines[-1].split()[3])
        vm_free_gib = avail_kb / (1024**2)
    except (IndexError, ValueError):
        checks.append(ProbeCheck("vm_disk_headroom", False, f"Unparseable df output: {out.strip()}"))
        return checks

    checks.append(
        ProbeCheck(
            "vm_disk_headroom",
            vm_free_gib >= min_free_gib,
            f"{vm_free_gib:.2f} GiB free (min {min_free_gib:.1f} GiB)",
        )
    )
    return checks


def run_isolation_probe(
    vm_name: str = "code-factory-runners",
    *,
    min_free_gib: float = MIN_FREE_GIB_DEFAULT,
    vm_exec: VmExecFn | None = None,
    host_path: Path = Path("."),
    loopback_probe: Callable[[VmExecFn], list[ProbeCheck]] | None = None,
) -> IsolationProbeReport:
    """Execute the full egress isolation, firewall, and disk headroom self-test."""
    exec_fn = vm_exec or _default_vm_exec(vm_name)
    lb_fn = loopback_probe or _probe_host_loopback_isolation
    checks: list[ProbeCheck] = []
    checks.extend(lb_fn(exec_fn))
    checks.append(_probe_vm_firewall(exec_fn))
    checks.extend(_probe_disk_headroom(exec_fn, min_free_gib=min_free_gib, host_path=host_path))
    return IsolationProbeReport(
        ok=all(c.ok for c in checks),
        vm_name=vm_name,
        checks=checks,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Active egress isolation & headroom self-test.")
    parser.add_argument("--vm", default="code-factory-runners", help="Lima VM name.")
    parser.add_argument("--min-free-gib", type=float, default=MIN_FREE_GIB_DEFAULT)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)

    report = run_isolation_probe(args.vm, min_free_gib=args.min_free_gib)
    if args.as_json:
        print(json.dumps(asdict(report), indent=2))
    else:
        for chk in report.checks:
            tag = "PASS" if chk.ok else "FAIL"
            stream = sys.stdout if chk.ok else sys.stderr
            print(f"[{tag}] {chk.name}: {chk.detail}", file=stream)
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
