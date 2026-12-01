"""Strict offline test isolation, KillGuard, and synthetic-fixture guards.

Loaded automatically by pytest (autouse fixtures):
1. Offline / live-service guard: blocks outbound TCP/UDP connections unless
   explicitly allowed by a test marker.
2. KillGuard: tracks subprocess PIDs spawned during a test and forbids calling
   ``os.kill`` on any PID not launched by the current test.
3. Synthetic-fixture guard helper: detects real PII/secret tokens in fixture data.
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager

try:
    import pytest
except ImportError:  # pragma: no cover - allows importing guards under unittest
    pytest = None  # type: ignore[assignment]

REAL_SECRET_RE = re.compile(
    r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|"
    r"sk-(?:ant-)?[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)


class NetworkBlockedError(RuntimeError):
    """Raised when a test attempts a live network connection while offline guard is active."""


class UnauthorizedKillError(PermissionError):
    """Raised when a test attempts to os.kill a PID it did not spawn."""


@contextmanager
def offline_socket_guard() -> Iterator[None]:
    """Block all live socket.connect / create_connection calls inside the context."""
    orig_connect = socket.socket.connect
    orig_connect_ex = socket.socket.connect_ex

    def _blocked_connect(self: socket.socket, address: object) -> None:
        raise NetworkBlockedError(
            f"Offline test guard blocked outbound socket connection to {address!r}."
        )

    def _blocked_connect_ex(self: socket.socket, address: object) -> int:
        raise NetworkBlockedError(
            f"Offline test guard blocked outbound socket connection to {address!r}."
        )

    socket.socket.connect = _blocked_connect  # type: ignore[assignment]
    socket.socket.connect_ex = _blocked_connect_ex  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = orig_connect  # type: ignore[assignment]
        socket.socket.connect_ex = orig_connect_ex  # type: ignore[assignment]


@contextmanager
def kill_guard() -> Iterator[set[int]]:
    """Track subprocess PIDs spawned inside the context and block killing any other PID."""
    spawned_pids: set[int] = set()
    orig_popen = subprocess.Popen
    orig_kill = os.kill

    class _TrackedPopen(orig_popen):  # type: ignore[misc,valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            if self.pid is not None:
                spawned_pids.add(self.pid)

    def _guarded_kill(pid: int, sig: int) -> None:
        if pid not in spawned_pids:
            raise UnauthorizedKillError(
                f"KillGuard blocked os.kill({pid}, {sig}): PID was not spawned by this test."
            )
        orig_kill(pid, sig)

    subprocess.Popen = _TrackedPopen  # type: ignore[misc]
    os.kill = _guarded_kill
    try:
        yield spawned_pids
    finally:
        subprocess.Popen = orig_popen  # type: ignore[misc]
        os.kill = orig_kill


def assert_synthetic_fixture_text(text: str, label: str = "fixture") -> None:
    """Fail if fixture content looks like a real secret or private key."""
    match = REAL_SECRET_RE.search(text)
    if match:
        raise AssertionError(
            f"Synthetic fixture guard failed on {label}: real-looking credential detected."
        )


if pytest is not None:

    @pytest.fixture(autouse=True)
    def _autouse_offline_guard(request: pytest.FixtureRequest) -> Iterator[None]:
        if request.node.get_closest_marker("allow_network"):
            yield
            return
        with offline_socket_guard():
            yield

    @pytest.fixture(autouse=True)
    def _autouse_kill_guard() -> Iterator[set[int]]:
        with kill_guard() as pids:
            yield pids
