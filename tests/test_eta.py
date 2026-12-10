from slurm_pulse.eta import estimate_eta, parse_progress
from slurm_pulse.models import Job


def test_tqdm_progress():
    progress = parse_progress("Epoch 3/8\n 37%|███▋      | 370/1000 [02:12<03:48,  2.76it/s]")
    assert progress is not None
    assert abs(progress.fraction - 0.37) < 1e-6
    assert progress.remaining_seconds == 3 * 60 + 48


def test_epoch_and_step_progress():
    epoch = parse_progress("Epoch 3/8 loss=1.842")
    assert epoch is not None and abs(epoch.fraction - 0.375) < 1e-6

    step = parse_progress("step 1200/5000 loss=0.421")
    assert step is not None and abs(step.fraction - 0.24) < 1e-6


def test_rate_based_eta():
    job = Job(job_id="1", state="RUNNING", elapsed_seconds=3600)
    progress = parse_progress("step 370/1000")
    eta, source = estimate_eta(
        job,
        progress,
        previous_fraction=0.30,
        previous_timestamp=1000.0,
        now=1060.0,
    )
    assert source == "log"
    assert eta is not None and 500 <= eta <= 580


def test_slurm_deadline_fallback():
    job = Job(job_id="1", state="RUNNING", time_left_seconds=7200)
    eta, source = estimate_eta(job, None, previous_fraction=None, previous_timestamp=None, now=1.0)
    assert (eta, source) == (7200, "slurm")


def test_pending_and_terminal_labels():
    pending = Job(
        job_id="1",
        state="PENDING",
        start_time="2026-12-08T19:30:00",
        reason="Resources",
    )
    assert pending.eta_label() == "12-08 19:30 开始 · 资源不足"

    completed = Job(job_id="2", state="COMPLETED", time_left_seconds=3600)
    assert completed.eta_label() == "—"


def test_running_eta_labels_are_explicit():
    logged = Job(job_id="1", state="RUNNING", eta_seconds=228, eta_source="log")
    assert logged.eta_label() == "3m 48s（日志预测）"
    assert "日志进度" in logged.eta_explanation()

    deadline = Job(job_id="2", state="RUNNING", eta_seconds=7200, eta_source="slurm")
    assert deadline.eta_label() == "≤ 2h 00m（Slurm 时限，非预测）"
    assert "截止" in deadline.eta_explanation()

    deadline_only = Job(job_id="4", state="RUNNING", time_left_seconds=7200)
    assert deadline_only.eta_label() == "≤ 2h 00m（Slurm 时限，非预测）"
    explanation = deadline_only.eta_explanation()
    assert "截止" in explanation and "无法预测" in explanation

    unknown = Job(job_id="3", state="RUNNING")
    assert unknown.eta_label() == "暂不可估算"
    assert unknown.progress_label() == "暂无可解析进度"


def test_progress_label_for_pending_and_terminal():
    pending = Job(job_id="1", state="PENDING")
    assert pending.progress_label() == "等待开始"
    completed = Job(job_id="2", state="COMPLETED")
    assert completed.progress_label() == "已结束"
