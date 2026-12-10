"""Credential handling, redaction and keyring backend policy.

Two rules drive this module:

* secrets never have a useful ``repr``/``str`` and are never written to
  ``config.toml``, SQLite, logs or error messages;
* the only accepted credential store is an operating-system protected store
  (Windows Credential Manager, SecretService/libsecret, KWallet or the macOS
  keychain).  A failing/unknown backend is reported to the caller instead of
  silently falling back to a plain file or a hand-rolled "encryption".
"""

from __future__ import annotations

import os
import re
import urllib.parse
from dataclasses import dataclass
from typing import Any

APP_SERVICE = "slurm-pulse"
BARK_ACCOUNT = "bark"

_PERCENT_RE = re.compile(r"%[0-9A-Fa-f]{2}")

_SECURE_BACKENDS = {
    "keyring.backends.Windows.WinVaultKeyring": "Windows 凭据管理器",
    "keyring.backends.SecretService.Keyring": "SecretService",
    "keyring.backends.libsecret.Keyring": "libsecret",
    "keyring.backends.kwallet.DBusKeyring": "KWallet",
    "keyring.backends.kwallet.DBusKeyringKWallet4": "KWallet 4",
    "keyring.backends.kwallet.DBusKeyringKWallet5": "KWallet 5",
    "keyring.backends.macOS.Keyring": "macOS 钥匙串",
}


class Secret:
    """An opaque secret value.

    ``repr``/``str`` are deliberately useless so a secret cannot leak through a
    traceback, ``print(config)`` or ``dataclasses.asdict``.  Call :meth:`reveal`
    at the exact point where the value is handed to SSH or the credential
    store.  Python strings cannot be reliably erased from memory; this class
    only prevents accidental copying into logs and serialized structures.
    """

    __slots__ = ("_value",)

    def __init__(self, value: Any = "") -> None:
        if isinstance(value, Secret):
            value = value.reveal()
        self._value = "" if value is None else str(value)

    def reveal(self) -> str:
        return self._value

    def __bool__(self) -> bool:
        return bool(self._value)

    def __len__(self) -> int:
        return len(self._value)

    def __repr__(self) -> str:
        return "Secret('***')" if self._value else "Secret('')"

    def __str__(self) -> str:
        return self.__repr__()

    def __format__(self, spec: str) -> str:
        return format(str(self), spec)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Secret):
            return self._value == other._value
        if isinstance(other, str):
            return self._value == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._value)

    def __deepcopy__(self, memo: dict[int, Any]) -> "Secret":
        return Secret(self._value)


@dataclass(frozen=True)
class CredentialResult:
    """Outcome of a credential-store operation.  Never contains a secret."""

    ok: bool
    code: str
    message: str


@dataclass(frozen=True)
class KeyringStatus:
    available: bool
    backend: str
    message: str
    code: str = ""


def _lower_percent_escapes(value: str) -> str:
    return _PERCENT_RE.sub(lambda match: match.group(0).lower(), value)


def _secret_variants(value: str) -> set[str]:
    variants = {value}
    for encoded in (
        urllib.parse.quote(value, safe=""),
        urllib.parse.quote_plus(value),
        urllib.parse.quote(value, safe="/"),
    ):
        variants.add(encoded)
        variants.add(_lower_percent_escapes(encoded))
        double = urllib.parse.quote(encoded, safe="")
        variants.add(double)
        variants.add(_lower_percent_escapes(double))
    # JSON-escaped form, in case a value is embedded in a serialized request.
    variants.add(value.replace("\\", "\\\\").replace('"', '\\"'))
    return {item for item in variants if item and item != "***"}


def redact_secrets(text: str, *secrets: Any) -> str:
    """Remove credentials from a message before it reaches logs or the UI.

    Handles raw values, URL-encoded/plus-encoded forms (upper- and lower-case
    percent escapes), JSON-escaped values and even very short passwords.
    """
    result = str(text)
    variants: set[str] = set()
    for secret in secrets:
        if isinstance(secret, Secret):
            secret = secret.reveal()
        if secret is None:
            continue
        value = str(secret)
        if not value:
            continue
        variants.update(_secret_variants(value))
    # Longest first so an encoded representation is removed as a whole.
    for variant in sorted(variants, key=len, reverse=True):
        if variant in result:
            result = result.replace(variant, "***")
    return result


