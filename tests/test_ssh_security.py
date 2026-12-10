import base64
import socket

import paramiko
import pytest

from slurm_pulse.config import SSHConfig
from slurm_pulse.ssh import (
    HostKeyChangedError,
    RemoteError,
    SSHClientWrapper,
    UnknownHostKeyError,
    _UnknownHostKeyPolicy,
    append_known_host,
    fingerprint_sha256,
    redact_secrets,
)


class FakeKey:
    def __init__(self, data: bytes = b"test-key-data", name: str = "ssh-ed25519") -> None:
        self.data = data
        self.name = name

    def asbytes(self) -> bytes:
        return self.data

    def get_name(self) -> str:
        return self.name

    def get_base64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")


class FakeTransport:
    def is_active(self) -> bool:
        return True

    def set_keepalive(self, seconds: int) -> None:
        pass


class FakeClient:
    instances = []
    behavior = "ok"

    def __init__(self) -> None:
        self.policy = None
        self.connected = False
        self.closed = False
        self.loaded_keys = []
        self.auth_attempted = False
        FakeClient.instances.append(self)

    def load_system_host_keys(self) -> None:
        pass

    def load_host_keys(self, path: str) -> None:
        self.loaded_keys.append(path)

    def set_missing_host_key_policy(self, policy) -> None:
        self.policy = policy

    def connect(self, **kwargs) -> None:
        if FakeClient.behavior == "unknown":
            raise self.policy.missing_host_key(self, "gpu01:2222", FakeKey())
        if FakeClient.behavior == "auth":
            self.auth_attempted = True
            raise paramiko.AuthenticationException("bad password")
        if FakeClient.behavior == "timeout":
            raise socket.timeout("timed out")
        if FakeClient.behavior == "changed":
            actual = FakeKey(b"new-key")
            expected = FakeKey(b"old-key")
            raise paramiko.BadHostKeyException("gpu01", actual, expected)
        if FakeClient.behavior == "unknown_once":
            FakeClient.behavior = "ok"
            raise self.policy.missing_host_key(self, "gpu01:2222", FakeKey())
        self.auth_attempted = True
        self.connected = True

    def get_transport(self):
        return FakeTransport()

    def close(self) -> None:
        self.closed = True


@pytest.fixture(autouse=True)
def reset_fake_client(monkeypatch):
    FakeClient.instances = []
    FakeClient.behavior = "ok"
    monkeypatch.setattr("slurm_pulse.ssh.paramiko.SSHClient", FakeClient)
    yield


def _config(**kwargs) -> SSHConfig:
    values = {"host": "gpu01", "user": "alice", "port": 2222, "strict_host_key": False}
    values.update(kwargs)
    return SSHConfig(**values)


def test_fingerprint_and_known_hosts_append(tmp_path):
    key = FakeKey()
    fingerprint = fingerprint_sha256(key)
    assert fingerprint.startswith("SHA256:")
    assert len(fingerprint) > 10

    path = tmp_path / "known_hosts"
    append_known_host("gpu01", 2222, key, path)
    append_known_host("gpu01", 2222, key, path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert lines[0].startswith("[gpu01]:2222 ssh-ed25519 ")


def test_unknown_host_key_is_not_trusted_silently(tmp_path):
    config = _config()
    wrapper = SSHClientWrapper(config, known_hosts_path=tmp_path / "known_hosts")
    FakeClient.behavior = "unknown"

    with pytest.raises(UnknownHostKeyError) as info:
        wrapper._connect()

    assert info.value.kind == "host_key_unknown"
    assert info.value.fingerprint.startswith("SHA256:")
    assert "ssh-keyscan" in str(info.value)
    assert not (tmp_path / "known_hosts").exists()
    assert wrapper._client is None


def test_user_confirmation_saves_key_and_retries(tmp_path):
    config = _config()
    seen = []

    def confirm(host, fingerprint, key_type, path):
        seen.append((host, fingerprint, key_type, path))
        return True

    wrapper = SSHClientWrapper(
        config,
        known_hosts_path=tmp_path / "known_hosts",
        host_key_callback=confirm,
    )
    FakeClient.behavior = "unknown_once"
    wrapper._connect()

    assert wrapper._client is not None
    assert wrapper._client.connected
    assert seen and seen[0][0] == "gpu01:2222"
    assert (tmp_path / "known_hosts").exists()


def test_strict_mode_does_not_ask(tmp_path):
    config = _config(strict_host_key=True)
    called = []
    wrapper = SSHClientWrapper(
        config,
        known_hosts_path=tmp_path / "known_hosts",
        host_key_callback=lambda *args: called.append(args) or True,
    )
    FakeClient.behavior = "unknown"

    with pytest.raises(UnknownHostKeyError) as info:
        wrapper._connect()

    assert not called
    assert "strict_host_key = true" in str(info.value)


def test_changed_host_key_is_rejected_with_fingerprints(tmp_path):
    config = _config()
    wrapper = SSHClientWrapper(config, known_hosts_path=tmp_path / "known_hosts")
    FakeClient.behavior = "changed"

    with pytest.raises(HostKeyChangedError) as info:
        wrapper._connect()

    assert info.value.kind == "host_key_changed"
    assert info.value.expected_fingerprint.startswith("SHA256:")
    assert info.value.fingerprint.startswith("SHA256:")
    assert "ssh-keygen -R" in str(info.value)


def test_auth_and_timeout_are_classified(tmp_path):
    wrapper = SSHClientWrapper(_config(password="super-secret"), known_hosts_path=tmp_path / "kh")
    FakeClient.behavior = "auth"
    with pytest.raises(RemoteError) as info:
        wrapper._connect()
    assert info.value.kind == "auth"
    assert "super-secret" not in str(info.value)

    FakeClient.behavior = "timeout"
    with pytest.raises(RemoteError) as info:
        wrapper._connect()
    assert info.value.kind == "timeout"
    assert "超时" in str(info.value)


def test_cancelled_confirmation_never_authenticates(tmp_path):
    config = _config()
    wrapper = SSHClientWrapper(
        config,
        known_hosts_path=tmp_path / "known_hosts",
        host_key_callback=lambda *args: False,
    )
    FakeClient.behavior = "unknown"

    with pytest.raises(UnknownHostKeyError):
        wrapper._connect()

    assert FakeClient.instances[-1].auth_attempted is False
    assert not (tmp_path / "known_hosts").exists()


def test_changed_key_is_rejected_before_authentication(tmp_path):
    config = _config()
    wrapper = SSHClientWrapper(config, known_hosts_path=tmp_path / "known_hosts")
    FakeClient.behavior = "changed"

    with pytest.raises(HostKeyChangedError):
        wrapper._connect()

    assert FakeClient.instances[-1].auth_attempted is False


def test_authentication_only_happens_after_key_confirmation(tmp_path):
    config = _config()
    wrapper = SSHClientWrapper(
        config,
        known_hosts_path=tmp_path / "known_hosts",
        host_key_callback=lambda *args: True,
    )
    FakeClient.behavior = "unknown_once"
    wrapper._connect()
    assert FakeClient.instances[-1].auth_attempted is True


def test_redact_secrets():
    assert redact_secrets("pw=abc123 bark=xyz789", "abc123", "xyz789") == "pw=*** bark=***"
    assert redact_secrets("nothing", "") == "nothing"
