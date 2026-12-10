import time

from slurm_pulse.models import Event, Job
from slurm_pulse.store import Store


def test_job_progress_roundtrip(tmp_path):
    store = Store(tmp_path / "state.db")
    job = Job(job_id="1", name="train", user="alice", state="RUNNING")
    store.upsert_job(job, now=100.0)
    store.update_progress("1", 0.42, "step 42/100", 110.0)

    fraction, timestamp, text = store.get_progress("1")
    assert fraction == 0.42
    assert timestamp == 110.0
    assert text == "step 42/100"


def test_recent_jobs_returns_terminal_history_newest_first(tmp_path):
    store = Store(tmp_path / "state.db")
    store.upsert_job(
        Job(job_id="1", name="running", user="alice", state="RUNNING"),
        now=100.0,
    )
    store.upsert_job(
        Job(
            job_id="2",
            name="older",
            user="alice",
            state="COMPLETED",
            node_list="gpu02",
            gres="gpu:2",
            partition="gpu",
            elapsed_seconds=60,
            end_time="2026-12-08T10:00:00",
        ),
        now=200.0,
    )
    store.upsert_job(
        Job(
            job_id="3",
            name="newer",
            user="alice",
            state="FAILED",
            node_list="gpu01",
            gres="gpu:4",
            partition="gpu",
            exit_code="1:0",
            end_time="2026-12-08T11:00:00",
        ),
        now=300.0,
    )

    jobs = store.recent_jobs()
    assert [job.job_id for job in jobs] == ["3", "2"]
    assert jobs[0].node_list == "gpu01"
    assert jobs[0].gres == "gpu:4"
    assert jobs[0].partition == "gpu"
    assert jobs[0].exit_code == "1:0"
    assert jobs[1].node_list == "gpu02"


def test_event_deduplication(tmp_path):
    store = Store(tmp_path / "state.db")
    event = Event(kind="job_end", title="done", body="job 1", job_id="1", dedupe_key="end:1")
    assert store.record_event(event) is not None
    assert store.record_event(event) is None
    assert len(store.pending_events()) == 1

    event_id = store.pending_events()[0]["id"]
    store.mark_event_notified(event_id)
    assert store.pending_events() == []
