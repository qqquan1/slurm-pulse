import json
import time
import urllib.parse
from dataclasses import asdict

import pytest

import slurm_pulse.security as security
import slurm_pulse.service as service_module
from slurm_pulse.config import (
    AppConfig,
    SSHConfig,
    config_to_toml,
    diagnostic_summary,
    load_config,
    save_config,
)
from slurm_pulse.models import Job, Snapshot
from slurm_pulse.security import (
    BARK_ACCOUNT,
    Secret,
    credential_account,
    delete_password_secret,
    delete_secret,
    load_bark_key_secret,
    load_password_secret,
    redact_secrets,
    save_bark_key_secret,
    save_password_secret,
    save_secret,
)
from slurm_pulse.service import MonitorService

PASSWORD = "FAKE-SSH-PASSWORD-a1b2c3"
BARK = "FAKE-BARK-KEY-z9y8x7"
SERVICE = "slurm-pulse"


class PasswordDeleteError(Exception):
    pass


class _Errors:
    PasswordDeleteError = PasswordDeleteError


class WinVaultKeyring:
    pass


WinVaultKeyring.__module__ = "keyring.backends.Windows"


class PlaintextKeyring:
    pass


PlaintextKeyring.__module__ = "keyrings.alt.file"


class UnknownKeyring:
    pass


UnknownKeyring.__module__ = "example.unknown.backend"


class FakeKeyring:
    def __init__(self, backend=None) -> None:
        self.store: dict[tuple[str, str], str] = {}
        self.backend = backend or WinVaultKeyring()
        self.errors = _Errors
        self.fail_set = False
        self.fail_get = False
        self.fail_delete = False
        self.wrong_readback = False

    def get_keyring(self):
        return self.backend

    def set_password(self, service: str, account: str, value: str) -> None:
        if self.fail_set:
            raise RuntimeError("set failed")
        self.store[(service, account)] = value

    def get_password(self, service: str, account: str):
        if self.fail_get:
            raise RuntimeError("get failed")
        if self.wrong_readback:
            return "different-value"
        return self.store.get((service, account))

    def delete_password(self, service: str, account: str) -> None:
        if self.fail_delete:
            raise RuntimeError("delete failed")
        if (service, account) not in self.store:
            raise PasswordDeleteError()
        del self.store[(service, account)]


@pytest.fixture
def fake_keyring(monkeypatch):
    fake = FakeKeyring()
    monkeypatch.setattr(security, "_keyring_disabled", lambda: False)
    monkeypatch.setattr(security, "_import_keyring", lambda: fake)
    return fake


def _config() -> AppConfig:
    config = AppConfig()
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.ssh.port = 22
    return config


# ---------------------------------------------------------------- serialization


def test_secrets_are_absent_from_repr_str_asdict_toml_and_diagnostics():
    config = _config()
    config.ssh.password = PASSWORD
    config.notify.bark_key = BARK

    blobs = [
        repr(config),
        str(config),
        repr(config.ssh),
        str(config.ssh),
        repr(config.notify),
        str(config.notify),
        repr(asdict(config)),
        json.dumps(diagnostic_summary(config), ensure_ascii=False),
        config_to_toml(config),
    ]
    for blob in blobs:
        assert PASSWORD not in blob
        assert BARK not in blob

    # asdict itself is a dataclass structure, but json.dumps must fail rather
    # than silently serialize the secret.
    with pytest.raises(TypeError):
        json.dumps(asdict(config))


def test_redaction_covers_encoded_and_short_secrets():
    short = "z9"
    encoded = urllib.parse.quote(BARK, safe="")
    encoded_lower_hex = encoded.replace("%2F", "%2f").replace("%2B", "%2b")
    text = f"raw={BARK} enc={encoded} lower={encoded_lower_hex} short={short}"

    redacted = redact_secrets(text, BARK, short)

    assert BARK not in redacted
    assert encoded not in redacted
    assert encoded_lower_hex not in redacted
    assert short not in redacted
    assert "***" in redacted


# --------------------------------------------------------------- keyring policy


