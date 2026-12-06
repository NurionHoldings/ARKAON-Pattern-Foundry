import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.development_control import (
    analyze_stall,
    classify_activity,
    control_status,
    cursor_running,
    handoff_interface,
    linux_trial_plan,
    mock_handoff,
    prepare_replacement,
    status_document,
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


if __name__ == "__main__":
    unittest.main()
