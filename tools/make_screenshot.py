"""Render demo windows to docs screenshots (used by the README)."""

from __future__ import annotations

import dataclasses
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLURM_PULSE_UI_STATE", "0")
if "--solid" in sys.argv:
    os.environ["SLURM_PULSE_GLASS"] = "0"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from slurm_pulse.config import AppConfig  # noqa: E402
from slurm_pulse.models import Job, Snapshot  # noqa: E402
from slurm_pulse.service import MonitorService  # noqa: E402
from slurm_pulse.ui import (  # noqa: E402
    ConnectDialog,
    JobDetailDialog,
    MonitorWindow,
    SettingsDialog,
    apply_ui_font,
)

DOCS = Path(__file__).resolve().parents[1] / "docs"
SOLID = "--solid" in sys.argv
HIDPI = "--hidpi" in sys.argv


def _settle(app: QApplication, times: int = 3) -> None:
    # Pump the event loop for slightly longer than the 150 ms nav indicator
    # animation so screenshots never capture a half-moved selection pill.
    deadline = time.time() + 0.22
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.01)
    for _ in range(times):
        app.processEvents()


def _save(window, app: QApplication, name: str) -> Path:
    _settle(app)
    output = DOCS / name
    window.grab().save(str(output))
    print(f"{output}  {window.width()}x{window.height()}")
    return output


def _job_row(window: MonitorWindow, job_id: str) -> int | None:
    for row in range(window.job_table.rowCount()):
        item = window.job_table.item(row, 1)
        if item is not None and item.text() == job_id:
            return row
    return None


def _demo_event_records() -> list[dict]:
    """Multi-day event history so the grouped events page can be reviewed."""
    now = time.time()
    samples = [
        (now - 25 * 60, "job_end", "任务失败",
         "debug-run (4106)\n状态: FAILED · 耗时: 23 分钟\n节点: demo-gpu02 · 退出码: 1"),
        (now - 52 * 60, "gpu_idle", "显卡占用但未在计算",
         "demo-gpu01 GPU3 利用率仅 1%，已连续 10 次低于 5%\n占用者: bob\n任务: 4101"),
        (now - 3 * 3600, "job_start", "任务开始运行",
         "llama-ft (4101)\n节点: demo-gpu01 · 分区: gpu\n时限: 24 小时"),
        (now - 26 * 3600, "job_end", "任务完成",
         "notebook (4104)\n状态: COMPLETED · 耗时: 3 小时 5 分钟\n"
         "节点: demo-gpu02 · 退出码: 0"),
        (now - 31 * 3600, "job_end", "任务取消",
         "eval-sweep (4102)\n状态: CANCELLED · 耗时: 12 分钟\n"
         "节点: demo-gpu01 · 退出码: 0"),
        (now - 62 * 3600, "job_end", "任务超时",
         "pretrain-v2 (4088)\n状态: TIMEOUT · 耗时: 6 小时\n"
         "节点: demo-gpu01 · 退出码: 0"),
        (now - 66 * 3600, "job_end", "任务完成",
         "embed-index (4090)\n状态: COMPLETED · 耗时: 48 分钟\n"
         "节点: demo-gpu02 · 退出码: 0"),
    ]
    return [
        {"ts": stamp, "kind": kind, "title": title, "body": body}
        for stamp, kind, title, body in samples
    ]


