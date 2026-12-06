import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from scripts.allowed_branch_continue import (
    PROFILES,
    TEST_TIMEOUT_SECONDS,
    ContinueError,
    _lock_is_stale,
    _minimal_env,
    _restore,
    allowed_branch,
    isolation_facts,
    continue_allowed,
    git,
    main,
    safe_paths,
)

FOUNDRY = "https://github.com/NurionHoldings/ARKAON-Pattern-Foundry.git"
BRANCH = "feat/image-quality-guard"


def run(repo: Path, *args: str) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True)
    return completed.stdout.strip()


def make_repo() -> tuple[tempfile.TemporaryDirectory, Path]:
    directory = tempfile.TemporaryDirectory()
    repo = Path(directory.name)
    run(repo, "init", "-b", BRANCH)
    note = repo / "note.txt"
    note.write_text("base\n", encoding="utf-8")
    run(repo, "add", "--", "note.txt")
    run(repo, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "base")
    run(repo, "remote", "add", "origin", FOUNDRY)
    return directory, repo


def stub(repo: Path, body: str) -> None:
    path = repo / "tests" / "test_allowed_branch_continue.py"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def write_policy(directory: Path, profiles=None) -> Path:
    body = {
        "schema_version": "arkaon.continue-policy/1",
        "source": "operator-local",
        "agent_calls_allowed": False,
        "profiles": {slug: list(argv) for slug, argv in (profiles or PROFILES).items()},
    }
    path = directory / "policy.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return path