def test_keyring_accepts_only_system_backends(monkeypatch):
    def module_with(backend):
        class Module:
            def get_keyring(self):
                return backend

        return Module()

    monkeypatch.setattr(security, "_keyring_disabled", lambda: False)
    monkeypatch.setattr(security, "_import_keyring", lambda: module_with(WinVaultKeyring()))
    status = security.keyring_status()
    assert status.available and "Windows" in status.backend

    monkeypatch.setattr(security, "_import_keyring", lambda: module_with(PlaintextKeyring()))
    status = security.keyring_status()
    assert not status.available
    assert "明文" in status.message or "拒绝" in status.message

    monkeypatch.setattr(security, "_import_keyring", lambda: module_with(UnknownKeyring()))
    status = security.keyring_status()
    assert not status.available
    assert "无法确认" in status.message


def test_backend_unavailable_is_reported_without_plaintext_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(security, "_keyring_disabled", lambda: True)
    config = _config()
    result = save_password_secret(config, PASSWORD, remember=True)
    assert not result.ok
    assert result.code == "disabled"
    assert not config.ssh.password

    save_config(config, tmp_path / "config.toml")
    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert PASSWORD not in text


def test_save_failure_verification_failure_and_delete_failure(fake_keyring):
    config = _config()
    fake_keyring.fail_set = True
    result = save_password_secret(config, PASSWORD, remember=True)
    assert not result.ok and result.code == "save_failed"
    assert fake_keyring.store == {}
    assert not config.ssh.password

    fake_keyring.fail_set = False
    fake_keyring.wrong_readback = True
    result = save_password_secret(config, PASSWORD, remember=True)
    assert not result.ok and result.code == "verify_failed"
    assert not config.ssh.password

    fake_keyring.wrong_readback = False
    result = save_password_secret(config, PASSWORD, remember=True)
    assert result.ok
    fake_keyring.fail_delete = True
    result = delete_password_secret(config)
    assert not result.ok and result.code == "delete_failed"
    assert config.ssh.password  # session value is not cleared on a failed delete


# ------------------------------------------------------------------- identities


def test_password_identity_includes_host_port_and_user(fake_keyring):
    alice_22 = _config()
    assert save_password_secret(alice_22, PASSWORD, remember=True).ok
    account = credential_account("gpu01", 22, "alice")
    assert "@gpu01:22" in account
    assert fake_keyring.store[(SERVICE, account)] == PASSWORD

    alice_2222 = _config()
    alice_2222.ssh.port = 2222
    value, result = load_password_secret(alice_2222)
    assert value == "" and result.code == "not_found"

    bob_22 = _config()
    bob_22.ssh.user = "bob"
    value, result = load_password_secret(bob_22)
    assert value == "" and result.code == "not_found"

    alice_22.ssh.password = Secret("")
    value, result = load_password_secret(alice_22)
    assert value == PASSWORD and result.ok


def test_legacy_password_is_migrated_only_for_port_22(fake_keyring):
    legacy = "alice@gpu01"
    fake_keyring.store[(SERVICE, legacy)] = PASSWORD

    non_default = _config()
    non_default.ssh.port = 2222
    value, result = load_password_secret(non_default)
    assert value == ""
    assert (SERVICE, legacy) in fake_keyring.store
    assert (SERVICE, credential_account("gpu01", 2222, "alice")) not in fake_keyring.store

    default_port = _config()
    value, result = load_password_secret(default_port)
    assert value == PASSWORD and result.ok and result.code == "migrated"
    assert (SERVICE, legacy) not in fake_keyring.store
    assert fake_keyring.store[(SERVICE, credential_account("gpu01", 22, "alice"))] == PASSWORD


def test_legacy_migration_failure_keeps_old_credential_and_reports_failure(fake_keyring):
    legacy = "alice@gpu01"
    fake_keyring.store[(SERVICE, legacy)] = PASSWORD
    fake_keyring.fail_set = True

    value, result = load_password_secret(_config())

    assert value == PASSWORD  # session can still use the old record
    assert not result.ok and result.code == "migration_failed"
    assert fake_keyring.store[(SERVICE, legacy)] == PASSWORD


