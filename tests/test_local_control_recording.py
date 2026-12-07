import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier

import pytest

from apf.collaboration_engine import (
    CollaborationError,
    accept_stored,
    load_store,
    open_request,
    standard_roster,
)
from apf.development_control import consume_activation, recover_queue, run_cutover
from apf.development_relay import (
    bind_approval,
    empty_queue,
    ingest,
    load_queue,
    locked_update,
)
from apf.development_watch import plan_watch

NOW = datetime(2026, 12, 7, tzinfo=UTC)
REPO = "NurionHoldings/ARKAON-Pattern-Foundry"
BRANCH = "feat/image-quality-guard"
AUTHOR = "NurionHoldings"


def _intake(item, state="TASK_REQUEST"):
    body = f"state: {state}\nrepository: {REPO}\nbranch: {BRANCH}\ntask_id: task-{item}"
    comment = {"id": item, "author": AUTHOR, "body": body}
    approval = bind_approval(
        task_id=f"task-{item}", comment_id=item, body=body, repository=REPO,
        branch=BRANCH, expires_at=(NOW + timedelta(hours=1)).isoformat(),
    )
    return comment, approval


def _commit(path, comment, approval):
    return locked_update(
        path, lambda queue: ingest(
            [comment], queue, approval=approval, now=NOW, grants={approval["digest"]},
        ),
    )


@pytest.mark.parametrize("size", [8, 32, 100])
@pytest.mark.parametrize("_repeat", range(3))
def test_parallel_records_keep_every_task_approval_and_history(tmp_path, size, _repeat):
    queue_path = tmp_path / "queue.json"
    store_path = tmp_path / "cycle.json"
    roster = standard_roster()
    start = Barrier(size, timeout=20)

    def submit(item):
        comment, approval = _intake(item)
        document = open_request(
            roster=roster, identity_id="eternion", secret="eternion-local",
            task_id=f"task-{item}", repository=REPO, branch=BRANCH,
            comment_id=item, objective="Synthetic record",
        )
        start.wait()
        _commit(queue_path, comment, approval)
        accept_stored(store_path, document)

    with ThreadPoolExecutor(max_workers=size) as pool:
        list(pool.map(submit, range(1, size + 1)))
    queue = load_queue(queue_path)
    store = load_store(store_path)
    assert set(queue["tasks"]) == {f"task-{item}" for item in range(1, size + 1)}
    assert len(queue["used_approvals"]) == len(set(queue["used_approvals"])) == size
    assert sorted(row["comment_id"] for row in queue["history"]) == list(range(1, size + 1))
    assert sorted(row["comment_id"] for row in store["tasks"].values()) == list(range(1, size + 1))
    assert not list(tmp_path.glob("*.lock"))


def test_parallel_duplicate_does_not_consume_a_second_approval_or_record(tmp_path):
    queue_path, store_path = tmp_path / "queue.json", tmp_path / "cycle.json"
    comment, approval = _intake(1)
    document = open_request(
        roster=standard_roster(), identity_id="eternion", secret="eternion-local",
        task_id="task-1", repository=REPO, branch=BRANCH, comment_id=1, objective="Synthetic record",
    )
    start = Barrier(32, timeout=20)

    def duplicate(_):
        start.wait()
        _commit(queue_path, comment, approval)
        try:
            accept_stored(store_path, document)
        except CollaborationError as error:
            assert str(error) == "work already accepted"
            return False
        return True

    with ThreadPoolExecutor(max_workers=32) as pool:
        assert sum(pool.map(duplicate, range(32))) == 1
    queue = load_queue(queue_path)
    assert list(queue["tasks"]) == ["task-1"]
    assert queue["used_approvals"] == [approval["digest"]]
    assert len(queue["history"]) == len(load_store(store_path)["tasks"]) == 1


def test_separate_processes_serialize_on_the_same_record(tmp_path):
    path = tmp_path / "queue.json"
    code = """
import sys, time
from pathlib import Path
from apf.development_relay import locked_update
path, writer = Path(sys.argv[1]), int(sys.argv[2])
sys.stdin.readline()
for slot in range(8):
    def change(queue):
        time.sleep(0.005)
        queue['history'].append({'writer': writer, 'slot': slot})
    locked_update(path, change)
"""
    src = Path(__file__).resolve().parents[1] / "src"

    def run(writer):
        return subprocess.run(
            [sys.executable, "-c", code, str(path), str(writer)], input=b"start\n",
            cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(src)}, timeout=30, check=False,
        ).returncode

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert list(pool.map(run, range(4))) == [0] * 4
    records = load_queue(path)["history"]
    assert len(records) == 32
    assert {(row["writer"], row["slot"]) for row in records} == {
        (writer, slot) for writer in range(4) for slot in range(8)
    }


