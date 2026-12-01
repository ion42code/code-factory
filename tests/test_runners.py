from __future__ import annotations

import unittest
from collections.abc import Sequence
from pathlib import Path

from runners.probe import (
    REQUIRED_FIREWALL_CIDRS,
    ProbeCheck,
    VmExecFn,
    probe_vm_loopback_blocked,
    run_isolation_probe,
)
from runners.slots import SlotConfig, start_slots, status_slots

REPO_ROOT = Path(__file__).resolve().parent.parent


def _offline_loopback_probe(vm_exec: VmExecFn) -> list[ProbeCheck]:
    return [
        ProbeCheck("host_loopback_listener", True, "127.0.0.1:45678 -> 'HOST-PROBE-OK'"),
        probe_vm_loopback_blocked(vm_exec, 45678),
    ]


def _healthy_vm_exec(cmd: Sequence[str]) -> tuple[int, str, str]:
    joined = " ".join(cmd)
    if "connect_ex" in joined:
        return (0, "", "")  # VM properly blocked from host 127.0.0.1
    if "iptables" in joined:
        rules = "\n".join(f"-A DOCKER-USER -d {cidr} -j DROP" for cidr in REQUIRED_FIREWALL_CIDRS)
        return (0, rules, "")
    if "df -Pk" in joined:
        # ~50 GiB free in 1K blocks
        return (0, "Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/vda 100000000 40000000 52428800 40% /\n", "")
    if "docker compose" in joined:
        return (0, "Started", "")
    if "docker ps" in joined:
        return (0, "factory-slot-1\tUp 2 minutes\n", "")
    return (0, "", "")


class TestRunners(unittest.TestCase):
    def test_isolation_probe_passes_on_healthy_vm(self) -> None:
        report = run_isolation_probe(
            "test-vm",
            min_free_gib=0.01,
            vm_exec=_healthy_vm_exec,
            loopback_probe=_offline_loopback_probe,
        )
        self.assertTrue(report.ok, msg=f"Probe unexpectedly failed: {report.checks}")

    def test_isolation_probe_fails_on_loopback_breach_or_missing_firewall(self) -> None:
        def breached_vm(cmd: Sequence[str]) -> tuple[int, str, str]:
            joined = " ".join(cmd)
            if "connect_ex" in joined:
                return (1, "", "reached host loopback!")
            if "iptables" in joined:
                return (0, "-A DOCKER-USER -j RETURN\n", "")
            return _healthy_vm_exec(cmd)

        report = run_isolation_probe(
            "test-vm",
            min_free_gib=0.01,
            vm_exec=breached_vm,
            loopback_probe=_offline_loopback_probe,
        )
        self.assertFalse(report.ok)
        failed_names = {c.name for c in report.checks if not c.ok}
        self.assertIn("vm_loopback_blocked", failed_names)
        self.assertIn("vm_egress_firewall", failed_names)

    def test_slots_refuse_start_when_probe_fails_and_start_with_short_tokens_when_healthy(self) -> None:
        cfg = SlotConfig(vm_name="test-vm", repo="org/app", slot_count=2, min_free_gib=0.01)
        commands_seen: list[list[str]] = []

        def recording_vm(cmd: Sequence[str]) -> tuple[int, str, str]:
            commands_seen.append(list(cmd))
            return _healthy_vm_exec(cmd)

        minted = {"count": 0}

        def fake_minter() -> str:
            minted["count"] += 1
            return f"SHORT_TOKEN_{minted['count']}"

        res = start_slots(
            cfg,
            token_minter=fake_minter,
            vm_exec=recording_vm,
            probe_fn=lambda: run_isolation_probe(
                cfg.vm_name,
                min_free_gib=cfg.min_free_gib,
                vm_exec=recording_vm,
                loopback_probe=_offline_loopback_probe,
            ),
        )
        self.assertEqual(res["slots"], ["factory-slot-1", "factory-slot-2"])
        self.assertEqual(minted["count"], 2)
        # Verify short-lived RUNNER_TOKEN passed, never a long-lived PAT
        compose_cmds = [c for c in commands_seen if "compose" in c]
        self.assertEqual(len(compose_cmds), 2)
        self.assertTrue(any("RUNNER_TOKEN=SHORT_TOKEN_1" in arg for arg in compose_cmds[0]))

        st = status_slots(cfg, vm_exec=_healthy_vm_exec)
        self.assertEqual(len(st["running"]), 1)

        def bad_disk_vm(cmd: Sequence[str]) -> tuple[int, str, str]:
            if "df" in cmd:
                return (0, "Filesystem 1024-blocks Used Available Capacity Mounted\n/dev/vda 1000 900 100 90% /\n", "")
            return _healthy_vm_exec(cmd)

        with self.assertRaises(RuntimeError):
            start_slots(
                cfg,
                token_minter=fake_minter,
                vm_exec=bad_disk_vm,
                probe_fn=lambda: run_isolation_probe(
                    cfg.vm_name,
                    min_free_gib=cfg.min_free_gib,
                    vm_exec=bad_disk_vm,
                    loopback_probe=_offline_loopback_probe,
                ),
            )

    def test_lima_and_compose_security_invariants(self) -> None:
        lima_text = (REPO_ROOT / "runners" / "lima.yaml").read_text(encoding="utf-8")
        self.assertIn("hostLoopback: false", lima_text)
        self.assertIn("writable: false", lima_text)
        self.assertNotIn("writable: true", lima_text)
        for cidr in REQUIRED_FIREWALL_CIDRS:
            self.assertIn(cidr, lima_text)

        compose_text = (REPO_ROOT / "runners" / "compose.yaml").read_text(encoding="utf-8")
        self.assertIn("cap_drop:", compose_text)
        self.assertIn("- ALL", compose_text)
        self.assertIn("read_only: true", compose_text)
        self.assertIn("mem_limit: 4g", compose_text)
        self.assertIn("memswap_limit: 4g", compose_text)
        self.assertNotIn("docker.sock", compose_text)
        self.assertNotIn("ports:", compose_text)


if __name__ == "__main__":
    unittest.main()
