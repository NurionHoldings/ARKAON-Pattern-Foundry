import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from apf.collaboration_engine import (
    POLL_SECONDS,
    CollaborationError,
    CONTINUE_INCIDENT,
    accept_once,
    accept_stored,
    act,
    assess_evidence,
    authenticate,
    cursor_handoff,
    discover,
    launch,
    load_store,
    mock_cycle,
    open_request,
    record_experience,
    recurrence_blocked,
    incident_applies,
    install_trusted_roster,
    learning_report,
    register_from_comment,
    register_member,
    require_trusted_roster,
    resume,
    reuse_lesson,
    review_tests,
    save_store,
    standard_roster,
    verify_commit_evidence,
)
from apf.development_delegation import BILLING_BLOCK_VERIFIED

TRACKS = (
    ("eternion", "eternion-local", "ledger-017-foundry", "NurionHoldings/ARKAON-Pattern-Foundry", "feat/image-quality-guard"),
    ("eternion", "eternion-local", "ledger-017-studio", "NurionHoldings/ARKAON-Document-Studio", "feat/design-quality-v4"),
    ("arkaon", "arkaon-local", "ledger-017-promo", "NurionHoldings/ARKAON-Promotion-Engine", "feat/promotion-network-v4"),
)
FAILURE = {
    "cause": "operator_approved was treated as a grant",
    "conditions": "the flag is true and no local grant is stored",
    "resolution": "flag is not a grant",
    "scope": "NurionHoldings/ARKAON-Pattern-Foundry",
    "counterexample": "a 64 character digest present in the local grant store",
    "prevention_test": "test_operator_approved_flag_cannot_bypass_the_grant",
}


def request(roster=None, task_id="ledger-018", comment_id=18, identity_id="eternion", secret="eternion-local", **extra):
    roster = standard_roster() if roster is None else roster
    body = dict(
        roster=roster,
        identity_id=identity_id,
        secret=secret,
        task_id=task_id,
        repository="NurionHoldings/ARKAON-Pattern-Foundry",
        branch="feat/image-quality-guard",
        comment_id=comment_id,
        objective="협업 순환을 모의로 검증한다",
    )
    body.update(extra)
    return open_request(**body)