@pytest.mark.parametrize("exit_phase", ["staged", "replaced"])
def test_process_death_preserves_atomic_record_and_allows_next_writer(tmp_path, exit_phase):
    path = tmp_path / "queue.json"
    _commit(path, *_intake(1))
    original = path.read_bytes()
    # The fixture child exits without running context managers, as on a crash.
    code = """
import os, sys
from pathlib import Path
from apf.development_relay import locked_update
path, phase = Path(sys.argv[1]), sys.argv[2]
fsync, replace = os.fsync, Path.replace
def staged(fd):
    fsync(fd)
    if phase == 'staged':
        os._exit(73)
def replaced(self, target):
    result = replace(self, target)
    if phase == 'replaced':
        os._exit(73)
    return result
os.fsync, Path.replace = staged, replaced
def change(queue):
    queue['used_approvals'].append('child-consumed')
    queue['tasks']['child'] = {'task_id': 'child'}
    queue['history'].append({'task_id': 'child'})
locked_update(path, change)
"""
    src = Path(__file__).resolve().parents[1] / "src"
    process = subprocess.run(
        [sys.executable, "-c", code, str(path), exit_phase],
        cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(src)}, timeout=20, check=False,
    )
    assert process.returncode == 73
    if exit_phase == "staged":
        assert path.read_bytes() == original
    _commit(path, *_intake(2))
    queue = load_queue(path)
    committed = exit_phase == "replaced"
    assert ("child" in queue["tasks"]) is committed
    assert ("child-consumed" in queue["used_approvals"]) is committed
    assert any(row["task_id"] == "child" for row in queue["history"]) is committed
    assert {"task-1", "task-2"} <= queue["tasks"].keys()
    assert not path.with_suffix(".lock").exists()


def test_technical_support_is_reference_only_and_cannot_launder_a_task(tmp_path):
    support, approval = _intake(10, "TECHNICAL_SUPPORT")
    task, _ = _intake(11)
    mixed = {**support, "id": 12, "body": f"{support['body']}\n{task['body']}"}
    forged = {**support, "id": 13, "author": "untrusted"}
    queue_path = tmp_path / "queue.json"
    queue = empty_queue()
    queue["watermark_set"] = True
    assert plan_watch([support, forged, mixed], queue, [], NOW, receive_only=True) == []
    assert plan_watch([support, forged, mixed], queue, [approval], NOW) == []
    assert not queue["used_approvals"] and not queue["tasks"]
    references = queue["preserved_fields"]["technical_support"]
    assert list(references) == ["10"]
    assert references["10"]["kind"] == "reference-only"
    assert references["10"]["execution_allowed"] is False
    assert "body" not in references["10"]

    locked_update(queue_path, lambda saved: saved.update(queue))
    later, _ = _intake(14, "TECHNICAL_SUPPORT")
    current = empty_queue()
    plan_watch([later], current, [], NOW, receive_only=True)
    merged = recover_queue(load_queue(queue_path), current)
    assert set(merged["preserved_fields"]["technical_support"]) == {"10", "14"}


def test_recovery_keeps_saved_approval_and_its_job_when_only_newer_records_are_present(tmp_path):
    older, current = tmp_path / "old.json", tmp_path / "new.json"
    _commit(older, *_intake(1))
    _commit(current, *_intake(2))
    merged = recover_queue(load_queue(older), load_queue(current))
    assert set(merged["tasks"]) == {"task-1", "task-2"}
    assert len(merged["used_approvals"]) == len(merged["history"]) == 2


def test_cutover_failure_does_not_erase_a_persisted_consumption(tmp_path):
    queue_path = tmp_path / "queue.json"
    digest = "a" * 64
    observed = {"pid": 4242, "started_at": NOW.isoformat()}
    stops = []

    def failed_health(_pid):
        _commit(queue_path, *_intake(1))
        locked_update(queue_path, lambda queue: consume_activation(queue, digest))
        return False

    options = {
        "queue_path": queue_path, "backup": empty_queue(), "observed": observed,
        "expected_pid": 4242, "expected_started_at": observed["started_at"],
        "operator": {"operator_authenticated": True, "digest": digest}, "stop": stops.append,
        "start": lambda: 4243, "health": failed_health,
    }
    restored = run_cutover(**options)
    assert restored["recovered"] and restored["approval_consumed"]
    queue = load_queue(queue_path)
    assert digest in queue["used_approvals"]
    assert "task-1" in queue["tasks"] and len(queue["history"]) == 1
    assert not queue["approval_reservations"]
    assert run_cutover(**options)["reason"] == "approval already used"
    assert stops == [4242]
