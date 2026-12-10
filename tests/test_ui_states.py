import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLURM_PULSE_UI_STATE", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import QApplication

from slurm_pulse.config import AppConfig
from slurm_pulse.models import Gpu, GpuProcess, Job, Snapshot
from slurm_pulse.service import MonitorService
from slurm_pulse.ui import (
    JobDetailDialog,
    MonitorWindow,
    _check_hint,
    _duration_cn,
    _eta_parts,
    _gpu_display_state,
    _job_gres_label,
)
from slurm_pulse.ui_theme import ACCENT, AMBER, GREEN, RED, glass_enabled, set_glass_enabled


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _window(app):
    service = MonitorService(AppConfig(), demo=True)
    window = MonitorWindow(service, demo=True)
    result = service.poll(notify=False)
    window.update_snapshot(result.snapshot, result.events)
    return service, window


def _job_ids(window) -> list[str]:
    ids = []
    for row in range(window.job_table.rowCount()):
        item = window.job_table.item(row, 1)
        if item is not None and item.text():
            ids.append(item.text())
    return ids


def test_empty_snapshot_shows_empty_states(app):
    service = MonitorService(AppConfig(), demo=True)
    window = MonitorWindow(service, demo=True)
    window.update_snapshot(Snapshot(timestamp=time.time(), host="demo", user="alice"), [])

    assert window.gpu_cards == []
    assert window.job_stack.currentWidget() is window.job_empty
    assert "暂无任务" in window.job_empty_title.text()
    assert window.job_table.rowCount() == 0
    assert window.node_table.rowCount() == 1

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_history_jobs_are_visible_when_connection_fails(app, tmp_path):
    config = AppConfig(config_path=tmp_path / "config.toml")
    service = MonitorService(config, demo=False)
    service.store.upsert_job(
        Job(
            job_id="4104",
            name="notebook",
            user="alice",
            state="COMPLETED",
            node_list="gpu02",
            gres="gpu:2",
            elapsed_seconds=3 * 3600 + 5 * 60,
            end_time="2026-12-08T12:00:00",
        ),
        now=time.time(),
    )

    window = MonitorWindow(service, demo=False)
    window.set_connection_error("SSH 连接超时", "timeout")

    assert window.job_stack.currentWidget() is window.job_splitter
    assert window.job_table.rowCount() >= 2
    assert "本机历史" in window.job_count_label.text()
    history_job = window._job_by_id.get("4104")
    assert history_job is not None
    assert history_job.node_list == "gpu02"

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_combo_popup_stays_readable_in_dark_system_palette(app):
    from PySide6.QtGui import QColor, QPalette

    original = app.palette()
    dark = QPalette()
    dark.setColor(QPalette.ColorRole.Window, QColor("#1e1e1e"))
    dark.setColor(QPalette.ColorRole.Base, QColor("#1e1e1e"))
    dark.setColor(QPalette.ColorRole.Text, QColor("#e8e8e8"))
    dark.setColor(QPalette.ColorRole.Button, QColor("#2b2b2b"))
    dark.setColor(QPalette.ColorRole.ButtonText, QColor("#e8e8e8"))
    app.setPalette(dark)
    try:
        service = MonitorService(AppConfig(), demo=True)
        window = MonitorWindow(service, demo=True)
        view = window.filter_combo.view()
        base = view.palette().color(QPalette.ColorRole.Base)
        assert base.lightness() > 200, f"combo popup background is {base.name()}"

        window.prepare_quit()
        window.close()
        service.close()
        app.processEvents()
    finally:
        app.setPalette(original)


def test_duration_eta_and_gres_formatting():
    assert _duration_cn(5 * 3600 + 12 * 60) == "5 小时 12 分钟"
    assert _duration_cn(3600) == "1 小时"
    assert _duration_cn(65) == "1 分 5 秒"
    assert _duration_cn(0) == "0 秒"
    assert _duration_cn(None) == "—"

    running = Job(job_id="1", state="RUNNING", eta_seconds=228, eta_source="log")
    assert _eta_parts(running)[:2] == ("约 3 分 48 秒", "日志预测")
    deadline = Job(job_id="2", state="RUNNING", time_left_seconds=7200)
    assert _eta_parts(deadline)[:2] == ("≤ 2 小时", "Slurm 时限，非预测")
    pending = Job(
        job_id="3",
        state="PENDING",
        reason="Resources",
        start_time="2026-12-08T19:30:00",
    )
    assert _eta_parts(pending)[:2] == ("暂不可估算", "预计 19:30 开始")
    terminal = Job(job_id="4", state="COMPLETED")
    assert _eta_parts(terminal)[:2] == ("—", "")

    assert _job_gres_label("gpu:4") == "4 张 GPU"
    assert _job_gres_label("gpu:2(IDX:0-1)") == "2 张 GPU · IDX 0-1"


