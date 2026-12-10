"""Configuration loading, saving and system credential-store helpers."""

from __future__ import annotations

import os
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .security import (
    APP_SERVICE,
    CredentialResult,
    Secret,
    credential_account,
    legacy_credential_account,
    save_secret,
)

APP_NAME = "slurm-pulse"
KEYRING_SERVICE = APP_SERVICE


def default_config_dir() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / APP_NAME
    return Path.home() / ".config" / APP_NAME


def default_config_path() -> Path:
    return default_config_dir() / "config.toml"


@dataclass
class SSHConfig:
    host: str = ""
    user: str = ""
    port: int = 22
    key_path: str = ""
    password: Secret = field(default_factory=Secret, repr=False)
    strict_host_key: bool = False

    def __setattr__(self, name: str, value: Any) -> None:
        # Keep assignments such as ``cfg.ssh.password = "..."`` safe even when
        # they come from older code or tests.
        if name == "password" and not isinstance(value, Secret):
            value = Secret(value)
        object.__setattr__(self, name, value)

    @property
    def keyring_name(self) -> str:
        """Credential identifier scoped to server + port + user."""
        return credential_account(self.host, self.port, self.user)

    @property
    def legacy_keyring_name(self) -> str:
        return legacy_credential_account(self.host, self.user)

    def expanded_key_path(self) -> str:
        if not self.key_path:
            return ""
        return os.path.expandvars(os.path.expanduser(self.key_path))


@dataclass
class MonitorConfig:
    poll_interval: int = 30
    idle_util: int = 5
    idle_samples: int = 10
    lookback_hours: int = 2
    log_tail_lines: int = 40
    max_running_logs: int = 5


@dataclass
class NotifyConfig:
    bark_key: Secret = field(default_factory=Secret, repr=False)
    bark_server: str = "https://api.day.app"
    bark_group: str = "slurm-pulse"
    on_job_start: bool = True
    on_job_end: bool = True
    on_gpu_idle: bool = False
    # Notifications contain only the job name/id/state/duration by default.
    include_details: bool = False

    def __setattr__(self, name: str, value: Any) -> None:
        if name == "bark_key" and not isinstance(value, Secret):
            value = Secret(value)
        object.__setattr__(self, name, value)


@dataclass
class AppConfig:
    ssh: SSHConfig = field(default_factory=SSHConfig)
    monitor: MonitorConfig = field(default_factory=MonitorConfig)
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    config_path: Path = field(default_factory=default_config_path)
    # Messages produced while loading (for example a failed plaintext
    # credential migration).  Never contains the secret itself.
    startup_warnings: list[str] = field(default_factory=list, repr=False)

    @property
    def state_dir(self) -> Path:
        return self.config_path.parent

    @property
    def db_path(self) -> Path:
        return self.state_dir / "state.db"

    @property
    def known_hosts_path(self) -> Path:
        """App-specific known_hosts, kept separate from ``~/.ssh/known_hosts``."""
        return self.state_dir / "known_hosts"

    def is_configured(self) -> bool:
        return bool(self.ssh.host and self.ssh.user)


def _atomic_write(path: Path, text: str) -> None:
    """Write a config file without keeping a secret-bearing backup."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        if sys.platform != "win32":
            try:
                tmp.chmod(0o600)
            except OSError:
                pass
        os.replace(tmp, path)
    except Exception:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _strip_toml_key(text: str, section: str, key: str) -> str:
    """Replace ``[section] key = ...`` with an empty value, preserving comments.

    Multi-line basic/literal strings are blanked through their closing
    delimiter so no part of a credential can remain in the file.
    """
    lines = text.splitlines()
    current = ""
    changed = False
    pattern = re.compile(
        rf"^\s*(?:{re.escape(key)}|[\"']{re.escape(key)}[\"'])\s*=\s*(?P<value>.*)$"
    )
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            current = stripped[1:-1].strip()
            continue
        match = pattern.match(line)
        if current != section or not match:
            continue
        indent = line[: len(line) - len(line.lstrip())]
        value = match.group("value").lstrip()
        lines[index] = f'{indent}{key} = ""'
        changed = True
        if value.startswith('"""') or value.startswith("'''"):
            quote = value[:3]
            if quote not in value[3:]:
                cursor = index + 1
                while cursor < len(lines):
                    finished = quote in lines[cursor]
                    lines[cursor] = ""
                    if finished:
                        break
                    cursor += 1
    if not changed:
        return text
    result = "\n".join(lines)
    if text.endswith("\n"):
        result += "\n"
    return result


