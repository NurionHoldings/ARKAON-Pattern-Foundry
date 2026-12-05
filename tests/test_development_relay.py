import os
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.development_executor import run_task
from apf.development_ledger import advance
from apf.development_relay import discard_stale_lock_object
from apf.development_relay import (
    RelayError,
    bind_approval,
    grant,
    ingest,
    load_grants,
    load_queue,
    locked_update,
    parse_blocks,
    save_grants,
    save_queue,
    stop,
)

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
LATER = (NOW + timedelta(hours=2)).isoformat()


def local(body, comment_id, task_id="ledger-002", branch="feat/image-quality-guard"):
    approval = bind_approval(
        task_id=task_id,
        comment_id=comment_id,
        body=body,
        repository="NurionHoldings/ARKAON-Pattern-Foundry",
        branch=branch,
        expires_at=LATER,
    )
    grants = set()
    grant(grants, approval)
    return approval, grants


BODY = "\n".join((
    "state: REVIEW",
    "task_id: ledger-001",
    "repository: NurionHoldings/ARKAON-Pattern-Foundry",
    "cursor_auto_execute: false",
    "state: NEXT_TASK",
    "task_id: ledger-002",
    "repository: NurionHoldings/ARKAON-Pattern-Foundry",
    "branch: feat/image-quality-guard",
    "cursor_auto_execute: false",
    "powershell -Command Remove-Item C:\\",
))


def comment(comment_id=7408022645, body=BODY, author="NurionHoldings"):
    return {"id": comment_id, "author": author, "body": body}


