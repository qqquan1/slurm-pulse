from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

from slurm_pulse import __version__
from slurm_pulse.config import (
    AppConfig,
    default_config_dir,
    default_config_path,
    load_config,
    save_config,
)
from slurm_pulse.diagnostics import build_diagnostics
from tools import build_release

ROOT = Path(__file__).resolve().parents[1]
FAKE_PASSWORD = "FAKE-DIAG-PASSWORD-7h3k9"
FAKE_BARK = "FAKE-DIAG-BARK-2m8n4"
FAKE_HOST = "private-gpu.example.com"
FAKE_USER = "secretuser"


def test_version_is_consistent_everywhere():
    assert build_release.read_version(ROOT) == __version__
    assert build_release.read_pyproject_version(ROOT) == __version__
    assert build_release.assert_versions_match(ROOT) == __version__


def test_default_data_directory_uses_appdata(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert default_config_dir() == tmp_path / "slurm-pulse"
    assert default_config_path() == tmp_path / "slurm-pulse" / "config.toml"

    cfg = AppConfig(config_path=default_config_path())
    assert cfg.state_dir == tmp_path / "slurm-pulse"
    assert cfg.db_path == tmp_path / "slurm-pulse" / "state.db"
    assert cfg.known_hosts_path == tmp_path / "slurm-pulse" / "known_hosts"


def test_upgrade_keeps_existing_settings(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[ssh]\nhost = "gpu01.example.com"\nuser = "alice"\n'
        "[monitor]\npoll_interval = 45\n",
        encoding="utf-8",
    )
    cfg = load_config(path)
    save_config(cfg)

    reloaded = load_config(path)
    assert reloaded.ssh.host == "gpu01.example.com"
    assert reloaded.ssh.user == "alice"
    assert reloaded.monitor.poll_interval == 45
    text = path.read_text(encoding="utf-8")
    assert FAKE_PASSWORD not in text
    assert FAKE_BARK not in text


def test_config_with_notepad_bom_still_loads(tmp_path):
    path = tmp_path / "config.toml"
    path.write_bytes(
        b"\xef\xbb\xbf[ssh]\nhost = \"gpu01.example.com\"\nuser = \"alice\"\n"
    )
    cfg = load_config(path)
    assert cfg.ssh.host == "gpu01.example.com"
    assert cfg.ssh.user == "alice"


def _diagnostic_config(tmp_path):
    cfg = AppConfig(config_path=tmp_path / "config.toml")
    cfg.ssh.host = FAKE_HOST
    cfg.ssh.user = FAKE_USER
    cfg.ssh.password = FAKE_PASSWORD
    cfg.ssh.key_path = "-----BEGIN OPENSSH PRIVATE KEY-----FAKE-KEY-MATERIAL"
    cfg.notify.bark_key = FAKE_BARK
    cfg.notify.bark_server = "https://barkuser:barkpass@internal.example:8443/path?token=FAKE"
    cfg.startup_warnings = [
        f"迁移失败: {FAKE_USER}@{FAKE_HOST}:22 password={FAKE_PASSWORD}"
    ]
    status = SimpleNamespace(
        last_success_ts=1_700_000_000.0,
        last_error=f"认证失败 {FAKE_USER}@{FAKE_HOST} key={FAKE_BARK}",
        error_kind="auth",
    )
    return cfg, status


def test_diagnostics_hide_identity_and_never_include_secrets(tmp_path):
    cfg, status = _diagnostic_config(tmp_path)
    text = build_diagnostics(cfg, status=status, generated_at=1_700_000_000.0)

    assert f"slurm-pulse {__version__}" in text
    assert FAKE_PASSWORD not in text
    assert FAKE_BARK not in text
    assert FAKE_HOST not in text
    assert FAKE_USER not in text
    assert "FAKE-KEY-MATERIAL" not in text
    assert "barkpass" not in text
    assert "token=FAKE" not in text
    assert "Bark server: https://internal.example:8443" in text
    assert "最近错误类别: auth" in text
    assert "***" in text
    assert "<user>@<server>" in text


def test_diagnostics_can_show_identity_but_still_redacts_secrets(tmp_path):
    cfg, status = _diagnostic_config(tmp_path)
    text = build_diagnostics(
        cfg, include_identity=True, status=status, generated_at=1_700_000_000.0
    )

    assert FAKE_HOST in text
    assert FAKE_USER in text
    assert FAKE_PASSWORD not in text
    assert FAKE_BARK not in text
    assert "FAKE-KEY-MATERIAL" not in text
    assert "barkpass" not in text
    assert "***" in text


def test_release_checks_reject_developer_data(tmp_path):
    clean = tmp_path / "clean"
    (clean / "_internal" / "PySide6" / "plugins" / "platforms").mkdir(parents=True)
    (clean / "_internal" / "slurm_pulse" / "assets").mkdir(parents=True)
    (clean / "slurm-pulse.exe").write_bytes(b"exe")
    (clean / "_internal" / "PySide6" / "plugins" / "platforms" / "qwindows.dll").write_bytes(b"dll")
    (clean / "_internal" / "slurm_pulse" / "assets" / "logo.png").write_bytes(b"png")

    assert build_release.is_forbidden_member("app/config.toml")
    assert build_release.is_forbidden_member("app/state.db")
    assert build_release.is_forbidden_member("app/known_hosts")
    assert build_release.is_forbidden_member("app/logs/output.log")
    assert build_release.is_forbidden_member("app/__pycache__/x.pyc")
    assert not build_release.is_forbidden_member("app/_internal/slurm_pulse/assets/logo.png")

    assert build_release.check_package_tree(clean) == []

    (clean / "config.toml").write_text("password = 'x'\n", encoding="utf-8")
    problems = build_release.check_package_tree(clean)
    assert any("config.toml" in problem for problem in problems)


def test_release_checks_reject_local_profile_marker(tmp_path):
    package = tmp_path / "package"
    (package / "_internal" / "PySide6" / "plugins" / "platforms").mkdir(parents=True)
    (package / "_internal" / "slurm_pulse" / "assets").mkdir(parents=True)
    (package / "slurm-pulse.exe").write_bytes(b"exe")
    platform_dir = package / "_internal" / "PySide6" / "plugins" / "platforms"
    (platform_dir / "qwindows.dll").write_bytes(b"dll")
    (package / "_internal" / "slurm_pulse" / "assets" / "logo.png").write_bytes(b"png")
    (package / "build.log.txt").write_text(
        r"source: C:\Users\developer\slurm-pulse\src", encoding="utf-8"
    )

    problems = build_release.check_package_tree(
        package, markers=[r"C:\Users\developer"]
    )
    assert any("个人信息" in problem for problem in problems)


def test_release_workflow_only_release_job_can_write():
    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "contents: write" not in ci
    assert workflow.count("contents: write") == 1
    assert workflow.index("contents: write") > workflow.index("release:")
    assert "--draft" in workflow
    assert "tools/build_release.py" in workflow


def test_spec_enables_portable_assets_and_credential_backend():
    spec = (ROOT / "slurm_pulse.spec").read_text(encoding="utf-8")
    assert "console=False" in spec
    assert "upx=False" in spec
    assert "slurm_pulse/assets" in spec
    assert "keyring.backends.Windows" in spec