def main() -> int:
    app = QApplication([])
    apply_ui_font(app)
    DOCS.mkdir(parents=True, exist_ok=True)
    service = MonitorService(AppConfig(), demo=True)
    window = MonitorWindow(service, demo=True)
    for _ in range(3):
        result = service.poll(notify=False)
        window.update_snapshot(result.snapshot, result.events)

    window.resize(1280, 800)
    window.show()
    _settle(app)

    if SOLID:
        window.show_page("overview")
        _save(window, app, "screenshot-solid.png")
        window.prepare_quit()
        window.close()
        service.close()
        return 0

    if HIDPI:
        window.show_page("overview")
        _save(window, app, "screenshot-hidpi.png")
        window.show_page("jobs")
        _save(window, app, "screenshot-hidpi-jobs.png")
        window.prepare_quit()
        window.close()
        service.close()
        return 0

    window.show_page("jobs")
    _save(window, app, "screenshot-default.png")

    window.show_page("overview")
    _save(window, app, "screenshot.png")

    window.show_page("jobs")
    _save(window, app, "screenshot-jobs.png")

    row = _job_row(window, "4101")
    if row is not None:
        window.job_table.selectRow(row)
        _settle(app)
        _save(window, app, "screenshot-detail.png")

    window._hide_job_panel()
    window.job_table.clearSelection()
    window.show_page("gpu")
    _save(window, app, "screenshot-gpu.png")

    window._scroll_to_nodes()
    _save(window, app, "screenshot-nodes.png")

    window._event_records = _demo_event_records()
    window._render_events()
    window.show_page("events")
    _save(window, app, "screenshot-events.png")

    window.resize(860, 580)
    _save(window, app, "screenshot-minimum-events.png")
    window.resize(1280, 800)

    window.show_page("jobs")
    window.resize(960, 680)
    _save(window, app, "screenshot-compact.png")

    window.resize(860, 580)
    window.show_page("jobs")
    _save(window, app, "screenshot-minimum-jobs.png")

    window.show_page("overview")
    _save(window, app, "screenshot-minimum.png")

    window.show_page("gpu")
    _settle(app)
    window.gpu_scroll.verticalScrollBar().setValue(0)
    _save(window, app, "screenshot-minimum-gpu.png")

    window.resize(1280, 800)
    window.show_page("overview")

    result = service.poll(notify=False)
    no_gpu = dataclasses.replace(result.snapshot, gpus=[])
    window.update_snapshot(no_gpu, [])
    window.show_page("gpu")
    _save(window, app, "screenshot-no-gpu.png")

    empty_service = MonitorService(AppConfig(), demo=True)
    empty_window = MonitorWindow(empty_service, demo=True)
    empty_window.resize(1280, 800)
    empty_window.show()
    empty_window.update_snapshot(
        Snapshot(timestamp=time.time(), host="demo", user="alice"),
        [],
    )
    empty_window._job_history = []
    empty_window._last_snapshot = Snapshot(
        timestamp=time.time(), host="demo", user="alice"
    )
    empty_window._fill_jobs(empty_window._last_snapshot)
    empty_window.show_page("jobs")
    _save(empty_window, app, "screenshot-empty.png")
    empty_window.prepare_quit()
    empty_window.close()
    empty_service.close()

    long_job = Job(
        job_id="8888",
        name=(
            "llama3-70b-sft-multilingual-long-context-qlora-"
            "ablation-with-a-very-long-experiment-name-2026-12-09"
        ),
        state="RUNNING",
        user="alice",
        partition="gpu",
        node_list="demo-gpu01",
        gres="gpu:4",
        elapsed_seconds=3 * 3600 + 12 * 60,
    )
    long_service = MonitorService(AppConfig(), demo=True)
    long_window = MonitorWindow(long_service, demo=True)
    long_window.resize(1280, 800)
    long_window.show()
    long_window.update_snapshot(
        Snapshot(
            timestamp=time.time(),
            host="demo-gpu01",
            user="alice",
            my_jobs=[long_job],
            all_jobs=[long_job],
        ),
        [],
    )
    long_window.show_page("jobs")
    _save(long_window, app, "screenshot-long-name.png")
    long_window.prepare_quit()
    long_window.close()
    long_service.close()

    with tempfile.TemporaryDirectory() as tmpdir:
        offline_config = AppConfig(config_path=Path(tmpdir) / "config.toml")
        offline_config.ssh.user = "alice"
        offline_config.ssh.host = "gpu.example.com"
        offline_service = MonitorService(offline_config, demo=False)
        now = time.time()
        offline_service.store.upsert_job(
            Job(
                job_id="4104",
                name="notebook",
                user="alice",
                state="COMPLETED",
                node_list="gpu02",
                gres="gpu:2",
                elapsed_seconds=3 * 3600 + 5 * 60,
                end_time=time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.localtime(now - 3600)
                ),
            ),
            now=now,
        )
        offline_service.store.upsert_job(
            Job(
                job_id="4106",
                name="debug-run",
                user="alice",
                state="FAILED",
                node_list="gpu02",
                gres="gpu:1",
                elapsed_seconds=23 * 60,
                exit_code="1:0",
                end_time=time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.localtime(now - 7200)
                ),
            ),
            now=now - 60,
        )
        offline_service.status.last_success_ts = now - 600
        offline_service.status.last_attempt_ts = now - 5
        offline_window = MonitorWindow(offline_service, demo=False)
        offline_window.resize(1280, 800)
        offline_window.show()
        offline_window.set_connection_error("SSH 连接超时（示例）", "timeout")
        offline_window.show_page("overview")
        _save(offline_window, app, "screenshot-offline.png")
        offline_window.show_page("jobs")
        _save(offline_window, app, "screenshot-offline-jobs.png")
        offline_window.prepare_quit()
        offline_window.close()
        offline_service.close()

    result = service.poll(notify=False)
    window.update_snapshot(result.snapshot, result.events)
    window.show_page("jobs")
    window.set_paused(True)
    _save(window, app, "screenshot-paused.png")
    window.set_paused(False)
    window.set_refreshing(True)
    _save(window, app, "screenshot-refreshing.png")
    window.set_refreshing(False)

    job = next(
        (item for item in result.snapshot.my_jobs if item.job_id == "4101"), None
    )
    if job is not None:
        dialog = JobDetailDialog(service, job, window)
        dialog.resize(940, 660)
        dialog.show()
        _settle(app)
        dialog.grab().save(str(DOCS / "screenshot-job-dialog.png"))
        print(DOCS / "screenshot-job-dialog.png")
        dialog.close()

    window.resize(1280, 800)
    window.show_page("overview")
    window.set_connection_error("SSH 连接超时（示例）", "timeout")
    _save(window, app, "screenshot-stale.png")

    connect_config = AppConfig()
    connect_config.ssh.host = "gpu.example.com"
    connect_config.ssh.user = "alice"
    connect_dialog = ConnectDialog(connect_config)
    connect_dialog.show()
    _settle(app)
    connect_dialog.grab().save(str(DOCS / "screenshot-connect.png"))
    print(DOCS / "screenshot-connect.png")
    connect_dialog.close()

    settings_dialog = SettingsDialog(AppConfig(), window)
    settings_dialog.resize(680, 640)
    settings_dialog.show()
    _settle(app)
    settings_dialog.grab().save(str(DOCS / "screenshot-settings.png"))
    print(DOCS / "screenshot-settings.png")
    settings_dialog.tabs.setCurrentIndex(1)
    _settle(app)
    settings_dialog.grab().save(str(DOCS / "screenshot-settings-monitor.png"))
    print(DOCS / "screenshot-settings-monitor.png")
    settings_dialog.close()

    window.prepare_quit()
    window.close()
    service.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
