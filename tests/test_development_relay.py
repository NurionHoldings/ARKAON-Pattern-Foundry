import tempfile
import unittest
from pathlib import Path

from apf.development_ledger import advance
from apf.development_relay import RelayError, ingest, load_queue, parse_blocks, save_queue, stop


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
        events = ingest([comment()], queue, operator_approved=True)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["task_id"], "ledger-002")
        self.assertEqual(events[0]["state"], "TASK_REQUEST")
        self.assertEqual(queue["history"][0]["task_id"], "ledger-001")
        self.assertEqual(queue["history"][0]["observed_state"], "REVIEW")
        accepted = advance(events[0], "TASK_ACCEPTED")
        self.assertEqual(accepted["state"], "TASK_ACCEPTED")
        again = ingest([comment()], queue, operator_approved=True)
        self.assertEqual(again, [])
        self.assertEqual(len(queue["tasks"]), 1)

    def test_restart_keeps_seen_comments(self):
        queue = load_queue(Path("missing-relay-queue.json"))
        ingest([comment()], queue, operator_approved=True)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            save_queue(path, queue)
            restored = load_queue(path)
        self.assertEqual(ingest([comment()], restored, operator_approved=True), [])
        self.assertIn("ledger-002", restored["tasks"])

    def test_rejects_unapproved_author_branch_agent_and_stop(self):
        queue = load_queue(Path("missing-relay-queue.json"))
        with self.assertRaises(RelayError):
            ingest([comment()], queue, operator_approved=False)
        ingest([comment(author="other-person")], queue, operator_approved=True)
        self.assertEqual(queue["failures"][-1]["reason"], "author is not allowed")
        main_branch = BODY.replace("feat/image-quality-guard", "main")
        ingest([comment(comment_id=2, body=main_branch)], queue, operator_approved=True)
        self.assertEqual(queue["failures"][-1]["reason"], "branch is not allowed")
        self.assertNotIn("ledger-002", queue["tasks"])
        agent = BODY.replace("cursor_auto_execute: false", "cursor_auto_execute: true")
        ingest([comment(comment_id=3, body=agent)], queue, operator_approved=True)
        self.assertIn("cannot start Cursor", queue["failures"][-1]["reason"])
        stop(queue)
        ingest([comment(comment_id=4)], queue, operator_approved=True)
        self.assertEqual(queue["failures"][-1]["reason"], "emergency stop")
        source = Path(__file__).resolve().parents[1].joinpath("src", "apf", "development_relay.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("os.system", source)


def json_text(blocks):
    return "\n".join(str(item) for item in blocks)


if __name__ == "__main__":
    unittest.main()