def credential_account(host: str, port: int | str | None, user: str) -> str:
    """Credential identifier scoped to server + port + user.

    A password saved for ``alice@gpu01:22`` is never reused for
    ``alice@gpu01:2222`` or ``bob@gpu01:22``.
    """
    host_text = (host or "").strip().lower()
    user_text = (user or "").strip()
    try:
        port_number = int(port) if port not in (None, "") else 22
    except (TypeError, ValueError):
        port_number = 22
    return f"{user_text}@{host_text}:{port_number}"


def legacy_credential_account(host: str, user: str) -> str:
    """Identifier used by versions that did not include the port."""
    return f"{(user or '').strip()}@{((host or '').strip().lower())}"


def _import_keyring():
    import keyring

    return keyring


def _keyring_disabled() -> bool:
    value = os.environ.get("SLURM_PULSE_DISABLE_KEYRING", "")
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _backend_name(backend: Any) -> str:
    cls = type(backend)
    return f"{cls.__module__}.{cls.__name__}"


def _classify_backend(backend: Any) -> tuple[bool, str, str]:
    name = _backend_name(backend)
    label = _SECURE_BACKENDS.get(name)
    if label:
        return True, label, ""

    if name.endswith("ChainerBackend"):
        sub_backends = getattr(backend, "backends", None)
        if not sub_backends:
            sub_backends = getattr(backend, "_backends", None)
        labels: list[str] = []
        insecure: list[str] = []
        for item in list(sub_backends or []):
            ok, item_label, _reason = _classify_backend(item)
            if ok:
                labels.append(item_label)
            elif type(item).__module__ == "keyring.backends.fail":
                continue
            else:
                insecure.append(_backend_name(item))
        if insecure:
            return (
                False,
                name,
                "keyring 链中包含非系统安全后端（"
                + "、".join(insecure)
                + "），已拒绝以免回退到明文或自制加密文件。",
            )
        if labels:
            unique = list(dict.fromkeys(labels))
            return True, "、".join(unique), ""
        return False, name, "keyring 链中没有可用的系统安全后端。"

    if "plaintext" in name.lower() or type(backend).__module__.startswith("keyrings.alt"):
        return (
            False,
            name,
            "检测到明文/兼容后端，已拒绝；只允许 Windows 凭据管理器、"
            "SecretService/libsecret、KWallet 或 macOS 钥匙串。",
        )
    if type(backend).__module__ == "keyring.backends.fail":
        return False, name, "没有可用的系统凭据后端。"
    return (
        False,
        name,
        f"无法确认 {name} 会使用系统安全存储，已拒绝。",
    )


def keyring_status() -> KeyringStatus:
    """Describe the active keyring backend without reading any credential."""
    if _keyring_disabled():
        return KeyringStatus(
            False,
            "",
            "系统凭据库已被环境变量 SLURM_PULSE_DISABLE_KEYRING 禁用；"
            "本次会话可以手动输入密码，但不会保存。",
            "disabled",
        )
    try:
        keyring = _import_keyring()
    except Exception:  # noqa: BLE001 - reported as a status, not raised
        return KeyringStatus(
            False,
            "",
            "未安装 keyring，系统凭据库不可用；本次会话可以手动输入，但不会保存。",
            "missing",
        )
    try:
        backend = keyring.get_keyring()
    except Exception as exc:  # noqa: BLE001 - reported as a status
        return KeyringStatus(
            False,
            "",
            f"系统凭据库初始化失败（{type(exc).__name__}）；不会回退到明文文件。",
            "backend_error",
        )
    ok, label, reason = _classify_backend(backend)
    if not ok:
        return KeyringStatus(
            False,
            label,
            f"系统凭据库不可用：{reason} 不会回退到明文文件。",
            "unsupported",
        )
    return KeyringStatus(
        True,
        label,
        f"凭据保存在{label}；不会写入 config.toml、日志或数据库。",
        "ok",
    )


