"""Redacted diagnostics for the About dialog and bug reports.

The report is designed to be safe to paste into a public issue: it never
contains passwords, private keys or Bark keys, and by default it hides the
server address and user name.  Callers must opt in to showing the identity.
"""

from __future__ import annotations

import os
import platform
import re
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import __version__
from .config import AppConfig
from .security import keyring_status, redact_secrets


def _replace_ci(text: str, old: str, new: str) -> str:
    if not old:
        return text
    return re.sub(re.escape(old), lambda _match: new, text, flags=re.IGNORECASE)


def display_path(value: str | Path) -> str:
    """Mask the Windows user profile in a path shown to the user."""
    text = str(value)
    candidates = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append((appdata, "%APPDATA%"))
    candidates.append((str(Path.home()), "%USERPROFILE%"))
    for source, label in sorted(candidates, key=lambda item: len(item[0]), reverse=True):
        if source and text.lower().startswith(source.lower()):
            return label + text[len(source):]
        text = _replace_ci(text, source, label)
    return text


def _mask_identity(text: str, cfg: AppConfig) -> str:
    """Remove host/user from free-form text (errors, warnings)."""
    result = text
    host = (cfg.ssh.host or "").strip()
    user = (cfg.ssh.user or "").strip()
    if len(host) >= 2:
        result = _replace_ci(result, host, "<server>")
    if len(user) >= 2:
        result = _replace_ci(result, user, "<user>")
    return result


def _secret_values(cfg: AppConfig) -> list[Any]:
    return [
        cfg.ssh.password,
        cfg.notify.bark_key,
    ]


def _qt_version() -> str:
    try:
        from PySide6 import __version__ as pyside_version
        from PySide6.QtCore import qVersion

        return f"Qt {qVersion()} (PySide6 {pyside_version})"
    except Exception:  # noqa: BLE001 - diagnostics must never fail
        return "不可用"


def _credential_backend() -> str:
    try:
        status = keyring_status()
    except Exception as exc:  # noqa: BLE001 - diagnostics must never fail
        return f"检查失败（{type(exc).__name__}）"
    if status.available:
        return f"可用（{status.backend}）"
    return f"不可用（{status.message}）"


def _file_state(path: Path) -> str:
    try:
        if not path.exists():
            return "不存在"
        size = path.stat().st_size
        return f"存在（{size} 字节）"
    except OSError as exc:
        return f"无法读取（{type(exc).__name__}）"


def _format_ts(value: float | None) -> str:
    if not value:
        return "从未成功"
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(value))


def _safe_server(url: str) -> str:
    """Show only scheme/host/port so URL credentials or tokens cannot leak."""
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port_number = parts.port
    except ValueError:
        return "（无效地址）"
    if not parts.scheme or not hostname:
        return "（未配置）"
    port = f":{port_number}" if port_number else ""
    return f"{parts.scheme}://{hostname}{port}"


def build_diagnostics(
    cfg: AppConfig,
    *,
    include_identity: bool = False,
    status: Any | None = None,
    demo: bool = False,
    generated_at: float | None = None,
) -> str:
    """Return a plain-text, redacted report suitable for a public issue."""
    now = time.time() if generated_at is None else generated_at
    packaged = bool(getattr(sys, "frozen", False))
    last_success = getattr(status, "last_success_ts", None)
    last_error = str(getattr(status, "last_error", "") or "")
    error_kind = str(getattr(status, "error_kind", "") or "")

    if include_identity:
        host = cfg.ssh.host or "（未填写）"
        user = cfg.ssh.user or "（未填写）"
    else:
        host = "（已隐藏）"
        user = "（已隐藏）"

    if last_error:
        safe_error = redact_secrets(last_error, *_secret_values(cfg))
        safe_error = display_path(safe_error)
        if not include_identity:
            safe_error = "（默认隐藏；勾选“包含服务器地址和用户名”后显示）"
    else:
        safe_error = "无"

    warnings = [
        display_path(redact_secrets(str(item), *_secret_values(cfg)))
        for item in cfg.startup_warnings
    ]
    if not include_identity:
        warnings = [_mask_identity(item, cfg) for item in warnings]

    key_path = cfg.ssh.key_path.strip()
    if "PRIVATE KEY" in key_path:
        key_path_text = "已配置（私钥内容已隐藏）"
    elif key_path:
        key_path_text = f"已配置（{display_path(key_path)}）"
    else:
        key_path_text = "未配置"

    lines = [
        f"slurm-pulse {__version__} · 诊断信息",
        f"生成时间: {_format_ts(now)}",
        "",
        "[运行环境]",
        f"程序形式: {'打包的 Windows 可执行文件' if packaged else '源码运行'}",
        f"Python: {platform.python_version()}",
        f"图形库: {_qt_version()}",
        f"操作系统: {platform.platform()}",
        "",
        "[本机数据目录]",
        f"数据目录: {display_path(cfg.state_dir)}",
        f"config.toml: {_file_state(cfg.config_path)}",
        f"state.db: {_file_state(cfg.db_path)}",
        f"known_hosts: {_file_state(cfg.known_hosts_path)}",
        "",
        "[连接]",
        f"演示模式: {'是' if demo else '否'}",
        f"服务器: {host}",
        f"端口: {cfg.ssh.port}",
        f"用户名: {user}",
        f"认证方式: {key_path_text}",
        f"本次会话提供密码: {'是' if cfg.ssh.password else '否'}",
        f"严格主机密钥: {'是' if cfg.ssh.strict_host_key else '否'}",
        f"最近成功采集: {_format_ts(last_success)}",
        f"最近错误类别: {error_kind or '无'}",
        f"最近错误: {safe_error}",
        "",
        "[通知]",
        f"Bark 已配置: {'是' if cfg.notify.bark_key else '否'}",
        f"Bark server: {_safe_server(cfg.notify.bark_server)}",
        f"通知包含详情: {'是' if cfg.notify.include_details else '否'}",
        "",
        "[监控]",
        f"刷新间隔: {cfg.monitor.poll_interval} 秒",
        f"GPU 空闲阈值: {cfg.monitor.idle_util}%",
        f"空闲判定采样: {cfg.monitor.idle_samples} 次",
        f"sacct 回看窗口: {cfg.monitor.lookback_hours} 小时",
        f"日志尾部行数: {cfg.monitor.log_tail_lines}",
        "",
        "[系统凭据库]",
        f"状态: {_credential_backend()}",
        "",
        "[启动提示]",
    ]
    if warnings:
        lines.extend(f"- {item}" for item in warnings)
    else:
        lines.append("- 无")
    lines.extend(
        [
            "",
            "说明: 此文件不包含密码、私钥或 Bark Key。默认隐藏服务器地址和用户名；"
            "分享前请再检查一遍是否包含你不希望公开的信息。",
        ]
    )
    return "\n".join(lines) + "\n"
