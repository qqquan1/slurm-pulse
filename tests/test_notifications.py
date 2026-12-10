from datetime import datetime

from slurm_pulse.config import AppConfig
from slurm_pulse.models import Job, Snapshot
from slurm_pulse.store import Store
from slurm_pulse.tracker import Tracker


def _epoch(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def _snapshot(job: Job, timestamp: float) -> Snapshot:
    return Snapshot(timestamp=timestamp, my_jobs=[job], all_jobs=[job])


def _tracker(tmp_path) -> Tracker:
    return Tracker(Store(tmp_path / "state.db"), AppConfig())


def test_first_launch_never_replays_history(tmp_path):
    tracker = _tracker(tmp_path)
    terminal = Job(
        job_id="100",
        name="old",
        state="COMPLETED",
        start_time="2026-12-08T09:00:00",
        end_time="2026-12-08T10:00:00",
        source="sacct",
    )
    assert tracker.process(_snapshot(terminal, 1000.0), previous_poll_ts=None) == []
    # Seeing the same historical job again is still silent.
    assert tracker.process(_snapshot(terminal, 1030.0), previous_poll_ts=1000.0) == []
    assert tracker.store.recent_events() == []


def test_sacct_short_job_after_last_poll_notifies_once(tmp_path):
    tracker = _tracker(tmp_path)
    ended = _epoch("2026-12-08T09:59:30")
    job = Job(
        job_id="101",
        name="short",
        state="COMPLETED",
        start_time="2026-12-08T09:00:00",
        end_time="2026-12-08T09:59:30",
        source="sacct",
    )
    events = tracker.process(_snapshot(job, ended + 30), previous_poll_ts=ended - 30)
    assert len(events) == 1
    assert events[0].kind == "job_end"
    assert "sacct" in events[0].body
    assert "两次轮询" in events[0].body

    assert tracker.process(_snapshot(job, ended + 60), previous_poll_ts=ended + 30) == []
    assert len(tracker.store.recent_events()) == 1


def test_sacct_historical_job_before_last_poll_is_silent(tmp_path):
    tracker = _tracker(tmp_path)
    ended = _epoch("2026-12-08T08:10:00")
    job = Job(
        job_id="102",
        name="history",
        state="FAILED",
        start_time="2026-12-08T08:00:00",
        end_time="2026-12-08T08:10:00",
        source="sacct",
    )
    assert tracker.process(_snapshot(job, ended + 60), previous_poll_ts=ended + 30) == []
    assert tracker.store.recent_events() == []


def test_restart_offline_completion_mentions_offline_gap(tmp_path):
    tracker = _tracker(tmp_path)
    running = Job(
        job_id="103",
        name="train",
        state="RUNNING",
        start_time="2026-12-08T08:00:00",
        elapsed_seconds=3600,
    )
    assert tracker.process(_snapshot(running, 1000.0), previous_poll_ts=None) == []

    completed = Job(
        job_id="103",
        name="train",
        state="COMPLETED",
        start_time="2026-12-08T08:00:00",
        end_time="2026-12-08T10:00:00",
        elapsed_seconds=7200,
        exit_code="0:0",
        source="sacct",
    )
    events = tracker.process(_snapshot(completed, 2000.0), previous_poll_ts=1000.0)
    assert len(events) == 1
    assert "没有成功采集到状态" in events[0].body
    assert tracker.process(_snapshot(completed, 2030.0), previous_poll_ts=2000.0) == []


def test_jobid_reuse_gets_its_own_terminal_event(tmp_path):
    tracker = _tracker(tmp_path)
    old_running = Job(
        job_id="200",
        name="old",
        state="RUNNING",
        start_time="2026-12-08T09:00:00",
    )
    assert tracker.process(_snapshot(old_running, 1000.0), previous_poll_ts=None) == []

    old_done = Job(
        job_id="200",
        name="old",
        state="COMPLETED",
        start_time="2026-12-08T09:00:00",
        end_time="2026-12-08T10:00:00",
        source="sacct",
    )
    first = tracker.process(_snapshot(old_done, 1100.0), previous_poll_ts=1000.0)
    assert len(first) == 1

    new_running = Job(
        job_id="200",
        name="new",
        state="RUNNING",
        start_time="2026-12-10T09:00:00",
    )
    assert tracker.process(_snapshot(new_running, 2000.0), previous_poll_ts=1100.0) == []

    new_done = Job(
        job_id="200",
        name="new",
        state="COMPLETED",
        start_time="2026-12-10T09:00:00",
        end_time="2026-12-10T10:00:00",
        source="sacct",
    )
    second = tracker.process(_snapshot(new_done, 2100.0), previous_poll_ts=2000.0)
    assert len(second) == 1
    assert first[0].dedupe_key != second[0].dedupe_key
    assert len(tracker.store.recent_events()) == 2


def test_short_job_reusing_terminal_jobid_is_announced(tmp_path):
    tracker = _tracker(tmp_path)
    old = Job(
        job_id="300",
        name="old",
        state="COMPLETED",
        start_time="2026-12-08T09:00:00",
        end_time="2026-12-08T10:00:00",
        source="sacct",
    )
    assert tracker.process(_snapshot(old, _epoch("2026-12-08T10:10:00")), previous_poll_ts=None) == []

    new = Job(
        job_id="300",
        name="new-short",
        state="COMPLETED",
        start_time="2026-12-10T09:00:00",
        end_time="2026-12-10T09:00:20",
        source="sacct",
    )
    ended = _epoch("2026-12-10T09:00:20")
    events = tracker.process(_snapshot(new, ended + 30), previous_poll_ts=ended - 30)
    assert len(events) == 1
    assert events[0].dedupe_key != "end:300:COMPLETED"
    assert len(tracker.store.recent_events()) == 1