class DevelopmentRelayTests(unittest.TestCase):
    def test_follow_up_is_normalized_and_a_repeat_does_nothing(self):
        blocks = parse_blocks(BODY)
        self.assertEqual([item["task_id"] for item in blocks], ["ledger-001", "ledger-002"])
        self.assertNotIn("powershell", json_text(blocks))
        queue = load_queue(Path("missing-relay-queue.json"))
        approval, grants = local(BODY, 7408022645)
        events = ingest([comment()], queue, approval=approval, now=NOW, grants=grants)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["task_id"], "ledger-002")
        self.assertEqual(events[0]["state"], "TASK_REQUEST")
        self.assertEqual(queue["history"][0]["task_id"], "ledger-001")
        self.assertEqual(queue["history"][0]["observed_state"], "REVIEW")
        accepted = advance(events[0], "TASK_ACCEPTED")
        self.assertEqual(accepted["state"], "TASK_ACCEPTED")
        again = ingest([comment()], queue, approval=approval, now=NOW, grants=grants)
        self.assertEqual(again, [])
        self.assertEqual(len(queue["tasks"]), 1)

    def test_restart_keeps_seen_comments(self):
        queue = load_queue(Path("missing-relay-queue.json"))
        approval, grants = local(BODY, 7408022645)
        ingest([comment()], queue, approval=approval, now=NOW, grants=grants)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            save_queue(path, queue)
            restored = load_queue(path)
        self.assertEqual(ingest([comment()], restored, approval=approval, now=NOW, grants=grants), [])
        self.assertIn("ledger-002", restored["tasks"])

    def test_rejects_unapproved_author_branch_agent_and_stop(self):
        queue = load_queue(Path("missing-relay-queue.json"))
        with self.assertRaises(RelayError):
            ingest([comment()], queue)
        approval, grants = local(BODY, 7408022645)
        ingest([comment(author="other-person")], queue, approval=approval, now=NOW, grants=grants)
        self.assertEqual(queue["failures"][-1]["reason"], "author is not allowed")
        main_branch = BODY.replace("feat/image-quality-guard", "main")
        main_approval, main_grants = local(main_branch, 2)
        ingest([comment(comment_id=2, body=main_branch)], queue, approval=main_approval, now=NOW, grants=main_grants)
        self.assertEqual(queue["failures"][-1]["reason"], "branch is not allowed")
        self.assertNotIn("ledger-002", queue["tasks"])
        agent = BODY.replace("cursor_auto_execute: false", "cursor_auto_execute: true")
        agent_approval, agent_grants = local(agent, 3)
        ingest([comment(comment_id=3, body=agent)], queue, approval=agent_approval, now=NOW, grants=agent_grants)
        self.assertIn("cannot start Cursor", queue["failures"][-1]["reason"])
        stop(queue)
        stop_approval, stop_grants = local(BODY, 4)
        ingest([comment(comment_id=4)], queue, approval=stop_approval, now=NOW, grants=stop_grants)
        self.assertEqual(queue["failures"][-1]["reason"], "emergency stop")
        source = Path(__file__).resolve().parents[1].joinpath("src", "apf", "development_relay.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("os.system", source)

    def test_local_approval_rejects_changes_and_reuse_without_trusting_role(self):
        now = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)
        later = (now + timedelta(hours=1)).isoformat()
        body = "\n".join((
            "state: TASK_REQUEST",
            "task_id: ledger-003",
            "repository: NurionHoldings/ARKAON-Pattern-Foundry",
            "branch: feat/image-quality-guard",
            "cursor_auto_execute: false",
            "role: operator",
        ))
        approval = bind_approval(
            task_id="ledger-003",
            comment_id=91,
            body=body,
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            expires_at=later,
        )
        queue = load_queue(Path("missing-relay-queue.json"))
        grants = set()
        grant(grants, approval)
        with self.assertRaises(RelayError):
            ingest([comment(91, body)], queue)
        forged = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(91, body)], forged, approval=approval, now=now, grants=set())
        self.assertEqual(forged["failures"][-1]["reason"], "approval is not in the local store")
        self.assertEqual(forged["seen_comments"], [])
        events = ingest([comment(91, body)], queue, approval=approval, now=now, grants=grants)
        self.assertEqual(events[0]["task_id"], "ledger-003")
        self.assertEqual(events[0]["role_label"], "operator")
        self.assertIs(events[0]["cursor_auto_execute"], False)
        replay = dict(queue)
        replay["seen_comments"] = []
        ingest([comment(91, body)], replay, approval=approval, now=now, grants=grants)
        self.assertEqual(replay["failures"][-1]["reason"], "approval already used")
        tampered = dict(approval)
        tampered["digest"] = "0" * 64
        changed = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(91, body)], changed, approval=tampered, now=now, grants=grants)
        self.assertEqual(changed["seen_comments"], [])
        self.assertEqual(changed["failures"][-1]["reason"], "approval changed")
        edited = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(91, body + "\nextra")], edited, approval=approval, now=now, grants=grants)
        self.assertEqual(edited["failures"][-1]["reason"], "approval body changed")
        stale = bind_approval(
            task_id="ledger-003", comment_id=91, body=body,
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            expires_at=(now - timedelta(minutes=1)).isoformat(),
        )
        expired = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(91, body)], expired, approval=stale, now=now, grants=set())
        self.assertEqual(expired["failures"][-1]["reason"], "approval expired")
        moved = bind_approval(
            task_id="ledger-004", comment_id=91, body=body,
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            expires_at=later,
        )
        other_task = load_queue(Path("missing-relay-queue.json"))
        moved_grants = set()
        grant(moved_grants, moved)
        ingest([comment(91, body)], other_task, approval=moved, now=now, grants=moved_grants)
        self.assertEqual(other_task["failures"][-1]["reason"], "approval task changed")
        self.assertNotIn("ledger-003", other_task["tasks"])
        outsider = load_queue(Path("missing-relay-queue.json"))
        outsider_approval, outsider_grants = local(body, 94, task_id="ledger-003")
        ingest([comment(94, body, author="other-person")], outsider, approval=outsider_approval, now=now, grants=outsider_grants)
        self.assertEqual(outsider["failures"][-1]["reason"], "author is not allowed")
        self.assertNotIn("ledger-003", outsider["tasks"])

    def test_empty_branch_and_duplicate_fields_are_rejected(self):
        missing = "\n".join((
            "state: TASK_REQUEST",
            "task_id: ledger-004",
            "repository: NurionHoldings/ARKAON-Pattern-Foundry",
            "cursor_auto_execute: false",
        ))
        approval, grants = local(missing, 11, task_id="ledger-004", branch="feat/image-quality-guard")
        queue = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(11, missing)], queue, approval=approval, now=NOW, grants=grants)
        self.assertEqual(queue["failures"][-1]["reason"], "branch is not allowed")
        self.assertNotIn("ledger-004", queue["tasks"])
        duplicated = missing + "\nbranch: feat/image-quality-guard\ntask_id: ledger-004"
        dup_approval, dup_grants = local(duplicated, 12, task_id="ledger-004")
        dup_queue = load_queue(Path("missing-relay-queue.json"))
        ingest([comment(12, duplicated)], dup_queue, approval=dup_approval, now=NOW, grants=dup_grants)
        self.assertEqual(dup_queue["failures"][-1]["reason"], "duplicate field")
        self.assertNotIn("ledger-004", dup_queue["tasks"])

    def test_locked_updates_keep_every_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"

            def add(item):
                def change(queue):
                    queue["history"].append({"comment_id": item, "task_id": "ledger-004", "observed_state": "REVIEW"})
                locked_update(path, change)

            threads = [threading.Thread(target=add, args=(item,)) for item in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(len(load_queue(path)["history"]), 8)
            self.assertFalse(path.with_suffix(".lock").exists())

    def test_grants_survive_restart_and_a_dead_lock_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            approval, grants = local(BODY, 7408022645)
            save_grants(root / "grants.json", [approval])
            restored = load_grants(root / "grants.json")
            self.assertEqual(restored[0]["digest"], approval["digest"])
            self.assertIn(approval["digest"], grants)
            lock = (root / "queue.json").with_suffix(".lock")
            lock.write_text("99999999\n", encoding="ascii")

            def remember(queue):
                queue["history"].append({"comment_id": 1, "task_id": "ledger-005", "observed_state": "REVIEW"})

            locked_update(root / "queue.json", remember)
            self.assertEqual(load_queue(root / "queue.json")["history"][0]["task_id"], "ledger-005")
            self.assertFalse(lock.exists())
            body = "\n".join((
                "state: TASK_REQUEST",
                "task_id: ledger-026",
                "repository: NurionHoldings/ARKAON-Pattern-Foundry",
                "branch: feat/image-quality-guard",
                "cursor_auto_execute: false",
            ))
            approval, grants = local(body, 91, task_id="ledger-026")
            queue = load_queue(root / "unused-reuse.json")
            ingest([comment(91, body)], queue, approval=approval, now=NOW, grants=grants)
            self.assertIn(approval["digest"], queue["used_approvals"])
            save_grants(root / "grants.json", [approval])
            save_queue(root / "queue.json", queue)
            (root / "body.txt").write_text(body, encoding="utf-8")
            probe = subprocess.run(
                [sys.executable, "-c", textwrap.dedent("""
                    import sys
                    from datetime import datetime
                    from pathlib import Path
                    sys.path.insert(0, sys.argv[1])
                    from apf.development_relay import grant, ingest, load_grants, load_queue
                    root = Path(sys.argv[2])
                    queue = load_queue(root / "queue.json")
                    queue["seen_comments"] = []
                    grants = set()
                    approvals = load_grants(root / "grants.json")
                    for item in approvals:
                        grant(grants, item)
                    body = (root / "body.txt").read_text(encoding="utf-8")
                    now = datetime.fromisoformat(sys.argv[3])
                    ingest([{"id": 91, "author": "NurionHoldings", "body": body}], queue, approval=approvals[0], now=now, grants=grants)
                    print(queue["failures"][-1]["reason"])
                """), str(Path(__file__).resolve().parents[1] / "src"), str(root), NOW.isoformat()],
                cwd=root,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"), "PYTHONIOENCODING": "utf-8"},
            )
            self.assertEqual(probe.stdout.strip(), "approval already used", probe.stderr)
            busy = (root / "other.json").with_suffix(".lock")
            busy.write_text(f"{os.getpid()}\n", encoding="ascii")
            with self.assertRaises(RelayError):
                locked_update(root / "other.json", remember)

    def test_stale_recovery_keeps_a_replacement_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            stale = Path(directory) / "queue.lock"
            stale.write_text("99999999\n", encoding="ascii")
            self.assertTrue(discard_stale_lock_object(stale))
            self.assertFalse(stale.exists())
            stale.write_text(f"{os.getpid()}\n", encoding="ascii")
            self.assertFalse(discard_stale_lock_object(stale))
            self.assertEqual(stale.read_text(encoding="ascii").strip(), str(os.getpid()))

    def test_mock_worker_reports_result_and_stop_without_cursor(self):
        body = "\n".join((
            "state: TASK_REQUEST",
            "task_id: ledger-004",
            "repository: NurionHoldings/ARKAON-Pattern-Foundry",
            "branch: feat/image-quality-guard",
            "cursor_auto_execute: false",
        ))
        approval, grants = local(body, 21, task_id="ledger-004")
        queue = load_queue(Path("missing-relay-queue.json"))
        events = ingest([comment(21, body)], queue, approval=approval, now=NOW, grants=grants)
        result = run_task(queue, events[0]["task_id"])
        self.assertEqual(result["status"], "result")
        self.assertFalse(result["cursor_called"])
        self.assertIn("cursor_auto_execute: false", result["comment"])
        self.assertNotIn("powershell", result["comment"])
        stop(queue)
        stopped = run_task(queue, events[0]["task_id"])
        self.assertEqual(stopped["status"], "stopped")
        self.assertFalse(stopped["cursor_called"])
        source = Path(__file__).resolve().parents[1].joinpath("src", "apf", "development_executor.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("os.system", source)


def json_text(blocks):
    return "\n".join(str(item) for item in blocks)


if __name__ == "__main__":
    unittest.main()
