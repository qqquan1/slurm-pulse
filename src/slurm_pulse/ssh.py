"""A small persistent SSH wrapper around paramiko.

Host keys are never accepted silently:

* a key that is already present in the system or app ``known_hosts`` is used;
* an unknown key raises :class:`UnknownHostKeyError`; with ``strict_host_key``
  off the UI may ask the user to verify the SHA256 fingerprint and then save it
  to the app-specific ``known_hosts`` file;
* a key that differs from the saved one always raises
  :class:`HostKeyChangedError` and is never auto-replaced.
"""

from __future__ import annotations

import base64
import hashlib
import os
import socket
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import paramiko

from .config import SSHConfig, default_config_dir
from .security import redact_secrets as _redact_secrets

HostKeyCallback = Callable[[str, str, str, str], bool]


class RemoteError(RuntimeError):
    """Raised when the remote command cannot be executed.

    ``kind`` is one of ``auth``, ``timeout``, ``dns``, ``refused``,
    ``host_key_unknown``, ``host_key_changed``, ``ssh``, ``network``,
    ``command`` or ``config``.  The UI uses it to decide which action to offer.
    """

    def __init__(self, message: str, *, kind: str = "remote") -> None:
        super().__init__(message)
        self.kind = kind


class HostKeyError(RemoteError):
    """Base class for host-key related failures."""

    def __init__(
        self,
        message: str,
        *,
        kind: str,
        host: str,
        port: int,
        fingerprint: str,
        key_type: str = "",
        expected_fingerprint: str = "",
        known_hosts_path: str = "",
        key: paramiko.PKey | None = None,
    ) -> None:
        super().__init__(message, kind=kind)
        self.host = host
        self.port = port
        self.fingerprint = fingerprint
        self.key_type = key_type
        self.expected_fingerprint = expected_fingerprint
        self.known_hosts_path = known_hosts_path
        self.key = key


class UnknownHostKeyError(HostKeyError):
    """The server presented a key that has not been trusted yet."""


class HostKeyChangedError(HostKeyError):
    """The server presented a different key than the one on record."""


@dataclass
class RemoteResult:
    exit_code: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0


def fingerprint_sha256(key: Any) -> str:
    """Return the OpenSSH-style ``SHA256:...`` fingerprint of a key."""
    digest = hashlib.sha256(key.asbytes()).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def fingerprint_md5(key: Any) -> str:
    """Legacy MD5 fingerprint, shown only to help users compare old records."""
    digest = hashlib.md5(key.asbytes()).digest()
    parts = [f"{byte:02x}" for byte in digest]
    return ":".join(parts)


def host_key_name(host: str, port: int) -> str:
    return host if port == 22 else f"[{host}]:{port}"


def host_label(host: str, port: int) -> str:
    """Human-readable ``host:port`` shown before a key is trusted."""
    if ":" in host and not host.startswith("["):
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def redact_secrets(text: str, *secrets: object) -> str:
    """Backward-compatible alias; the implementation lives in security.py."""
    return _redact_secrets(text, *secrets)


_ERROR_HINTS = {
    "auth": "检查用户名、私钥路径或密码；密码可用 `slurm-pulse set-password` 保存。",
    "timeout": "确认 VPN/网络可达、SSH 端口正确，并且防火墙没有拦截。",
    "dns": "检查 ssh.host 的拼写或本机 DNS。",
    "refused": "确认 SSH 端口正确，且服务器 sshd 正在运行。",
    "host_key_unknown": "先通过独立渠道核对 SHA256 指纹，确认后在连接窗口选择“信任并记住”。",
    "host_key_changed": "不要直接信任；先向管理员核实。确认是服务器更换密钥后，删除旧记录再重连。",
    "ssh": "SSH 协商失败；检查服务器 SSH 版本、加密算法和登录限制。",
    "network": "检查网络、VPN、主机地址和端口。",
    "command": "远端命令执行失败；检查 Slurm 模块是否已加载以及当前用户权限。",
    "config": "检查配置文件路径和读写权限。",
    "remote": "请查看下方详细信息，并在网络恢复后重试。",
}


def error_hint(kind: str) -> str:
    return _ERROR_HINTS.get(kind, _ERROR_HINTS["remote"])


def _auth_error_message(host: str, user: str) -> str:
    return (
        f"SSH 认证失败（{user}@{host}）。请检查用户名、私钥路径或密码；"
        "密码可通过 `slurm-pulse set-password` 存入 Windows 凭据管理器。"
        "如果集群要求短信/OTP 二次验证，当前版本不支持。"
    )


