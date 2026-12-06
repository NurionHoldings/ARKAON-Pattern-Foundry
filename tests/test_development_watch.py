import importlib.util
import os
import subprocess
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from apf.collaboration_bridge import register_posted_reply
from apf.development_executor import ACCOUNT_EVIDENCE, CURSOR_PROBE
from apf.development_relay import bind_approval, empty_queue, load_grants, load_queue, save_grants
from apf.development_watch import (
    blocked_comment,
    claim_single_instance,
    plan_watch,
    receive_granted,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
BODY = "\n".join((
    "state: TASK_REQUEST",
    "task_id: ledger-005",
    "repository: NurionHoldings/ARKAON-Pattern-Foundry",
    "branch: feat/image-quality-guard",
    "cursor_auto_execute: false",
))


def approval():
    return bind_approval(
        task_id="ledger-005",
        comment_id=31,
        body=BODY,
        repository="NurionHoldings/ARKAON-Pattern-Foundry",
        branch="feat/image-quality-guard",
        expires_at=(NOW + timedelta(hours=2)).isoformat(),
    )


def load_watch_script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "development-watch.py"
    spec = importlib.util.spec_from_file_location("watch_for_test", path)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    return script


class DevelopmentWatchTests(unittest.TestCase):
    def test_receive_schedule_defaults_to_five_minutes(self):
        script = load_watch_script()
        with patch.dict(os.environ, {"ARKAON_WATCH_POLL_SECONDS": ""}):
            self.assertEqual(script.poll_seconds([]), 300)
            self.assertEqual(script.poll_seconds(["--poll", "5"]), 5)

    def test_next_task_is_received_after_a_transient_github_failure(self):
        script = load_watch_script()
        next_task = {
            "id": 31,
            "author": "other-requester",
            "body": BODY.replace("TASK_REQUEST", "NEXT_TASK"),
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script.poll(root, comments=[])
            with (
                patch.object(script, "fetch_comments", side_effect=[
                    script.GitHubReadError("read timed out"), [next_task],
                ]) as fetch,
                patch.object(script, "wait_for_stop", side_effect=[False, True]) as wait,
                patch.object(script, "publish") as publish,
                patch("builtins.print"),
            ):
                script.run_receive_loop(
                    root, interval=300, once=False, comments=None, publish_enabled=False,
                    code_sha="",
                )
            queue = load_queue(root / "queue.json")
            self.assertEqual(fetch.call_count, 2)
            self.assertEqual([call.args for call in wait.call_args_list], [(root, 300)] * 2)
            publish.assert_not_called()
            self.assertEqual([item["source_comment_id"] for item in queue["outbox"]], [31])
            self.assertIn("execution: waiting", queue["outbox"][0]["body"])
            self.assertEqual(queue["used_approvals"], [])
            self.assertEqual(queue["tasks"], {})

    def test_a_failed_github_read_is_not_reported_as_empty_success(self):
        script = load_watch_script()
        expired = subprocess.TimeoutExpired(["gh"], 30, stderr=b"private diagnostics")
        with patch.object(script.subprocess, "run", side_effect=expired):
            with self.assertRaisesRegex(script.GitHubReadError, "^GitHub comment read failed$"):
                script.fetch_comments()

    def test_only_a_persisted_grant_is_received_and_the_status_is_blocked(self):
        granted = approval()
        queue = empty_queue()
        comment = {"id": 31, "author": "NurionHoldings", "body": BODY}
        other = {"id": 32, "author": "NurionHoldings", "body": BODY.replace("ledger-005", "ledger-006")}
        missed = receive_granted([comment, other], queue, [], NOW)
        self.assertEqual(missed, [])
        self.assertEqual(queue["seen_comments"], [])
        events = receive_granted([comment, other], queue, [granted], NOW)
        self.assertEqual(events[0]["task_id"], "ledger-005")
        self.assertNotIn("ledger-006", queue["tasks"])
        self.assertEqual(queue["seen_comments"], [31])
        text = blocked_comment(events[0])
        self.assertIn("execution: blocked", text)
        self.assertIn("cursor_auto_execute: false", text)
        self.assertIn("모의 결과는 이 작업의 완료가 아니다.", text)
        source = Path(__file__).resolve().parents[1].joinpath("scripts", "development-watch.py").read_text(encoding="utf-8")
        self.assertNotIn("os.system", source)
        self.assertNotIn("shell=True", source)
        self.assertNotIn("agent -p", source)

    def test_saved_grant_is_what_the_watcher_reads(self):
        granted = approval()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "grants.json"
            save_grants(path, [granted])
            queue = load_queue(Path(directory) / "missing.json")
            events = receive_granted(
                [{"id": 31, "author": "NurionHoldings", "body": BODY}],
                queue,
                load_grants(path),
                NOW,
            )
        self.assertEqual(events[0]["task_id"], "ledger-005")

    def test_confirmed_plan_still_cannot_launch_the_cli(self):
        self.assertEqual(ACCOUNT_EVIDENCE["plan"], "Pro+")
        self.assertEqual(ACCOUNT_EVIDENCE["price_usd_monthly"], 60)
        self.assertEqual(ACCOUNT_EVIDENCE["cursor_models_remaining_percent"], 32)
        self.assertEqual(ACCOUNT_EVIDENCE["other_models_remaining_percent"], 95)
        self.assertEqual(ACCOUNT_EVIDENCE["on_demand_spending"], "disabled")
        self.assertTrue(ACCOUNT_EVIDENCE["same_account_linked"])
        self.assertEqual(ACCOUNT_EVIDENCE["cli_subscription_tier"], "Pro+")
        self.assertTrue(ACCOUNT_EVIDENCE["headless_flag_present"])
        self.assertFalse(ACCOUNT_EVIDENCE["headless_permission_confirmed"])
        self.assertFalse(ACCOUNT_EVIDENCE["call_allowed"])
        self.assertFalse(CURSOR_PROBE["call_allowed"])
        self.assertTrue(CURSOR_PROBE["install_performed"])
        self.assertEqual(CURSOR_PROBE["official_cli_version"], "2026.12.02-8b70b6c")
        source = Path(__file__).resolve().parents[1].joinpath("scripts", "development-watch.py").read_text(encoding="utf-8")
        self.assertNotIn("--force", source)
        self.assertNotIn("irm ", source)

    def test_new_unapproved_comment_waits_without_consuming_approval(self):
        queue = empty_queue()
        old = {"id": 10, "author": "NurionHoldings", "body": BODY}
        self.assertEqual(plan_watch([old], queue, [], NOW), [])
        self.assertEqual(queue["watermark"], 10)
        self.assertEqual(queue["seen_comments"], [])
        fresh = {"id": 11, "author": "NurionHoldings", "body": BODY.replace("ledger-005", "ledger-011-receive-probe")}
        actions = plan_watch([old, fresh], queue, [], NOW)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["kind"], "waiting")
        self.assertIn("source_comment_id: 11", actions[0]["body"])
        self.assertIn("승인 파일은 만들지 않았고", actions[0]["body"])
        self.assertEqual(queue["seen_comments"], [])
        self.assertEqual(queue["waiting_comments"], [])
        returned = {"id": 12, "author": "NurionHoldings", "body": actions[0]["body"]}
        register_posted_reply(queue, reply_id=12, source_comment_id=11, task_id="ledger-011-receive-probe", kind="waiting")
        again = plan_watch([old, fresh, returned], queue, [], NOW)
        self.assertEqual(again, [])
        self.assertEqual(queue["waiting_comments"], [11])
        self.assertEqual(queue["seen_comments"], [])

    def test_existing_return_is_recovered_without_a_second_post(self):
        granted = approval()
        queue = empty_queue()
        comment = {"id": 31, "author": "NurionHoldings", "body": BODY}
        first = plan_watch([comment], queue, [granted], NOW)
        self.assertEqual(first[0]["kind"], "blocked")
        self.assertFalse(queue["tasks"]["ledger-005"].get("reported"))
        returned = {"id": 80, "author": "NurionHoldings", "body": first[0]["body"]}
        register_posted_reply(
            queue,
            reply_id=80,
            source_comment_id=first[0]["source_comment_id"],
            task_id="ledger-005",
            kind="blocked",
        )
        second = plan_watch([comment, returned], queue, [granted], NOW)
        self.assertEqual(second, [])
        self.assertTrue(queue["tasks"]["ledger-005"]["reported"])
        self.assertEqual(queue["tasks"]["ledger-005"]["result_comment_id"], 80)
        self.assertEqual(queue["used_approvals"].count(granted["digest"]), 1)

    def test_receive_only_ignores_valid_grants_and_existing_tasks(self):
        granted = approval()
        queue = empty_queue()
        comment = {"id": 31, "author": "NurionHoldings", "body": BODY}
        plan_watch([], queue, [], NOW, receive_only=True)
        actions = plan_watch([comment], queue, [granted], NOW, receive_only=True)
        self.assertEqual([item["kind"] for item in actions], ["waiting"])
        self.assertEqual(queue["seen_comments"], [])
        self.assertEqual(queue["used_approvals"], [])
        self.assertEqual(queue["tasks"], {})
        receive_granted([comment], queue, [granted], NOW)
        before = list(queue["used_approvals"])
        actions = plan_watch([comment], queue, [granted], NOW, receive_only=True)
        self.assertEqual(actions, [])
        self.assertEqual(queue["used_approvals"], before)
        self.assertFalse(queue["tasks"]["ledger-005"].get("reported"))

    def test_live_pid_keeps_the_single_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "watcher.pid"
            self.assertTrue(claim_single_instance(path, 10, lambda pid: False))
            self.assertFalse(claim_single_instance(path, 11, lambda pid: pid == 10))
            self.assertTrue(claim_single_instance(path, 12, lambda pid: False))
            self.assertEqual(path.read_text(encoding="ascii").strip(), "12")


if __name__ == "__main__":
    unittest.main()
