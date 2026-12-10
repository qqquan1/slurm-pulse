import time

from slurm_pulse.config import AppConfig
from slurm_pulse.models import Job, Snapshot
from slurm_pulse.store import Store
from slurm_pulse.tracker import Tracker


def _snapshot(job: Job) -> Snapshot:
    return Snapshot(timestamp=time.time(), my_jobs=[job], all_jobs=[job])


def test_job_start_and_end_events(tmp_path):
    store = Store(tmp_path / "state.db")
    tracker = Tracker(store, AppConfig())

    pending = Job(job_id="1", name="train", user="alice", state="PENDING")
    assert tracker.process(_snapshot(pending)) == []

    running = Job(
        job_id="1",
        name="train",
        user="alice",
        state="RUNNING",
        elapsed_seconds=10,
        node_list="gpu01",
        partition="gpu",
    )
    events = tracker.process(_snapshot(running))
    assert len(events) == 1
    assert events[0].kind == "job_start"

    completed = Job(
        job_id="1",
        name="train",
        user="alice",
        state="COMPLETED",
        elapsed_seconds=100,
        node_list="gpu01",
        exit_code="0:0",
    )
    events = tracker.process(_snapshot(completed))
    assert len(events) == 1
    assert events[0].kind == "job_end"
    assert "任务完成" in events[0].title

    # Same terminal state again must not re-notify.
    assert tracker.process(_snapshot(completed)) == []
    assert len(store.recent_events()) == 2
