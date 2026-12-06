import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.development_control import (
    agent_readiness,
    analyze_stall,
    assemble_control,
    classify_activity,
    control_status,
    cursor_running,
    guard_repeat,
    handoff_interface,
    linux_trial_plan,
    mock_handoff,
    observe_processes,
    prepare_cutover,
    prepare_replacement,
    status_document,
    watcher_code_version,
    watch_timeline,
)
from apf.development_relay import empty_queue

NOW = datetime(2026, 12, 6, 2, 0, tzinfo=timezone.utc)


class DevelopmentControlTests(unittest.TestCase):
    def test_process_response_and_progress_stay_separate(self):
        observed = cursor_running(["Cursor.exe", "python.exe"])
        self.assertTrue(observed["cursor_process_running"])
        self.assertFalse(observed["cursor_called"])
        idle = cursor_running(["python.exe"])
        self.assertFalse(idle["cursor_process_running"])
        queue = empty_queue()
        queue["bridge_queue"].append({"task_id": "one", "claimed_state": "IMPLEMENTING", "verified_state": "", "cursor_called": False})
        activity = classify_activity(queue)
        self.assertEqual(activity["claimed"], ["IMPLEMENTING"])
        self.assertEqual(activity["verified"], [""])
        self.assertFalse(activity["cursor_called"])
        interface = handoff_interface()
        self.assertEqual(interface["command"], "agent")
        self.assertFalse(interface["call_allowed"])
        self.assertFalse(interface["headless_permission_confirmed"])

    def test_status_page_lists_stalls_without_starting_work(self):
        queue = empty_queue()
        queue["failures"].append({"comment_id": 1, "reason": "source comment was not observed"})
        queue["bridge_pending"].append({"source_comment_id": 2, "task_id": "one"})
        report = control_status(queue, image_names=[])
        self.assertTrue(report["readonly"])
        self.assertFalse(report["restart_performed"])
        self.assertEqual(report["stall"]["failures"], 1)
        self.assertEqual(report["stall"]["pending_replies"], 1)
        page = status_document(report)
        self.assertIn("개발 관제", page)
        self.assertIn("미전달 응답: 1", page)
        self.assertIn("호출 허용: false", page)
        stall = analyze_stall(queue)
        self.assertEqual(stall["failures"], 1)

    def test_mock_handoff_and_replacement_do_not_run(self):
        item = {
            "task_id": "shown",
            "source_comment_id": 1,
            "repository": "NurionHoldings/ARKAON-Pattern-Foundry",
            "branch": "feat/image-quality-guard",
            "base_sha": "f202864a5e714270d225bfe387e7f3d925463ff3",
            "allowed_scope": "src/apf/development_control.py",
            "reasons": [],
        }
        approval = {
            "task_id": item["task_id"],
            "repository": item["repository"],
            "branch": item["branch"],
            "base_sha": item["base_sha"],
            "allowed_scope": item["allowed_scope"],
            "expires_at": (NOW + timedelta(hours=1)).isoformat(),
        }
        result = mock_handoff(item, approval, NOW)
        self.assertEqual(result["execution"], "mock")
        self.assertFalse(result["cursor_called"])
        self.assertFalse(result["interface"]["call_allowed"])
        plan = linux_trial_plan()
        self.assertFalse(plan["executed_here"])
        self.assertFalse(plan["os_policy_changed"])
        self.assertFalse(plan["foundry"]["pull_request_opened"])
        self.assertEqual(plan["promotion_engine"]["evidence_run"], 47600119706)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "development-watch.py"
            script.write_text("print('watch')\n", encoding="utf-8")
            queue = root / "queue.json"
            queue.write_text("{}", encoding="utf-8")
            replacement = prepare_replacement(pid=22348, script=script, queue_path=queue, backup_path=root / "backup" / "queue.json")
        self.assertFalse(replacement["restart_performed"])
        self.assertFalse(replacement["cursor_called"])
        self.assertIn("leave the running watcher untouched", replacement["steps"])

    def test_live_observations_keep_the_process_and_block_a_repeat(self):
        now = datetime(2026, 12, 6, 3, 2, tzinfo=timezone.utc)
        records = [
            {"pid": 31636, "name": "Cursor.exe", "path": r"C:\cursor\Cursor.exe", "started_at": "2026-12-04T01:52:34+00:00", "command": ""},
            {"pid": 22348, "name": "python.exe", "path": r"C:\Python\python.exe", "started_at": "2026-12-05T02:46:42+00:00", "command": "python development-watch.py --state C:\\ARKAON\\development-watch-receive --poll 300"},
            {"pid": 99, "name": "python.exe", "path": r"C:\Python\python.exe", "started_at": "2026-12-06T03:07:26+00:00", "command": "python -c \"development-watch.py --state x\""},
        ]
        host = observe_processes(records, observed_at=now.isoformat(), source="test-snapshot")
        self.assertTrue(host["ide_running"])
        self.assertFalse(host["development_process_observed"])
        self.assertEqual([item["pid"] for item in host["watchers"]], [22348])
        self.assertNotIn("token", host["watchers"][0]["command"])
        code = watcher_code_version(
            started_at="2026-12-05T02:46:42+00:00",
            module_mtime="2026-12-06T02:50:00+00:00",
            queue_keys=["tasks", "waiting_comments"],
            script_sha256="a" * 64,
            head_sha="b7e86911f904d4cd96ff839452c2c6fb7b1afba6",
        )
        self.assertFalse(code["running_matches_disk"])
        queue = empty_queue()
        queue["waiting_comments"] = [7449939558]
        events = [
            {"id": 7449939558, "role": "request", "created_at": "2026-12-06T02:26:30+00:00"},
            {"id": 7450000407, "role": "response", "created_at": "2026-12-06T02:31:20+00:00"},
            {"id": 7450381106, "role": "review", "created_at": "2026-12-06T03:01:53+00:00"},
        ]
        timeline = watch_timeline(queue, events, now=now, watcher_alive=True, queue_written_at="2026-12-06T03:01:27+00:00")
        self.assertEqual(timeline["cause"], "approval-wait")
        self.assertEqual(timeline["last_response_id"], 7450000407)
        self.assertEqual(timeline["retry_count"], 0)
        self.assertGreater(timeline["waits"][0]["wait_seconds"], 0)
        self.assertFalse(guard_repeat(queue, 7449939558)["post"])
        dead = watch_timeline(queue, events, now=now, watcher_alive=False)
        self.assertEqual(dead["cause"], "system-fault")
        readiness = agent_readiness(version="2026.12.02-8b70b6c", installed=True, approval_mode="not-opened", billing_block_verified=False, headless_permission_confirmed=False)
        self.assertFalse(readiness["launch_performed"])
        report = assemble_control(queue=queue, records=records, events=events, now=now, readiness=readiness, source="test-snapshot", code=code, queue_written_at=timeline["queue_written_at"])
        page = status_document(report)
        self.assertIn("에테르니언", page)
        self.assertIn("아르카온", page)
        self.assertIn("승인 대기", page)
        self.assertIn("approval-wait", page)
        self.assertIn("호출 허용: false", page)
        self.assertFalse(report["restart_performed"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "development-watch.py"
            script.write_text("print('watch')\n", encoding="utf-8")
            queue_path = root / "queue.json"
            queue_path.write_text('{"kept": true}', encoding="utf-8")
            cutover = prepare_cutover(
                pid=22348,
                script=script,
                queue_path=queue_path,
                backup_dir=root / "backup",
                command="python development-watch.py --poll 300",
                head_sha="b7e86911f904d4cd96ff839452c2c6fb7b1afba6",
            )
            self.assertFalse(cutover["restart_performed"])
            self.assertFalse(cutover["trial_ready"])
            self.assertEqual(queue_path.read_text(encoding="utf-8"), '{"kept": true}')
            self.assertEqual((root / "backup" / "queue.json").read_text(encoding="utf-8"), '{"kept": true}')
            self.assertEqual(len(cutover["queue_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