def _blank_comment_lines_containing(text: str, secret: str) -> str:
    """Remove leftover copies of a credential from comments."""
    lines = text.splitlines()
    changed = False
    for index, line in enumerate(lines):
        if line.lstrip().startswith("#") and secret in line:
            lines[index] = ""
            changed = True
    if not changed:
        return text
    result = "\n".join(lines)
    if text.endswith("\n"):
        result += "\n"
    return result


def _migrate_plaintext_password(
    config_path: Path, password: str, ssh: SSHConfig
) -> CredentialResult:
    if not ssh.host or not ssh.user:
        return CredentialResult(
            False,
            "migration_failed",
            "config.toml 的 [ssh] 中存在明文 password，但缺少 host/user，"
            "无法确定保存范围；请删除该字段并在设置中重新输入。",
        )
    account = credential_account(ssh.host, ssh.port, ssh.user)
    result = save_secret(APP_SERVICE, account, password)
    if not result.ok:
        return CredentialResult(
            False,
            "migration_failed",
            "config.toml 中的明文 SSH 密码未能迁移到系统凭据库；"
            "原值仍保留在配置文件中，未创建任何备份。请修复凭据库后重启。",
        )
    text = config_path.read_text(encoding="utf-8-sig")
    new_text = _strip_toml_key(text, "ssh", "password")
    if password in new_text and len(password) >= 4:
        new_text = _blank_comment_lines_containing(new_text, password)
    if password in new_text:
        return CredentialResult(
            False,
            "migration_rewrite_failed",
            "SSH 密码已写入系统凭据库并校验成功，但无法从 config.toml 完整移除明文"
            "（可能存在注释或多行副本）；为避免丢失其他配置，未改写文件。"
            "请手动删除 [ssh] password。",
        )
    try:
        _atomic_write(config_path, new_text)
    except OSError:
        return CredentialResult(
            False,
            "migration_rewrite_failed",
            "SSH 密码已写入系统凭据库并校验成功，但无法从 config.toml 移除明文；"
            "请手动删除 [ssh] password。",
        )
    return CredentialResult(True, "migrated", "config.toml 中的明文 SSH 密码已迁移到系统凭据库。")


def _migrate_plaintext_bark_key(config_path: Path, key: str) -> CredentialResult:
    result = save_secret(APP_SERVICE, "bark", key)
    if not result.ok:
        return CredentialResult(
            False,
            "migration_failed",
            "config.toml 中的明文 Bark Key 未能迁移到系统凭据库；"
            "原值仍保留在配置文件中，未创建任何备份。请修复凭据库后重启。",
        )
    text = config_path.read_text(encoding="utf-8-sig")
    new_text = _strip_toml_key(text, "notify", "bark_key")
    if key in new_text:
        new_text = _blank_comment_lines_containing(new_text, key)
    if key in new_text:
        return CredentialResult(
            False,
            "migration_rewrite_failed",
            "Bark Key 已写入系统凭据库并校验成功，但无法从 config.toml 完整移除明文"
            "（可能存在注释或多行副本）；为避免丢失其他配置，未改写文件。"
            "请手动删除 [notify] bark_key。",
        )
    try:
        _atomic_write(config_path, new_text)
    except OSError:
        return CredentialResult(
            False,
            "migration_rewrite_failed",
            "Bark Key 已写入系统凭据库并校验成功，但无法从 config.toml 移除明文；"
            "请手动删除 [notify] bark_key。",
        )
    return CredentialResult(True, "migrated", "config.toml 中的明文 Bark Key 已迁移到系统凭据库。")


