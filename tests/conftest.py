"""Dogfooded offline + KillGuard fixtures for code-factory's own test suite."""

from __future__ import annotations

import os
import socket
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager

try:
    import pytest
except ImportError:  # pragma: no cover
    pytest = None  # type: ignore[assignment]


@contextmanager
def offline_guard() -> Iterator[None]:
    orig_connect = socket.socket.connect

    def _guarded(self: socket.socket, address: object) -> None:
        # Allow local loopback (127.0.0.1 / ::1) for runners/probe.py loopback self-tests
        if isinstance(address, tuple) and address and address[0] in {"127.0.0.1", "localhost", "::1"}:
            return orig_connect(self, address)
        raise RuntimeError(f"Offline test guard blocked outbound connection to {address!r}")

    socket.socket.connect = _guarded  # type: ignore[assignment]
    try:
        yield
    finally:
        socket.socket.connect = orig_connect  # type: ignore[assignment]


@contextmanager
def kill_guard() -> Iterator[set[int]]:
    spawned: set[int] = set()
    orig_popen = subprocess.Popen
    orig_kill = os.kill

    class _TrackedPopen(orig_popen):  # type: ignore[misc,valid-type]
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            if self.pid is not None:
                spawned.add(self.pid)

    def _guarded_kill(pid: int, sig: int) -> None:
        if pid not in spawned:
            raise PermissionError(f"KillGuard blocked os.kill({pid}, {sig})")
        orig_kill(pid, sig)

    subprocess.Popen = _TrackedPopen  # type: ignore[misc]
    os.kill = _guarded_kill
    try:
        yield spawned
    finally:
        subprocess.Popen = orig_popen  # type: ignore[misc]
        os.kill = orig_kill


if pytest is not None:

    @pytest.fixture(autouse=True)
    def _autouse_offline_guard() -> Iterator[None]:
        with offline_guard():
            yield

    @pytest.fixture(autouse=True)
    def _autouse_kill_guard() -> Iterator[set[int]]:
        with kill_guard() as pids:
            yield pids