def _unknown_key_message(
    host: str,
    port: int,
    key_type: str,
    fingerprint: str,
    known_hosts_path: str,
    *,
    strict: bool,
) -> str:
    lines = [
        f"首次连接到 {host_label(host, port)}，主机密钥尚未受信任。",
        f"密钥类型: {key_type or 'unknown'}",
        f"SHA256 指纹: {fingerprint}",
    ]
    if strict:
        lines.append(
            "当前 strict_host_key = true，程序不会自动信任任何新密钥。"
            f"请先把该主机的公钥写入 {known_hosts_path} 后再连接。"
        )
    else:
        lines.append(
            "如果这是第一次连接，请通过独立渠道（集群文档、管理员、已有终端）核对上面的指纹，"
            "确认一致后再选择“信任并记住”。不要仅凭弹窗直接信任。"
        )
    lines.extend(
        [
            f"信任后会保存到: {known_hosts_path}",
            "也可以手动执行（把输出的公钥追加到上面的文件）:",
            f'  ssh-keyscan -p {port} {host}',
        ]
    )
    return "\n".join(lines)


def _changed_key_message(
    host: str,
    port: int,
    expected: str,
    actual: str,
    known_hosts_path: str,
) -> str:
    return "\n".join(
        [
            f"{host_label(host, port)} 的主机密钥与已保存的记录不一致，连接已中止。",
            f"已保存指纹: {expected or 'unknown'}",
            f"服务器当前指纹: {actual}",
            "这可能只是服务器重装或更换了密钥，也可能是中间人攻击。",
            "请先向集群管理员核实。确认无误后，删除旧记录再重新连接：",
            f'  ssh-keygen -R "{host_key_name(host, port)}"',
            f"如果旧记录来自 slurm-pulse，可检查并编辑: {known_hosts_path}",
        ]
    )


def append_known_host(host: str, port: int, key: paramiko.PKey, path: Path) -> None:
    """Append a verified host key to the app-specific known_hosts file."""
    name = host_key_name(host, port)
    line = f"{name} {key.get_name()} {key.get_base64()}"
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if line in existing.splitlines():
        return
    with path.open("a", encoding="utf-8") as handle:
        if existing and not existing.endswith("\n"):
            handle.write("\n")
        handle.write(line + "\n")
    if os.name != "nt":
        try:
            path.chmod(0o600)
        except OSError:
            pass


