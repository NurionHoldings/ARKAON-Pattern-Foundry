import base64
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from apf.development_control import exchange_watcher, included_usage_gate
from apf.supervisor_activation import (
    MODELS,
    ORIGIN,
    POOL,
    RP_ID,
    ActivationDenied,
    PilotJournal,
    build_scope,
    challenge,
    console_page,
    revocation_challenge,
    result_payload,
)


NOW = datetime(2026, 12, 6, 5, 9, tzinfo=timezone.utc)
STARTED = "2026-12-05T02:46:42+00:00"
HEAD = "a" * 40
TASKS = ("b" * 64, "c" * 64)


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class OwnerActivationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pilot.sqlite3"
        self.owner_key = ec.generate_private_key(ec.SECP256R1())
        self.verifier_key = ed25519.Ed25519PrivateKey.generate()
        self.credential_id = b"fixture owner key"
        self.journal = self.open_journal()
        self.scope = build_scope(
            model=MODELS[0], head=HEAD, pid=4242, started_at=STARTED,
            expires_at=(NOW + timedelta(minutes=10)).isoformat(),
            paths=("src/apf/development_control.py",), task_digests=TASKS,
        )

    def open_journal(self):
        key_der = self.owner_key.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        return PilotJournal(self.path, self.credential_id, key_der, self.verifier_key.public_key())

    def assertion(self, *, flags=0x05, origin=ORIGIN, key=None, proof_challenge=None):
        client = json.dumps({
            "type": "webauthn.get", "challenge": b64(proof_challenge or challenge(self.scope)), "origin": origin,
        }).encode()
        auth = sha256(RP_ID.encode()).digest() + bytes([flags]) + b"\0\0\0\1"
        signature = (key or self.owner_key).sign(auth + sha256(client).digest(),
                                                 ec.ECDSA(hashes.SHA256()))
        return {"id": b64(self.credential_id), "clientDataJSON": b64(client),
                "authenticatorData": b64(auth), "signature": b64(signature)}

    def consume(self, task=TASKS[0], *, journal=None, head=HEAD, pid=4242,
                started=STARTED, now=NOW, observed_scope=None):
        return (journal or self.journal).consume_before_launch(
            task, now=now, head=head, pid=pid, started_at=started, observed_scope=observed_scope,
        )

    def result(self, ordinal=1):
        return {
            "scope": challenge(self.scope).hex(), "ordinal": ordinal, "task": TASKS[ordinal - 1],
            "result_sha": "d" * 40, "test_log_sha256": "e" * 64,
            "provider_event_sha256": "f" * 64, "test_exit": 0, "additional_cost_krw": 0,
        }

    def verify_result(self, evidence, *, key=None):
        signature = (key or self.verifier_key).sign(result_payload(evidence))
        self.journal.record_verified_result(evidence["ordinal"], evidence=evidence, signature=signature)

    def scoped_authority(self, tasks=TASKS):
        self.scope = build_scope(
            model=MODELS[0], head=HEAD, pid=4242, started_at=STARTED,
            expires_at=(NOW + timedelta(minutes=10)).isoformat(),
            paths=("src/apf/development_control.py",), task_digests=tasks,
            intent_digest="1" * 64, operations=("RUN_INCLUDED_CYCLE",),
        )
        self.journal.approve(self.scope, self.assertion(), now=NOW)
        return {
            "repository": self.scope["repository"], "branch": self.scope["branch"],
            "model": MODELS[0], "fast": False,
            "paths": ["src/apf/development_control.py"], "intent_digest": "1" * 64,
            "budget": {"mode": "included-only", "day_krw": 10000, "month_krw": 30000, "target_krw": 2000},
            "operation": "RUN_INCLUDED_CYCLE", "worktree_clean": True,
        }

    def test_scoped_consent_rejects_mismatches_and_resumes_only_from_verified_head(self):
        context = self.scoped_authority()
        for edit in (
            {"repository": "other/repository"}, {"branch": "main"}, {"model": MODELS[1]},
            {"operation": "WATCHER_REPLACE"}, {"intent_digest": "2" * 64},
            {"paths": []}, {"budget": {}}, {"worktree_clean": False},
        ):
            with self.subTest(edit=edit), self.assertRaisesRegex(ActivationDenied, "observed work"):
                self.consume(observed_scope={**context, **edit})
        self.assertEqual(self.journal.counts(), (0, 0))
        self.assertEqual(self.consume(observed_scope=context), 1)
        with self.assertRaisesRegex(ActivationDenied, "result base"):
            self.verify_result(self.result())
        self.verify_result({**self.result(), "base_sha": HEAD})
        reopened = self.open_journal()
        with self.assertRaisesRegex(ActivationDenied, "checkpoint"):
            self.consume(TASKS[1], journal=reopened, observed_scope=context)
        self.assertEqual(self.consume(TASKS[1], journal=reopened, head="d" * 40, observed_scope=context), 2)
        with self.assertRaisesRegex(ActivationDenied, "incomplete"):
            self.verify_result({**self.result(2), "base_sha": "d" * 40})
        self.verify_result({**self.result(2), "base_sha": "d" * 40, "result_sha": "e" * 40})
        self.assertEqual(reopened.counts(), (2, 2))

    def test_revocation_requires_its_own_signed_challenge_and_survives_restart(self):
        context = self.scoped_authority()
        self.assertEqual(self.consume(observed_scope=context), 1)
        digest = challenge(self.scope).hex()
        revocation = self.assertion(proof_challenge=revocation_challenge(self.scope))
        with self.assertRaisesRegex(ActivationDenied, "revocation scope"):
            self.journal.revoke("0" * 64, revocation, now=NOW)
        with self.assertRaisesRegex(ActivationDenied, "authentication"):
            self.journal.revoke(digest, self.assertion(), now=NOW)
        self.journal.revoke(digest, revocation, now=NOW)
        self.verify_result({**self.result(), "base_sha": HEAD})
        reopened = self.open_journal()
        with self.assertRaisesRegex(ActivationDenied, "revoked"):
            self.consume(TASKS[1], journal=reopened, head="d" * 40, observed_scope=context)
        with self.assertRaisesRegex(ActivationDenied, "cannot be reset"):
            reopened.approve(self.scope, self.assertion(), now=NOW)
        self.assertEqual(reopened.counts(), (1, 1))

    def test_scoped_consent_cannot_expand_a_single_signed_attempt(self):
        context = self.scoped_authority(TASKS[:1])
        self.assertEqual(self.consume(observed_scope=context), 1)
        self.verify_result({**self.result(), "base_sha": HEAD})
        with self.assertRaisesRegex(ActivationDenied, "signed attempt limit"):
            self.consume(TASKS[1], head="d" * 40, observed_scope=context)

    def test_hash_without_verified_owner_does_not_create_approval(self):
        for fixture in ({}, self.assertion(flags=0x01), self.assertion(origin="http://localhost"),
                        self.assertion(key=ec.generate_private_key(ec.SECP256R1()))):
            with self.assertRaises(ActivationDenied):
                self.journal.approve(self.scope, fixture, now=NOW)
        self.assertFalse(self.path.exists())

    def test_tampering_with_model_expiry_or_paths_invalidates_signature(self):
        assertion = self.assertion()
        for edit in ({"model": MODELS[1]}, {"expires_at": (NOW + timedelta(hours=1)).isoformat()},
                     {"paths": ["tests/test_development_control.py"]}, {"fast": True}):
            with self.assertRaises(ActivationDenied):
                self.journal.approve({**self.scope, **edit}, assertion, now=NOW)
        self.assertFalse(self.path.exists())

    def test_consumed_attempt_survives_a_restart_and_cannot_be_retried(self):
        self.journal.approve(self.scope, self.assertion(), now=NOW)
        self.assertEqual(self.consume(), 1)
        reopened = self.open_journal()
        self.assertEqual(reopened.counts(), (1, 0))
        for task in TASKS:
            with self.assertRaisesRegex(ActivationDenied, "prior attempt"):
                self.consume(task, journal=reopened)
        with self.assertRaisesRegex(ActivationDenied, "cannot be reset"):
            reopened.approve(self.scope, self.assertion(), now=NOW)
        self.assertEqual(reopened.counts(), (1, 0))

    def test_independent_signed_verification_and_two_attempt_limit(self):
        self.journal.approve(self.scope, self.assertion(), now=NOW)
        self.assertEqual(self.consume(), 1)
        evidence = self.result()
        with self.assertRaisesRegex(ActivationDenied, "signature"):
            self.verify_result(evidence, key=ed25519.Ed25519PrivateKey.generate())
        evidence.pop("additional_cost_krw")
        with self.assertRaisesRegex(ActivationDenied, "incomplete"):
            self.verify_result(evidence)
        self.verify_result(self.result())
        self.assertEqual(self.journal.counts(), (1, 1))
        self.assertEqual(self.consume(TASKS[1]), 2)
        self.assertEqual(self.journal.counts(), (2, 1))
        self.verify_result(self.result(2))
        self.assertEqual(self.journal.counts(), (2, 2))
        with self.assertRaisesRegex(ActivationDenied, "two attempts"):
            self.consume("d" * 64)

    def test_concurrent_dispatch_consumes_at_most_one_current_slot(self):
        self.journal.approve(self.scope, self.assertion(), now=NOW)

        def reserve(_):
            try:
                return self.consume(journal=self.open_journal())
            except ActivationDenied:
                return None

        with ThreadPoolExecutor(max_workers=4) as executor:
            self.assertCountEqual([1, None, None, None], list(executor.map(reserve, range(4))))
        self.assertEqual(self.journal.counts(), (1, 0))

    def test_scope_and_expiry_are_checked_when_each_slot_is_consumed(self):
        self.journal.approve(self.scope, self.assertion(), now=NOW)
        with self.assertRaisesRegex(ActivationDenied, "identity"):
            self.consume(pid=99)
        with self.assertRaisesRegex(ActivationDenied, "identity"):
            self.consume(head="f" * 40)
        with self.assertRaisesRegex(ActivationDenied, "identity"):
            self.consume(started="2026-12-05T02:46:43+00:00")
        with self.assertRaisesRegex(ActivationDenied, "authentication"):
            self.consume(now=NOW + timedelta(minutes=10))
        self.assertEqual(self.journal.counts(), (0, 0))

    def test_screen_never_offers_manual_receipt_creation(self):
        preview = console_page()
        self.assertIn("<button disabled>", preview)
        self.assertNotIn("navigator.credentials", preview)
        enrolled = console_page(self.scope, self.credential_id)
        self.assertIn(MODELS[0], enrolled)
        self.assertIn("userVerification:'required'", enrolled)
        self.assertIn("Windows 소유자 인증 및 승인 저장", enrolled)
        self.assertNotIn("pilot-execution-ledger.json", enrolled)