class CollaborationEngineTests(unittest.TestCase):
    def test_identity_is_authenticated_and_cannot_hold_two_roles(self):
        self.assertFalse(BILLING_BLOCK_VERIFIED)
        roster = standard_roster()
        with self.assertRaises(CollaborationError):
            register_from_comment("role: auditor")
        with self.assertRaises(CollaborationError):
            register_member(roster, "eternion", "auditor", "other-secret")
        with self.assertRaises(CollaborationError):
            authenticate(roster, "eternion", "wrong")
        document = request(roster)
        with self.assertRaises(CollaborationError):
            act(document, "TASK_ACCEPTED", roster=roster, identity_id="eternion", secret="eternion-local")
        accepted = act(document, "TASK_ACCEPTED", roster=roster, identity_id="worker", secret="worker-local")
        with self.assertRaises(CollaborationError):
            act(accepted, "AUDIT_REVIEW", roster=roster, identity_id="worker", secret="worker-local")
        widened = dict(document)
        widened["model_download_allowed"] = True
        with self.assertRaises(CollaborationError):
            act(widened, "TASK_ACCEPTED", roster=roster, identity_id="worker", secret="worker-local")

    def test_same_task_number_cannot_cross_repositories_or_overwrite(self):
        roster = standard_roster()
        store = {"experiences": [], "results": [], "seen": [], "tasks": {}}
        first = request(roster, task_id="shared-number", repository="NurionHoldings/ARKAON-Pattern-Foundry", branch="feat/image-quality-guard")
        second = request(
            roster,
            task_id="shared-number",
            comment_id=19,
            repository="NurionHoldings/ARKAON-Document-Studio",
            branch="feat/design-quality-v4",
            objective="스튜디오 작업을 따로 보관한다",
        )
        accept_once(store, first)
        accept_once(store, second)
        self.assertEqual(len(store["tasks"]), 2)
        with self.assertRaises(CollaborationError):
            accept_once(store, request(roster, task_id="shared-number", objective="다른 목적으로 덮어쓴다"))

    def test_concurrent_intake_keeps_every_repository_task(self):
        roster = standard_roster()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cycle.json"
            documents = [
                request(roster, task_id=f"parallel-{item}", comment_id=100 + item, objective=f"동시 접수 {item}")
                for item in range(8)
            ]
            errors = []

            def intake(document):
                try:
                    accept_stored(path, document)
                except CollaborationError as error:
                    errors.append(str(error))

            threads = [threading.Thread(target=intake, args=(document,)) for document in documents]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(len(load_store(path)["tasks"]), 8)

    def test_restarts_reach_one_final_result(self):
        roster = standard_roster()
        document = act(
            act(request(roster), "TASK_ACCEPTED", roster=roster, identity_id="worker", secret="worker-local"),
            "IMPLEMENTING",
            roster=roster,
            identity_id="worker",
            secret="worker-local",
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cycle.json"
            save_store(path, {"tasks": {f"{document['repository']}|{document['task_id']}": document}, "results": [], "recoveries": [], "roster": roster})
            with self.assertRaises(CollaborationError):
                resume(path, document["task_id"], roster=roster, identity_id="worker", secret="wrong")
            with self.assertRaises(CollaborationError):
                resume(path, document["task_id"], roster=roster, identity_id="auditor", secret="auditor-local")
            seen = []
            for _ in range(8):
                current = next(item for item in load_store(path)["tasks"].values() if item["task_id"] == document["task_id"])
                identity_id, secret = ("auditor", "auditor-local") if current["state"] in {"REVIEW_REQUEST", "AUDIT_REVIEW"} else ("worker", "worker-local")
                seen.append(resume(path, document["task_id"], roster=roster, identity_id=identity_id, secret=secret))
                if seen[-1].get("final"):
                    break
            self.assertEqual(seen[-1]["state"], "NEXT_TASK")
            self.assertEqual(len(load_store(path)["results"]), 1)
            self.assertGreaterEqual(len(load_store(path)["recoveries"]), 1)
            self.assertTrue(all(item["final"] is False for item in load_store(path)["recoveries"]))
            again = resume(path, document["task_id"], roster=roster, identity_id="auditor", secret="auditor-local")
            self.assertTrue(again["resumed"])
            self.assertEqual(len(load_store(path)["results"]), 1)

    def test_failure_dna_blocks_recurrence_and_fix_request_can_be_reverified(self):
        roster = standard_roster()
        finding = discover(
            "가중치 다운로드 없이 추론하지 않는다",
            roster=roster,
            identity_id="arkaon",
            secret="arkaon-local",
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            comment_id=17,
        )
        self.assertEqual(finding["requester"], "requester-arkaon")
        store = {"experiences": [], "results": []}
        with self.assertRaises(CollaborationError):
            record_experience(store, signature="operator-approved-bypass", outcome="failure", lesson="flag is not a grant")
        record_experience(store, signature="operator-approved-bypass", outcome="failure", **FAILURE)
        prevented = mock_cycle(finding, store, roster=roster, failure_signature="operator-approved-bypass")
        self.assertEqual(prevented["execution"], "prevented")
        self.assertEqual(prevented["delivery"], "mock")
        self.assertEqual(recurrence_blocked(store, "operator-approved-bypass"), "flag is not a grant")
        current = finding
        for state in ("TASK_ACCEPTED", "IMPLEMENTING", "TESTING", "REVIEW_REQUEST"):
            current = act(current, state, roster=roster, identity_id="worker", secret="worker-local")
        failed = review_tests(current, roster=roster, identity_id="auditor", secret="auditor-local", passed=False)
        self.assertEqual(failed["state"], "FIX_REQUEST")
        current = failed
        for state in ("IMPLEMENTING", "TESTING", "REVIEW_REQUEST"):
            current = act(current, state, roster=roster, identity_id="worker", secret="worker-local")
        evidence = assess_evidence({
            "commit_sha": "500db53d52b846f2f9671c4ca133b2f5e99d3683",
            "files": ["src/apf/collaboration_engine.py"],
            "test_result": "passed",
            "artifact_sha256": "a" * 64,
            "observed": "fixture",
            "engine": "mock",
        })
        self.assertEqual(evidence["delivery"], "mock")
        with self.assertRaises(CollaborationError):
            assess_evidence({**evidence, "engine": "mock", "delivery": "real", "observed": "fixture"})
        closed = review_tests(current, roster=roster, identity_id="auditor", secret="auditor-local", passed=True, evidence={
            "commit_sha": "500db53d52b846f2f9671c4ca133b2f5e99d3683",
            "files": ["src/apf/collaboration_engine.py"],
            "test_result": "passed",
            "artifact_sha256": "a" * 64,
            "observed": "fixture",
        })
        self.assertEqual(closed["state"], "NEXT_TASK")
        self.assertEqual(closed["delivery"], "mock")

    def test_three_tracks_mock_cycle_without_calling_agent(self):
        roster = standard_roster()
        store = {"experiences": [], "results": [], "seen": [], "tasks": {}}
        results = []
        for offset, (identity_id, secret, task_id, repository, branch) in enumerate(TRACKS):
            document = request(
                roster,
                identity_id=identity_id,
                secret=secret,
                task_id=task_id,
                comment_id=7430543321 + offset,
                repository=repository,
                branch=branch,
            )
            accept_once(store, document)
            results.append(mock_cycle(document, store, roster=roster))
        self.assertEqual([item["repository"] for item in results], [track[3] for track in TRACKS])
        self.assertTrue(all(item["cursor_called"] is False and item["execution"] == "mock" and item["delivery"] == "mock" for item in results))
        self.assertEqual(POLL_SECONDS, 300)
        self.assertFalse(cursor_handoff(request(roster))["ready"])
        with self.assertRaises(CollaborationError):
            launch(cursor_handoff(request(roster)))
        source = Path(__file__).resolve().parents[1].joinpath("scripts", "development-watch.py").read_text(encoding="utf-8")
        self.assertNotIn("collaboration_engine", source)
        self.assertNotIn("agent -p", source)

    def test_unrelated_work_incident_and_git_evidence_are_not_strings(self):
        store = {"experiences": []}
        record_experience(store, outcome="failure", **CONTINUE_INCIDENT)
        self.assertEqual(
            incident_applies(store, CONTINUE_INCIDENT["signature"], conditions=CONTINUE_INCIDENT["conditions"], scope=CONTINUE_INCIDENT["scope"]),
            CONTINUE_INCIDENT["resolution"],
        )
        self.assertIsNone(incident_applies(store, CONTINUE_INCIDENT["signature"], conditions="other", scope=CONTINUE_INCIDENT["scope"]))
        claimed = assess_evidence({
            "commit_sha": "500db53d52b846f2f9671c4ca133b2f5e99d3683",
            "files": ["src/apf/collaboration_engine.py"],
            "test_result": "passed",
            "artifact_sha256": "a" * 64,
            "observed": "git",
            "engine": "git",
        })
        self.assertEqual(claimed["delivery"], "mock")
        self.assertFalse(claimed["verified"])
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
            target = repo / "note.txt"
            target.write_text("kept\n", encoding="utf-8")
            subprocess.run(["git", "add", "--", "note.txt"], cwd=repo, check=True, capture_output=True)
            subprocess.run(
                ["git", "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "base"],
                cwd=repo, check=True, capture_output=True,
            )
            sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()
            verified = verify_commit_evidence(repo, commit_sha=sha, files=["note.txt"])
            self.assertEqual(verified["delivery"], "real")
            self.assertTrue(verified["verified"])
            with self.assertRaises(CollaborationError):
                verify_commit_evidence(repo, commit_sha="a" * 40, files=["note.txt"])

    def test_fixture_roster_is_not_authentication_and_one_lesson_transfers(self):
        with self.assertRaises(CollaborationError):
            require_trusted_roster(standard_roster())
        with tempfile.TemporaryDirectory() as directory:
            roster = {"__meta__": {"source": "operator-local"}}
            register_member(roster, "worker", "implementer", "worker-local")
            installed = install_trusted_roster(Path(directory) / "roster.json", roster)
            self.assertEqual(installed["source"], "operator-local")
            self.assertNotIn("worker-local", Path(directory).joinpath("roster.json").read_text(encoding="utf-8"))
        store = {"experiences": []}
        record_experience(store, outcome="failure", **CONTINUE_INCIDENT)
        reused = reuse_lesson(
            store,
            signature=CONTINUE_INCIDENT["signature"],
            conditions=CONTINUE_INCIDENT["conditions"],
            scope=CONTINUE_INCIDENT["scope"],
            action="external-test-command",
            project="NurionHoldings/ARKAON-Promotion-Engine",
        )
        self.assertTrue(reused["prevented"])
        self.assertEqual(reused["delivery"], "decision")
        self.assertFalse(reused["cursor_called"])
        counterexample = reuse_lesson(
            store,
            signature=CONTINUE_INCIDENT["signature"],
            conditions=CONTINUE_INCIDENT["conditions"],
            scope=CONTINUE_INCIDENT["scope"],
            action="fixed-profile",
            project="NurionHoldings/ARKAON-Document-Studio",
        )
        self.assertFalse(counterexample["prevented"])
        self.assertEqual(counterexample["execution"], "counterexample")
        other_scope = reuse_lesson(
            store,
            signature=CONTINUE_INCIDENT["signature"],
            conditions=CONTINUE_INCIDENT["conditions"],
            scope="live homepage",
            action="external-test-command",
            project="NurionHoldings/ARKAON-Pattern-Foundry",
        )
        self.assertEqual(other_scope["execution"], "not-applicable")
        report = learning_report(reused=reused["prevented"])
        self.assertEqual(report["reused_on_another_project"], "one-case")
        self.assertEqual(report["judgment_accuracy"], "unverified")
        self.assertEqual(report["design_quality"], "unverified")
        self.assertEqual(report["autonomous_development"], "blocked")


if __name__ == "__main__":
    unittest.main()
