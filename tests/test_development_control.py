import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from apf.development_control import (
    account_budget_observation,
    agent_readiness,
    analyze_stall,
    assemble_control,
    first_poll_plan,
    isolated_state,
    classify_activity,
    conservative_krw,
    control_status,
    cursor_running,
    guard_repeat,
    handoff_interface,
    included_usage_gate,
    kst_period_keys,
    linux_trial_plan,
    mock_handoff,
    observe_processes,
    activation_scope_digest,
    bind_execution_evidence,
    begin_delivery,
    bind_activation_approval,
    controller_capabilities,
    compare_git_identity,
    confirm_backup_hash,
    exchange_watcher,
    execute_included_cycles,
    confirm_watcher_identity,
    consume_activation,
    execution_module_paths,
    live_entry_decision,
    observation_record,
    owner_scope_allows,
    publish_then_record,
    ready_queue,
    reconcile_recorded_reply,
    separate_heartbeat,
    load_fixture_document,
    lookup_owner_approval,
    load_grant_document,
    note_publish_failure,
    official_included_command,
    operator_approval_page,
    operator_next_action,
    pilot_ledger_path,
    pilot_preflight,
    pilot_scope_digest,
    prepare_cutover,
    prepare_replacement,
    publish_allowed,
    recover_queue,
    release_budget,
    replacement_authorization,
    reserve_budget,
    require_live_entry,
    run_cutover,
    run_pilot_cycles,
    screen_activation_grant,
    settle_budget,
    single_task_handoff_plan,
    status_document,
    watcher_code_version,
    watch_timeline,
    verify_cycle_evidence,
    wave_status,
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

    def test_query_failure_stall_retries_and_secrets_stay_separate(self):
        now = datetime(2026, 12, 6, 3, 30, tzinfo=timezone.utc)
        queue = empty_queue()
        queue["waiting_comments"] = [7449939558]
        queue["failures"] = [{"comment_id": 1, "reason": "source comment was not observed"}]
        queue["retries"] = []
        stale = watch_timeline(queue, [], now=now, watcher_alive=True, queue_written_at="2026-12-06T02:00:00+00:00")
        self.assertEqual(stale["cause"], "watcher-stall")
        self.assertEqual(stale["failure_count"], 1)
        self.assertEqual(stale["retry_count"], 0)
        failed = assemble_control(
            queue=queue,
            records=[],
            events=[],
            now=now,
            readiness=agent_readiness(version="2026.12.02-8b70b6c", installed=True, approval_mode="not-opened", billing_block_verified=False, headless_permission_confirmed=False),
            source="process-query",
            code={"running_matches_disk": False},
            query_ok=False,
            query_error="query-failed",
        )
        self.assertEqual(failed["timeline"]["cause"], "process-query-failed")
        self.assertIsNone(failed["host"]["ide_running"])
        self.assertEqual(failed["parties"]["cursor"]["state"], "query-failed")
        self.assertIn("Decision V1", failed["open_work"])
        self.assertIn("Media Vault", failed["open_work"])
        secret = "python development-watch.py --state C:\\private --poll 300 --token ghp_example"
        host = observe_processes([
            {"pid": 1, "name": "Cursor.exe", "path": "Cursor.exe", "started_at": "2026-12-04T00:00:00+00:00", "command": ""},
            {"pid": 2, "name": "agent.exe", "path": "agent.exe", "started_at": "2026-12-06T00:00:00+00:00", "command": "agent -p"},
            {"pid": 3, "name": "python.exe", "path": "python.exe", "started_at": "2026-12-05T00:00:00+00:00", "command": secret},
        ], observed_at=now.isoformat(), source="test")
        self.assertTrue(host["ide_running"])
        self.assertTrue(host["development_process_observed"])
        self.assertEqual(host["watchers"][0]["command"], "[redacted]")
        self.assertNotIn("ghp_example", status_document({"stall": analyze_stall(queue), "process": cursor_running(["Cursor.exe"]), "handoff": handoff_interface(), "host": host, "timeline": stale, "parties": {}, "open_work": queue["open_work"]}))
        plan = single_task_handoff_plan(task_id="ARKAON-CONTROLLER-CUTOVER-V1", version="2026.12.02-8b70b6c")
        self.assertFalse(plan["ready"])
        self.assertFalse(plan["launch_performed"])
        first = first_poll_plan(queue, 7449939558, code_sha="7b2910fb5968c7f505bfc3617d5f698c2a6b0913")
        self.assertFalse(first["github_post"])
        self.assertFalse(first["post_when_approved"])

    def test_old_queue_survives_cutover_failure_without_losing_new_records(self):
        from apf.development_relay import load_queue, locked_update, save_queue
        from apf.development_watch import claim_single_instance

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            live = root / "live"
            trial = root / "trial"
            live.mkdir()
            original = {
                "schema_version": "arkaon.development-relay/1",
                "waiting_comments": [7449939558],
                "used_approvals": ["grant-1"],
                "tasks": {},
                "failures": [],
                "watcher_pid": 22348,
            }
            source = live / "queue.json"
            source.write_text(json.dumps(original), encoding="utf-8")
            loaded = load_queue(source)
            self.assertEqual(loaded["waiting_comments"], [7449939558])
            self.assertEqual(loaded["used_approvals"], ["grant-1"])
            self.assertEqual(loaded["preserved_fields"]["watcher_pid"], 22348)
            self.assertIn("Chameleon", loaded["open_work"])
            with self.assertRaises(RuntimeError):
                isolated_state(live, live)
            isolated_state(trial, live)
            pid_path = live / "watcher.pid"
            self.assertTrue(claim_single_instance(pid_path, 22348, lambda pid: pid == 22348))
            self.assertFalse(claim_single_instance(pid_path, 99999, lambda pid: pid == 22348))
            backup = dict(loaded)
            save_queue(trial / "queue.json", loaded)

            def killed(queue):
                queue["waiting_comments"].append(999)
                raise RuntimeError("killed during cutover")

            with self.assertRaises(RuntimeError):
                locked_update(trial / "queue.json", killed)
            self.assertNotIn(999, load_queue(trial / "queue.json")["waiting_comments"])
            current = load_queue(trial / "queue.json")
            current["waiting_comments"].append(7450000407)
            current["retries"].append({"comment_id": 1, "attempt": 1})
            save_queue(trial / "queue.json", current)
            restored = recover_queue(backup, load_queue(trial / "queue.json"))
            self.assertIn(7449939558, restored["waiting_comments"])
            self.assertIn(7450000407, restored["waiting_comments"])
            self.assertIn("grant-1", restored["used_approvals"])
            self.assertEqual(restored["retries"][0]["attempt"], 1)
            self.assertEqual((trial / "queue.json").read_text(encoding="utf-8").count("7450000407") > 0, True)

    def test_replace_flag_is_not_approval_and_fixture_cannot_publish(self):
        flagged = replacement_authorization(replace_flag=True, approval=None)
        self.assertFalse(flagged["operator_approved"])
        self.assertFalse(flagged["live_replacement_allowed"])
        self.assertEqual(flagged["reason"], "replace flag is not operator approval")
        forged = {"approved": True, "task_id": "ARKAON-CONTROLLER-ACTIVATION-V1", "expected_pid": 22348, "expected_sha": "d8ada8da2724bd58ff344b02f0ee299648971096"}
        approved = replacement_authorization(replace_flag=False, approval=forged)
        self.assertFalse(approved["operator_approved"])
        self.assertEqual(approved["reason"], "approval is not in the local store")
        both = replacement_authorization(replace_flag=True, approval=forged)
        self.assertFalse(both["live_replacement_allowed"])
        self.assertFalse(both["activation_performed"])
        with self.assertRaises(RuntimeError):
            load_grant_document(forged)
        self.assertFalse(publish_allowed(fixture=True, requested=True))
        self.assertTrue(publish_allowed(fixture=False, requested=True))
        identity = compare_git_identity(head_sha="aaa", expected_sha="bbb", committed={"a.py": "1"}, worktree={"a.py": "2"})
        self.assertFalse(identity["sha_matches"])
        self.assertFalse(identity["files_match_head"])
        queue = empty_queue()
        queue["waiting_comments"] = [7449939558]
        self.assertFalse(guard_repeat(queue, 7449939558)["post"])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "queue.json"
            source.write_bytes(b'{"kept":true}')
            backup = root / "backup.json"
            backup.write_bytes(source.read_bytes())
            checked = confirm_backup_hash(source, backup)
            self.assertTrue(checked["matches"])
            backup.write_bytes(b"{}")
            self.assertFalse(confirm_backup_hash(source, backup)["matches"])
        watcher = confirm_watcher_identity({"pid": 22348, "started_at": "2026-12-05T02:46:42+00:00", "path": "C:\\Python\\python.exe"}, expected_pid=22348)
        self.assertTrue(watcher["same_process"])
        self.assertFalse(watcher["stopped"])
        self.assertFalse(confirm_watcher_identity({"pid": 1, "started_at": "2026-12-05T02:46:42+00:00", "path": "python.exe"}, expected_pid=22348)["pid_matches"])

    def test_activation_grant_rejects_expiry_reuse_identity_and_null_fixture(self):
        now = datetime(2026, 12, 6, 3, 40, tzinfo=timezone.utc)
        started = "2026-12-05T02:46:42.4966850Z"
        sha = "4c1810466addce44a04ec14cdcceb2cf2a914943"
        body = "state: APPROVED\ntask_id: CONTROLLER-ACTIVATION-GATE-V2\n"
        grant = bind_activation_approval(
            task_id="CONTROLLER-ACTIVATION-GATE-V2",
            comment_id=7450752485,
            body=body,
            repository="NurionHoldings/ARKAON-Pattern-Foundry",
            branch="feat/image-quality-guard",
            expires_at="2026-12-06T04:00:00+00:00",
            expected_pid=22348,
            expected_started_at=started,
            expected_sha=sha,
        )
        identity = {"head_sha": sha, "sha_matches": True, "files_match_head": True}
        observed = {"pid": 22348, "started_at": started}
        common = {"replace_flag": True, "grants": [grant], "used": [], "observed": observed, "identity": identity, "now": now, "task_id": grant["task_id"]}
        allowed = screen_activation_grant(**common)
        self.assertTrue(allowed["payload_sha256_matches"])
        self.assertFalse(allowed["operator_authenticated"])
        self.assertFalse(allowed["live_replacement_allowed"])
        self.assertEqual(allowed["reason"], "sha256 match is not operator authentication")
        self.assertFalse(allowed["activation_performed"])
        reused_pid = screen_activation_grant(**{**common, "observed": {"pid": 22348, "started_at": "2026-12-06T03:00:00+00:00"}})
        self.assertEqual(reused_pid["reason"], "watcher identity changed")
        other_sha = screen_activation_grant(**{**common, "identity": {"head_sha": "b" * 40, "sha_matches": False, "files_match_head": True}})
        self.assertEqual(other_sha["reason"], "code identity does not match")
        dirty = screen_activation_grant(**{**common, "identity": {"head_sha": sha, "sha_matches": True, "files_match_head": False, "mismatched": ["src/apf/development_watch.py"]}})
        self.assertEqual(dirty["reason"], "imported code does not match HEAD")
        expired = bind_activation_approval(
            task_id=grant["task_id"], comment_id=7450752485, body=body,
            repository=grant["repository"], branch=grant["branch"], expires_at="2026-12-06T03:00:00+00:00",
            expected_pid=22348, expected_started_at=started, expected_sha=sha,
        )
        self.assertEqual(screen_activation_grant(**{**common, "grants": [expired]})["reason"], "approval expired")
        queue = empty_queue()
        consume_activation(queue, allowed["digest"])
        self.assertEqual(screen_activation_grant(**{**common, "used": queue["used_approvals"]})["reason"], "approval already used")
        with self.assertRaises(RuntimeError):
            consume_activation(queue, allowed["digest"])
        with self.assertRaises(RuntimeError):
            load_fixture_document(None)
        self.assertEqual(load_fixture_document([]), [])
        action = {"task_id": "CONTROLLER-ACTIVATION-GATE-V2", "source_comment_id": 8800000003}
        first = begin_delivery(queue, action, already_posted=False)
        self.assertFalse(first["retry"])
        note_publish_failure(queue, action)
        self.assertEqual(len(queue["failures"]), 1)
        self.assertNotIn(8800000003, queue["waiting_comments"])
        second = begin_delivery(queue, action, already_posted=False)
        self.assertTrue(second["retry"])
        self.assertEqual(len(queue["retries"]), 1)
        queue["waiting_comments"] = [8800000003]
        answered = begin_delivery(queue, action, already_posted=True)
        self.assertFalse(answered["attempt"])
        self.assertEqual(len(queue["retries"]), 1)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blocked = live_entry_decision(
                ["--replace-live", "--state", str(root / "live")],
                root,
                now=now,
                identity={"head_sha": sha, "sha_matches": False, "files_match_head": False},
                observed=observed,
                grants=[grant],
                used=[],
            )
            target = root / "live"
            with self.assertRaises(RuntimeError):
                require_live_entry(blocked, target)
            self.assertFalse(target.exists())
        modules = execution_module_paths(Path(__file__).resolve().parents[1])
        self.assertIn("scripts/development-watch.py", modules)
        self.assertIn("src/apf/development_control.py", modules)

    def test_fixture_null_and_forged_grant_do_not_touch_the_live_watcher(self):
        repo = Path(__file__).resolve().parents[1]
        script = repo / "scripts" / "development-watch.py"
        live = Path(os.environ["LOCALAPPDATA"]) / "ARKAON" / "development-watch-receive"
        pid_before = (live / "watcher.pid").read_bytes()
        queue_before = (live / "queue.json").read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "gh-called.txt"
            fake = root / "gh.cmd"
            fake.write_text(f'@echo called>"{marker}"\r\nexit /b 1\r\n', encoding="ascii")
            fixture = root / "fixture.json"
            fixture.write_text("null", encoding="ascii")
            state = root / "state"
            env = os.environ.copy()
            env["ARKAON_GH"] = str(fake)
            env["PYTHONPATH"] = str(repo / "src")
            env["PYTHONIOENCODING"] = "utf-8"
            null_run = subprocess.run(
                [sys.executable, str(script), "--state", str(state), "--once", "--fixture", str(fixture), "--poll", "300"],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(null_run.returncode, 0)
            self.assertIn("a fixture cannot fall back to GitHub", null_run.stderr)
            self.assertFalse(marker.exists())
            forged = root / "approval.json"
            forged.write_text(json.dumps({"approved": True, "task_id": "CONTROLLER-ACTIVATION-GATE-V2", "expected_pid": 22348, "expected_sha": "4c1810466addce44a04ec14cdcceb2cf2a914943"}), encoding="utf-8")
            refused = subprocess.run(
                [sys.executable, str(script), "--state", str(live), "--once", "--replace-live", "--approval", str(forged), "--poll", "300"],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(refused.returncode, 0)
            self.assertIn("approval is not in the local store", refused.stderr)
            self.assertFalse(marker.exists())
            cutover = subprocess.run(
                [sys.executable, str(script), "--cutover", "--state", str(live)],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(cutover.returncode, 0)
            self.assertIn("the live watcher is reserved", cutover.stderr)
            self.assertFalse(marker.exists())
        self.assertEqual((live / "watcher.pid").read_bytes(), pid_before)
        self.assertEqual((live / "queue.json").read_bytes(), queue_before)

    def test_owner_ledger_cutover_is_isolated_from_a_matching_hash(self):
        from apf.development_relay import empty_queue, load_queue, locked_update, save_queue
        from apf.self_improvement_execution import parse_approval_receipt, record_approval

        started = "2026-12-06T00:00:00+00:00"
        sha = "c00e5d37f766da7fb6f5f98eb73a8d9baa4e2f48"
        scope = activation_scope_digest(task_id="CONTROLLER-CUTOVER-FINAL-V3", expected_pid=4242, expected_started_at=started, expected_sha=sha)
        source = "a" * 40
        receipt_document = {
            "schema_version": "apf.owner-approval-receipt/1.0",
            "state": "OWNER_APPROVED",
            "request_id": "CONTROLLER-CUTOVER-FINAL-V3",
            "scope_digest": scope,
            "approver": "operator",
            "approved_at": "2026-12-06T03:40:00+00:00",
            "allowed_paths": ["scripts/development-watch.py"],
            "allowed_operations": ["RUN_TESTS"],
        }
        hashed = bind_activation_approval(
            task_id="CONTROLLER-CUTOVER-FINAL-V3", comment_id=7450898731, body="state: APPROVED\n",
            repository="NurionHoldings/ARKAON-Pattern-Foundry", branch="feat/image-quality-guard",
            expires_at="2026-12-06T04:00:00+00:00", expected_pid=4242, expected_started_at=started, expected_sha=sha,
        )
        forged = screen_activation_grant(
            replace_flag=True, grants=[hashed], used=[], observed={"pid": 4242, "started_at": started},
            identity={"head_sha": sha, "sha_matches": True, "files_match_head": True},
            now=datetime(2026, 12, 6, 3, 40, tzinfo=timezone.utc), task_id=hashed["task_id"],
        )
        self.assertTrue(forged["payload_sha256_matches"])
        self.assertFalse(forged["operator_authenticated"])
        self.assertEqual(lookup_owner_approval({"schema_version": "arkaon.development-grants/1", "approvals": [hashed]}, receipt_document, source_commit_sha=source, expected_request_id="CONTROLLER-CUTOVER-FINAL-V3", expected_scope_digest=scope)["reason"], "approval is not in the owner ledger")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ledger_path = root / "owner-approvals.json"
            receipt = parse_approval_receipt(receipt_document, source_commit_sha=source)
            record_approval(ledger_path=ledger_path, receipt=receipt, expected_request_id=receipt.request_id, expected_scope_digest=scope)
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            operator = lookup_owner_approval(ledger, receipt_document, source_commit_sha=source, expected_request_id=receipt.request_id, expected_scope_digest=scope)
            self.assertTrue(operator["operator_authenticated"])
            tampered = json.loads(json.dumps(ledger))
            tampered["entries"][0]["approver"] = "forged"
            self.assertEqual(lookup_owner_approval(tampered, receipt_document, source_commit_sha=source, expected_request_id=receipt.request_id, expected_scope_digest=scope)["reason"], "approval changed")
            queue_path = root / "queue.json"
            backup = empty_queue()
            save_queue(queue_path, backup)
            observed = {"pid": 4242, "started_at": started}
            stops = []

            def stop(pid):
                stops.append(pid)
                nested = run_cutover(queue_path=queue_path, backup=backup, observed=observed, expected_pid=4242, expected_started_at=started, operator=operator, stop=lambda _pid: stops.append("nested"), start=lambda: 1, health=lambda _pid: True)
                self.assertEqual(nested["reason"], "approval already reserved")
                self.assertNotIn("nested", stops)

            def start():
                def add(queue):
                    queue["waiting_comments"] = sorted(set(queue.get("waiting_comments") or []) | {8800000099})
                locked_update(queue_path, add)
                return 5151

            confirmed = run_cutover(queue_path=queue_path, backup=backup, observed=observed, expected_pid=4242, expected_started_at=started, operator=operator, stop=stop, start=start, health=lambda pid: pid == 5151)
            self.assertTrue(confirmed["approval_consumed"])
            self.assertFalse(confirmed["activation_performed"])
            self.assertEqual(stops, [4242])
            self.assertIn(operator["digest"], load_queue(queue_path)["used_approvals"])
            self.assertIn(8800000099, load_queue(queue_path)["waiting_comments"])
            reused = run_cutover(queue_path=queue_path, backup=backup, observed=observed, expected_pid=4242, expected_started_at=started, operator=operator, stop=lambda _pid: stops.append("reused"), start=lambda: 1, health=lambda _pid: True)
            self.assertEqual(reused["reason"], "approval already used")
            self.assertNotIn("reused", stops)
            reserved = run_cutover(queue_path=queue_path, backup={}, observed={"pid": 22348, "started_at": started}, expected_pid=22348, expected_started_at=started, operator=operator, stop=lambda _pid: stops.append("live"), start=lambda: 1, health=lambda _pid: True)
            self.assertEqual(reserved["reason"], "the live watcher is reserved")
            self.assertNotIn("live", stops)
            failed_path = root / "failed.json"
            failed_backup = empty_queue()
            save_queue(failed_path, failed_backup)

            def fail_start():
                def add(queue):
                    queue["waiting_comments"] = [8800000100]
                locked_update(failed_path, add)
                return 6161

            failed = run_cutover(queue_path=failed_path, backup=failed_backup, observed=observed, expected_pid=4242, expected_started_at=started, operator=operator, stop=lambda _pid: None, start=fail_start, health=lambda _pid: False)
            self.assertTrue(failed["recovered"])
            self.assertFalse(failed["approval_consumed"])
            restored = load_queue(failed_path)
            self.assertIn(8800000100, restored["waiting_comments"])
            self.assertNotIn(operator["digest"], restored["used_approvals"])
            self.assertEqual(restored["approval_reservations"], [])
        capabilities = controller_capabilities(blocked="권한 통제")
        self.assertEqual(len(capabilities), 12)
        self.assertEqual(sum(item["continues"] for item in capabilities), 11)
        self.assertTrue(all(item["evidence_is_not_a_claimed_state"] for item in capabilities))

    def test_wave1_links_observation_dependencies_and_evidence_without_publishing(self):
        from apf.development_relay import empty_queue, load_queue, save_queue

        live = Path(os.environ["LOCALAPPDATA"]) / "ARKAON" / "development-watch-receive" / "queue.json"
        before = live.read_bytes()
        now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        stale = observation_record(query_ok=True, source="queue-file", observed_at="2026-12-06T03:00:00+00:00", now=now, poll_seconds=300)
        self.assertEqual(stale["freshness"], "stale")
        failed = observation_record(query_ok=False, source="process-query", observed_at="2026-12-06T03:59:00+00:00", now=now)
        self.assertEqual(failed["freshness"], "unknown")
        self.assertEqual(failed["query"], "failed")
        graph = ready_queue([
            {"task_id": "alpha", "dependencies": [], "blocked": True},
            {"task_id": "beta", "dependencies": []},
            {"task_id": "gamma", "dependencies": ["alpha"]},
        ])
        self.assertEqual(graph["ready"], ["beta"])
        self.assertEqual(graph["held"], ["alpha", "gamma"])
        cycle = ready_queue([
            {"task_id": "left", "dependencies": ["right"]},
            {"task_id": "right", "dependencies": ["left"]},
        ])
        self.assertFalse(cycle["accepted"])
        self.assertEqual(cycle["ready"], [])
        self.assertEqual(cycle["reason"], "dependency cycle")
        heartbeat = separate_heartbeat(heartbeat_at="2026-12-06T03:00:00+00:00", evidence_at="2026-12-06T03:59:00+00:00", now=now, waiting=True)
        self.assertEqual(heartbeat["cause"], "watcher-stall")
        self.assertEqual(heartbeat["evidence_at"], "2026-12-06T03:59:00+00:00")
        self.assertNotEqual(heartbeat["heartbeat_at"], heartbeat["evidence_at"])
        approval = separate_heartbeat(heartbeat_at="2026-12-06T03:59:00+00:00", evidence_at="", now=now, waiting=True)
        self.assertEqual(approval["cause"], "approval-wait")
        self.assertEqual(approval["evidence_at"], "unknown")
        queue = empty_queue()
        calls = {"publish": 0}

        def publish(_action):
            calls["publish"] += 1
            return 9100

        def record(_queue, _reply_id):
            raise RuntimeError("record failed")

        action = {"task_id": "beta", "source_comment_id": 8800000200, "kind": "waiting"}
        recorded = publish_then_record(queue, action, publish=publish, record=record)
        self.assertEqual(calls["publish"], 1)
        self.assertEqual(recorded["reply_id"], 9100)
        self.assertIn(8800000200, queue["waiting_comments"])
        duplicate = reconcile_recorded_reply(queue, reply_id=9100, source_comment_id=8800000200, task_id="beta")
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(len([item for item in queue["posted_replies"] if item["reply_id"] == 9100]), 1)
        forged = bind_execution_evidence({"co_author": "display-only", "repository": "NurionHoldings/ARKAON-Pattern-Foundry", "branch": "feat/image-quality-guard", "head_sha": "a" * 40, "test_evidence": "passed", "test_evidence_sha256": "0" * 64})
        self.assertFalse(forged["verified"])
        self.assertEqual(forged["reason"], "co-author display is not execution evidence")
        mismatch = bind_execution_evidence({"repository": "NurionHoldings/ARKAON-Pattern-Foundry", "branch": "feat/image-quality-guard", "head_sha": "a" * 40, "claimed_sha": "b" * 40, "test_evidence": "passed", "test_evidence_sha256": __import__("hashlib").sha256(b"passed").hexdigest()})
        self.assertFalse(mismatch["verified"])
        self.assertIn("sha mismatch", mismatch["reason"])
        status = wave_status(observation=stale, link={"source_comment_id": 8800000200, "reply_id": 9100, "retry_count": 0}, graph=graph, heartbeat=heartbeat, evidence=forged)
        self.assertEqual(status["ready"], ["beta"])
        self.assertEqual(status["held"], ["alpha", "gamma"])
        self.assertFalse(status["verified"])
        self.assertFalse(status["execution_allowed"])
        missing = wave_status(observation=failed, link={}, graph={"accepted": False, "reason": "dependency cycle", "ready": [], "held": []}, heartbeat={"cause": "process-query-failed"}, evidence={})
        self.assertEqual(missing["reply_id"], "unknown")
        self.assertEqual(missing["verified"], "unknown")
        page = status_document({"stall": analyze_stall(queue), "process": cursor_running([]), "handoff": handoff_interface(), "host": {}, "timeline": {}, "parties": {}, "observation": failed, "wave": status})
        self.assertIn("unknown", page)
        self.assertIn("관측 신선도: unknown", page)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "queue.json"
            backup = empty_queue()
            save_queue(path, backup)
            operator = {"operator_authenticated": True, "digest": "c" * 64}
            observed = {"pid": 4242, "started_at": "2026-12-06T00:00:00+00:00"}
            stopped = []
            crashed = run_cutover(queue_path=path, backup=backup, observed=observed, expected_pid=4242, expected_started_at=observed["started_at"], operator=operator, stop=lambda pid: stopped.append(pid), start=lambda: 1, health=lambda _pid: True, crash_at="after-reserve")
            self.assertTrue(crashed["recovered"])
            self.assertFalse(crashed["stopped"])
            self.assertEqual(stopped, [])
            self.assertEqual(load_queue(path)["approval_reservations"], [])
            terminated = []
            failed_run = run_cutover(queue_path=path, backup=backup, observed=observed, expected_pid=4242, expected_started_at=observed["started_at"], operator=operator, stop=lambda _pid: None, start=lambda: 7070, health=lambda _pid: False, terminate=terminated.append)
            self.assertEqual(terminated, [7070])
            self.assertNotIn(4242, terminated)
            self.assertFalse(failed_run["approval_consumed"])
            reserved = run_cutover(queue_path=path, backup=backup, observed={"pid": 7777, "started_at": observed["started_at"]}, expected_pid=7777, expected_started_at=observed["started_at"], operator=operator, stop=lambda pid: stopped.append(pid), start=lambda: 1, health=lambda _pid: True, reserved_pids={7777})
            self.assertEqual(reserved["reason"], "the reserved watcher is not stopped")
            self.assertNotIn(7777, stopped)
        scope = activation_scope_digest(task_id="WINDOWS-CONTROLLER-WAVE1-001", expected_pid=4242, expected_started_at="2026-12-06T00:00:00+00:00", expected_sha="a" * 40)
        receipt = {
            "schema_version": "apf.owner-approval-receipt/1.0",
            "state": "OWNER_APPROVED",
            "request_id": "WINDOWS-CONTROLLER-WAVE1-001",
            "scope_digest": scope,
            "approver": "operator",
            "approved_at": "2026-12-06T03:40:00+00:00",
            "allowed_paths": ["scripts/development-watch.py"],
            "allowed_operations": ["RUN_TESTS"],
        }
        from apf.self_improvement_execution import parse_approval_receipt, record_approval
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "owner-approvals.json"
            parsed = parse_approval_receipt(receipt, source_commit_sha="d" * 40)
            record_approval(ledger_path=ledger_path, receipt=parsed, expected_request_id=parsed.request_id, expected_scope_digest=scope)
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            authenticated = lookup_owner_approval(ledger, receipt, source_commit_sha="d" * 40, expected_request_id=parsed.request_id, expected_scope_digest=scope)
            self.assertTrue(owner_scope_allows(authenticated, receipt, path="scripts/development-watch.py", operation="RUN_TESTS")["scope_allowed"])
            self.assertEqual(owner_scope_allows(authenticated, receipt, path="scripts/evil.py", operation="RUN_TESTS")["reason"], "approval path is outside the ledger")
        self.assertEqual(live.read_bytes(), before)

    def test_budget_gate_fails_closed_and_does_not_charge(self):
        self.assertEqual(conservative_krw(1000), 1200)
        self.assertEqual(kst_period_keys(datetime(2026, 12, 6, 15, 30, tzinfo=timezone.utc))["day"], "2026-12-07")
        observed = account_budget_observation()
        self.assertFalse(observed["usage_confirmed"])
        self.assertFalse(observed["cli_invoked"])
        self.assertIsNone(observed["provider_remaining_krw"])
        queue = empty_queue()
        now = datetime(2026, 12, 6, 4, 0, tzinfo=timezone.utc)
        blocked = reserve_budget(queue, task_id="ASV-BUDGET-GATE-V1", requested_krw=1000, now=now, account=observed)
        self.assertFalse(blocked["reservation_allowed"])
        self.assertFalse(blocked["execution_allowed"])
        self.assertEqual(blocked["charged_krw"], 0)
        self.assertFalse(blocked["cursor_called"])
        self.assertIn("not confirmed", blocked["reason"])
        self.assertEqual(queue["budget_ledger"], {})
        confirmed = {
            "usage_confirmed": True,
            "usage_delayed": False,
            "hard_cap_guaranteed": True,
            "provider_remaining_krw": 5000,
            "documented_period": "monthly",
            "plan_kind": "legacy",
            "on_demand_enabled": True,
        }
        over_task = reserve_budget(queue, task_id="task-cap", requested_krw=1000, now=now, account=confirmed, receipt_authenticated=True)
        self.assertFalse(over_task["reservation_allowed"])
        self.assertIn("single-task cap", over_task["reason"])
        self.assertEqual(over_task["charged_krw"], 0)
        held = reserve_budget(queue, task_id="fit", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True)
        self.assertTrue(held["reservation_allowed"])
        self.assertEqual(held["reserve_krw"], 960)
        self.assertFalse(held["execution_allowed"])
        self.assertFalse(held["cursor_called"])
        duplicate = reserve_budget(queue, task_id="fit", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True)
        self.assertEqual(duplicate["reason"], "duplicate budget reservation")
        delayed = dict(confirmed, usage_delayed=True, usage_confirmed=False)
        self.assertFalse(reserve_budget(queue, task_id="late", requested_krw=800, now=now, account=delayed, receipt_authenticated=True)["reservation_allowed"])
        unknown_plan = dict(confirmed, plan_kind="")
        self.assertIn("plan kind is unknown", reserve_budget(queue, task_id="plan", requested_krw=800, now=now, account=unknown_plan, receipt_authenticated=True)["reason"])
        weekly_on_legacy = dict(confirmed, documented_period="weekly")
        self.assertIn("legacy plan period is monthly", reserve_budget(queue, task_id="period", requested_krw=800, now=now, account=weekly_on_legacy, receipt_authenticated=True)["reason"])
        small_provider = dict(confirmed, provider_remaining_krw=100)
        self.assertIn("provider remaining budget", reserve_budget(queue, task_id="provider", requested_krw=800, now=now, account=small_provider, receipt_authenticated=True)["reason"])
        no_receipt = reserve_budget(queue, task_id="comment", requested_krw=800, now=now, account=confirmed)
        self.assertIn("not an execution receipt", no_receipt["reason"])
        self.assertFalse(no_receipt["execution_allowed"])
        day = dict(queue)
        day["budget_ledger"] = {"month": "2026-12", "day": "2026-12-06", "spent": [{"task_id": "old", "day": "2026-12-06", "month": "2026-12", "reserve_krw": 9500}], "reservations": []}
        self.assertIn("daily operator budget", reserve_budget(day, task_id="day", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True)["reason"])
        released = release_budget(queue, "fit")
        self.assertTrue(released["released"])
        self.assertEqual(released["charged_krw"], 0)
        self.assertEqual(queue["budget_ledger"]["reservations"], [])
        again = reserve_budget(queue, task_id="fit", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True)
        self.assertTrue(again["reservation_allowed"])
        settled = settle_budget(queue, "fit")
        self.assertTrue(settled["settled"])
        self.assertEqual(settled["charged_krw"], 0)
        self.assertEqual(settled["recorded_krw"], 960)
        self.assertFalse(settled["cursor_called"])
        self.assertEqual(settle_budget(queue, "fit")["reason"], "reservation is absent")
        from apf.development_relay import load_queue, locked_update, save_queue
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "queue.json"
            save_queue(path, empty_queue())
            first = {}
            def reserve_first(current):
                first.update(reserve_budget(current, task_id="one", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True))
            locked_update(path, reserve_first)
            second = {}
            def reserve_second(current):
                current["budget_ledger"]["spent"].append({"task_id": "prior", "day": "2026-12-06", "month": "2026-12", "reserve_krw": 9100})
                second.update(reserve_budget(current, task_id="two", requested_krw=800, now=now, account=confirmed, receipt_authenticated=True))
            locked_update(path, reserve_second)
            self.assertTrue(first["reservation_allowed"])
            self.assertFalse(second["reservation_allowed"])
            self.assertEqual(load_queue(path)["budget_ledger"]["reservations"][0]["task_id"], "one")
            self.assertEqual(sum(item["reserve_krw"] for item in load_queue(path)["budget_ledger"]["spent"]), 9100)

    def test_two_cycle_pilot_blocks_without_a_fresh_owner_receipt(self):
        now = datetime(2026, 12, 6, 4, 48, tzinfo=timezone.utc)
        stale = included_usage_gate(approval_mode="allowlist", on_demand_enabled=False, usage_confirmed=True, cursor_remaining_percent=27, other_remaining_percent=91, observed_at="2026-12-06T04:22:00+00:00", now=now, files_match_head=True, head_sha="a" * 40, expected_sha="a" * 40)
        self.assertIn("included usage confirmation is stale", stale["reasons"])
        self.assertFalse(stale["paid_reservation"])
        enabled = included_usage_gate(approval_mode="allowlist", on_demand_enabled=True, usage_confirmed=True, cursor_remaining_percent=27, other_remaining_percent=91, observed_at=now.isoformat(), now=now, files_match_head=True, head_sha="a" * 40, expected_sha="a" * 40)
        self.assertIn("on-demand is not confirmed off", enabled["reasons"])
        blocked = pilot_preflight(usage=stale, ledger=None, receipt_document=None, source_commit_sha="b" * 40, expected_request_id="ASV-LIVE-TWO-CYCLE-PILOT-V1", expected_scope_digest="c" * 64, now=now, paths=["src/apf/development_control.py"], operations=["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"])
        self.assertFalse(blocked["live_call_allowed"])
        self.assertFalse(blocked["live_replacement_allowed"])
        self.assertFalse(blocked["included_cycle_allowed"])
        self.assertIn("approval is not in the owner ledger", blocked["reason"])
        self.assertEqual(blocked["additional_cost_krw"], 0)
        stopped = []
        refused = exchange_watcher(preflight=blocked, observed={"pid": 22348, "started_at": "2026-12-05T02:46:42Z", "path": "python.exe"}, expected_pid=22348, expected_started_at="2026-12-05T02:46:42Z", backup_matches=True, stop=lambda pid: stopped.append(pid), start=lambda: 1, health=lambda _pid: True, terminate=None, queue=empty_queue(), backup=empty_queue())
        self.assertEqual(stopped, [])
        self.assertFalse(refused["stopped"])
        self.assertFalse(refused["cursor_called"])
        scope = pilot_scope_digest(task_id="ASV-LIVE-TWO-CYCLE-PILOT-V1", expected_pid=4242, expected_started_at="2026-12-06T00:00:00+00:00", expected_sha="b" * 40, expires_at="2026-12-06T05:30:00+00:00", max_uses=2)
        receipt = {"schema_version": "apf.owner-approval-receipt/1.0", "state": "OWNER_APPROVED", "request_id": "ASV-LIVE-TWO-CYCLE-PILOT-V1", "scope_digest": scope, "approver": "operator", "approved_at": "2026-12-06T04:40:00+00:00", "allowed_paths": ["src/apf/development_control.py"], "allowed_operations": ["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"]}
        from apf.self_improvement_execution import parse_approval_receipt
        parsed = parse_approval_receipt(receipt, source_commit_sha="b" * 40)
        entry = {**parsed.canonical_document(), "receipt_digest": parsed.digest(), "expires_at": "2026-12-06T05:30:00+00:00", "expected_pid": 4242, "expected_started_at": "2026-12-06T00:00:00+00:00", "expected_sha": "b" * 40, "max_uses": 2, "consumed": 0, "reservations": [], "model": "composer-2.5", "fast": False}
        ledger = {"schema_version": "apf.owner-approval-ledger/1.0", "entries": [entry]}
        fresh = included_usage_gate(approval_mode="allowlist", on_demand_enabled=False, usage_confirmed=True, cursor_remaining_percent=27, other_remaining_percent=91, observed_at=now.isoformat(), now=now, files_match_head=True, head_sha="b" * 40, expected_sha="b" * 40, selected_model="composer-2.5", fast=False)
        passed = pilot_preflight(usage=fresh, ledger=ledger, receipt_document=receipt, source_commit_sha="b" * 40, expected_request_id="ASV-LIVE-TWO-CYCLE-PILOT-V1", expected_scope_digest=scope, now=now, paths=["src/apf/development_control.py"], operations=["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"])
        self.assertEqual(passed["reason"], "pilot preflight passed")
        self.assertTrue(passed["live_call_allowed"])
        self.assertTrue(passed["live_replacement_allowed"])
        comment = pilot_preflight(usage=fresh, ledger=ledger, receipt_document={"body": "GitHub comment"}, source_commit_sha="b" * 40, expected_request_id="ASV-LIVE-TWO-CYCLE-PILOT-V1", expected_scope_digest=scope, now=now, paths=["src/apf/development_control.py"], operations=["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"])
        self.assertIn("approval is not in the owner ledger", comment["reason"])
        self.assertFalse(comment["live_call_allowed"])
        spent = {"schema_version": "apf.owner-approval-ledger/1.0", "entries": [{**entry, "consumed": 2}]}
        exhausted = pilot_preflight(usage=fresh, ledger=spent, receipt_document=receipt, source_commit_sha="b" * 40, expected_request_id="ASV-LIVE-TWO-CYCLE-PILOT-V1", expected_scope_digest=scope, now=now, paths=["src/apf/development_control.py"], operations=["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"])
        self.assertIn("approval use count is exhausted", exhausted["reason"])
        self.assertFalse(exhausted["live_call_allowed"])
        calls = []
        def worker(task):
            calls.append(task["task_id"])
            if task["task_id"] == "fail":
                return {"ok": False, "verified": False, "cursor_called": False}
            return {"ok": True, "verified": True, "head_sha": "b" * 40, "cursor_called": False}
        queue = empty_queue()
        finished = run_pilot_cycles(queue, [{"task_id": "one"}, {"task_id": "two"}, {"task_id": "three"}], worker, backup=empty_queue(), armed=True)
        self.assertEqual(finished["calls"], ["one", "two"])
        self.assertEqual(finished["completed"], 2)
        self.assertFalse(finished["cursor_called"])
        self.assertEqual(finished["additional_cost_krw"], 0)
        self.assertEqual(run_pilot_cycles(queue, [{"task_id": "four"}], worker, backup=empty_queue(), armed=True)["reason"], "automatic execution is stopped")
        self.assertEqual(calls, ["one", "two"])
        failed_queue = empty_queue()
        failed = run_pilot_cycles(failed_queue, [{"task_id": "fail"}, {"task_id": "next"}], worker, backup=empty_queue(), armed=True)
        self.assertTrue(failed["recovered"])
        self.assertEqual(failed["calls"], ["fail"])
        self.assertEqual(failed_queue.get("pilot_cycles"), [])
        crash_queue = empty_queue()
        crashed = run_pilot_cycles(crash_queue, [{"task_id": "kept"}, {"task_id": "boom", "crash_before": True}], worker, backup=empty_queue(), armed=True)
        self.assertTrue(crashed["recovered"])
        self.assertEqual([item["task_id"] for item in crash_queue.get("pilot_cycles") or []], ["kept"])
        self.assertEqual(crashed["calls"], ["kept"])
        stopped_exchange = []
        terminated = []
        exchange_queue = empty_queue()
        exchange_queue["pilot_cycles"].append({"task_id": "kept", "verified": True})
        failed_exchange = exchange_watcher(preflight=passed, observed={"pid": 4242, "started_at": "2026-12-06T00:00:00+00:00", "path": "python.exe"}, expected_pid=4242, expected_started_at="2026-12-06T00:00:00+00:00", backup_matches=True, stop=stopped_exchange.append, start=lambda: 7070, health=lambda pid: pid != 7070, terminate=terminated.append, restart=lambda: 4242, queue=exchange_queue, backup=empty_queue())
        self.assertEqual(stopped_exchange, [4242])
        self.assertEqual(terminated, [7070])
        self.assertNotIn(4242, terminated)
        self.assertEqual(failed_exchange["restarted_pid"], 4242)
        self.assertTrue(failed_exchange["restart_healthy"])
        self.assertTrue(failed_exchange["recovered"])
        self.assertFalse(failed_exchange["cursor_called"])
        self.assertEqual([item["task_id"] for item in exchange_queue.get("pilot_cycles") or []], ["kept"])

    def test_live_calls_recheck_usage_and_do_not_write_the_ledger(self):
        now = datetime(2026, 12, 6, 4, 59, tzinfo=timezone.utc)
        missing = Path(tempfile.mkdtemp()) / "pilot-execution-ledger.json"
        blocked = execute_included_cycles(ledger_path=missing, tasks=[{"task_id": "one"}], usage_reader=lambda: {}, adapter=lambda task: {"cursor_called": True}, verifier=lambda result: True, now=now, backup=empty_queue())
        self.assertFalse(missing.exists())
        self.assertFalse(blocked["cursor_called"])
        self.assertEqual(blocked["operator_action"], "승인 화면의 영수증을 로컬 승인 원장에 직접 저장하라")
        self.assertEqual(blocked["entry"], "execute_included_cycles")
        self.assertIn(str(pilot_ledger_path()), operator_approval_page({"request_id": "ASV-LIVE-EXECUTION-FINAL-V1"}))
        self.assertIn("저장하지 않는다", operator_approval_page({"request_id": "ASV-LIVE-EXECUTION-FINAL-V1"}))
        command = official_included_command("report the diff")
        self.assertNotIn("--force", command)
        self.assertNotIn("--yolo", command)
        self.assertNotIn("--trust", command)
        self.assertEqual(command[3], "composer-2.5")
        scope = pilot_scope_digest(task_id="ASV-LIVE-EXECUTION-FINAL-V1", expected_pid=22348, expected_started_at="2026-12-05T02:46:42Z", expected_sha="b" * 40, expires_at="2026-12-06T06:00:00+00:00", max_uses=2)
        receipt = {"schema_version": "apf.owner-approval-receipt/1.0", "state": "OWNER_APPROVED", "request_id": "ASV-LIVE-EXECUTION-FINAL-V1", "scope_digest": scope, "approver": "operator", "approved_at": "2026-12-06T04:50:00+00:00", "allowed_paths": ["src/apf/development_control.py"], "allowed_operations": ["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"]}
        from apf.self_improvement_execution import parse_approval_receipt
        parsed = parse_approval_receipt(receipt, source_commit_sha="b" * 40)
        entry = {**parsed.canonical_document(), "receipt_digest": parsed.digest(), "expires_at": "2026-12-06T06:00:00+00:00", "expected_pid": 22348, "expected_started_at": "2026-12-05T02:46:42Z", "expected_sha": "b" * 40, "max_uses": 2, "consumed": 0, "reservations": [], "model": "composer-2.5", "fast": False}
        with tempfile.TemporaryDirectory() as directory:
            ledger_path = Path(directory) / "pilot-execution-ledger.json"
            ledger_path.write_text(json.dumps({"schema_version": "apf.owner-approval-ledger/1.0", "entries": [entry]}), encoding="utf-8")
            reads = []
            adapter_calls = []
            def reader():
                reads.append(len(reads) + 1)
                on_demand = len(reads) == 2
                return {"approval_mode": "allowlist", "on_demand_enabled": on_demand, "usage_confirmed": True, "cursor_remaining_percent": 27, "other_remaining_percent": 91, "observed_at": now.isoformat(), "files_match_head": True, "head_sha": "b" * 40, "expected_sha": "b" * 40, "selected_model": "composer-2.5", "fast": False, "request_id": "ASV-LIVE-EXECUTION-FINAL-V1", "source_commit_sha": "b" * 40, "receipt": receipt, "paths": ["src/apf/development_control.py"], "operations": ["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"]}
            def adapter(task):
                adapter_calls.append(task["task_id"])
                return {"adapter": "official-cli", "cursor_called": True, "tests_passed": True, "head_sha": "b" * 40, "additional_cost_krw": 0}
            stopped = execute_included_cycles(ledger_path=ledger_path, tasks=[{"task_id": "one"}, {"task_id": "two"}], usage_reader=reader, adapter=adapter, verifier=lambda result: verify_cycle_evidence(result, expected_sha="b" * 40), now=now, backup=empty_queue())
            self.assertEqual(adapter_calls, ["one"])
            self.assertEqual(len(reads), 2)
            self.assertIn("on-demand is not confirmed off", stopped["reason"])
            self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]["consumed"], 1)
            ledger_path.write_text(json.dumps({"schema_version": "apf.owner-approval-ledger/1.0", "entries": [{**entry}]}), encoding="utf-8")
            def stable_reader():
                reads.append("stable")
                return {"approval_mode": "allowlist", "on_demand_enabled": False, "usage_confirmed": True, "cursor_remaining_percent": 27, "other_remaining_percent": 91, "observed_at": now.isoformat(), "files_match_head": True, "head_sha": "b" * 40, "expected_sha": "b" * 40, "selected_model": "composer-2.5", "fast": False, "request_id": "ASV-LIVE-EXECUTION-FINAL-V1", "source_commit_sha": "b" * 40, "receipt": receipt, "paths": ["src/apf/development_control.py"], "operations": ["RUN_INCLUDED_CYCLE", "WATCHER_REPLACE"]}
            finished = execute_included_cycles(ledger_path=ledger_path, tasks=[{"task_id": "alpha"}, {"task_id": "beta"}, {"task_id": "gamma"}], usage_reader=stable_reader, adapter=adapter, verifier=lambda result: verify_cycle_evidence(result, expected_sha="b" * 40), now=now, backup=empty_queue())
            self.assertEqual(finished["completed"], 2)
            self.assertEqual([item["task_id"] for item in finished["calls"]], ["alpha", "beta"])
            self.assertFalse(finished["auto_execute"])
            self.assertEqual(finished["additional_cost_krw"], 0)
            self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]["consumed"], 2)
            self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]["reservations"], [])
            ledger_path.write_text(json.dumps({"schema_version": "apf.owner-approval-ledger/1.0", "entries": [{**entry}]}), encoding="utf-8")
            unverified = execute_included_cycles(ledger_path=ledger_path, tasks=[{"task_id": "bad"}, {"task_id": "next"}], usage_reader=stable_reader, adapter=lambda task: {"adapter": "official-cli", "cursor_called": True, "tests_passed": False, "head_sha": "b" * 40, "additional_cost_krw": 0}, verifier=lambda result: verify_cycle_evidence(result, expected_sha="b" * 40), now=now, backup=empty_queue())
            self.assertEqual(unverified["calls"], [])
            self.assertEqual(unverified["reason"], "pilot result was not independently verified")
            saved = json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]
            self.assertEqual(saved["consumed"], 0)
            self.assertEqual(saved["reservations"], [])
            crashed = execute_included_cycles(ledger_path=ledger_path, tasks=[{"task_id": "crash", "crash_after_reserve": True}], usage_reader=stable_reader, adapter=adapter, verifier=lambda result: True, now=now, backup=empty_queue())
            self.assertTrue(crashed["recovered"])
            self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]["consumed"], 0)
            self.assertEqual(json.loads(ledger_path.read_text(encoding="utf-8"))["entries"][0]["reservations"], [])
        self.assertEqual(operator_next_action("selected model is outside the included pool"), "포함 풀의 Composer 2.5를 선택한 뒤 같은 실행 진입점을 다시 실행하라")


if __name__ == "__main__":
    unittest.main()
