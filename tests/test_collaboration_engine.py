import tempfile
import unittest
from pathlib import Path

from apf.collaboration_engine import (
    POLL_SECONDS,
    CollaborationError,
    accept_once,
    cursor_handoff,
    discover,
    launch,
    load_store,
    mock_cycle,
    open_request,
    record_experience,
    recurrence_blocked,
    resume,
    save_store,
    transition,
)
from apf.development_delegation import BILLING_BLOCK_VERIFIED

TRACKS = (
    ("requester-eternion", "ledger-017-foundry", "NurionHoldings/ARKAON-Pattern-Foundry", "feat/image-quality-guard"),
    ("requester-eternion", "ledger-017-studio", "NurionHoldings/ARKAON-Document-Studio", "feat/design-quality-v4"),
    ("requester-arkaon", "ledger-017-promo", "NurionHoldings/ARKAON-Promotion-Engine", "feat/promotion-network-v4"),
)


def request(task_id="ledger-017", comment_id=7430543321, requester="requester-eternion", **extra):
    body = dict(
        requester=requester,
        task_id=task_id,
        repository="NurionHoldings/ARKAON-Pattern-Foundry",
        branch="feat/image-quality-guard",
        comment_id=comment_id,
        objective="협업 순환을 모의로 검증한다",
    )
    body.update(extra)
    return open_request(**body)


class CollaborationEngineTests(unittest.TestCase):
    def test_roles_stay_separated_and_hold_flags_cannot_widen(self):
        self.assertFalse(BILLING_BLOCK_VERIFIED)
        document = request()
        with self.assertRaises(CollaborationError):
            transition(document, "TASK_ACCEPTED", actor="requester-eternion")
        accepted = transition(document, "TASK_ACCEPTED", actor="implementer")
        with self.assertRaises(CollaborationError):
            transition(accepted, "IMPLEMENTING", actor="auditor")
        widened = dict(document)
        widened["model_download_allowed"] = True
        with self.assertRaises(CollaborationError):
            transition(widened, "TASK_ACCEPTED", actor="implementer")

    def test_three_tracks_mock_cycle_without_calling_agent(self):
        store = {"experiences": [], "results": [], "seen": [], "tasks": {}}
        results = []
        for offset, (requester, task_id, repository, branch) in enumerate(TRACKS):
            document = request(
                task_id=task_id,
                comment_id=7430543321 + offset,
                requester=requester,
                repository=repository,
                branch=branch,
            )
            accept_once(store, document)
            results.append(mock_cycle(document, store))
        self.assertEqual([item["repository"] for item in results], [track[2] for track in TRACKS])
        self.assertTrue(all(item["cursor_called"] is False and item["execution"] == "mock" for item in results))
        self.assertEqual(results[0]["states"][-1], "NEXT_TASK")
        with self.assertRaises(CollaborationError):
            accept_once(store, request(task_id="ledger-017-foundry", comment_id=7430543321))

    def test_arkaon_finding_cannot_verify_itself_and_a_failure_does_not_recur(self):
        finding = discover(
            "가중치 다운로드 없이 추론하지 않는다",
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            comment_id=17,
        )
        self.assertEqual(finding["requester"], "requester-arkaon")
        self.assertFalse(finding["approved_by_requester"])
        with self.assertRaises(CollaborationError):
            transition(finding, "AUDIT_REVIEW", actor="requester-arkaon")
        store = {"experiences": [], "results": []}
        record_experience(store, signature="operator-approved-bypass", outcome="failure", lesson="flag is not a grant")
        prevented = mock_cycle(finding, store, failure_signature="operator-approved-bypass")
        self.assertEqual(prevented["execution"], "prevented")
        self.assertEqual(prevented["lesson"], "flag is not a grant")
        self.assertEqual(recurrence_blocked(store, "operator-approved-bypass"), "flag is not a grant")

    def test_intake_interval_is_five_minutes_and_restart_does_not_duplicate(self):
        self.assertEqual(POLL_SECONDS, 300)
        document = request()
        self.assertFalse(cursor_handoff(document)["ready"])
        with self.assertRaises(CollaborationError):
            launch(cursor_handoff(document))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cycle.json"
            saved = transition(transition(document, "TASK_ACCEPTED", actor="implementer"), "IMPLEMENTING", actor="implementer")
            save_store(path, {"tasks": {saved["task_id"]: saved}, "results": [], "seen": [], "experiences": []})
            first = resume(path, saved["task_id"])
            second = resume(path, saved["task_id"])
            self.assertEqual(first["state"], "TESTING")
            self.assertFalse(first["duplicated"])
            self.assertTrue(second["resumed"])
            self.assertEqual(len(load_store(path)["results"]), 1)

    def test_receive_watcher_stays_separate(self):
        source = Path(__file__).resolve().parents[1].joinpath("scripts", "development-watch.py").read_text(encoding="utf-8")
        self.assertNotIn("collaboration_engine", source)
        self.assertNotIn("agent -p", source)


if __name__ == "__main__":
    unittest.main()
