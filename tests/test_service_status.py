import time

import pytest

import slurm_pulse.service as service_module
from slurm_pulse.config import AppConfig
from slurm_pulse.models import Snapshot
from slurm_pulse.service import MonitorService
from slurm_pulse.ssh import RemoteError


def _service(tmp_path) -> MonitorService:
    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.monitor.poll_interval = 30
    return MonitorService(config)


def test_failure_keeps_last_success_and_recovers(tmp_path, monkeypatch):
    service = _service(tmp_path)

    def fail(*args, **kwargs):
        raise RemoteError("network down", kind="timeout")

    monkeypatch.setattr(service_module, "collect_snapshot", fail)
    with pytest.raises(RemoteError):
        service.poll(notify=False)
    assert service.status.error_kind == "timeout"
    assert service.status.consecutive_failures == 1
    assert service.status.last_success_ts is None

    now = time.time()
    snapshot = Snapshot(timestamp=now, host="gpu01", user="alice")
    monkeypatch.setattr(service_module, "collect_snapshot", lambda *a, **k: snapshot)
    monkeypatch.setattr(service_module, "fetch_logs", lambda *a, **k: {})
    service.poll(notify=False)
    assert service.status.consecutive_failures == 0
    assert service.status.last_error == ""
    assert service.status.last_success_ts == now
    assert not service.data_is_stale

    service.status.last_success_ts = time.time() - 1000
    assert service.data_is_stale


def test_error_details_are_redacted(tmp_path, monkeypatch):
    service = _service(tmp_path)
    service.config.ssh.password = "ssh-secret"
    service.config.notify.bark_key = "bark-secret"

    def fail(*args, **kwargs):
        raise RemoteError("bad ssh-secret and bark-secret", kind="auth")

    monkeypatch.setattr(service_module, "collect_snapshot", fail)
    with pytest.raises(RemoteError):
        service.poll(notify=False)
    assert "ssh-secret" not in service.status.last_error
    assert "bark-secret" not in service.status.last_error
    assert "***" in service.status.last_error


def test_doctor_distinguishes_host_key_failure(tmp_path, monkeypatch):
    service = _service(tmp_path)

    def fail(*args, **kwargs):
        raise RemoteError("unknown key SHA256:abc", kind="host_key_unknown")

    monkeypatch.setattr(service_module, "check_remote_environment", fail)
    checks = service.test_connection()
    assert checks[0][0] == "SSH 主机密钥"
    assert checks[0][1] is False
    assert "unknown key" in checks[0][2]
    assert any(name == "Slurm 命令" and not ok for name, ok, _ in checks)