class IncludedPoolAndRecoveryTests(unittest.TestCase):
    def test_gpt62_uses_only_other_models_and_never_switches_model(self):
        conditions = {
            "approval_mode": "allowlist", "on_demand_enabled": False, "usage_confirmed": True,
            "cursor_remaining_percent": 0, "other_remaining_percent": 20,
            "observed_at": NOW.isoformat(), "now": NOW, "files_match_head": True,
            "head_sha": HEAD, "expected_sha": HEAD, "selected_model": MODELS[1], "fast": False,
            "plan_kind": "legacy", "observed_pool": POOL,
        }
        self.assertTrue(included_usage_gate(**conditions)["included_path"])
        for edit in ({"other_remaining_percent": 0, "cursor_remaining_percent": 100},
                     {"other_remaining_percent": True}, {"other_remaining_percent": None},
                     {"on_demand_enabled": None}, {"fast": True},
                     {"plan_kind": "new"}, {"observed_pool": "cursor-models"},
                     {"selected_model": "composer-2.5"}, {"selected_model": "auto"}):
            self.assertFalse(included_usage_gate(**{**conditions, **edit})["included_path"])

    def test_new_process_health_exception_cleans_up_only_new_pid(self):
        steps = []
        queue = {"waiting_comments": [2]}

        def health(pid):
            if pid == 4243:
                raise OSError("health unavailable")
            return True

        def restart():
            self.assertEqual(queue["waiting_comments"], [1, 2])
            raise OSError("restart unavailable")

        result = exchange_watcher(
            preflight={"live_replacement_allowed": True},
            observed={"pid": 4242, "started_at": STARTED, "path": "python.exe"},
            expected_pid=4242, expected_started_at=STARTED, backup_matches=True,
            stop=lambda pid: steps.append(("stop", pid)), start=lambda: 4243,
            terminate=lambda pid: steps.append(("terminate", pid)), health=health,
            queue=queue, backup={"waiting_comments": [1]}, restart=restart,
        )
        self.assertEqual(steps, [("stop", 4242), ("terminate", 4243)])
        self.assertTrue(result["recovered"])
        self.assertFalse(result["restart_healthy"])


if __name__ == "__main__":
    unittest.main()
