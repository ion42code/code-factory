from __future__ import annotations

import unittest
from pathlib import Path

from hooks.block_pii import evaluate_tool_payload, scan_text_for_pii
from hooks.pre_push import run_pre_push

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestHooks(unittest.TestCase):
    def test_block_pii_detects_outbound_pii_and_tokens(self) -> None:
        # Constructed dynamically so secret scanners never treat test fixture as a leaked secret
        fake_pat = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2"
        findings = scan_text_for_pii(
            f"Send jane.doe@company.io SSN 123-45-6789 phone 555-867-5309 token {fake_pat}",
            custom_identifiers=["AcmeInternalProject"],
        )
        cats = {f.category for f in findings}
        self.assertIn("email", cats)
        self.assertIn("ssn", cats)
        self.assertIn("phone", cats)
        self.assertIn("github_pat", cats)

        custom_hits = scan_text_for_pii(
            "Querying AcmeInternalProject docs",
            custom_identifiers=["AcmeInternalProject"],
        )
        self.assertEqual([h.category for h in custom_hits], ["custom_identifier"])

    def test_block_pii_allows_safe_synthetic_examples_and_local_reads(self) -> None:
        self.assertEqual(scan_text_for_pii("Contact user@example.com for docs"), [])
        # Local ReadFile tool call is not an outbound network tool
        local_payload = {
            "tool_name": "ReadFile",
            "tool_input": {"path": "docs/notes.md", "text": "jane.doe@company.io"},
        }
        self.assertEqual(evaluate_tool_payload(local_payload), [])

        outbound_payload = {
            "tool_name": "WebSearch",
            "tool_input": {"query": "jane.doe@company.io"},
        }
        self.assertEqual(len(evaluate_tool_payload(outbound_payload)), 1)

    def test_pre_push_runs_cleanly_on_repo(self) -> None:
        outcomes = run_pre_push(
            REPO_ROOT,
            budget_seconds=30.0,
            changed_files=["docs/DECISIONS.md"],
        )
        self.assertTrue(len(outcomes) >= 2)
        self.assertTrue(all(o.ok for o in outcomes), msg=f"Pre-push failed: {outcomes}")


if __name__ == "__main__":
    unittest.main()