def test_legacy_delete_failure_reports_partial_migration(fake_keyring):
    legacy = "alice@gpu01"
    fake_keyring.store[(SERVICE, legacy)] = PASSWORD
    fake_keyring.fail_delete = True

    value, result = load_password_secret(_config())

    assert value == PASSWORD
    assert not result.ok and result.code == "legacy_delete_failed"
    assert fake_keyring.store[(SERVICE, legacy)] == PASSWORD
    assert fake_keyring.store[(SERVICE, credential_account("gpu01", 22, "alice"))] == PASSWORD


def test_session_only_password_is_never_written_to_the_store(fake_keyring):
    config = _config()
    result = save_password_secret(config, PASSWORD, remember=False)
    assert result.ok and result.code == "session_only"
    assert config.ssh.password == PASSWORD
    assert fake_keyring.store == {}


# --------------------------------------------------------------------- Bark key


def test_bark_key_is_stored_outside_toml(fake_keyring, tmp_path):
    config = _config()
    path = tmp_path / "config.toml"
    config.config_path = path
    save_config(config)

    result = save_bark_key_secret(config, BARK)
    assert result.ok
    assert fake_keyring.store[(SERVICE, BARK_ACCOUNT)] == BARK
    text = path.read_text(encoding="utf-8")
    assert BARK not in text
    assert "bark_key =" not in text

    config.notify.bark_key = Secret("")
    value, _ = load_bark_key_secret(config)
    assert value == BARK

    assert config_to_toml(config).find(BARK) == -1


def test_plaintext_bark_key_migration_success(fake_keyring, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\n\n"
        f"[notify]\nbark_key = \"{BARK}\"\n",
        encoding="utf-8",
    )

    config = load_config(path)

    assert BARK not in path.read_text(encoding="utf-8")
    assert fake_keyring.store[(SERVICE, BARK_ACCOUNT)] == BARK
    assert config.notify.bark_key == BARK
    assert not config.startup_warnings
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml"]


def test_multiline_plaintext_bark_key_is_fully_removed(fake_keyring, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\n\n"
        '[notify]\nbark_key = """' + BARK + "\nMORE-SECRET-PART\"\"\"\n",
        encoding="utf-8",
    )

    load_config(path)

    text = path.read_text(encoding="utf-8")
    assert BARK not in text
    assert "MORE-SECRET-PART" not in text
    assert fake_keyring.store[(SERVICE, BARK_ACCOUNT)] == BARK + "\nMORE-SECRET-PART"


def test_plaintext_bark_key_migration_failure_keeps_original(fake_keyring, tmp_path):
    path = tmp_path / "config.toml"
    original = (
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\n\n"
        f"[notify]\nbark_key = \"{BARK}\"\n"
    )
    path.write_text(original, encoding="utf-8")
    fake_keyring.fail_set = True

    config = load_config(path)

    assert BARK in path.read_text(encoding="utf-8")
    assert fake_keyring.store == {}
    assert config.startup_warnings
    assert all(BARK not in warning for warning in config.startup_warnings)
    # The value is still available in memory so the user does not lose it.
    assert config.notify.bark_key == BARK
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.toml"]


def test_plaintext_password_migration(fake_keyring, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\nport = 22\n"
        f"password = \"{PASSWORD}\"\n",
        encoding="utf-8",
    )

    config = load_config(path)

    assert PASSWORD not in path.read_text(encoding="utf-8")
    assert fake_keyring.store[(SERVICE, credential_account("gpu01", 22, "alice"))] == PASSWORD
    assert config.ssh.password == PASSWORD


def test_plaintext_password_migration_removes_commented_copies(fake_keyring, tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\nport = 22\n"
        f"# old password = \"{PASSWORD}\"\n"
        f"password = \"{PASSWORD}\"\n",
        encoding="utf-8",
    )

    config = load_config(path)

    assert PASSWORD not in path.read_text(encoding="utf-8")
    assert fake_keyring.store[(SERVICE, credential_account("gpu01", 22, "alice"))] == PASSWORD
    assert not config.startup_warnings


