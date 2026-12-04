import unittest

from apf.development_ledger import LedgerError, advance, comment, validate


def task():
    return {
        "schema_version": "arkaon.development-ledger/1",
        "task_id": "ledger-001",
        "repository": "NurionHoldings/ARKAON-Pattern-Foundry",
        "state": "TASK_REQUEST",
        "main_merge_allowed": False,
        "production_deploy_allowed": False,
        "payment_allowed": False,
        "external_post_allowed": False,
        "model_download_allowed": False,
        "cursor_auto_execute": False,
    }


class DevelopmentLedgerTests(unittest.TestCase):
    def test_request_can_be_accepted_and_reported_without_starting_cursor(self):
        accepted = advance(task(), "TASK_ACCEPTED")
        self.assertEqual(accepted["state"], "TASK_ACCEPTED")
        self.assertIn("cursor_auto_execute: false", comment(accepted, "접수만 기록한다."))
        with self.assertRaises(LedgerError):
            advance(accepted, "REVIEW_REQUEST")

    def test_forbidden_action_and_unknown_repository_are_rejected(self):
        paid = task()
        paid["payment_allowed"] = True
        with self.assertRaises(LedgerError):
            validate(paid)
        other = task()
        other["repository"] = "NurionHoldings/topgunkorea-preview"
        with self.assertRaises(LedgerError):
            validate(other)
        automatic = task()
        automatic["cursor_auto_execute"] = True
        with self.assertRaises(LedgerError):
            validate(automatic)


if __name__ == "__main__":
    unittest.main()