def _require_keyring() -> tuple[Any | None, KeyringStatus]:
    status = keyring_status()
    if not status.available:
        return None, status
    try:
        return _import_keyring(), status
    except Exception:  # noqa: BLE001 - reported to the caller
        return None, KeyringStatus(
            False,
            status.backend,
            "系统凭据库在读取时不可用；不会回退到明文文件。",
            "missing",
        )


def save_secret(service: str, account: str, value: str) -> CredentialResult:
    """Store a secret and verify it can be read back."""
    if isinstance(value, Secret):
        value = value.reveal()
    if not value:
        return delete_secret(service, account)
    keyring, status = _require_keyring()
    if keyring is None:
        return CredentialResult(False, status.code or "backend_unavailable", status.message)
    try:
        keyring.set_password(service, account, value)
    except Exception as exc:  # noqa: BLE001 - deliberately no raw exception text
        return CredentialResult(
            False,
            "save_failed",
            f"无法写入{status.backend or '系统凭据库'}（{type(exc).__name__}）。"
            "未保存任何明文回退。",
        )
    try:
        readback = keyring.get_password(service, account)
    except Exception as exc:  # noqa: BLE001
        return CredentialResult(
            False,
            "verify_failed",
            f"写入后无法读取校验（{type(exc).__name__}），不能确认保存成功。",
        )
    if readback != value:
        return CredentialResult(
            False,
            "verify_failed",
            "写入后读取校验不一致，不能确认保存成功。",
        )
    return CredentialResult(True, "saved", f"已保存到{status.backend}。")


def load_secret(service: str, account: str) -> tuple[str, CredentialResult]:
    keyring, status = _require_keyring()
    if keyring is None:
        return "", CredentialResult(False, status.code or "backend_unavailable", status.message)
    try:
        value = keyring.get_password(service, account) or ""
    except Exception as exc:  # noqa: BLE001
        return "", CredentialResult(
            False,
            "read_failed",
            f"无法从{status.backend or '系统凭据库'}读取凭据（{type(exc).__name__}）。",
        )
    if value:
        return str(value), CredentialResult(True, "loaded", f"已从{status.backend}读取。")
    return "", CredentialResult(True, "not_found", f"{status.backend}中没有已保存的凭据。")


def delete_secret(service: str, account: str) -> CredentialResult:
    keyring, status = _require_keyring()
    if keyring is None:
        return CredentialResult(False, status.code or "backend_unavailable", status.message)
    try:
        keyring.delete_password(service, account)
    except Exception as exc:  # noqa: BLE001
        if type(exc).__name__ == "PasswordDeleteError":
            return CredentialResult(True, "not_found", "没有已保存的凭据，无需删除。")
        return CredentialResult(
            False,
            "delete_failed",
            f"无法从{status.backend or '系统凭据库'}删除凭据（{type(exc).__name__}）。",
        )
    return CredentialResult(True, "deleted", f"已从{status.backend}删除。")


def secret_exists(service: str, account: str) -> tuple[bool, CredentialResult]:
    value, result = load_secret(service, account)
    return bool(value), result


# --------------------------------------------------------------------------
# SSH password helpers
# --------------------------------------------------------------------------


