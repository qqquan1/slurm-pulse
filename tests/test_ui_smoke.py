import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLURM_PULSE_UI_STATE", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication

from slurm_pulse import __version__
from slurm_pulse.config import AppConfig
from slurm_pulse.service import MonitorService
from slurm_pulse.ui import AboutDialog, ConnectDialog, MonitorWindow


def test_window_renders_demo_snapshot():
    app = QApplication.instance() or QApplication([])
    service = MonitorService(AppConfig(), demo=True)
    window = MonitorWindow(service, demo=True)
    result = service.poll(notify=False)
    window.update_snapshot(result.snapshot, result.events)

    assert len(window.gpu_cards) == 8
    assert window.job_table.rowCount() >= 3
    assert window.job_table.columnCount() == 7
    assert window.node_table.rowCount() == 2
    assert window.node_table.cellWidget(0, 2) is not None

    job_rows = [
        row
        for row in range(window.job_table.rowCount())
        if window.job_table.item(row, 1) is not None
    ]
    assert job_rows
    first_job = job_rows[0]
    assert window.job_table.cellWidget(first_job, 3) is not None
    assert window.job_table.cellWidget(first_job, 4) is not None
    assert window.job_table.cellWidget(first_job, 6) is not None

    window.prepare_quit()
    window.close()
    service.close()
    app.processEvents()


def test_about_dialog_hides_identity_and_secrets_by_default(tmp_path):
    app = QApplication.instance() or QApplication([])
    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "private-gpu.example.com"
    config.ssh.user = "secretuser"
    config.ssh.password = "FAKE-ABOUT-PASSWORD-3p9x"
    config.notify.bark_key = "FAKE-ABOUT-BARK-8q2m"

    dialog = AboutDialog(config)
    text = dialog.report.toPlainText()
    assert __version__ in text
    for value in (
        "private-gpu.example.com",
        "secretuser",
        "FAKE-ABOUT-PASSWORD-3p9x",
        "FAKE-ABOUT-BARK-8q2m",
    ):
        assert value not in text

    dialog.include_identity.setChecked(True)
    visible = dialog.report.toPlainText()
    assert "private-gpu.example.com" in visible
    assert "secretuser" in visible
    assert "FAKE-ABOUT-PASSWORD-3p9x" not in visible
    assert "FAKE-ABOUT-BARK-8q2m" not in visible

    dialog.close()
    app.processEvents()


def test_connect_dialog_prefills_saved_config():
    app = QApplication.instance() or QApplication([])
    config = AppConfig()
    config.ssh.host = "gpu.example.com"
    config.ssh.user = "alice"
    dialog = ConnectDialog(config)
    assert dialog.host.text() == "gpu.example.com"
    assert dialog.user.text() == "alice"
    dialog.close()
    app.processEvents()
