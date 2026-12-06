import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.collaboration_bridge import (
    BridgeError,
    audit_does_not_approve,
    comment_cannot_approve,
    keep_existing_bytes,
    local_approval_matches,
    mock_cursor,
    review_request,
    self_review,
)
from apf.development_delegation import BILLING_BLOCK_VERIFIED
from apf.development_relay import empty_queue, load_queue, locked_update
from apf.development_watch import plan_watch

NOW = datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc)
SHA = "f202864a5e714270d225bfe387e7f3d925463ff3"
REPO = "NurionHoldings/ARKAON-Pattern-Foundry"
BRANCH = "feat/image-quality-guard"


def block(state, task_id="COLLAB-BRIDGE-V1-001", **extra):
    fields = {
        "state": state,
        "task_id": task_id,
        "repository": REPO,
        "branch": BRANCH,
        "base_sha": SHA,
        "objective": "receive a development request",
        "allowed_scope": "src/apf/collaboration_bridge.py",
        "dependencies": "",
        "acceptance_criteria": "the request is stored and not executed",
        "test_plan": "tests/test_collaboration_bridge.py",
        "rollback_plan": "restore the captured bytes",
        "approval_status": "",
        "budget_limit": "0",
        "cursor_auto_execute": "false",
    }
    fields.update(extra)
    return "\n".join(f"{key}: {value}" for key, value in fields.items())


def comment(comment_id, body):
    return {"id": comment_id, "author": "NurionHoldings", "body": body}


def approval(when=None, **extra):
    body = {
        "task_id": "COLLAB-BRIDGE-V1-001",
        "repository": REPO,
        "branch": BRANCH,
        "base_sha": SHA,
        "allowed_scope": "src/apf/collaboration_bridge.py",
        "expires_at": (when or (NOW + timedelta(hours=1))).isoformat(),
    }
    body.update(extra)
    return body


