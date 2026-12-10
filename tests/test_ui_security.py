import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("SLURM_PULSE_UI_STATE", "0")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

import slurm_pulse.ui as ui_module
from slurm_pulse.config import AppConfig
from slurm_pulse.security import CredentialResult, Secret
from slurm_pulse.ui import ConnectDialog, SettingsDialog

PASSWORD = "FAKE-UI-PASSWORD-4d5e6f"
BARK = "FAKE-UI-BARK-1q2w3e"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _config() -> AppConfig:
    config = AppConfig()
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.notify.bark_key = Secret(BARK)
    return config


@pytest.mark.parametrize("dialog_class", [ConnectDialog, SettingsDialog])
def test_dialogs_do_not_prefill_or_remember_by_default(app, dialog_class):
    config = _config()
    dialog = dialog_class(config)

    assert dialog.remember_password.isChecked() is False
    assert dialog.password.echoMode() == QLineEdit.EchoMode.Password
    assert dialog.bark_key.echoMode() == QLineEdit.EchoMode.Password
    assert dialog.password.text() == ""
    assert dialog.bark_key.text() == ""
    assert dialog.session_password == ""
    assert dialog.session_bark_key == ""
    # The secret object is unchanged and was never placed into a line edit.
    assert config.notify.bark_key == BARK

    dialog.close()
    app.processEvents()


def test_save_failure_is_not_reported_as_success(app, monkeypatch):
    config = _config()
    dialog = SettingsDialog(config)
    dialog.password.setText(PASSWORD)
    dialog.remember_password.setChecked(True)

    critical = []
    saved = []
    monkeypatch.setattr(
        ui_module,
        "save_password_secret",
        lambda *a, **k: CredentialResult(False, "save_failed", "写入失败"),
    )
    monkeypatch.setattr(ui_module.QMessageBox, "critical", lambda *a, **k: critical.append(a))
    monkeypatch.setattr(ui_module, "save_config", lambda *a, **k: saved.append(a))

    dialog._save()

    assert critical
    assert not saved
    assert dialog.result() != QDialog.DialogCode.Accepted
    dialog.close()
    app.processEvents()


def test_delete_failure_is_not_reported_as_success(app, monkeypatch):
    config = _config()
    dialog = SettingsDialog(config)

    warnings = []
    monkeypatch.setattr(ui_module, "delete_password_secret", lambda *a, **k: CredentialResult(False, "delete_failed", "删除失败"))
    monkeypatch.setattr(ui_module.QMessageBox, "warning", lambda *a, **k: warnings.append(a))

    dialog._delete_saved_password()

    assert warnings
    assert dialog.delete_password_requested is False
    assert dialog.session_password == ""
    dialog.close()
    app.processEvents()


def test_session_password_is_dropped_when_the_target_changes(app):
    config = _config()
    config.ssh.password = Secret(PASSWORD)
    dialog = SettingsDialog(config)
    assert dialog._edited_config().ssh.password == PASSWORD

    dialog.host.setText("gpu02")
    assert not dialog._edited_config().ssh.password
    dialog.close()
    app.processEvents()


def test_password_is_session_only_when_remember_is_unchecked(app, monkeypatch, tmp_path):
    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    dialog = SettingsDialog(config)
    dialog.password.setText(PASSWORD)
    assert dialog.remember_password.isChecked() is False

    calls = []

    def fake_save(cfg, password, *, remember):
        calls.append((password, remember))
        cfg.ssh.password = Secret(password)
        return CredentialResult(True, "session_only", "本次会话")

    monkeypatch.setattr(ui_module, "save_password_secret", fake_save)
    monkeypatch.setattr(ui_module, "save_config", lambda cfg: tmp_path / "config.toml")
    monkeypatch.setattr(ui_module, "set_glass_enabled", lambda value: None)

    dialog._save()

    assert calls == [(PASSWORD, False)]
    assert dialog.session_password == PASSWORD
    assert dialog.result() == QDialog.DialogCode.Accepted

    dialog.close()
    app.processEvents()