def test_side_panel_is_responsive_and_columns_restore(app):
    service, window = _window(app)
    window.show()
    app.processEvents()
    window.resize(1280, 800)
    app.processEvents()
    row = next(
        row
        for row in range(window.job_table.rowCount())
        if window.job_table.item(row, 1) is not None
    )
    window.job_table.selectRow(row)
    app.processEvents()
    assert not window.job_panel.isHidden()
    assert window.job_table.isColumnHidden(5)
    assert window.job_table.isColumnHidden(6)

    window._hide_job_panel()
    assert window.job_panel.isHidden()
    assert not window.job_table.isColumnHidden(5)
    assert not window.job_table.isColumnHidden(6)

    window.job_table.clearSelection()
    window.resize(960, 680)
    app.processEvents()
    window.job_table.selectRow(row)
    app.processEvents()
    assert window.job_panel.isHidden()
    assert not window.job_table.isColumnHidden(5)

    window.job_table.clearSelection()
    window.resize(900, 680)
    app.processEvents()
    assert window.job_table.isColumnHidden(5)
    assert window.job_table.isColumnHidden(6)

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_long_job_name_elides_with_tooltip(app):
    service, window = _window(app)
    name = "very-long-training-job-name-" * 6
    job = Job(job_id="9999", name=name, state="RUNNING")
    window._add_job_row(job)
    row = window.job_table.rowCount() - 1
    assert window.job_table.item(row, 0).toolTip() == name
    assert window.job_table.textElideMode() == Qt.TextElideMode.ElideRight

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_many_jobs_scroll_instead_of_clipping(app):
    service, window = _window(app)
    window.show()
    window.resize(1280, 800)
    window.show_page("jobs")
    app.processEvents()
    for index in range(40):
        window._add_job_row(Job(job_id=str(9000 + index), name=f"job-{index}", state="RUNNING"))
    app.processEvents()
    assert window.job_table.rowCount() >= 40
    assert window.job_table.verticalScrollBar().maximum() > 0

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_filters_and_search(app):
    service, window = _window(app)
    assert "4101" in _job_ids(window)

    window.set_search_text("4101")
    assert _job_ids(window) == ["4101"]

    window.set_search_text("")
    window.set_job_filter("pending")
    assert _job_ids(window) == ["4103"]

    window.set_job_filter("failed")
    assert _job_ids(window) == ["4106"]

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_stale_banner_and_recovery(app):
    service, window = _window(app)
    assert window.error_banner.isHidden()

    window.set_connection_error("SSH timeout while polling", kind="timeout")
    assert not window.error_banner.isHidden()
    assert "数据已过期" in window.error_banner.text()
    assert "最近成功采集" in window.error_banner.text()
    assert window.gpu_cards and all(card.state_key == "stale" for card in window.gpu_cards)

    result = service.poll(notify=False)
    window.update_snapshot(result.snapshot, result.events)
    assert window.error_banner.isHidden()
    assert window.gpu_cards and all(card.state_key != "stale" for card in window.gpu_cards)

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_gpu_states_distinguish_allocation_and_unknown():
    process = GpuProcess(pid=1, gpu_uuid="u", user="alice", job_id="1")

    unknown = Gpu(0, "u", "A100", 0, 0, 0, 0, [], utilization_known=False, allocated=False)
    assert _gpu_display_state(unknown, idle_count=0, idle_samples=10, stale=False)[0] == "unknown"

    allocated_idle = Gpu(0, "u", "A100", 0, 0, 81920, 31, [], allocated=True)
    assert _gpu_display_state(allocated_idle, idle_count=0, idle_samples=10, stale=False)[0] == "allocated_idle"

    busy = Gpu(0, "u", "A100", 91, 20000, 81920, 60, [process], allocated=True)
    assert _gpu_display_state(busy, idle_count=0, idle_samples=10, stale=False)[0] == "busy"

    low = Gpu(0, "u", "A100", 1, 20000, 81920, 50, [process], allocated=True)
    assert _gpu_display_state(low, idle_count=0, idle_samples=10, stale=False)[0] == "idle"
    assert _gpu_display_state(low, idle_count=10, idle_samples=10, stale=False)[0] == "idle_long"

    unmanaged = Gpu(0, "u", "A100", 91, 20000, 81920, 60, [process], allocated=False)
    assert _gpu_display_state(unmanaged, idle_count=0, idle_samples=10, stale=False)[0] == "unmanaged"

    stale = _gpu_display_state(busy, idle_count=0, idle_samples=10, stale=True)
    assert stale[0] == "stale" and "过期" in stale[1]