class _UnknownHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Record the key and refuse it; the wrapper decides whether to ask."""

    def __init__(self, host: str, port: int, known_hosts_path: Path, strict: bool) -> None:
        self.host = host
        self.port = port
        self.known_hosts_path = known_hosts_path
        self.strict = strict

    def missing_host_key(self, client, hostname: str, key: paramiko.PKey) -> None:
        fingerprint = fingerprint_sha256(key)
        raise UnknownHostKeyError(
            _unknown_key_message(
                self.host,
                self.port,
                key.get_name(),
                fingerprint,
                str(self.known_hosts_path),
                strict=self.strict,
            ),
            kind="host_key_unknown",
            host=self.host,
            port=self.port,
            fingerprint=fingerprint,
            key_type=key.get_name(),
            known_hosts_path=str(self.known_hosts_path),
            key=key,
        )


def classify_connection_error(exc: BaseException) -> str:
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "timeout"
    if isinstance(exc, socket.gaierror):
        return "dns"
    if isinstance(exc, ConnectionRefusedError):
        return "refused"
    if isinstance(exc, paramiko.AuthenticationException):
        return "auth"
    if isinstance(exc, paramiko.BadHostKeyException):
        return "host_key_changed"
    if isinstance(exc, paramiko.SSHException):
        return "ssh"
    return "network"


class SSHClientWrapper:
    def __init__(
        self,
        config: SSHConfig,
        connect_timeout: int = 15,
        *,
        known_hosts_path: str | Path | None = None,
        host_key_callback: HostKeyCallback | None = None,
    ) -> None:
        self.config = config
        self.connect_timeout = connect_timeout
        self.known_hosts_path = Path(known_hosts_path) if known_hosts_path else default_config_dir() / "known_hosts"
        self.host_key_callback = host_key_callback
        self._client: paramiko.SSHClient | None = None

    def _connect(self) -> None:
        if not self.config.host or not self.config.user:
            raise RemoteError("SSH host/user is not configured. Run `slurm-pulse init`.", kind="config")

        kwargs = {
            "hostname": self.config.host,
            "port": self.config.port,
            "username": self.config.user,
            "timeout": self.connect_timeout,
            "banner_timeout": self.connect_timeout,
            "auth_timeout": self.connect_timeout,
            "allow_agent": True,
            "look_for_keys": True,
        }
        key_path = self.config.expanded_key_path()
        if key_path:
            kwargs["key_filename"] = key_path
        password = self.config.password.reveal() if self.config.password else ""
        if password:
            kwargs["password"] = password

        attempt = 0
        while True:
            client = paramiko.SSHClient()
            try:
                client.load_system_host_keys()
                if self.known_hosts_path.exists():
                    client.load_host_keys(str(self.known_hosts_path))
            except (OSError, paramiko.SSHException) as exc:
                client.close()
                raise RemoteError(
                    f"无法读取 known_hosts 文件 {self.known_hosts_path}: {exc}",
                    kind="config",
                ) from exc

            client.set_missing_host_key_policy(
                _UnknownHostKeyPolicy(
                    self.config.host,
                    self.config.port,
                    self.known_hosts_path,
                    self.config.strict_host_key,
                )
            )

            try:
                client.connect(**kwargs)
            except UnknownHostKeyError as exc:
                client.close()
                if (
                    attempt == 0
                    and not self.config.strict_host_key
                    and self.host_key_callback is not None
                    and exc.key is not None
                ):
                    try:
                        accepted = bool(
                            self.host_key_callback(
                                host_label(exc.host, exc.port),
                                exc.fingerprint,
                                exc.key_type,
                                str(self.known_hosts_path),
                            )
                        )
                    except Exception:  # noqa: BLE001 - a broken callback means "do not trust"
                        accepted = False
                    if accepted:
                        try:
                            append_known_host(exc.host, exc.port, exc.key, self.known_hosts_path)
                        except OSError as write_exc:
                            raise RemoteError(
                                f"无法写入主机密钥记录 {self.known_hosts_path}: {write_exc}",
                                kind="config",
                            ) from write_exc
                        attempt += 1
                        continue
                raise
            except paramiko.BadHostKeyException as exc:
                client.close()
                actual = fingerprint_sha256(exc.key)
                expected = fingerprint_sha256(exc.expected_key) if exc.expected_key else ""
                raise HostKeyChangedError(
                    _changed_key_message(
                        self.config.host,
                        self.config.port,
                        expected,
                        actual,
                        str(self.known_hosts_path),
                    ),
                    kind="host_key_changed",
                    host=self.config.host,
                    port=self.config.port,
                    fingerprint=actual,
                    expected_fingerprint=expected,
                    key_type=getattr(exc.key, "get_name", lambda: "")(),
                    known_hosts_path=str(self.known_hosts_path),
                    key=exc.key,
                ) from exc
            except paramiko.AuthenticationException:
                client.close()
                raise RemoteError(
                    _auth_error_message(self.config.host, self.config.user),
                    kind="auth",
                ) from None
            except (paramiko.SSHException, socket.timeout, TimeoutError, OSError) as exc:
                client.close()
                kind = classify_connection_error(exc)
                if kind == "timeout":
                    message = (
                        f"SSH 连接超时（{self.config.host}:{self.config.port}）。"
                        "请确认 VPN/网络可达、端口正确，且防火墙未拦截。"
                    )
                elif kind == "dns":
                    message = f"无法解析主机名 {self.config.host}。请检查 ssh.host 的拼写或本机 DNS。"
                elif kind == "refused":
                    message = (
                        f"SSH 端口 {self.config.port} 拒绝连接（{self.config.host}）。"
                        "请确认端口正确且 sshd 正在运行。"
                    )
                else:
                    message = (
                        f"SSH 连接失败（{self.config.host}:{self.config.port}），"
                        f"错误类型：{type(exc).__name__}。{error_hint(kind)}"
                    )
                raise RemoteError(message, kind=kind) from None

            transport = client.get_transport()
            if transport is not None:
                transport.set_keepalive(30)
            self._client = client
            return

    def _ensure_connected(self) -> paramiko.SSHClient:
        if self._client is None:
            self._connect()
        assert self._client is not None
        transport = self._client.get_transport()
        if transport is None or not transport.is_active():
            self.close()
            self._connect()
        assert self._client is not None
        return self._client

    def run(self, command: str, timeout: int = 30) -> RemoteResult:
        """Execute a command and return its output.

        A single reconnect is attempted if the underlying transport died.
        Commands are expected to be non-interactive.
        """
        for attempt in (1, 2):
            client = self._ensure_connected()
            try:
                stdin, stdout, stderr = client.exec_command(command, timeout=timeout, get_pty=False)
                stdin.close()
                channel = stdout.channel
                channel.settimeout(timeout)
                out = stdout.read().decode("utf-8", "replace")
                err = stderr.read().decode("utf-8", "replace")
                code = channel.recv_exit_status()
                return RemoteResult(exit_code=code, stdout=out, stderr=err)
            except (paramiko.SSHException, socket.timeout, TimeoutError, OSError):
                self.close()
                if attempt == 2:
                    raise RemoteError(
                        "远端命令执行失败或 SSH 连接已断开；"
                        "请检查 Slurm 模块是否已加载以及网络是否正常。",
                        kind="command",
                    ) from None
        raise RemoteError("远端命令执行失败。", kind="command")

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            finally:
                self._client = None