class CollaborationBridgeTests(unittest.TestCase):
    def test_old_request_and_new_plan_are_classified_without_execution(self):
        queue = empty_queue()
        old = comment(10, "\n".join((
            "state: TASK_REQUEST",
            "task_id: ledger-005",
            "repository: " + REPO,
            "branch: " + BRANCH,
            "cursor_auto_execute: false",
        )))
        self.assertEqual(plan_watch([old], queue, [], NOW), [])
        plan = comment(11, block("DEVELOPMENT_PLAN"))
        actions = plan_watch([old, plan], queue, [], NOW)
        self.assertEqual(actions[0]["kind"], "waiting")
        self.assertIn("purpose: plan", actions[0]["body"])
        self.assertIn("execution_allowed: false", actions[0]["body"])
        self.assertIn("source_comment_id: 11", actions[0]["body"])
        stored = queue["bridge_queue"][-1]
        self.assertEqual(stored["purpose"], "plan")
        self.assertFalse(stored["execution_allowed"])
        self.assertFalse(stored["cursor_called"])
        again = plan_watch([old, plan, comment(12, actions[0]["body"])], queue, [], NOW)
        self.assertEqual(again, [])

    def test_queue_survives_restart_and_rejects_duplicates_conflicts_and_bad_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"

            def send(comments):
                def change(queue):
                    plan_watch(comments, queue, [], NOW)
                locked_update(path, change)

            send([comment(1, block("TASK_REQUEST", task_id="seed"))])
            send([comment(1, block("TASK_REQUEST", task_id="seed")), comment(2, block("QUEUED_NOT_AUTHORIZED"))])
            send([
                comment(2, block("QUEUED_NOT_AUTHORIZED")),
                comment(3, block("QUEUED_NOT_AUTHORIZED")),
                comment(4, block("TASK_REQUEST", task_id="foreign", repository="NurionHoldings/not-a-repo", branch="main")),
                comment(5, block("TASK_REQUEST", task_id="short-sha", base_sha="abc")),
                comment(6, block("NEXT_TASK", task_id="later", dependencies="missing-task")),
            ])
            restored = load_queue(path)
            keys = [item["deduplication_key"] for item in restored["bridge_queue"]]
            self.assertEqual(keys.count(f"{REPO}|COLLAB-BRIDGE-V1-001"), 1)
            self.assertIn("duplicate task", [item["reason"] for item in restored["failures"]])
            self.assertTrue(any("repository is not allowed" in item["reason"] for item in restored["failures"]))
            short = next(item for item in restored["bridge_queue"] if item["source_comment_id"] == 5)
            self.assertIn("base sha is not a full commit", short["reasons"])
            self.assertFalse(short["execution_allowed"])
            dependent = next(item for item in restored["bridge_queue"] if item["task_id"] == "later")
            self.assertIn("dependency is unfinished: missing-task", dependent["reasons"])
            self.assertEqual(restored["bridge_queue"][0]["task_id"], "seed")

    def test_comment_approval_expires_and_a_matching_grant_still_cannot_call_cursor(self):
        queue = empty_queue()
        plan_watch([comment(1, block("TASK_REQUEST", task_id="seed"))], queue, [], NOW)
        plan_watch([comment(2, block("APPROVED", approval_status="APPROVED"))], queue, [], NOW)
        item = queue["bridge_queue"][-1]
        self.assertEqual(item["claimed_approval"], "APPROVED")
        self.assertEqual(item["approval_status"], "unapproved")
        with self.assertRaises(BridgeError):
            comment_cannot_approve("state: APPROVED")
        with self.assertRaises(BridgeError):
            local_approval_matches(item, approval(source="comment"), NOW)
        with self.assertRaises(BridgeError):
            local_approval_matches(item, approval(NOW - timedelta(minutes=1)), NOW)
        self.assertFalse(BILLING_BLOCK_VERIFIED)
        result = mock_cursor(item, approval(), NOW)
        self.assertEqual(result["execution"], "mock")
        self.assertFalse(result["cursor_called"])
        self.assertFalse(result["tests_run"])
        self.assertEqual(result["test_result"], "not-run")
        self.assertFalse(result["passed"])
        self.assertEqual(result["cost_usd"], 0)
        reviewed = self_review(queue, item, result)
        self.assertFalse(reviewed["verified"])
        self.assertEqual(queue["unverified"][-1]["reason"], "tests were not run")
        self.assertNotIn("bridge:COLLAB-BRIDGE-V1-001", [row.get("signature") for row in queue.get("experiences") or []])
        text = review_request(item, result)
        self.assertIn(f"source_comment_id: {item['source_comment_id']}", text)
        self.assertIn(f"base_sha: {SHA}", text)
        self.assertIn("tests_run: false", text)
        self.assertIn("감사 결과는 실행 승인이 아니다.", text)
        self.assertFalse(audit_does_not_approve({**item, "state": "AUDIT_REVIEW"})["execution_allowed"])

    def test_restart_lock_and_failed_work_keep_the_original_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "queue.json"
            target = root / "kept.txt"
            target.write_bytes(b"kept")

            def send(comment_id, task_id):
                def change(queue):
                    plan_watch([comment(comment_id, block("DEVELOPMENT_PLAN", task_id=task_id))], queue, [], NOW)
                locked_update(path, change)

            send(1, "seed")
            threads = [threading.Thread(target=send, args=(2, "one")), threading.Thread(target=send, args=(3, "two"))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            restored = load_queue(path)
            self.assertEqual({item["task_id"] for item in restored["bridge_queue"]}, {"seed", "one", "two"})
            self.assertFalse(path.with_suffix(".lock").exists())
            self.assertEqual(keep_existing_bytes(target, b"kept", failed=True), b"kept")
            target.write_bytes(b"changed")
            self.assertEqual(keep_existing_bytes(target, b"kept", failed=True), b"kept")


if __name__ == "__main__":
    unittest.main()