def test_check_hints_are_actionable():
    assert "GPU" in _check_hint("nvidia-smi", "not found in PATH")
    assert "module load slurm" in _check_hint("squeue", "not found")
    assert "短任务" in _check_hint("sacct", "not found")
    assert "指纹" in _check_hint("SSH 主机密钥", "unknown")


def test_events_page_groups_by_day_with_visible_headers(app):
    service, window = _window(app)
    now = time.time()
    window._event_records = [
        {"ts": now - 60, "kind": "job_end", "title": "任务失败", "body": "debug-run (4106)"},
        {"ts": now - 120, "kind": "job_start", "title": "任务开始运行", "body": "llama-ft (4101)"},
        {"ts": now - 27 * 3600, "kind": "job_end", "title": "任务完成", "body": "notebook (4104)"},
    ]
    window._render_events()

    text = window.event_view.toPlainText()
    assert "今天" in text and "昨天" in text
    assert "2 条" in text and "1 条" in text
    assert MonitorWindow._event_tone({"title": "任务失败"}) == RED
    assert MonitorWindow._event_tone({"title": "任务完成"}) == GREEN
    assert MonitorWindow._event_tone({"title": "任务开始运行"}) == ACCENT
    assert MonitorWindow._event_tone({"title": "显卡占用但未在计算"}) == AMBER

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_nav_buttons_leave_room_for_selected_bold_label(app):
    service, window = _window(app)
    window.resize(1280, 800)
    window.show()
    window.show_page("gpu")
    app.processEvents()

    selected = window.nav._buttons["gpu"]
    for button in window.nav._buttons.values():
        bold = QFont(button.font())
        bold.setWeight(QFont.Weight.DemiBold)
        advance = QFontMetrics(bold).horizontalAdvance(button.text())
        # 22 px padding per side plus the 1 px border, with a little slack.
        assert button.width() - advance >= 40
    assert selected.isChecked()

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_filtering_out_selected_job_closes_panel(app):
    service, window = _window(app)
    window.resize(1280, 800)
    window.show()
    window.show_page("jobs")
    app.processEvents()
    row = next(
        row
        for row in range(window.job_table.rowCount())
        if window.job_table.item(row, 1) is not None
        and window.job_table.item(row, 1).text() == "4101"
    )
    window.job_table.selectRow(row)
    app.processEvents()
    assert not window.job_panel.isHidden()

    window.filter_combo.setCurrentIndex(
        window.filter_combo.findData("completed")
    )
    app.processEvents()
    assert window.job_panel.isHidden()
    assert window._selected_job_id() == ""
    assert not window.detail_button.isEnabled()

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_refresh_updates_jobs_in_place_and_keeps_selection_scroll(app):
    service, window = _window(app)
    jobs = [
        Job(
            job_id=str(5000 + index),
            name=f"train-{index}",
            state="RUNNING",
            user="alice",
            node_list="demo-gpu01",
            gres="gpu:1",
            elapsed_seconds=60 + index,
        )
        for index in range(24)
    ]
    snapshot = Snapshot(
        timestamp=time.time(),
        host="demo",
        user="alice",
        my_jobs=list(jobs),
        all_jobs=list(jobs),
    )
    window.update_snapshot(snapshot, [])
    window.resize(1280, 800)
    window.show()
    window.show_page("jobs")
    app.processEvents()

    row = next(
        row
        for row in range(window.job_table.rowCount())
        if window.job_table.item(row, 1) is not None
        and window.job_table.item(row, 1).text() == "5005"
    )
    window.job_table.selectRow(row)
    app.processEvents()
    bar = window.job_table.verticalScrollBar()
    bar.setValue(min(120, bar.maximum()))
    scroll_value = bar.value()
    progress_widget = window.job_table.cellWidget(row, 3)
    panel_job_before = window.job_panel.job.job_id

    for job in jobs:
        job.elapsed_seconds += 60
    updated = Snapshot(
        timestamp=time.time(),
        host="demo",
        user="alice",
        my_jobs=list(jobs),
        all_jobs=list(jobs),
    )
    window.update_snapshot(updated, [])
    app.processEvents()

    assert window._selected_job_id() == "5005"
    assert window.job_panel.job.job_id == panel_job_before == "5005"
    assert window.job_table.cellWidget(row, 3) is progress_widget
    assert bar.value() == scroll_value

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_pause_state_is_visible_and_not_marked_stale(app):
    service, window = _window(app)
    window._last_success_ts = time.time() - 3600
    window.set_paused(True)
    app.processEvents()

    assert window.refresh_label.text() == "已暂停刷新"
    assert window.pause_button.text() == "继续"
    assert window.pause_button.property("paused") == "true"
    assert "已暂停" in window.overview_freshness.text()
    assert "已暂停" in window.status_label.text()

    window.set_paused(False)
    app.processEvents()
    assert window.pause_button.text() == "暂停"
    assert window.pause_button.property("paused") == "false"

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_refreshing_keeps_previous_rows_visible(app):
    service, window = _window(app)
    rows = window.job_table.rowCount()
    window.set_refreshing(True)
    assert window.refresh_label.text() == "刷新中…"
    assert window.job_table.rowCount() == rows
    window.set_refreshing(False)

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_open_detail_dialog_is_not_disturbed_by_refresh(app):
    service, window = _window(app)
    job = next(iter(window._job_by_id.values()))
    dialog = JobDetailDialog(service, job, window)
    dialog.show()
    app.processEvents()
    dialog.text.setPlainText("\n".join(f"log line {i}" for i in range(200)))
    bar = dialog.text.verticalScrollBar()
    bar.setValue(bar.maximum())
    scroll_value = bar.value()
    content = dialog.text.toPlainText()

    window.update_snapshot(window._last_snapshot, [])
    app.processEvents()

    assert dialog.text.toPlainText() == content
    assert bar.value() == scroll_value

    dialog.close()
    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_glass_can_be_disabled_at_runtime(app):
    service, window = _window(app)
    original = glass_enabled()
    try:
        set_glass_enabled(False)
        window.apply_glass_mode()
        assert window.nav._buttons["jobs"].property("glass") == "false"
        assert window.top_bar.glass_enabled is False

        set_glass_enabled(True)
        window.apply_glass_mode()
        assert window.nav._buttons["jobs"].property("glass") == "true"
        assert window.top_bar.glass_enabled is True
    finally:
        set_glass_enabled(original)
        window.apply_glass_mode()

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_progress_change_time_is_shown_in_job_panel(app):
    service, window = _window(app)
    job = next(item for item in window._job_by_id.values() if item.has_progress)
    job.progress_updated_ts = time.time() - 125
    window.job_panel.show_job(job)
    assert "分钟前" in window.job_panel._values["progress_updated"].text()

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_ui_state_persists_filter_sort_and_selection(app, tmp_path, monkeypatch):
    import slurm_pulse.ui as ui_module
    from PySide6.QtCore import QSettings

    settings = QSettings(
        str(tmp_path / "ui_state.ini"), QSettings.Format.IniFormat
    )
    monkeypatch.setattr(ui_module, "_ui_state_enabled", lambda: True)
    monkeypatch.setattr(ui_module, "_ui_settings", lambda: settings)

    service, window = _window(app)
    window.show_page("jobs")
    window.filter_combo.setCurrentIndex(
        window.filter_combo.findData("running")
    )
    window.job_sort_combo.setCurrentIndex(
        window.job_sort_combo.findData("job_id_desc")
    )
    app.processEvents()
    row = next(
        row
        for row in range(window.job_table.rowCount())
        if window.job_table.item(row, 1) is not None
        and window.job_table.item(row, 1).text() == "4101"
    )
    window.job_table.selectRow(row)
    window._save_ui_state()
    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()

    service2 = MonitorService(AppConfig(), demo=True)
    window2 = MonitorWindow(service2, demo=True)
    result = service2.poll(notify=False)
    window2.update_snapshot(result.snapshot, result.events)
    app.processEvents()

    assert window2.filter_combo.currentData() == "running"
    assert window2.job_sort_combo.currentData() == "job_id_desc"
    assert window2._selected_job_id() == "4101"
    assert window2.nav.current_key() == "jobs"

    window2.prepare_quit()
    window2.close()
    service2.close()
    app.processEvents()


def test_overview_tiles_and_page_navigation(app):
    service, window = _window(app)
    assert window.pages.currentIndex() == 1
    assert window.nav.current_key() == "jobs"
    assert window._stat_tiles["running"].value_label.text().isdigit()
    assert "/ 8" in window._stat_tiles["gpu"].value_label.text()
    assert window.overview_running_body.count() > 0
    assert window.overview_pending_body.count() > 0

    window.show_page("gpu")
    app.processEvents()
    assert window.pages.currentIndex() == 2
    assert window.nav.current_key() == "gpu"

    window.show_page("events")
    app.processEvents()
    assert window.pages.currentIndex() == 3
    assert window.nav.current_key() == "events"

    window.show_page("jobs")
    app.processEvents()
    assert window.pages.currentIndex() == 1

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_glass_controls_exist_and_degrade_cleanly(app):
    from slurm_pulse.ui_theme import GlassSurface

    service, window = _window(app)
    assert isinstance(window.top_bar, GlassSurface)
    assert window.nav.current_key() == "jobs"
    assert window.findChild(GlassSurface) is not None

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()