def test_inline_private_key_is_ignored_and_not_re_saved(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        "[ssh]\nhost = \"gpu01\"\nuser = \"alice\"\n"
        'key_path = "-----BEGIN OPENSSH PRIVATE KEY-----\\nAAAAFAKE\\n'
        '-----END OPENSSH PRIVATE KEY-----"\n',
        encoding="utf-8",
    )

    config = load_config(path)
    assert config.ssh.key_path == ""
    assert any("私钥" in warning for warning in config.startup_warnings)

    save_config(config, path)
    text = path.read_text(encoding="utf-8")
    assert "BEGIN OPENSSH PRIVATE KEY" not in text


# ---------------------------------------------------------- SQLite and exports


def test_poll_does_not_write_credentials_to_sqlite(tmp_path, monkeypatch):
    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.ssh.password = Secret(PASSWORD)
    config.notify.bark_key = Secret(BARK)
    service = MonitorService(config)

    job = Job(
        job_id="4101",
        name="train",
        user="alice",
        state="RUNNING",
        node_list="gpu01",
        stdout_path="/home/alice/train.log",
    )
    snapshot = Snapshot(
        timestamp=time.time(),
        host="gpu01",
        user="alice",
        my_jobs=[job],
        all_jobs=[job],
    )
    monkeypatch.setattr(service_module, "collect_snapshot", lambda *a, **k: snapshot)
    monkeypatch.setattr(service_module, "fetch_logs", lambda *a, **k: {"4101": "step 1/10"})

    service.poll(notify=False)
    service.close()

    raw = (tmp_path / "state.db").read_bytes()
    assert PASSWORD.encode() not in raw
    assert BARK.encode() not in raw

    exported = json.dumps(diagnostic_summary(config), ensure_ascii=False)
    assert PASSWORD not in exported and BARK not in exported


def test_service_errors_redact_raw_and_encoded_password(tmp_path, monkeypatch):
    from slurm_pulse.ssh import RemoteError

    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.ssh.password = Secret(PASSWORD)
    service = MonitorService(config)
    encoded = urllib.parse.quote(PASSWORD, safe="")

    def boom(*args, **kwargs):
        raise RuntimeError(f"raw={PASSWORD} encoded={encoded}")

    monkeypatch.setattr(service_module, "collect_snapshot", boom)

    with pytest.raises(RemoteError) as info:
        service.poll(notify=False)

    assert PASSWORD not in str(info.value)
    assert encoded not in str(info.value)
    assert PASSWORD not in service.status.last_error
    service.close()


def test_tracker_redacts_credentials_from_events_and_sqlite(tmp_path):
    from slurm_pulse.store import Store
    from slurm_pulse.tracker import Tracker

    config = AppConfig(config_path=tmp_path / "config.toml")
    config.ssh.host = "gpu01"
    config.ssh.user = "alice"
    config.ssh.password = Secret(PASSWORD)
    config.notify.bark_key = Secret(BARK)
    config.notify.include_details = True
    store = Store(tmp_path / "state.db")
    tracker = Tracker(store, config)

    def snapshot(state: str, now: float) -> Snapshot:
        job = Job(
            job_id="77",
            name=f"job-{PASSWORD}",
            user="alice",
            state=state,
            node_list=f"node-{BARK}",
        )
        return Snapshot(timestamp=now, host="gpu01", user="alice", my_jobs=[job], all_jobs=[job])

    first = snapshot("PENDING", 1000.0)
    tracker.process(first)
    events = tracker.process(snapshot("RUNNING", 1030.0), previous_poll_ts=1000.0)

    assert events
    for event in events:
        assert PASSWORD not in event.title
        assert PASSWORD not in event.body
        assert BARK not in event.title
        assert BARK not in event.body
    raw = (tmp_path / "state.db").read_bytes()
    assert PASSWORD.encode() not in raw
    assert BARK.encode() not in raw


def test_unsafe_bark_server_is_rejected():
    from slurm_pulse.config import NotifyConfig
    from slurm_pulse.notifier import BarkNotifier

    notifier = BarkNotifier(NotifyConfig(bark_key=BARK, bark_server="http://bark.example.com"))
    ok, detail = notifier.send("title", "body")
    assert not ok
    assert "https" in detail
    assert BARK not in detail
