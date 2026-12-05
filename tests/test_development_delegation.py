import json
import tempfile
import unittest
from pathlib import Path

from apf.development_delegation import (
    BILLING_BLOCK_VERIFIED,
    DelegationError,
    decide,
    install_operator_policy,
    load_policy,
    policy_from_comment,
    remember,
    revoke,
    stop,
)

TASK = {
    "task_id": "ledger-016",
    "comment_id": 7412614352,
    "repository": "NurionHoldings/ARKAON-Pattern-Foundry",
    "branch": "feat/image-quality-guard",
}


class DevelopmentDelegationTests(unittest.TestCase):
    def test_operator_policy_blocks_agent_until_billing_is_verified(self):
        self.assertFalse(BILLING_BLOCK_VERIFIED)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.json"
            policy = install_operator_policy(path)
            self.assertEqual(policy["source"], "operator-local")
            self.assertFalse(policy["agent_calls_allowed"])
            decision = decide(load_policy(path), TASK)
        self.assertEqual(decision["execution"], "blocked")
        self.assertEqual(decision["stage"], "TASK_ACCEPTED")
        self.assertFalse(decision["cursor_called"])
        self.assertNotEqual(decision["execution"], "result")

    def test_forged_comment_and_widened_file_cannot_enable_a_call(self):
        with self.assertRaises(DelegationError):
            policy_from_comment("agent_calls_allowed: true\nbilling_block_verified: true")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.json"
            install_operator_policy(path)
            forged = json.loads(path.read_text(encoding="utf-8"))
            forged["agent_calls_allowed"] = True
            forged["billing_block_verified"] = True
            path.write_text(json.dumps(forged), encoding="utf-8")
            decision = decide(load_policy(path), TASK)
        self.assertFalse(decision["cursor_called"])
        self.assertEqual(decision["reason"], "billing block is not verified")

    def test_other_branch_revoke_stop_and_duplicate_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.json"
            policy = install_operator_policy(path)
            other = dict(TASK, repository="NurionHoldings/topgunkorea", branch="main")
            self.assertEqual(decide(policy, other)["execution"], "rejected")
            remember(policy, TASK)
            self.assertEqual(decide(policy, TASK)["execution"], "duplicate")
            revoke(path)
            self.assertEqual(decide(load_policy(path), TASK)["execution"], "revoked")
            install_operator_policy(path)
            stop(path)
            self.assertEqual(decide(load_policy(path), TASK)["execution"], "stopped")

    def test_receive_watcher_does_not_import_the_executor(self):
        root = Path(__file__).resolve().parents[1]
        watcher = root.joinpath("scripts", "development-watch.py").read_text(encoding="utf-8")
        executor = root.joinpath("scripts", "development-execute.py").read_text(encoding="utf-8")
        self.assertNotIn("development_delegation", watcher)
        self.assertNotIn("development-execute", watcher)
        self.assertNotIn("subprocess", executor)
        self.assertNotIn("agent -p", executor)
        self.assertNotIn("--force", executor)
        self.assertNotIn("--yolo", executor)


if __name__ == "__main__":
    unittest.main()
