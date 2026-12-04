import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.development_executor import ACCOUNT_EVIDENCE, CURSOR_PROBE
from apf.development_relay import bind_approval, empty_queue, load_grants, load_queue, save_grants
from apf.development_watch import blocked_comment, receive_granted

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


class DevelopmentWatchTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