class AllowedBranchContinueTests(unittest.TestCase):
    def setUp(self):
        self.policy_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.policy_dir.cleanup)
        self.policy = write_policy(Path(self.policy_dir.name))

    def continue_repo(self, repo: Path, paths: list[str], message: str):
        return continue_allowed(repo, paths, message, push=False, policy_path=self.policy)

    def test_only_exact_development_remotes_are_allowed(self):
        self.assertEqual(allowed_branch(FOUNDRY, BRANCH), BRANCH)
        self.assertEqual(
            allowed_branch("git@github.com:NurionHoldings/ARKAON-Promotion-Engine.git", "feat/promotion-network-v4"),
            "feat/promotion-network-v4",
        )
        for remote, branch in (
            (FOUNDRY, "main"),
            (FOUNDRY + ".evil.example", BRANCH),
            ("https://github.com/NurionHoldings/topgunkorea.git", "main"),
            ("https://example.invalid/ARKAON-Pattern-Foundry.git", BRANCH),
        ):
            with self.assertRaises(ContinueError):
                allowed_branch(remote, branch)
        with self.assertRaises(ContinueError):
            main(["--test-command", "python -c print(1)", "--message", "x", "--paths", "a"])

    def test_existing_staged_work_and_prior_edits_are_preserved(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        other = repo / "other.txt"
        other.write_text("safe\n", encoding="utf-8")
        run(repo, "add", "--", "other.txt")
        run(repo, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "other")
        other.write_text("operator other\n", encoding="utf-8")
        run(repo, "add", "--", "other.txt")
        note = repo / "note.txt"
        note.write_text("operator note\n", encoding="utf-8")
        with self.assertRaises(ContinueError):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertEqual(note.read_text(encoding="utf-8"), "operator note\n")
        self.assertEqual(other.read_text(encoding="utf-8"), "operator other\n")
        self.assertEqual(run(repo, "diff", "--cached", "--name-only"), "other.txt")
        self.assertEqual(run(repo, "rev-list", "--count", "HEAD"), "2")

    def test_failed_test_restores_the_captured_bytes_not_head(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        other = repo / "other.txt"
        other.write_text("operator other\n", encoding="utf-8")
        note = repo / "note.txt"
        note.write_text("operator note\n", encoding="utf-8")
        stub(repo, "raise SystemExit(1)\n")
        with self.assertRaisesRegex(ContinueError, "captured files"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertEqual(note.read_text(encoding="utf-8"), "operator note\n")
        self.assertEqual(other.read_text(encoding="utf-8"), "operator other\n")
        self.assertEqual(run(repo, "status", "--porcelain", "--", "other.txt"), "?? other.txt")
        self.assertEqual(run(repo, "rev-list", "--count", "HEAD"), "1")

    def test_timeout_and_outside_edit_do_not_commit(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        other = repo / "other.txt"
        other.write_text("operator other\n", encoding="utf-8")
        note = repo / "note.txt"
        note.write_text("operator note\n", encoding="utf-8")
        stub(repo, "import time\ntime.sleep(30)\n")
        import scripts.allowed_branch_continue as gate
        previous = gate.TEST_TIMEOUT_SECONDS
        gate.TEST_TIMEOUT_SECONDS = 1
        try:
            with self.assertRaisesRegex(ContinueError, "timed out"):
                self.continue_repo(repo, ["note.txt"], "must not commit")
        finally:
            gate.TEST_TIMEOUT_SECONDS = previous
        self.assertEqual(note.read_text(encoding="utf-8"), "operator note\n")
        self.assertEqual(other.read_text(encoding="utf-8"), "operator other\n")
        self.assertGreaterEqual(TEST_TIMEOUT_SECONDS, 60)

        note.write_text("base\n", encoding="utf-8")
        stub(repo, "from pathlib import Path\nPath('other.txt').write_text('changed\\n', encoding='utf-8')\n")
        result = self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertEqual(result["state"], "UNCHANGED")
        self.assertEqual(other.read_text(encoding="utf-8"), "operator other\n")
        self.assertFalse((repo / "changed-by-test.txt").exists())
        self.assertEqual(run(repo, "rev-list", "--count", "HEAD"), "1")

    def test_passed_profile_commits_only_the_listed_file(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        other = repo / "other.txt"
        other.write_text("operator other\n", encoding="utf-8")
        (repo / "note.txt").write_text("task result\n", encoding="utf-8")
        stub(repo, "")
        previous = {key: os.environ.get(key) for key in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")}
        os.environ.update({
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        })
        try:
            result = self.continue_repo(repo, ["note.txt"], "Record only the listed file.")
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(result["state"], "COMMITTED")
        self.assertFalse(result["pushed"])
        self.assertEqual(run(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"), "note.txt")
        self.assertEqual((repo / "note.txt").read_text(encoding="utf-8"), "task result\n")
        self.assertEqual(other.read_text(encoding="utf-8"), "operator other\n")
        self.assertNotIn("other.txt", run(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"))

    def test_forged_origin_lock_and_unsafe_paths_stop_before_a_commit(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        run(repo, "remote", "set-url", "origin", FOUNDRY + ".evil.example")
        note = repo / "note.txt"
        note.write_text("operator note\n", encoding="utf-8")
        with self.assertRaises(ContinueError):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertEqual(note.read_text(encoding="utf-8"), "operator note\n")
        self.assertEqual(run(repo, "rev-list", "--count", "HEAD"), "1")
        run(repo, "remote", "set-url", "origin", FOUNDRY)
        run(repo, "remote", "set-url", "--push", "origin", "https://example.invalid/push.git")
        with self.assertRaisesRegex(ContinueError, "push url"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        run(repo, "remote", "set-url", "--push", "origin", FOUNDRY)
        run(repo, "config", "--local", "url.https://example.invalid/.insteadOf", "https://github.com/NurionHoldings/")
        with self.assertRaisesRegex(ContinueError, "push url"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        with self.assertRaises(ContinueError):
            safe_paths(repo, ["*.txt"])
        with self.assertRaises(ContinueError):
            safe_paths(repo, [".git/config"])
        folder = repo / "folder"
        folder.mkdir()
        with self.assertRaises(ContinueError):
            safe_paths(repo, ["folder"])
        with self.assertRaises(ContinueError):
            git(repo, ["push", "--force", "origin", BRANCH])
        lock = repo / ".git" / "arkaon-continue.lock"
        lock.write_text(f"{os.getpid()}\n", encoding="ascii")
        with self.assertRaisesRegex(ContinueError, "already running"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        lock.write_text("99999999\n", encoding="ascii")
        with self.assertRaises(ContinueError):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertFalse(lock.exists())

    def test_clean_and_new_files_are_restored_and_links_are_rejected(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        clean = repo / "clean.txt"
        clean.write_text("clean\n", encoding="utf-8")
        run(repo, "add", "--", "clean.txt")
        run(repo, "-c", "user.email=test@example.com", "-c", "user.name=Test", "commit", "-m", "clean")
        snapshot, tracked_clean = __import__(
            "scripts.allowed_branch_continue", fromlist=["_capture"]
        )._capture(repo, [Path("note.txt")])
        clean.write_text("touched\n", encoding="utf-8")
        (repo / "new.txt").write_text("new\n", encoding="utf-8")
        _restore(repo, snapshot, tracked_clean)
        self.assertEqual(clean.read_text(encoding="utf-8"), "clean\n")
        self.assertFalse((repo / "new.txt").exists())
        link = repo / "linked.txt"
        try:
            link.symlink_to(repo / "note.txt")
        except OSError:
            link = None
        if link is not None:
            try:
                with self.assertRaisesRegex(ContinueError, "symlink"):
                    safe_paths(repo, ["linked.txt"])
            finally:
                link.unlink(missing_ok=True)
        fresh = repo / ".git" / "arkaon-continue.lock"
        fresh.write_text("", encoding="ascii")
        self.assertFalse(_lock_is_stale(fresh))
        os.utime(fresh, (time.time() - 5, time.time() - 5))
        self.assertTrue(_lock_is_stale(fresh))
        fresh.unlink()

    def test_a_widened_policy_is_rejected_in_a_clean_repository(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        widened = dict(PROFILES)
        widened["NurionHoldings/ARKAON-Pattern-Foundry"] = ("cmd.exe", "/c", "echo")
        bad = write_policy(Path(self.policy_dir.name), widened)
        with self.assertRaisesRegex(ContinueError, "fixed profile"):
            continue_allowed(repo, ["note.txt"], "must not commit", push=False, policy_path=bad)

    def test_a_changed_remote_is_put_back(self):
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        stub(
            repo,
            "import subprocess\n"
            "subprocess.check_call(['git', 'remote', 'set-url', 'origin', "
            "'git@github.com:NurionHoldings/ARKAON-Pattern-Foundry.git'])\n",
        )
        with self.assertRaisesRegex(ContinueError, "identity"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertEqual(run(repo, "remote", "get-url", "origin"), FOUNDRY)

    def test_policy_env_and_a_killed_lock_are_bounded(self):
        facts = isolation_facts()
        self.assertFalse(facts["os_firewall"])
        self.assertFalse(facts["os_job_object"])
        self.assertEqual(facts["boundary"], "process-and-environment")
        os.environ["ARKAON_SECRET"] = "planted"
        self.addCleanup(os.environ.pop, "ARKAON_SECRET", None)
        self.assertNotIn("ARKAON_SECRET", _minimal_env())
        probed = subprocess.run(
            [sys.executable, "-c", "import os; print('ARKAON_SECRET' in os.environ)"],
            capture_output=True,
            text=True,
            timeout=10,
            env=_minimal_env(),
            check=False,
        )
        self.assertEqual(probed.stdout.strip(), "False")
        directory, repo = make_repo()
        self.addCleanup(directory.cleanup)
        inside = write_policy(repo)
        with self.assertRaisesRegex(ContinueError, "outside the repository"):
            continue_allowed(repo, ["note.txt"], "must not commit", push=False, policy_path=inside)
        lock = repo / ".git" / "arkaon-continue.lock"
        holder = subprocess.Popen(
            [sys.executable, "-c", "import os,sys,time,pathlib; pathlib.Path(sys.argv[1]).write_bytes(f'{os.getpid()}\\n'.encode()); time.sleep(30)", str(lock)],
        )
        self.addCleanup(holder.kill)
        for _ in range(50):
            if lock.is_file():
                break
            time.sleep(0.05)
        with self.assertRaisesRegex(ContinueError, "already running"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        holder.kill()
        holder.wait(timeout=10)
        with self.assertRaisesRegex(ContinueError, "captured files"):
            self.continue_repo(repo, ["note.txt"], "must not commit")
        self.assertFalse(lock.exists())


class SupervisorGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = str(Path(__file__).resolve().parents[1] / "src")
        with patch.object(sys, "path", [src, *sys.path]):
            from apf import cli_readiness_probe, development_control, development_relay, development_watch

        cls.probe = cli_readiness_probe
        cls.control = development_control
        cls.relay = development_relay
        cls.watch = development_watch

    def test_five_second_run_wait_holds_only_this_task_and_its_dependents(self):
        tasks = [
            {"task_id": "needs-run"},
            {"task_id": "dependent", "dependencies": ["needs-run"]},
            {"task_id": "independent"},
        ]
        for elapsed, state in ((4999, "awaiting-run"), (5000, "held-no-response"),
                               (60000, "held-no-response"), (None, "unknown-held")):
            with self.subTest(elapsed=elapsed):
                result = self.control.ready_queue(tasks, local_run_waits_ms={"needs-run": elapsed})
                self.assertEqual(result["local_run_wait"], {"needs-run": state})
                self.assertEqual(result["ready"], ["independent"])
                self.assertEqual(result["held"], ["dependent", "needs-run"])
                self.assertFalse(result["execution_allowed"])
                self.assertFalse(result["cursor_called"])

    def test_conditional_receive_keeps_a_full_cached_page_open_to_new_pages(self):
        watch = self.watch
        with patch.object(watch, "_COMMENTS_PER_PAGE", 2):
            fetch = self._github_fixture([
                (200, {"ETag": '"first"'}, [1, 2]),
                (200, {"ETag": 'W/"empty"'}, []),
                (304, {}, []),
                (200, {"ETag": '"new"'}, [3]),
                (304, {}, []),
                (304, {}, []),
            ])
            reader = watch.ConditionalCommentReader(run=fetch)
            rows, statuses = reader.read()
            self.assertEqual(statuses, (200, 200))
            self.assertEqual([row["id"] for row in rows], [1, 2])
            rows[0]["id"] = 99
            rows, statuses = reader.read()
            self.assertEqual(statuses, (304, 200))
            self.assertEqual([row["id"] for row in rows], [1, 2, 3])
            self.assertEqual(reader.read()[1], (304, 304))
        calls = [call.args[0] for call in fetch.call_args_list]
        self.assertIn('If-None-Match: "first"', calls[2])
        self.assertIn('If-None-Match: W/"empty"', calls[3])
        self.assertIn('If-None-Match: "new"', calls[5])
        self.assertTrue(all(call[call.index("--method") + 1] == "GET" for call in calls))

    def test_rate_limit_and_offline_reads_leave_snapshot_and_intake_intact(self):
        watch = self.watch
        now = datetime(2026, 12, 6, 6, tzinfo=timezone.utc)
        task = "\n".join((
            "state: TASK_REQUEST", "task_id: fixture",
            "repository: NurionHoldings/ARKAON-Pattern-Foundry",
            "branch: feat/image-quality-guard", "cursor_auto_execute: false",
        ))
        with patch.object(watch, "_COMMENTS_PER_PAGE", 2), tempfile.TemporaryDirectory() as directory:
            response = self._github_fixture([
                (200, {"ETag": '"original"'}, [10, 11]),
                (200, {"ETag": '"tail"'}, []),
                (200, {"ETag": '"uncommitted"'}, [10, 11]),
                (429, {"Retry-After": "45", "X-RateLimit-Remaining": "0",
                       "X-RateLimit-Reset": "1110"}, []),
                subprocess.TimeoutExpired(["gh"], 12),
                (304, {}, []),
                (200, {"ETag": '"changed"'}, [{"id": 12, "body": task}]),
                (304, {}, []),
                (304, {}, []),
            ])
            reader = watch.ConditionalCommentReader(run=response, clock=lambda: 1000)
            path = Path(directory) / "queue.json"

            def receive():
                rows, _ = reader.read()
                self.relay.locked_update(path, lambda queue: watch.plan_watch(
                    rows, queue, [], now, receive_only=True,
                ))

            receive()
            before = path.read_bytes()
            with self.assertRaises(watch.ConditionalReadDeferred) as limited:
                receive()
            self.assertEqual(limited.exception.status, 429)
            self.assertEqual(watch.conditional_receive_delay(1, retry_after=limited.exception.retry_after), 111)
            with self.assertRaises(watch.ConditionalReadDeferred):
                receive()
            self.assertEqual(path.read_bytes(), before)
            receive()
            self.assertIn('If-None-Match: "original"', response.call_args_list[5].args[0])
            self.relay.locked_update(path, lambda q: q["waiting_comments"].append(12))
            receive()
            queue = self.relay.load_queue(path)
            self.assertEqual(queue["outbox"], [])
            self.assertEqual(queue["waiting_comments"], [12])
            self.assertEqual(queue["used_approvals"], [])
            self.assertEqual(queue["tasks"], {})
            self.assertEqual(watch.conditional_receive_delay(2, jitter_seconds=3), 63)
            self.assertEqual(watch.conditional_receive_delay(0), 15)

    def _github_fixture(self, pages):
        def result(page):
            if isinstance(page, Exception):
                return page
            status, headers, rows = page
            fields = "".join(f"{key}: {value}\r\n" for key, value in headers.items())
            body = json.dumps([{"id": row, "body": ""} if isinstance(row, int) else row for row in rows])
            payload = f"HTTP/2.0 {status}\r\n{fields}\r\n{body if status != 304 else ''}"
            return subprocess.CompletedProcess([], int(status != 200), payload.encode())

        return Mock(side_effect=[result(page) for page in pages])

    def test_isolated_conditional_loop_honors_backoff_and_resets_after_recovery(self):
        path = Path(__file__).resolve().parents[1] / "scripts" / "development-watch.py"
        spec = importlib.util.spec_from_file_location("watch_for_continue_test", path)
        script = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(script)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reader = Mock()
            reader.read.side_effect = [
                self.watch.ConditionalReadDeferred(429, 111),
                self.watch.ConditionalReadDeferred(),
                ([], (200,)),
                self.watch.ConditionalReadDeferred(),
            ]
            with (
                patch.object(script, "wait_for_stop", side_effect=[False, False, False, True]) as wait,
                patch.object(script, "_live_state", return_value=root / "reserved-live"),
                patch.object(script, "randint", return_value=3),
                patch.object(script.time, "monotonic", return_value=0),
                patch.object(script, "publish") as publish,
                patch("builtins.print"),
            ):
                script.run_receive_loop(root, interval=300, once=False, comments=None,
                                        publish_enabled=False, code_sha="", conditional_reader=reader)
            self.assertEqual([call.args[1] for call in wait.call_args_list], [111, 63, 15, 33])
            publish.assert_not_called()
            self.assertTrue(self.relay.load_queue(root / "queue.json")["publish_suppressed"])
            with patch.object(script, "_live_state", return_value=root):
                with self.assertRaisesRegex(RuntimeError, "live watcher state"):
                    script.run_receive_loop(root, interval=300, once=True, comments=None,
                                            publish_enabled=False, code_sha="", conditional_reader=reader)

    def test_unsettled_budget_remains_reserved_across_kst_day_and_month_rollover(self):
        account = {
            # Synthetic data for the local reservation check only: never a provider receipt.
            "usage_confirmed": True, "hard_cap_guaranteed": True, "provider_remaining_krw": 5000,
            "documented_period": "monthly", "plan_kind": "legacy", "on_demand_enabled": True,
        }
        for day in (29, 31):
            with self.subTest(day=day), tempfile.TemporaryDirectory() as directory:
                before = datetime(2026, 12, day, 14, 59, tzinfo=timezone.utc)
                after = before + timedelta(minutes=2)
                path = Path(directory) / "queue.json"

                def reserve(task_id, amount, now):
                    result = {}

                    def update(queue):
                        result.update(self.control.reserve_budget(
                            queue, task_id=task_id, requested_krw=amount, now=now,
                            account=account, receipt_authenticated=True,
                        ))

                    self.relay.locked_update(path, update)
                    return result

                self.assertTrue(reserve("pending", 800, before)["reservation_allowed"])
                self.assertTrue(reserve("small", 100, after)["reservation_allowed"])
                self.assertEqual(reserve("pending", 800, after)["reason"], "duplicate budget reservation")

                def add_history(queue):
                    current = self.control.kst_period_keys(after)
                    queue["budget_ledger"]["spent"] = [
                        {"task_id": "same-day", **current, "reserve_krw": 8200},
                        {"task_id": "same-month", "month": current["month"],
                         "day": current["month"] + "-01" if day == 29 else current["month"] + "-02",
                         "reserve_krw": 20300},
                    ]

                self.relay.locked_update(path, add_history)
                blocked = reserve("over-cap", 800, after)
                self.assertFalse(blocked["reservation_allowed"])
                self.assertFalse(blocked["execution_allowed"])
                self.assertIn("daily operator budget", blocked["reason"])
                self.assertIn("monthly operator budget", blocked["reason"])
                saved = self.relay.load_queue(path)["budget_ledger"]
                self.assertEqual([row["task_id"] for row in saved["reservations"]], ["pending", "small"])

    def test_paid_pilot_target_warns_without_relaxing_provider_period_bounds(self):
        now = datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)
        queue = self.relay.empty_queue()
        preview = self.control.preview_paid_pilot_budget
        fit = preview(queue, now=now, estimated_total_krw=4800,
                      provider_day_bound_krw=6000, provider_month_bound_krw=6000)
        self.assertTrue(fit["target_exceeded"])
        self.assertTrue(fit["budget_bounds_fit"])
        self.assertFalse(fit["reservation_allowed"])
        self.assertFalse(fit["execution_allowed"])
        self.assertFalse(fit["cursor_called"])
        self.assertIsNone(fit["actual_cost_krw"])
        self.assertEqual(queue["budget_ledger"], {})
        self.assertFalse(preview(queue, now=now, estimated_total_krw=2000)["target_exceeded"])
        for day_bound in (None, True, 10001):
            with self.subTest(day_bound=day_bound):
                result = preview(queue, now=now, provider_day_bound_krw=day_bound,
                                 provider_month_bound_krw=10000)
                self.assertFalse(result["budget_bounds_fit"])
                self.assertIn("KST day", result["reasons"][0])
        excess = preview(queue, now=now, estimated_total_krw=100,
                         provider_day_bound_krw=10000, provider_month_bound_krw=30001)
        self.assertFalse(excess["budget_bounds_fit"])
        self.assertIn("KST month", excess["reasons"][0])

    def test_paid_pilot_preview_counts_old_holds_and_blocks_unsettled_second_attempt(self):
        now = datetime(2026, 12, 6, 6, 0, tzinfo=timezone.utc)
        queue = self.relay.empty_queue()
        queue["budget_ledger"] = {
            "spent": [
                {"day": "2026-12-06", "month": "2026-12", "reserve_krw": 2000},
                {"day": "2026-12-05", "month": "2026-12", "reserve_krw": 24000},
            ],
            "reservations": [{"day": "2026-11-30", "month": "2026-11", "reserve_krw": 1000}],
        }
        before = json.dumps(queue)
        preview = self.control.preview_paid_pilot_budget
        bounds = {"provider_day_bound_krw": 7000, "provider_month_bound_krw": 3000}
        first = preview(queue, now=now, **bounds)
        self.assertTrue(first["budget_bounds_fit"])
        self.assertEqual((first["remaining_day_krw"], first["remaining_month_krw"]), (7000, 3000))
        second = preview(queue, now=now, second_attempt=True, **bounds)
        self.assertFalse(second["budget_bounds_fit"])
        self.assertIn("unsettled budget reservation blocks another pilot attempt", second["reasons"])
        self.assertEqual(json.dumps(queue), before)

    def test_isolated_readiness_never_passes_comment_content_or_secrets_to_cli(self):
        module = self.probe
        comment = {
            "id": 31,
            "body": (
                "state: NEXT_TASK\ntask_id: read-only\n"
                f"repository: {module.REPOSITORY}\nbranch: {module.BRANCH}\n"
                "cursor_auto_execute: false\nbudget_limit: 0\nuntrusted content\n"
            ),
        }
        node, entry = Path("node"), Path("index.js")
        outputs = [
            f'{module.CURSOR_PROBE["official_cli_version"]}\n'.encode(),
            b'{"isAuthenticated":true,"email":"private-email"}',
            f"\t{module.MODELS[0]}  Display Name\nprivate-model\n".encode(),
        ]
        with (
            patch.object(module, "_read_comment", return_value=comment),
            patch.object(module, "_installed_bundle", return_value=(node, entry)),
            patch.dict(os.environ, {"NODE_OPTIONS": "private-options", "CURSOR_API_KEY": "private-key"}),
            patch.object(module.subprocess, "run", side_effect=[
                subprocess.CompletedProcess([], 0, stdout, b"private-stderr") for stdout in outputs
            ]) as run_cli,
        ):
            report = module.readiness_report(31)
        self.assertEqual(report["isolated_watcher_receive"], "waiting")
        self.assertEqual(
            [call.args[0] for call in run_cli.call_args_list],
            [
                ["node", "index.js", "--version"],
                ["node", "index.js", "status", "--format", "json"],
                ["node", "index.js", "models"],
            ],
        )
        for call in run_cli.call_args_list:
            self.assertFalse({"NODE_OPTIONS", "CURSOR_API_KEY"} & call.kwargs["env"].keys())
            self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
            self.assertEqual(call.kwargs["timeout"], 15)
            self.assertFalse(Path(call.kwargs["cwd"]).exists())
        self.assertNotIn("private-", json.dumps(report))
        self.assertEqual(report["verification"], {
            "non_generative_readiness": True,
            "usage_or_cost_verified": False,
            "execution_allowed": False,
            "cursor_called": False,
        })
        report["probe"]["checks"][1]["sanitized_stdout"]["authenticated"] = False
        self.assertFalse(module.verify_cli_observations(report["probe"])["non_generative_readiness"])

    def test_timeout_and_unrecognized_output_do_not_verify_readiness(self):
        module = self.probe
        with (
            patch.object(module, "_installed_bundle", return_value=(Path("node"), Path("index.js"))),
            patch.object(module.subprocess, "run", side_effect=[
                subprocess.TimeoutExpired(["node"], 15, output=b"private-data"),
                subprocess.CompletedProcess([], 0, b'{"isAuthenticated":"true"}'),
                subprocess.CompletedProcess([], 1, b"private-data"),
            ]),
        ):
            probe = module.probe_cli()
        self.assertEqual([row["status"] for row in probe["checks"]],
                         ["timeout", "unrecognized-output", "exit-error"])
        self.assertNotIn("private-data", json.dumps(probe))
        self.assertFalse(module.verify_cli_observations(probe)["non_generative_readiness"])

    def test_wrong_github_issue_or_execution_request_never_reaches_cli(self):
        module = self.probe
        comment = {"id": 31, "issue_url": module.ISSUE_URL + "0", "body": ""}
        with patch.object(module.subprocess, "run", return_value=subprocess.CompletedProcess(
            [], 0, json.dumps(comment).encode(),
        )) as gh:
            with self.assertRaisesRegex(RuntimeError, "Foundry issue 191"):
                module.readiness_report(31)
            gh.assert_called_once()
            self.assertIn("GET", gh.call_args.args[0])

        comment["body"] = (
            "state: TASK_REQUEST\ntask_id: read-only\n"
            f"repository: {module.REPOSITORY}\nbranch: {module.BRANCH}\n"
            "cursor_auto_execute: true\n"
        )
        with patch.object(module, "_read_comment", return_value=comment), patch.object(module, "probe_cli") as cli:
            with self.assertRaisesRegex(RuntimeError, "outside the read-only"):
                module.readiness_report(31)
            cli.assert_not_called()


def load_tests(loader, tests, _pattern):
    # Keep the fixed profile command while also exercising the existing owner journal suite.
    src = str(Path(__file__).resolve().parents[1] / "src")
    with patch.object(sys, "path", [src, *sys.path]):
        from tests import test_supervisor_activation

    tests.addTests(loader.loadTestsFromModule(test_supervisor_activation))
    return tests


if __name__ == "__main__":
    unittest.main()
