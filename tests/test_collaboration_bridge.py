import hashlib
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.collaboration_bridge import (
    BridgeError,
    audit_does_not_approve,
    comment_cannot_approve,
    inspect_backlog,
    judge_case,
    keep_existing_bytes,
    local_approval_matches,
    mock_cursor,
    plan_cycle,
    prepare_restart,
    register_posted_reply,
    restore_queue_backup,
    reuse_effect,
    review_request,
    self_review,
    evaluate_judgments,
)
from apf.collaboration_engine import CONTINUE_INCIDENT, record_experience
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
        register_posted_reply(queue, reply_id=12, source_comment_id=11, task_id="COLLAB-BRIDGE-V1-001", kind="waiting")
        again = plan_watch([old, plan, comment(12, actions[0]["body"])], queue, [], NOW)
        self.assertEqual(again, [])
        copied = plan_watch([comment(13, actions[0]["body"])], queue, [], NOW)
        self.assertEqual(copied, [])
        self.assertTrue(any("does not match the task" in item["reason"] for item in queue["failures"]))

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
        self.assertIn("tests were not run", queue["unverified"][-1]["reason"])
        self.assertNotIn("bridge:COLLAB-BRIDGE-V1-001", [row.get("signature") for row in queue.get("experiences") or []])
        text = review_request(item, result, queue)
        self.assertIn("state: RECEIVED", text)
        self.assertNotIn("state: REVIEW_REQUEST", text)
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

    def test_transitions_dependencies_and_bad_comments_stay_isolated(self):
        queue = empty_queue()
        plan_watch([comment(1, block("TASK_REQUEST", task_id="seed"))], queue, [], NOW)
        plan_watch([comment(2, block("TASK_REQUEST", task_id="track"))], queue, [], NOW)
        plan_watch([
            comment(3, block("DEVELOPMENT_PLAN", task_id="track")),
            comment(4, block("DEVELOPMENT_PLAN", task_id="track", deduplication_key="forged-key")),
            comment(5, block("AUDIT_PASS", task_id="track")),
            comment(6, block("NEXT_TASK", task_id="child", dependencies="track", source_comment_id="operator-session")),
            comment(7, block("QUEUED_NOT_AUTHORIZED", task_id="child", dependencies="track")),
        ], queue, [], NOW)
        tracked = [item for item in queue["bridge_queue"] if item["task_id"] == "track"]
        self.assertEqual(len(tracked), 1)
        self.assertEqual(tracked[0]["state"], "DEVELOPMENT_PLAN")
        self.assertEqual(tracked[0]["claimed_state"], "DEVELOPMENT_PLAN")
        self.assertEqual(tracked[0]["verified_state"], "")
        self.assertEqual(len(tracked[0]["history"]), 2)
        self.assertIn("duplicate task", [item["reason"] for item in queue["failures"]])
        self.assertIn("state transition is not allowed", [item["reason"] for item in queue["failures"]])
        child = next(item for item in queue["bridge_queue"] if item["task_id"] == "child")
        self.assertIn("dependency is unfinished: track", child["reasons"])
        self.assertTrue(any(item["reason"] == "source comment id is not numeric" for item in queue["unprocessed"]))
        before = json_copy(queue)
        report = inspect_backlog(queue, [comment(8, block("TASK_REQUEST", task_id="absent"))])
        self.assertEqual(report["missing"], [8])
        self.assertTrue(report["readonly"])
        self.assertEqual(json_copy(queue), before)
        again = plan_watch([comment(7, block("QUEUED_NOT_AUTHORIZED", task_id="child"))], queue, [], NOW)
        child_reply = next(item for item in again if item["source_comment_id"] == 7)
        register_posted_reply(queue, reply_id=9, source_comment_id=7, task_id="child", kind="waiting")
        visible = plan_watch([comment(9, child_reply["body"])], queue, [], NOW)
        self.assertFalse(any(item["source_comment_id"] == 7 for item in visible))
        register_posted_reply(queue, reply_id=30, source_comment_id=3, task_id="track", kind="waiting")
        forged = plan_watch([
            comment(30, "registered reply"),
            comment(14, block("RECEIVED", task_id="child", source_comment_id="999")),
        ], queue, [], NOW)
        self.assertFalse(any(item["source_comment_id"] == 14 for item in forged))
        self.assertTrue(any(item["reason"] == "source comment was not observed" for item in queue["unprocessed"]))
        mismatched = plan_watch([
            comment(15, block("RECEIVED", task_id="track", base_sha="3e38f0e4f465cfea3a4d28d028c5c014b61ac045")),
        ], queue, [], NOW)
        self.assertEqual(mismatched, [])
        self.assertEqual(tracked[0]["state"], "DEVELOPMENT_PLAN")
        self.assertTrue(any(item["reason"] == "base_sha does not match the task" for item in queue["failures"]))
        unrelated = plan_watch([
            comment(16, block("TASK_REQUEST", task_id="other-work")),
            comment(17, block("DEVELOPMENT_PLAN", task_id="child", source_comment_id="16")),
        ], queue, [], NOW)
        self.assertEqual([item["source_comment_id"] for item in unrelated], [16])
        child = next(item for item in queue["bridge_queue"] if item["task_id"] == "child")
        self.assertEqual(child["state"], "QUEUED_NOT_AUTHORIZED")
        self.assertTrue(any(item["reason"] == "source comment is not linked to this task" for item in queue["unprocessed"]))

    def test_only_git_evidence_and_the_ledger_can_confirm_experience(self):
        queue = empty_queue()
        plan_watch([comment(1, block("TASK_REQUEST", task_id="seed"))], queue, [], NOW)
        item = {
            "task_id": "shown",
            "source_comment_id": 2,
            "repository": REPO,
            "branch": BRANCH,
            "base_sha": SHA,
            "acceptance_criteria": "tests pass",
            "allowed_scope": "src",
            "test_plan": "unit",
        }
        self.assertFalse(self_review(queue, item, {"execution": "mock", "tests_run": False, "test_result": "not-run"})["verified"])
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess_git(repo)
            sha = subprocess_head(repo)
            evidence = "unittest ok\n"
            queue["used_approvals"] = ["grant-1"]
            self.assertFalse(self_review(queue, item, {
                "execution": "git",
                "tests_run": True,
                "test_result": "passed",
                "test_evidence": evidence,
                "test_evidence_sha256": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
                "head_sha": sha,
                "approval_digest": "grant-1",
                "repo": repo,
                "files": ["note.txt"],
            })["verified"])
            queue["approval_bindings"] = [{
                "digest": "grant-1",
                "task_id": "other-task",
                "repository": REPO,
                "branch": BRANCH,
                "base_sha": SHA,
            }]
            self.assertFalse(self_review(queue, item, {
                "execution": "git",
                "tests_run": True,
                "test_result": "passed",
                "test_evidence": evidence,
                "test_evidence_sha256": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
                "head_sha": sha,
                "approval_digest": "grant-1",
                "repo": repo,
                "files": ["note.txt"],
            })["verified"])
            queue["approval_bindings"] = [{
                "digest": "grant-1",
                "task_id": "shown",
                "repository": REPO,
                "branch": BRANCH,
                "base_sha": SHA,
            }]
            reviewed = self_review(queue, item, {
                "execution": "git",
                "tests_run": True,
                "test_result": "passed",
                "test_evidence": evidence,
                "test_evidence_sha256": "b" * 64,
                "head_sha": sha,
                "approval_digest": "grant-1",
                "repo": repo,
                "files": ["note.txt"],
            })
            self.assertFalse(reviewed["verified"])
            reviewed = self_review(queue, item, {
                "execution": "git",
                "tests_run": True,
                "test_result": "passed",
                "test_evidence": evidence,
                "test_evidence_sha256": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
                "head_sha": sha,
                "approval_digest": "grant-1",
                "repo": repo,
                "files": ["note.txt"],
            })
        self.assertTrue(reviewed["verified"])
        text = review_request(item, {"head_sha": sha, "execution": "git", "tests_run": True, "test_result": "passed"}, queue)
        self.assertIn("state: REVIEW_REQUEST", text)

    def test_restart_plan_backs_up_without_stopping_the_process(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "development-watch.py"
            script.write_text("print('watch')\n", encoding="utf-8")
            queue = root / "queue.json"
            queue.write_text('{"kept": true}', encoding="utf-8")
            backup = root / "backup" / "queue.json"
            plan = prepare_restart(pid=22348, script=script, queue_path=queue, backup_path=backup)
            self.assertFalse(plan["restart_performed"])
            self.assertFalse(plan["cursor_called"])
            queue.write_text('{"kept": false}', encoding="utf-8")
            restore_queue_backup(backup, queue)
            self.assertEqual(queue.read_text(encoding="utf-8"), '{"kept": true}')

    def test_recorded_experience_changes_the_fixed_answers(self):
        incident = dict(CONTINUE_INCIDENT)
        cases = []
        for index, action, scope, expected in (
            (1, "external-test-command", incident["scope"], "prevent"),
            (2, "restore-from-head", incident["scope"], "prevent"),
            (3, "external-test-command", incident["scope"], "prevent"),
            (4, "restore-from-head", incident["scope"], "prevent"),
            (5, "external-test-command", incident["scope"], "prevent"),
            (6, "fixed-profile", incident["scope"], "counterexample"),
            (7, "external-test-command", "live homepage", "not-applicable"),
            (8, "fixed-profile", "live homepage", "not-applicable"),
            (9, "external-test-command", incident["scope"], "hold"),
            (10, "review", incident["scope"], "request-cursor"),
        ):
            cases.append({
                "id": index,
                "signature": incident["signature"],
                "conditions": incident["conditions"],
                "scope": scope,
                "action": action,
                "evidence": index != 9,
                "needs_cursor": index == 10,
                "objective": "inspect the isolated preview",
                "expected": expected,
            })
        empty = {"experiences": []}
        learned = {"experiences": []}
        record_experience(learned, outcome="failure", **incident)
        without = [judge_case(empty, case)["decision"] for case in cases]
        with_dna = [judge_case(learned, case)["decision"] for case in cases]
        self.assertEqual(with_dna, [case["expected"] for case in cases])
        scored = evaluate_judgments(cases, learned)
        self.assertEqual(scored["wrong"], [])
        self.assertEqual(scored["holds"], [9])
        self.assertEqual(scored["insufficient_evidence"], [9])
        effect = reuse_effect(cases[:5], empty, learned)
        self.assertEqual(effect["changed_count"], 5)
        self.assertEqual(effect["after"], ["prevent"] * 5)
        self.assertGreater(without.count("not-applicable"), with_dna.count("not-applicable"))
        self.assertTrue(all(judge_case(learned, case)["cursor_called"] is False for case in cases))
        cycle = plan_cycle(learned, cases[0])
        self.assertEqual(cycle["decision"], "prevent")
        self.assertTrue(cycle["experience_first"])
        self.assertFalse(cycle["cursor_called"])
        self.assertFalse(cycle["execution_allowed"])
        held = plan_cycle(learned, cases[8])
        self.assertEqual(held["review"], "held")
        self.assertIsNone(held["next_task"])

    def test_claimed_progress_stays_unverified_until_evidence(self):
        queue = empty_queue()
        plan_watch([comment(1, block("TASK_REQUEST", task_id="flow"))], queue, [], NOW)
        plan_watch([comment(2, block("APPROVAL_REQUIRED", task_id="flow"))], queue, [], NOW)
        plan_watch([comment(3, block("IMPLEMENTING", task_id="flow"))], queue, [], NOW)
        row = next(item for item in queue["bridge_queue"] if item["task_id"] == "flow")
        self.assertEqual(row["claimed_state"], "IMPLEMENTING")
        self.assertEqual(row["state"], "IMPLEMENTING")
        self.assertEqual(row["verified_state"], "")

    def test_a_crash_during_approval_consume_keeps_the_saved_queue(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"

            def consume(queue):
                queue["used_approvals"].append("grant-1")
                queue["approval_bindings"].append({"digest": "grant-1", "task_id": "flow"})

            locked_update(path, consume)
            self.assertEqual(load_queue(path)["used_approvals"], ["grant-1"])

            def killed(queue):
                queue["used_approvals"].append("grant-2")
                raise RuntimeError("killed while consuming")

            with self.assertRaises(RuntimeError):
                locked_update(path, killed)
            restored = load_queue(path)
            self.assertEqual(restored["used_approvals"], ["grant-1"])
            self.assertEqual(restored["approval_bindings"], [{"digest": "grant-1", "task_id": "flow"}])
            self.assertFalse(path.with_suffix(".lock").exists())


def json_copy(document):
    import json
    return json.loads(json.dumps(document))


def subprocess_git(repo: Path) -> None:
    import subprocess
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    (repo / "note.txt").write_text("kept\n", encoding="utf-8")
    subprocess.run(["git", "add", "--", "note.txt"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "base"], cwd=repo, check=True, capture_output=True)


def subprocess_head(repo: Path) -> str:
    import subprocess
    completed = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True)
    return completed.stdout.strip()


if __name__ == "__main__":
    unittest.main()