def load_password_secret(config: Any) -> tuple[str, CredentialResult]:
    """Load the SSH password for the exact host/port/user identity.

    Legacy identifiers (``user@host``) are migrated only when the current port
    is 22, because only then can the old record be attributed unambiguously.
    """
    ssh = config.ssh
    if ssh.password:
        return ssh.password.reveal(), CredentialResult(
            True, "session", "使用本次会话输入的密码。"
        )
    if not ssh.host or not ssh.user:
        return "", CredentialResult(False, "config", "尚未配置 SSH 主机和用户名。")

    account = credential_account(ssh.host, ssh.port, ssh.user)
    value, result = load_secret(APP_SERVICE, account)
    if value:
        return value, result
    if not result.ok:
        return "", result
    try:
        port = int(ssh.port)
    except (TypeError, ValueError):
        port = 22
    if port != 22:
        return "", CredentialResult(
            True,
            "not_found",
            "未找到该服务器、端口和用户的保存密码；旧版无端口标识的凭据不会被自动使用。",
        )

    legacy_account = legacy_credential_account(ssh.host, ssh.user)
    legacy_value, legacy_result = load_secret(APP_SERVICE, legacy_account)
    if not legacy_value:
        if not legacy_result.ok:
            return "", legacy_result
        return "", result

    save_result = save_secret(APP_SERVICE, account, legacy_value)
    if not save_result.ok:
        return legacy_value, CredentialResult(
            False,
            "migration_failed",
            "找到旧版密码记录，但迁移到新标识失败；本次会话继续使用旧记录，"
            "旧记录未被删除。请检查系统凭据库后重试。",
        )
    delete_result = delete_secret(APP_SERVICE, legacy_account)
    if not delete_result.ok:
        return legacy_value, CredentialResult(
            False,
            "legacy_delete_failed",
            "密码已按新标识保存并校验成功，但旧标识记录删除失败；"
            "旧记录仍留在系统凭据库中，请手动删除。",
        )
    return legacy_value, CredentialResult(
        True, "migrated", f"旧版密码记录已迁移到 {account}。"
    )


def save_password_secret(
    config: Any,
    password: str,
    *,
    remember: bool,
) -> CredentialResult:
    """Save the SSH password, or keep it in memory for this session only."""
    if not remember:
        config.ssh.password = Secret(password)
        return CredentialResult(
            True,
            "session_only",
            "密码仅在本次会话的内存中使用，关闭程序后不会保留，也不会写入配置文件。",
        )
    if not password:
        return CredentialResult(False, "empty", "密码为空，未保存。")
    if not config.ssh.host or not config.ssh.user:
        return CredentialResult(False, "config", "请先填写 SSH 主机和用户名。")
    account = credential_account(config.ssh.host, config.ssh.port, config.ssh.user)
    result = save_secret(APP_SERVICE, account, password)
    if result.ok:
        config.ssh.password = Secret(password)
    return result


def delete_password_secret(config: Any) -> CredentialResult:
    """Delete saved credentials for the current identity and clear session value."""
    if not config.ssh.host or not config.ssh.user:
        return CredentialResult(False, "config", "请先填写 SSH 主机和用户名。")
    account = credential_account(config.ssh.host, config.ssh.port, config.ssh.user)
    result = delete_secret(APP_SERVICE, account)
    if not result.ok:
        return result
    try:
        port = int(config.ssh.port)
    except (TypeError, ValueError):
        port = 22
    if port == 22:
        legacy_result = delete_secret(
            APP_SERVICE, legacy_credential_account(config.ssh.host, config.ssh.user)
        )
        if not legacy_result.ok:
            return legacy_result
    config.ssh.password = Secret("")
    return result


# --------------------------------------------------------------------------
# Bark key helpers
# --------------------------------------------------------------------------


def load_bark_key_secret(config: Any) -> tuple[str, CredentialResult]:
    if config.notify.bark_key:
        return config.notify.bark_key.reveal(), CredentialResult(
            True, "session", "使用本次会话输入的 Bark Key。"
        )
    return load_secret(APP_SERVICE, BARK_ACCOUNT)


def save_bark_key_secret(config: Any, key: str) -> CredentialResult:
    result = save_secret(APP_SERVICE, BARK_ACCOUNT, key)
    if result.ok:
        config.notify.bark_key = Secret(key)
    return result


def delete_bark_key_secret(config: Any) -> CredentialResult:
    result = delete_secret(APP_SERVICE, BARK_ACCOUNT)
    if result.ok:
        config.notify.bark_key = Secret("")
    return result