def load_config(path: str | Path | None = None) -> AppConfig:
    config_path = Path(path).expanduser() if path else default_config_path()
    cfg = AppConfig(config_path=config_path)
    if not config_path.exists():
        return cfg

    text = config_path.read_text(encoding="utf-8-sig")
    data = tomllib.loads(text)
    ssh = data.get("ssh", {})
    monitor = data.get("monitor", {})
    notify = data.get("notify", {})

    key_path = str(ssh.get("key_path", "")).strip()
    key_path_has_private_key = "PRIVATE KEY" in key_path
    if key_path_has_private_key:
        # Never load or re-save inline key material into config.toml.
        key_path = ""
    cfg.ssh = SSHConfig(
        host=str(ssh.get("host", "")).strip(),
        user=str(ssh.get("user", "")).strip(),
        port=int(ssh.get("port", 22)),
        key_path=key_path,
        strict_host_key=bool(ssh.get("strict_host_key", False)),
    )
    cfg.monitor = MonitorConfig(
        poll_interval=max(5, int(monitor.get("poll_interval", 30))),
        idle_util=int(monitor.get("idle_util", 5)),
        idle_samples=max(1, int(monitor.get("idle_samples", 10))),
        lookback_hours=max(1, int(monitor.get("lookback_hours", 2))),
        log_tail_lines=max(5, int(monitor.get("log_tail_lines", 40))),
        max_running_logs=max(1, int(monitor.get("max_running_logs", 5))),
    )
    cfg.notify = NotifyConfig(
        bark_server=str(notify.get("bark_server", "https://api.day.app")).strip(),
        bark_group=str(notify.get("bark_group", "slurm-pulse")).strip(),
        on_job_start=bool(notify.get("on_job_start", True)),
        on_job_end=bool(notify.get("on_job_end", True)),
        on_gpu_idle=bool(notify.get("on_gpu_idle", False)),
        include_details=bool(notify.get("include_details", False)),
    )

    password_plain = ssh.get("password")
    if isinstance(password_plain, str) and password_plain:
        cfg.ssh.password = Secret(password_plain)
        result = _migrate_plaintext_password(config_path, password_plain, cfg.ssh)
        if not result.ok:
            cfg.startup_warnings.append(result.message)

    bark_plain = notify.get("bark_key")
    if isinstance(bark_plain, str) and bark_plain:
        cfg.notify.bark_key = Secret(bark_plain)
        result = _migrate_plaintext_bark_key(config_path, bark_plain)
        if not result.ok:
            cfg.startup_warnings.append(result.message)

    if key_path_has_private_key:
        cfg.startup_warnings.append(
            "config.toml 的 [ssh] key_path 看起来是私钥内容；已忽略该值，"
            "请改为私钥文件路径，避免把私钥留在配置文件中。"
        )
    for inline_key in ("private_key", "private_key_content", "key_content"):
        if inline_key in ssh and ssh[inline_key]:
            cfg.startup_warnings.append(
                "config.toml 的 [ssh] 中包含内联私钥内容，本程序不会读取它；"
                "请删除该字段并改用 key_path。"
            )
            break
    return cfg


