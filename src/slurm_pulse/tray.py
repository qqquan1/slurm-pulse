"""Windows system tray controller."""

from __future__ import annotations

import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QRectF, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon

from . import __version__
from .config import load_config
from .security import Secret, credential_account
from .service import MonitorService, PollResult
from .ssh import error_hint
from .ui import (
    AboutDialog,
    ConnectDialog,
    MonitorWindow,
    SettingsDialog,
    apply_saved_appearance,
    apply_ui_font,
)
from .ui_theme import ACCENT, AMBER, GREEN, RED, app_icon, logo_pixmap


class PollSignals(QObject):
    done = Signal(object)
    failed = Signal(object)


class TrayController(QObject):
    def __init__(
        self,
        app: QApplication,
        config_path: str | None,
        demo: bool = False,
        *,
        session_password: str = "",
        session_bark_key: str = "",
    ) -> None:
        super().__init__()
        self.app = app
        self.config_path = config_path
        self.demo = demo
        self._session_password = session_password
        self._session_bark_key = session_bark_key
        self.config = load_config(config_path)
        self._session_identity = (
            credential_account(
                self.config.ssh.host, self.config.ssh.port, self.config.ssh.user
            )
            if session_password
            else ""
        )
        if self._session_password:
            self.config.ssh.password = Secret(self._session_password)
        if self._session_bark_key:
            self.config.notify.bark_key = Secret(self._session_bark_key)
        self.service = MonitorService(self.config, demo=demo)
        self.window = MonitorWindow(self.service, demo=demo)
        self.signals = PollSignals()
        self.signals.done.connect(self._on_poll_done)
        self.signals.failed.connect(self._on_poll_failed)
        self.executor = ThreadPoolExecutor(max_workers=1)
        self._busy = False
        self._paused = False
        self._last_error = ""
        self._had_failure = False
        self._connect_prompted = False
        self._icons: dict[str, QIcon] = {}

        self.window.refresh_requested.connect(lambda: self.refresh_now(force=True))
        self.window.connect_requested.connect(self.open_connect)
        self.window.settings_requested.connect(self.open_settings)
        self.window.pause_requested.connect(self._set_paused)

        self.tray = QSystemTrayIcon(self._icon(ACCENT), self)
        self.tray.setToolTip("slurm-pulse")
        self.tray.activated.connect(self._on_activated)
        self.menu = QMenu()
        self.status_action = self.menu.addAction("状态：正在连接…")
        self.status_action.setEnabled(False)
        self.menu.addSeparator()
        self.open_action = self.menu.addAction("打开面板")
        self.open_action.triggered.connect(self.show_window)
        self.refresh_action = self.menu.addAction("立即刷新")
        self.refresh_action.triggered.connect(lambda: self.refresh_now(force=True))
        self.pause_action = self.menu.addAction("暂停刷新")
        self.pause_action.setCheckable(True)
        self.pause_action.triggered.connect(self._set_paused)
        self.menu.addSeparator()
        self.settings_action = self.menu.addAction("设置")
        self.settings_action.triggered.connect(self.open_settings)
        self.about_action = self.menu.addAction("关于 slurm-pulse")
        self.about_action.triggered.connect(self.open_about)
        self.menu.addSeparator()
        self.quit_action = self.menu.addAction("退出")
        self.quit_action.triggered.connect(self.quit)
        self.tray.setContextMenu(self.menu)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_now)
        self.timer.setInterval(max(5, self.config.monitor.poll_interval) * 1000)

    def start(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.window.set_status("系统托盘不可用，已改为普通窗口运行", error=True)
        self.tray.show()
        self.window.setWindowIcon(app_icon())
        if self.service.credential_warning:
            self.window.set_status(self.service.credential_warning, error=True)
        self.window.show()
        if self.config.startup_warnings:
            QMessageBox.warning(
                self.window,
                "凭据安全提示",
                "\n\n".join(self.config.startup_warnings),
            )
            self.config.startup_warnings.clear()
        self.timer.start()
        self.refresh_now()

    def refresh_now(self, force: bool = False) -> None:
        if self._busy or (self._paused and not force):
            return
        self._busy = True
        self.window.set_refreshing(True)
        future = self.executor.submit(self.service.poll)
        future.add_done_callback(self._poll_finished)

    def _poll_finished(self, future) -> None:
        try:
            result: PollResult = future.result()
        except Exception as exc:  # noqa: BLE001 - surfaced in the UI
            self.signals.failed.emit(exc)
            return
        self.signals.done.emit(result)

    def _on_poll_done(self, result: PollResult) -> None:
        self._busy = False
        self.window.set_refreshing(False)
        self._last_error = ""
        self._connect_prompted = False
        snapshot = result.snapshot
        self.window.update_snapshot(snapshot, result.events)
        if result.errors:
            self.window.set_status(f"注意: {result.errors[0]}", error=True)
        self._update_tray(snapshot)
        if self._had_failure:
            self._had_failure = False
            self.tray.showMessage(
                "slurm-pulse 已恢复",
                "SSH 采集已恢复，数据重新变为实时。",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )
        for event in result.events[:3]:
            self.tray.showMessage(
                event.title,
                event.body.splitlines()[0],
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            )

    def _on_poll_failed(self, exc: Exception) -> None:
        self._busy = False
        self.window.set_refreshing(False)
        self._had_failure = True
        message = str(exc)
        kind = getattr(exc, "kind", "")
        self.window.set_connection_error(message, kind)
        self.tray.setIcon(self._icon(RED))
        last = self.service.status.last_success_ts
        last_text = time.strftime("%H:%M:%S", time.localtime(last)) if last else "尚未成功"
        self.tray.setToolTip(
            f"slurm-pulse · 连接失败\n"
            f"最近成功采集: {last_text}\n{message[:100]}"
        )
        self.status_action.setText(f"状态：连接失败 · 最近成功 {last_text}")
        if message != self._last_error:
            self.tray.showMessage(
                "slurm-pulse 采集失败",
                f"{message[:150]}\n建议：{error_hint(kind)}",
                QSystemTrayIcon.MessageIcon.Warning,
                6000,
            )
            self._last_error = message
        if kind in {"host_key_unknown", "auth"} and not self.demo and not self._connect_prompted:
            self._connect_prompted = True
            QTimer.singleShot(0, self.open_connect)

    def _update_tray(self, snapshot) -> None:
        if self._paused:
            self.tray.setIcon(self._icon(AMBER))
            self.tray.setToolTip(
                "slurm-pulse · 已暂停刷新\n数据不会自动更新；继续后立即刷新"
            )
            self.status_action.setText("状态：已暂停刷新")
            return
        running = len(snapshot.running_jobs)
        pending = len(snapshot.pending_jobs)
        if any(gpu.allocated is not None for gpu in snapshot.gpus):
            free = sum(1 for gpu in snapshot.gpus if not gpu.processes and gpu.allocated is False)
        else:
            free = len(snapshot.free_gpus)
        if pending:
            color = AMBER
        elif running:
            color = ACCENT
        else:
            color = GREEN
        self.tray.setIcon(self._icon(color))
        host = snapshot.host or "unknown"
        last = self.service.status.last_success_ts
        last_text = time.strftime("%H:%M:%S", time.localtime(last)) if last else "—"
        self.tray.setToolTip(
            f"slurm-pulse · {snapshot.user}@{host}\n"
            f"运行 {running} · 排队 {pending} · 空闲卡 {free}/{len(snapshot.gpus)}\n"
            f"最近成功采集 {last_text}"
        )
        self.status_action.setText(
            f"状态：{snapshot.user}@{host} · 运行 {running} · 排队 {pending} · 最近 {last_text}"
        )

    def _icon(self, color: str) -> QIcon:
        cached = self._icons.get(color)
        if cached is not None:
            return cached
        pixmap = QPixmap(64, 64)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(0, 0, 58, 58, logo_pixmap())
        # 小圆点保留连接/暂停状态，不必用图标整体换色。
        painter.setPen(QPen(QColor("#ffffff"), 3))
        painter.setBrush(QColor(color))
        painter.drawEllipse(QRectF(40, 40, 22, 22))
        painter.end()
        icon = QIcon(pixmap)
        self._icons[color] = icon
        return icon

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_window()

    def show_window(self) -> None:
        self.window.showNormal()
        self.window.raise_()
        self.window.activateWindow()

    def _set_paused(self, paused: bool) -> None:
        paused = bool(paused)
        if self._paused == paused:
            self.pause_action.setChecked(paused)
            self.window.set_paused(paused)
            return
        self._paused = paused
        self.pause_action.setChecked(paused)
        self.pause_action.setText("继续刷新" if paused else "暂停刷新")
        self.window.set_paused(paused)
        if paused:
            self.timer.stop()
            self.tray.setIcon(self._icon(AMBER))
            self.tray.setToolTip(
                "slurm-pulse · 已暂停刷新\n数据不会自动更新；继续后立即刷新"
            )
            self.status_action.setText("状态：已暂停刷新")
        else:
            self.timer.start()
            self.refresh_now(force=True)

    def open_connect(self) -> None:
        dialog = ConnectDialog(self.config, self.window)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if dialog.delete_password_requested:
                self._session_password = ""
                self._session_identity = ""
            elif dialog.session_password:
                self._session_password = dialog.session_password
                self._session_identity = credential_account(
                    dialog.host.text().strip(),
                    dialog.port.value(),
                    dialog.user.text().strip(),
                )
            if dialog.session_bark_key:
                self._session_bark_key = dialog.session_bark_key
            dialog.session_password = ""
            dialog.session_bark_key = ""
            # A successful real connection leaves demo mode so the next poll
            # uses the configured SSH host instead of the simulator.
            self.demo = False
            self._reload()

    def open_about(self) -> None:
        AboutDialog(
            self.config,
            self.window,
            status=self.service.status,
            demo=self.demo,
        ).exec()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.config, self.window)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        if dialog.delete_password_requested:
            self._session_password = ""
            self._session_identity = ""
        if dialog.session_password:
            self._session_password = dialog.session_password
            self._session_identity = credential_account(
                dialog.host.text().strip(),
                dialog.port.value(),
                dialog.user.text().strip(),
            )
        if dialog.delete_bark_requested:
            self._session_bark_key = ""
        if dialog.session_bark_key:
            self._session_bark_key = dialog.session_bark_key
        dialog.session_password = ""
        dialog.session_bark_key = ""
        self._reload()

    def _reload(self) -> None:
        self.service.close()
        self.config = load_config(self.config_path)
        current_identity = credential_account(
            self.config.ssh.host, self.config.ssh.port, self.config.ssh.user
        )
        if self._session_password and self._session_identity != current_identity:
            # Never reuse a session password across a different host/port/user.
            self._session_password = ""
            self._session_identity = ""
        if self._session_password:
            self.config.ssh.password = Secret(self._session_password)
        if self._session_bark_key:
            self.config.notify.bark_key = Secret(self._session_bark_key)
        self.service = MonitorService(self.config, demo=self.demo)
        self.window.set_service(self.service)
        self.timer.setInterval(max(5, self.config.monitor.poll_interval) * 1000)
        self.timer.start()
        self.refresh_now(force=True)

    def quit(self) -> None:
        self.timer.stop()
        self.window.prepare_quit()
        self.window.close()
        self._session_password = ""
        self._session_bark_key = ""
        self._session_identity = ""
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.service.close()
        self.tray.hide()
        self.app.quit()


def run_gui(config_path: str | None = None, demo: bool = False) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("slurm-pulse")
    app.setApplicationDisplayName("slurm-pulse")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(app_icon())
    app.setQuitOnLastWindowClosed(False)
    apply_ui_font(app)
    apply_saved_appearance()

    lock = QLockFile(str(Path(tempfile.gettempdir()) / "slurm-pulse.lock"))
    if not lock.tryLock(200):
        QMessageBox.information(None, "slurm-pulse", "slurm-pulse 已经在运行，请查看系统托盘。")
        return 0

    session_password = ""
    session_bark_key = ""
    dialog = None
    if not demo:
        config = load_config(config_path)
        if not config.is_configured():
            dialog = ConnectDialog(config, allow_demo=True)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return 0
            demo = dialog.demo_requested
            if not demo:
                session_password = dialog.session_password
                session_bark_key = dialog.session_bark_key
    controller = TrayController(
        app,
        config_path,
        demo=demo,
        session_password=session_password,
        session_bark_key=session_bark_key,
    )
    if dialog is not None:
        dialog.session_password = ""
        dialog.session_bark_key = ""
    session_password = ""
    session_bark_key = ""
    controller.start()
    return app.exec()