def _q(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _b(value: bool) -> str:
    return "true" if value else "false"


def config_to_toml(cfg: AppConfig) -> str:
    lines = [
        "# slurm-pulse configuration",
        "# SSH passwords and the Bark key are stored in the system credential",
        "# manager (Windows Credential Manager / SecretService / KWallet / macOS",
        "# keychain), never in this file.",
        "",
        "[ssh]",
        f"host = {_q(cfg.ssh.host)}",
        f"user = {_q(cfg.ssh.user)}",
        f"port = {cfg.ssh.port}",
        f"key_path = {_q(cfg.ssh.key_path)}",
        f"strict_host_key = {_b(cfg.ssh.strict_host_key)}",
        "# strict_host_key = true: require a key already present in known_hosts.",
        "# strict_host_key = false: ask once for an unknown key, never accept a changed one.",
        "",
        "[monitor]",
        f"poll_interval = {cfg.monitor.poll_interval}",
        f"idle_util = {cfg.monitor.idle_util}",
        f"idle_samples = {cfg.monitor.idle_samples}",
        f"lookback_hours = {cfg.monitor.lookback_hours}",
        f"log_tail_lines = {cfg.monitor.log_tail_lines}",
        f"max_running_logs = {cfg.monitor.max_running_logs}",
        "",
        "[notify]",
        "# bark_key is intentionally absent: it is stored in the system credential manager.",
        f"bark_server = {_q(cfg.notify.bark_server)}",
        f"bark_group = {_q(cfg.notify.bark_group)}",
        f"on_job_start = {_b(cfg.notify.on_job_start)}",
        f"on_job_end = {_b(cfg.notify.on_job_end)}",
        f"on_gpu_idle = {_b(cfg.notify.on_gpu_idle)}",
        f"include_details = {_b(cfg.notify.include_details)}",
        "",
    ]
    return "\n".join(lines)


def save_config(cfg: AppConfig, path: str | Path | None = None) -> Path:
    config_path = Path(path).expanduser() if path else cfg.config_path
    config_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write(config_path, config_to_toml(cfg))
    cfg.config_path = config_path
    return config_path


def diagnostic_summary(cfg: AppConfig) -> dict[str, Any]:
    """A redacted configuration summary suitable for bug reports/exports."""
    return {
        "config_path": str(cfg.config_path),
        "ssh": {
            "host": cfg.ssh.host,
            "port": cfg.ssh.port,
            "user": cfg.ssh.user,
            "key_path": cfg.ssh.key_path,
            "strict_host_key": cfg.ssh.strict_host_key,
            "password_configured": bool(cfg.ssh.password),
        },
        "notify": {
            "bark_server": cfg.notify.bark_server,
            "bark_group": cfg.notify.bark_group,
            "bark_key_configured": bool(cfg.notify.bark_key),
            "on_job_start": cfg.notify.on_job_start,
            "on_job_end": cfg.notify.on_job_end,
            "on_gpu_idle": cfg.notify.on_gpu_idle,
            "include_details": cfg.notify.include_details,
        },
        "monitor": {
            "poll_interval": cfg.monitor.poll_interval,
            "idle_util": cfg.monitor.idle_util,
            "idle_samples": cfg.monitor.idle_samples,
            "lookback_hours": cfg.monitor.lookback_hours,
            "log_tail_lines": cfg.monitor.log_tail_lines,
            "max_running_logs": cfg.monitor.max_running_logs,
        },
        "warnings": list(cfg.startup_warnings),
    }


def init_config(path: str | Path | None = None, force: bool = False) -> Path:
    config_path = Path(path).expanduser() if path else default_config_path()
    if config_path.exists() and not force:
        return config_path
    config_path.parent.mkdir(parents=True, exist_ok=True)
    template = """# slurm-pulse configuration
# Fill in the SSH host you use from MobaXterm. Ideally use an SSH key.
# Password login is supported through the system credential manager:
#   slurm-pulse set-password
# The Bark key is entered in the settings window and stored in the same
# system credential manager; it is never written to this file.

[ssh]
host = "gpu.example.com"
user = "your_username"
port = 22
key_path = "~/.ssh/id_ed25519"
# false = 首次连接时由你核对 SHA256 指纹后信任（一次性）；
# true  = 只接受已经写入 known_hosts 的主机密钥。
# 密钥发生变化时始终拒绝连接，不会静默替换。
strict_host_key = false

[monitor]
poll_interval = 30
idle_util = 5
idle_samples = 10
lookback_hours = 2
log_tail_lines = 40
max_running_logs = 5

[notify]
bark_server = "https://api.day.app"
bark_group = "slurm-pulse"
on_job_start = true
on_job_end = true
on_gpu_idle = false
include_details = false
"""
    config_path.write_text(template, encoding="utf-8")
    return config_path
