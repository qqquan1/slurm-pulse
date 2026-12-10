"""PySide6 monitor window and dialogs."""

from __future__ import annotations

import html
import os
import sys
import time
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import (
    QEasingCurve,
    QRectF,
    QSettings,
    Qt,
    QTimer,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPen,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .collector import check_remote_environment
from .config import AppConfig, save_config
from .diagnostics import build_diagnostics, display_path
from .models import Event, Gpu, Job, Snapshot
from .notifier import BarkNotifier
from .security import (
    APP_SERVICE,
    BARK_ACCOUNT,
    Secret,
    credential_account,
    delete_bark_key_secret,
    delete_password_secret,
    keyring_status,
    load_bark_key_secret,
    load_password_secret,
    save_bark_key_secret,
    save_password_secret,
    secret_exists,
)
from .service import MonitorService
from .ssh import SSHClientWrapper, error_hint, redact_secrets
from .ui_theme import (
    ACCENT,
    ACCENT_DARK,
    ACCENT_SOFT,
    AMBER,
    BAR_BG,
    GREEN,
    glass_enabled,
    MUTED,
    ORANGE,
    PURPLE,
    RED,
    SLATE,
    STATE_CANCELLED,
    STATE_COMPLETED,
    STATE_FAILED,
    STATE_PENDING,
    STATE_RUNNING,
    SURFACE_HOVER,
    TEXT,
    TEXT_SECOND,
    Backdrop,
    BrandMark,
    GlassSurface,
    MONO_STACK,
    StatusDot,
    build_qss,
    mono_font,
    set_glass_enabled,
)

_STATE_COLORS = {
    "RUNNING": STATE_RUNNING,
    "COMPLETING": STATE_RUNNING,
    "CONFIGURING": STATE_RUNNING,
    "PENDING": STATE_PENDING,
    "COMPLETED": STATE_COMPLETED,
    "FAILED": STATE_FAILED,
    "TIMEOUT": STATE_FAILED,
    "OUT_OF_MEMORY": STATE_FAILED,
    "NODE_FAIL": STATE_FAILED,
    "CANCELLED": STATE_CANCELLED,
    "PREEMPTED": STATE_CANCELLED,
}

_STATE_LABELS = {
    "RUNNING": "运行中",
    "PENDING": "排队中",
    "COMPLETING": "收尾中",
    "CONFIGURING": "配置中",
    "COMPLETED": "已完成",
    "FAILED": "失败",
    "CANCELLED": "已取消",
    "TIMEOUT": "超时",
    "OUT_OF_MEMORY": "显存不足",
    "NODE_FAIL": "节点故障",
    "PREEMPTED": "被抢占",
    "UNKNOWN": "未知",
}

_STATE_SYMBOLS = {
    "RUNNING": "●",
    "PENDING": "○",
    "COMPLETED": "√",
    "FAILED": "×",
    "CANCELLED": "×",
    "TIMEOUT": "!",
    "OUT_OF_MEMORY": "!",
    "NODE_FAIL": "!",
    "PREEMPTED": "!",
    "UNKNOWN": "?",
}

_QSS = build_qss()


def _ui_state_enabled() -> bool:
    return os.environ.get("SLURM_PULSE_UI_STATE", "1").strip().lower() not in {
        "0",
        "off",
        "false",
        "no",
    }


def _ui_settings() -> QSettings:
    return QSettings("slurm-pulse", "slurm-pulse")


def apply_saved_appearance() -> None:
    """Apply the persisted "reduce transparency" choice before the UI opens."""
    if not _ui_state_enabled():
        return
    if _ui_settings().value("ui/reduce_transparency", False, type=bool):
        set_glass_enabled(False)


def apply_ui_font(app) -> None:
    """Load a CJK-capable system font, including in Qt's offscreen mode."""
    candidates: list[Path] = []
    if sys.platform == "win32":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        candidates.extend([fonts / "msyh.ttc", fonts / "msyhbd.ttc", fonts / "simhei.ttf"])
    for path in candidates:
        if not path.exists():
            continue
        font_id = QFontDatabase.addApplicationFont(str(path))
        if font_id < 0:
            continue
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            app.setFont(QFont(families[0], 10))
            return
    app.setFont(QFont("Segoe UI", 10))


def _item(text: str, color: QColor | None = None) -> QTableWidgetItem:
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    if color is not None:
        item.setBackground(color)
    return item


def _ago(timestamp: float | None, now: float | None = None) -> str:
    if timestamp is None:
        return "—"
    seconds = max(0, int((now or time.time()) - timestamp))
    if seconds < 5:
        return "刚刚"
    if seconds < 60:
        return f"{seconds} 秒前"
    if seconds < 3600:
        return f"{seconds // 60} 分钟前"
    return f"{seconds // 3600} 小时前"


def _clock(timestamp: float | None) -> str:
    if timestamp is None:
        return "—"
    return time.strftime("%m-%d %H:%M:%S", time.localtime(timestamp))


def _duration_cn(seconds: int | float | None) -> str:
    """Human duration in Chinese, e.g. ``5 小时 12 分钟``."""
    if seconds is None:
        return "—"
    total = max(0, int(seconds))
    days, remainder = divmod(total, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)
    if days:
        return f"{days} 天 {hours} 小时" if hours else f"{days} 天"
    if hours:
        return f"{hours} 小时 {minutes} 分钟" if minutes else f"{hours} 小时"
    if minutes:
        if secs and total < 600:
            return f"{minutes} 分 {secs} 秒"
        return f"{minutes} 分钟"
    return f"{secs} 秒"


def _memory_pair(used_mib: int | None, total_mib: int | None) -> str:
    if not total_mib or total_mib <= 0 or used_mib is None:
        return "—"
    return f"{used_mib / 1024:.1f} / {total_mib / 1024:.1f} GiB"


def _bar_color(fraction: float) -> str:
    if fraction >= 0.92:
        return RED
    if fraction >= 0.8:
        return AMBER
    return ACCENT


def _short(text: str, limit: int = 30) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _state_color(state: str) -> str:
    return _STATE_COLORS.get(state, TEXT_SECOND)


def _state_text(job: Job) -> str:
    label = _STATE_LABELS.get(job.state_normalized, job.state_normalized)
    symbol = _STATE_SYMBOLS.get(job.state_normalized, "?")
    return f"{symbol} {label}"


def _pending_parts(job: Job) -> tuple[str, str]:
    import re

    label = ""
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", job.start_time or "")
    if match:
        _, month, day, hour, minute = match.groups()
        label = f"{month}-{day} {hour}:{minute} 开始"
    else:
        match = re.search(r"(\d{2}:\d{2})", job.start_time or "")
        if match:
            label = f"{match.group(1)} 开始"
    reason = {"Priority": "优先级不足", "Resources": "资源不足"}.get(job.reason, job.reason)
    if reason == "None":
        reason = ""
    return label or "等待开始", reason


def _eta_parts(job: Job) -> tuple[str, str, str]:
    """Return ``(value, source, tone)`` for the main table and side panel."""
    if job.is_terminal:
        return "—", "", MUTED
    if job.is_pending:
        value, reason = _pending_parts(job)
        if "开始" in value:
            start = value.removesuffix(" 开始")
            clock = start.split()[-1] if start.split() else start
            # A start estimate is not a completion ETA; keep "预计剩余"
            # honest and put the start hint in the quieter source line.
            return "暂不可估算", f"预计 {clock} 开始", AMBER
        return "暂不可估算", reason or "等待 Slurm 调度", AMBER
    if job.eta_seconds is not None:
        if job.eta_source == "slurm":
            return f"≤ {_duration_cn(job.eta_seconds)}", "Slurm 时限，非预测", TEXT
        source = {"log": "日志预测", "history": "历史预测"}.get(
            job.eta_source, job.eta_source or "估算"
        )
        return f"约 {_duration_cn(job.eta_seconds)}", source, TEXT
    if job.time_left_seconds is not None:
        return f"≤ {_duration_cn(job.time_left_seconds)}", "Slurm 时限，非预测", TEXT
    return "暂不可估算", "无可靠进度", MUTED


def _eta_compact(job: Job) -> str:
    value, source, _ = _eta_parts(job)
    if job.is_terminal:
        return "—"
    if job.is_pending:
        return value
    if job.eta_source == "slurm" or (job.eta_seconds is None and job.time_left_seconds is not None):
        return f"时限 {value}"
    if job.eta_source in {"log", "history"}:
        return f"{'日志预测' if job.eta_source == 'log' else '历史预测'} {value.replace('约 ', '')}"
    return value


def _eta_explanation_cn(job: Job) -> str:
    """Chinese explanation of where the ETA comes from, for all UI surfaces."""
    if job.is_terminal:
        return "任务已经结束，预计剩余时间不再适用。"
    if job.is_pending:
        value, reason = _pending_parts(job)
        reason_text = f"排队原因：{reason}。" if reason else "Slurm 尚未分配资源。"
        if "开始" in value:
            start = value.removesuffix(" 开始")
            return f"Slurm 预计 {start} 开始运行；{reason_text}这是开始时间，不是完成时间。"
        return f"任务仍在排队；{reason_text}获得资源后才能估算完成时间。"
    if job.eta_seconds is not None and job.eta_source in {"log", "history"}:
        basis = "日志进度" if job.eta_source == "log" else "历史进度"
        progress = f"当前进度 {job.progress_label()}，" if job.has_progress else ""
        return (
            f"根据{basis}估算：{progress}预计还需 {_duration_cn(job.eta_seconds)}。"
            "该数值会随新日志更新，仅作参考。"
        )
    if job.eta_seconds is not None and job.eta_source == "slurm":
        return (
            f"Slurm 时限还剩 {_duration_cn(job.eta_seconds)}。"
            "这是最晚截止时间，不是预计完成时间；任务可能提前结束。"
        )
    if job.time_left_seconds is not None:
        return (
            f"Slurm 时限还剩 {_duration_cn(job.time_left_seconds)}。"
            "这是最晚截止时间，不是预计完成时间；"
            "日志中没有可解析的进度，因此无法预测真实剩余时长。"
        )
    return "日志中没有可解析的进度，也没有可用的历史估计，因此暂不可估算完成时间。"


def _node_state_label(state: str) -> str:
    text = (state or "").upper()
    for prefix, label in (
        ("IDLE", "空闲"),
        ("MIXED", "混合"),
        ("ALLOCATED", "已分配"),
        ("COMPLETING", "收尾中"),
        ("DRAIN", "排空"),
        ("DOWN", "宕机"),
        ("FAIL", "故障"),
        ("NOT_RESPONDING", "无响应"),
    ):
        if text.startswith(prefix):
            return label
    return state or "未知"


def _friendly_gres(raw: str) -> str:
    import re

    text = (raw or "").strip()
    if not text or text.lower() in {"(null)", "n/a", "na", "none"}:
        return "—"
    match = re.match(r"gpu:(\d+)(?:\(IDX:([^)]+)\))?", text)
    if match:
        count, indices = match.groups()
        return f"{count} 张 GPU" + (f" · IDX {indices}" if indices else "")
    return text


def _friendly_time(text: str) -> str:
    import re

    value = (text or "").strip().replace("T", " ")
    match = re.search(r"(\d{4}-\d{2}-\d{2})[ ](\d{2}:\d{2})", value)
    if match:
        return f"{match.group(1)} {match.group(2)}"
    return value or "—"


def _job_gres_label(raw: str) -> str:
    text = (raw or "").strip()
    if not text:
        return ""
    if text.startswith("gpu:"):
        return _friendly_gres(text)
    return text


def _gpu_state_color(state_key: str) -> str:
    return {
        "free": GREEN,
        "busy": ACCENT,
        "idle": AMBER,
        "idle_long": ORANGE,
        "hot": RED,
        "allocated_idle": TEXT_SECOND,
        "unmanaged": PURPLE,
        "unknown": MUTED,
        "stale": MUTED,
    }.get(state_key, MUTED)


def _gpu_display_state(
    gpu: Gpu,
    *,
    idle_count: int,
    idle_samples: int,
    stale: bool,
) -> tuple[str, str, str]:
    """Return ``(style_key, label, symbol)`` without conflating concepts."""
    if stale:
        return "stale", "数据过期", "!"
    if not gpu.utilization_known:
        if gpu.processes:
            return "unknown", "利用率未知", "?"
        return "unknown", "状态未知", "?"
    if not gpu.processes:
        if gpu.allocated is True:
            return "allocated_idle", "已分配", "■"
        if gpu.allocated is False:
            return "free", "空闲", "○"
        return "unknown", "分配未知", "?"
    if gpu.allocated is False:
        return "unmanaged", "未分配", "▲"
    if gpu.temperature_known and gpu.temperature_c >= 85:
        return "hot", "高温", "!"
    if gpu.is_idle:
        if idle_count >= idle_samples:
            return "idle_long", "长期低利用", "▲"
        return "idle", "低利用", "▲"
    return "busy", "计算中", "●"


class SoftComboBox(QComboBox):
    """A combo box with a hand-drawn chevron that matches the warm theme."""

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(TEXT_SECOND), 1.4))
        center_x = self.width() - 15
        center_y = self.height() / 2 - 1
        painter.drawLine(
            int(center_x - 3),
            int(center_y - 1),
            int(center_x),
            int(center_y + 2),
        )
        painter.drawLine(
            int(center_x),
            int(center_y + 2),
            int(center_x + 3),
            int(center_y - 1),
        )


class ElidedLabel(QLabel):
    """A single-line label that elides long text and keeps the full tooltip."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.set_full_text(text)

    def set_full_text(self, text: str) -> None:
        self._full_text = text or ""
        self.setToolTip(self._full_text)
        self._apply_elide()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._apply_elide()

    def _apply_elide(self) -> None:
        width = max(0, self.width() - 2)
        elided = QFontMetrics(self.font()).elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, width
        )
        QLabel.setText(self, elided)


def _divider(vertical: bool = False) -> QFrame:
    line = QFrame()
    line.setObjectName("vDivider")
    if vertical:
        line.setFixedWidth(1)
        line.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
    else:
        line.setFixedHeight(1)
        line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return line


class ConnectionPill(QWidget):
    """Status dot plus a short label; never a competing coloured badge."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(7)
        self.dot = StatusDot(MUTED)
        self.label = QLabel("正在连接")
        self.label.setObjectName("connText")
        self.label.setStyleSheet(f"color: {MUTED};")
        layout.addWidget(self.dot)
        layout.addWidget(self.label)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def set_state(self, text: str, color: str, tooltip: str = "") -> None:
        self.dot.set_color(color)
        self.label.setText(text)
        self.label.setStyleSheet(f"color: {color};")
        self.setToolTip(tooltip)
        self.setAccessibleName(text)


class SegmentedNav(QWidget):
    """Floating glass page switch with a short, predictable indicator slide."""

    changed = Signal(str)

    def __init__(
        self,
        items: list[tuple[str, str, str]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("segmentedNav")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._current = ""
        self._indicator = QRectF()
        self._buttons: dict[str, QPushButton] = {}
        self._order: list[str] = []
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        for key, label, hint in items:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setProperty("glass", "true" if glass_enabled() else "false")
            button.setAccessibleName(f"{label}，{hint}")
            button.setToolTip(f"{label}  ({hint})")
            # The checked label is semibold and therefore wider than the
            # normal state.  Reserve its width plus breathing room so the
            # white indicator never crowds the text.
            checked_font = QFont(button.font())
            checked_font.setWeight(QFont.Weight.DemiBold)
            button.setMinimumWidth(
                QFontMetrics(checked_font).horizontalAdvance(label) + 2 * 22 + 2
            )
            button.clicked.connect(
                lambda _checked=False, page=key: self._activate(page)
            )
            layout.addWidget(button)
            self._group.addButton(button)
            self._buttons[key] = button
            self._order.append(key)
        self._animation = QVariantAnimation(self)
        self._animation.setDuration(150)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.valueChanged.connect(self._on_animation)

    def set_current(self, key: str, *, animate: bool = True, emit: bool = False) -> None:
        if key not in self._buttons:
            return
        self._current = key
        for name, button in self._buttons.items():
            button.setChecked(name == key)
        target = QRectF(self._buttons[key].geometry())
        if not animate or not self._indicator.isValid():
            self._indicator = target
            self.update()
        else:
            self._animation.stop()
            self._animation.setStartValue(self._indicator)
            self._animation.setEndValue(target)
            self._animation.start()
        if emit:
            self.changed.emit(key)

    def current_key(self) -> str:
        return self._current

    def _activate(self, key: str) -> None:
        if key == self._current:
            return
        self.set_current(key, animate=True, emit=True)

    def _on_animation(self, value) -> None:
        self._indicator = value
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._indicator.isValid() or self._indicator.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self._indicator.adjusted(0.5, 0.5, -0.5, -0.5)
        if glass_enabled():
            painter.setBrush(QColor(58, 52, 42, 24))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(
                rect.adjusted(1.0, 2.0, 1.0, 4.0), 9.0, 9.0
            )
            painter.setBrush(QColor(255, 255, 255))
            painter.setPen(QPen(QColor(255, 255, 255), 1.0))
        else:
            painter.setBrush(QColor("#D8E4EE"))
            painter.setPen(QPen(QColor("#AFC3D4"), 1.0))
        painter.drawRoundedRect(rect, 9.0, 9.0)
        if glass_enabled():
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(120, 110, 92, 48), 1.0))
            painter.drawRoundedRect(
                rect.adjusted(0.5, 0.5, -0.5, -0.5), 8.5, 8.5
            )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        if self._current in self._buttons:
            self._indicator = QRectF(self._buttons[self._current].geometry())
            self.update()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt API
        if event.key() in (
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Home,
            Qt.Key.Key_End,
        ):
            if not self._order:
                return
            try:
                index = self._order.index(self._current)
            except ValueError:
                index = 0
            if event.key() == Qt.Key.Key_Left:
                index = max(0, index - 1)
            elif event.key() == Qt.Key.Key_Right:
                index = min(len(self._order) - 1, index + 1)
            elif event.key() == Qt.Key.Key_Home:
                index = 0
            else:
                index = len(self._order) - 1
            key = self._order[index]
            self.set_current(key, animate=True, emit=True)
            self._buttons[key].setFocus(Qt.FocusReason.OtherFocusReason)
            return
        super().keyPressEvent(event)


class StatTile(QPushButton):
    """Compact overview statistic; the number is the visual anchor."""

    clicked_key = Signal(str)

    def __init__(self, key: str, label: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.key = key
        self.setObjectName("statTile")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(label)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(116)
        self.setMinimumHeight(72)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(0)
        self.value_label = QLabel("—")
        self.value_label.setObjectName("statValue")
        layout.addWidget(self.value_label)
        self.caption_label = QLabel(label)
        self.caption_label.setObjectName("statLabel")
        layout.addWidget(self.caption_label)
        self.hint_label = ElidedLabel("")
        self.hint_label.setObjectName("statHint")
        layout.addWidget(self.hint_label)
        for widget in (self.value_label, self.caption_label, self.hint_label):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.clicked.connect(lambda _checked=False: self.clicked_key.emit(self.key))

    def set_value(self, value: str, hint: str | None = None) -> None:
        self.value_label.setText(value)
        if hint is not None:
            self.hint_label.set_full_text(hint)


class _Bar(QWidget):
    """A slim rounded bar used in cards and table cells."""

    def __init__(
        self,
        fraction: float,
        color: str = ACCENT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._fraction = min(1.0, max(0.0, float(fraction or 0.0)))
        self._color = QColor(color)
        self.setFixedHeight(12)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

    def set_value(self, fraction: float) -> None:
        value = min(1.0, max(0.0, float(fraction or 0.0)))
        if abs(value - self._fraction) > 1e-6:
            self._fraction = value
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        height = 5.0
        rect = QRectF(0, (self.height() - height) / 2, self.width(), height)
        if rect.width() <= 0:
            return
        radius = height / 2
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(BAR_BG))
        painter.drawRoundedRect(rect, radius, radius)
        if self._fraction > 0:
            width = max(height, rect.width() * self._fraction)
            fill = QRectF(rect.x(), rect.y(), min(width, rect.width()), height)
            painter.setBrush(self._color)
            painter.drawRoundedRect(fill, radius, radius)


class _ProgressCell(QWidget):
    """Slim bar plus a right-aligned value, or a quiet fallback label."""

    def __init__(
        self,
        fraction: float | None,
        text: str,
        color: str = ACCENT,
        value_width: int = 38,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.mode = "text" if fraction is None else "bar"
        self._bar: _Bar | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(8)
        if fraction is None:
            label = QLabel(text)
            label.setStyleSheet(f"color: {TEXT_SECOND}; font-size: 9pt;")
            layout.addWidget(label, 1)
            self._label = label
            return
        self._bar = _Bar(fraction, color)
        layout.addWidget(self._bar, 1)
        label = QLabel(text)
        label.setFont(mono_font(9.0))
        label.setFixedWidth(value_width)
        label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        label.setStyleSheet(f"color: {TEXT_SECOND}; font-size: 9pt;")
        layout.addWidget(label)
        self._label = label

    def set_value(self, fraction: float | None, text: str) -> None:
        """Update in place when the cell keeps the same display mode."""
        if self._bar is not None and fraction is not None:
            self._bar.set_value(fraction)
        self._label.setText(text)


class _TwoLineCell(QWidget):
    """Primary/secondary text for a table cell, e.g. node and GPU count."""

    def __init__(
        self,
        primary: str,
        secondary: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 3, 12, 3)
        layout.setSpacing(0)
        self.primary = ElidedLabel("")
        self.primary.setStyleSheet(
            f"color: {TEXT}; font-size: 9.5pt; font-weight: 500;"
        )
        layout.addWidget(self.primary)
        self.secondary = ElidedLabel("")
        self.secondary.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        layout.addWidget(self.secondary)
        self.set_texts(primary, secondary)

    def set_texts(self, primary: str, secondary: str = "") -> None:
        self.primary.set_full_text(primary)
        self.secondary.set_full_text(secondary)
        self.secondary.setVisible(bool(secondary))


class _EtaCell(QWidget):
    """Two-line ETA cell: value first, source/reason in a quieter line."""

    def __init__(
        self,
        value: str,
        source: str,
        tone: str = TEXT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 3, 12, 3)
        layout.setSpacing(0)
        self.value = ElidedLabel("")
        layout.addWidget(self.value)
        self.source = ElidedLabel("")
        layout.addWidget(self.source)
        self.set_state(value, source, tone)

    def set_state(self, value: str, source: str, tone: str = TEXT) -> None:
        self.value.set_full_text(value)
        self.value.setStyleSheet(
            f"color: {TEXT if tone == AMBER else tone}; font-size: 9.5pt;"
        )
        self.source.set_full_text(source)
        self.source.setVisible(bool(source))
        self.source.setStyleSheet(
            f"color: {AMBER if tone == AMBER else MUTED}; font-size: 8.5pt;"
        )


class OverviewJobRow(QPushButton):
    """One running/pending job on the overview; keyboard reachable."""

    activated = Signal(str)

    def __init__(self, job: Job, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job_id = job.job_id
        self.setObjectName("overviewRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{job.display_name}，{_state_text(job)}")
        self.setToolTip(f"{job.display_name}\n{_eta_explanation_cn(job)}")
        self.setMinimumHeight(52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(12)

        dot = StatusDot(_state_color(job.state_normalized))
        row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(1)
        name = ElidedLabel(job.display_name)
        name.setStyleSheet(
            f"color: {TEXT}; font-size: 9.5pt; font-weight: 500;"
        )
        info.addWidget(name)
        meta_parts = [f"Job {job.job_id}"]
        if job.node_list:
            meta_parts.append(job.node_list)
        gres = _job_gres_label(job.gres or "")
        if gres:
            meta_parts.append(gres)
        meta = ElidedLabel(" · ".join(meta_parts))
        meta.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        info.addWidget(meta)
        row.addLayout(info, 1)

        self.progress_box = QWidget()
        self.progress_box.setFixedWidth(168)
        progress_row = QHBoxLayout(self.progress_box)
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        if job.has_progress:
            fraction = min(1.0, max(0.0, job.progress_fraction or 0.0))
            progress_row.addWidget(_Bar(fraction, ACCENT), 1)
            percent = QLabel(f"{fraction * 100:.0f}%")
            percent.setFont(mono_font(8.5))
            percent.setFixedWidth(34)
            percent.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            percent.setStyleSheet(f"color: {TEXT_SECOND}; font-size: 8.5pt;")
            progress_row.addWidget(percent)
        else:
            fallback = QLabel("等待开始" if job.is_pending else "暂无进度")
            fallback.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
            progress_row.addWidget(fallback, 1)
        row.addWidget(self.progress_box, 0, Qt.AlignmentFlag.AlignVCenter)

        eta_value, eta_source, eta_tone = _eta_parts(job)
        eta_box = QWidget()
        eta_box.setFixedWidth(150)
        eta_layout = QVBoxLayout(eta_box)
        eta_layout.setContentsMargins(0, 0, 0, 0)
        eta_layout.setSpacing(0)
        eta_label = ElidedLabel(eta_value)
        eta_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        eta_label.setStyleSheet(
            f"color: {TEXT if eta_tone == AMBER else eta_tone}; font-size: 9pt;"
        )
        eta_layout.addWidget(eta_label)
        if eta_source:
            source_label = ElidedLabel(eta_source)
            source_label.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            source_label.setStyleSheet(
                f"color: {AMBER if eta_tone == AMBER else MUTED}; font-size: 8.5pt;"
            )
            eta_layout.addWidget(source_label)
        row.addWidget(eta_box, 0, Qt.AlignmentFlag.AlignVCenter)

        for widget in (self.progress_box, eta_box):
            widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.clicked.connect(lambda _checked=False: self.activated.emit(self.job_id))

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self.progress_box.setVisible(self.width() >= 470)


class OverviewRecentRow(QPushButton):
    """Compact finished-job line for the overview column."""

    activated = Signal(str)

    def __init__(self, job: Job, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job_id = job.job_id
        self.setObjectName("overviewRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{job.display_name}，{_state_text(job)}")
        self.setToolTip(job.display_name)
        self.setMinimumHeight(44)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        row.setSpacing(10)
        dot = StatusDot(_state_color(job.state_normalized))
        row.addWidget(dot, 0, Qt.AlignmentFlag.AlignVCenter)
        info = QVBoxLayout()
        info.setSpacing(0)
        name = ElidedLabel(job.display_name)
        name.setStyleSheet(f"color: {TEXT}; font-size: 9.5pt;")
        info.addWidget(name)
        meta_parts = [_STATE_LABELS.get(job.state_normalized, job.state_normalized)]
        ended = _ago(job.end_epoch)
        if ended != "—":
            meta_parts.append(ended)
        if job.exit_code:
            meta_parts.append(f"退出码 {job.exit_code}")
        meta = ElidedLabel(" · ".join(meta_parts))
        meta.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        info.addWidget(meta)
        row.addLayout(info, 1)
        duration = QLabel(_duration_cn(job.elapsed_seconds))
        duration.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        duration.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        row.addWidget(duration)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.clicked.connect(lambda _checked=False: self.activated.emit(self.job_id))


class GpuNodeSummaryRow(QPushButton):
    """Node-level allocation summary on the overview (not a GPU card)."""

    activated = Signal(str)

    def __init__(
        self,
        node: str,
        total: int,
        allocated: int,
        free: int,
        low: int,
        unknown: int,
        allocation_known: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.node = node
        self.setObjectName("overviewRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(f"{node} GPU 分配摘要")
        self.setMinimumHeight(64)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        top = QHBoxLayout()
        top.setSpacing(8)
        name = ElidedLabel(node)
        name.setStyleSheet(f"color: {TEXT}; font-size: 9.5pt; font-weight: 500;")
        top.addWidget(name, 1)
        value = QLabel(f"{allocated} / {total}" if allocation_known else f"— / {total}")
        value.setFont(mono_font(9.0, QFont.Weight.Medium))
        value.setStyleSheet(f"color: {TEXT_SECOND}; font-size: 9pt;")
        top.addWidget(value)
        caption = QLabel("已分配" if allocation_known else "分配未知")
        caption.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        top.addWidget(caption)
        layout.addLayout(top)
        fraction = (allocated / total) if total and allocation_known else 0.0
        layout.addWidget(_Bar(fraction, ACCENT))
        if allocation_known:
            sub = f"{free} 空闲"
            if low:
                sub += f" · {low} 低利用"
            if unknown:
                sub += f" · {unknown} 未知"
        else:
            sub = "集群未返回逐卡分配，无法判断空闲卡"
        hint = ElidedLabel(sub)
        hint.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        layout.addWidget(hint)
        for child in self.findChildren(QLabel):
            child.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.clicked.connect(lambda _checked=False: self.activated.emit(self.node))


class GpuCard(QFrame):
    """One GPU card: identity/status, utilization, memory, owner, ETA."""

    def __init__(
        self,
        gpu: Gpu,
        host: str,
        job: Job | None,
        *,
        idle_count: int = 0,
        idle_samples: int = 10,
        stale: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.gpu = gpu
        self.node = gpu.node or host or "unknown"
        state_key, state_text, symbol = _gpu_display_state(
            gpu,
            idle_count=idle_count,
            idle_samples=idle_samples,
            stale=stale,
        )
        self.state_key = state_key
        self.setObjectName("gpuCard")
        self.setProperty("state", state_key)
        self.setMinimumWidth(258)
        self.setMinimumHeight(190)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(self._tooltip(job))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        identity = QVBoxLayout()
        identity.setSpacing(0)
        title = QLabel(f"GPU {gpu.index}")
        title.setObjectName("gpuCardTitle")
        identity.addWidget(title)
        name = ElidedLabel(gpu.name or "型号未知")
        name.setObjectName("gpuCardName")
        identity.addWidget(name)
        header.addLayout(identity, 1)
        status = QLabel(f"{symbol} {state_text}")
        status.setStyleSheet(
            f"color: {_gpu_state_color(state_key)}; font-size: 9pt; font-weight: 600;"
        )
        header.addWidget(status, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        util_fraction = gpu.utilization / 100.0 if gpu.utilization_known else None
        layout.addWidget(
            self._metric(
                "利用率",
                util_fraction,
                f"{gpu.utilization}%" if gpu.utilization_known else "未知",
                ACCENT,
                value_width=54,
            )
        )

        memory_fraction = gpu.memory_percent / 100.0 if gpu.memory_known else None
        layout.addWidget(
            self._metric(
                "显存",
                memory_fraction,
                _memory_pair(gpu.memory_used_mib, gpu.memory_total_mib)
                if gpu.memory_known
                else "未知",
                _bar_color(memory_fraction or 0.0),
                value_width=118,
            )
        )

        layout.addWidget(_divider())
        primary, secondary = self._owner_parts(gpu, job)
        owner_box = QVBoxLayout()
        owner_box.setSpacing(0)
        owner = ElidedLabel(primary)
        owner.setObjectName("gpuOwner")
        owner_box.addWidget(owner)
        detail = ElidedLabel(secondary)
        detail.setObjectName("gpuOwnerSub")
        owner_box.addWidget(detail)
        layout.addLayout(owner_box)
        layout.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        left = QLabel(self._footer_left(gpu))
        left.setObjectName("gpuFooter")
        if gpu.temperature_known and gpu.temperature_c >= 80:
            left.setStyleSheet(f"color: {RED}; font-size: 8.5pt; font-weight: 600;")
        footer.addWidget(left)
        footer.addStretch(1)
        right = QLabel(self._eta_text(job, gpu))
        right.setObjectName("gpuFooter")
        right.setToolTip(_eta_explanation_cn(job) if job is not None else "")
        footer.addWidget(right)
        layout.addLayout(footer)

    @staticmethod
    def _metric(
        name: str,
        fraction: float | None,
        text: str,
        color: str,
        *,
        value_width: int,
    ) -> QWidget:
        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        label = QLabel(name)
        label.setObjectName("gpuMetricLabel")
        label.setFixedWidth(40)
        row.addWidget(label)
        if fraction is None:
            unknown = QLabel("不可见")
            unknown.setObjectName("gpuMetricLabel")
            row.addWidget(unknown, 1)
        else:
            row.addWidget(_Bar(fraction, color), 1)
        value = QLabel(text)
        value.setObjectName("gpuMetricValue")
        value.setFont(mono_font(9.0))
        value.setFixedWidth(value_width)
        value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(value)
        return box

    @staticmethod
    def _owner_parts(gpu: Gpu, job: Job | None) -> tuple[str, str]:
        if not gpu.processes:
            if gpu.allocated is True:
                return "已分配，暂无可见进程", "Slurm 已分配；nvidia-smi 未报告进程"
            if gpu.allocated is False:
                return "无运行任务", "Slurm 未分配"
            return "占用信息未知", "Slurm 分配与进程信息不可见"
        primary = (job.display_name if job else "") or gpu.job_names or "GPU 进程"
        parts: list[str] = []
        if gpu.users:
            parts.append(gpu.users)
        if gpu.job_ids:
            parts.append(f"Job {gpu.job_ids}")
        elif gpu.processes:
            parts.append(f"pid {gpu.processes[0].pid}")
        if len(gpu.processes) > 1:
            parts.append(f"{len(gpu.processes)} 个进程")
        return primary, " · ".join(parts)

    @staticmethod
    def _footer_left(gpu: Gpu) -> str:
        if gpu.processes:
            elapsed = gpu.processes[0].elapsed_seconds
            runtime = f"已运行 {_duration_cn(elapsed)}" if elapsed is not None else "运行时长未知"
            if gpu.temperature_known:
                return f"{runtime} · {gpu.temperature_c}°C"
            return runtime
        if gpu.temperature_known:
            return f"温度 {gpu.temperature_c}°C"
        return "温度未知"

    @staticmethod
    def _eta_text(job: Job | None, gpu: Gpu) -> str:
        if job is not None:
            return _eta_compact(job)
        if gpu.processes:
            return "未映射到 Slurm 任务"
        return "—"

    def _tooltip(self, job: Job | None) -> str:
        gpu = self.gpu
        lines = [
            f"节点: {self.node}",
            f"GPU: {gpu.index} ({gpu.name})",
            f"Slurm 分配: {'已分配' if gpu.allocated is True else '未分配' if gpu.allocated is False else '未知'}",
            f"nvidia-smi 利用率: {gpu.utilization}%" if gpu.utilization_known else "nvidia-smi 利用率: 未知",
            f"显存: {_memory_pair(gpu.memory_used_mib, gpu.memory_total_mib)}"
            if gpu.memory_known
            else "显存: 未知",
            f"温度: {gpu.temperature_c}°C" if gpu.temperature_known else "温度: 未知",
            f"占用者: {gpu.users or '—'}",
            f"关联 JobID: {gpu.job_ids or '—'}",
            "注意: Slurm 已分配不等于 GPU 正在计算；低利用率不能单独证明显卡可提交。",
        ]
        if job is not None:
            value, source, _ = _eta_parts(job)
            lines.append(f"预计剩余: {value}（{source}）")
            lines.append(_eta_explanation_cn(job))
        return "\n".join(lines)


class JobSidePanel(QFrame):
    """Compact selected-job summary; full logs stay in the detail dialog."""

    detail_requested = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.job: Job | None = None
        self.setObjectName("sidePanel")
        self.setMinimumWidth(286)
        self.setMaximumWidth(336)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)

        header = QHBoxLayout()
        self.title = ElidedLabel("")
        self.title.setObjectName("sideTitle")
        header.addWidget(self.title, 1)
        close = QPushButton("收起")
        close.setToolTip("收起任务摘要")
        close.setObjectName("ghostButton")
        close.clicked.connect(self.closed.emit)
        header.addWidget(close)
        layout.addLayout(header)

        self.state_label = QLabel("")
        layout.addWidget(self.state_label)
        self.meta = QLabel("")
        self.meta.setObjectName("sideMeta")
        self.meta.setWordWrap(True)
        layout.addWidget(self.meta)

        divider = _divider()
        layout.addWidget(divider)

        facts = QGridLayout()
        facts.setHorizontalSpacing(12)
        facts.setVerticalSpacing(6)
        self._values: dict[str, QLabel] = {}
        for row, (key, label) in enumerate(
            (
                ("progress", "进度"),
                ("runtime", "已运行"),
                ("eta", "预计剩余"),
                ("limit", "时限"),
                ("node", "节点"),
                ("gres", "GPU"),
                ("progress_updated", "进度更新"),
                ("exit", "退出码"),
            )
        ):
            name = QLabel(label)
            name.setObjectName("factLabel")
            value = ElidedLabel("—")
            value.setObjectName("factValue")
            facts.addWidget(name, row, 0, Qt.AlignmentFlag.AlignTop)
            facts.addWidget(value, row, 1)
            self._values[key] = value
        facts.setColumnStretch(1, 1)
        layout.addLayout(facts)

        self.note = QLabel("")
        self.note.setObjectName("sideNote")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addStretch(1)

        detail = QPushButton("查看日志与事件")
        detail.setObjectName("primary")
        detail.clicked.connect(self._request_detail)
        layout.addWidget(detail)

    def show_job(self, job: Job) -> None:
        self.job = job
        self.title.set_full_text(job.display_name)
        state = job.state_normalized
        self.state_label.setText(_state_text(job))
        self.state_label.setStyleSheet(
            f"color: {_state_color(state)}; font-size: 9.5pt; font-weight: 600;"
        )
        meta = [f"Job {job.job_id}"]
        if job.user:
            meta.append(job.user)
        if job.partition:
            meta.append(job.partition)
        self.meta.setText(" · ".join(meta))

        self._values["progress"].set_full_text(job.progress_label())
        self._values["runtime"].set_full_text(_duration_cn(job.elapsed_seconds))
        eta_value, eta_source, _ = _eta_parts(job)
        eta_text = f"{eta_value}（{eta_source}）" if eta_source else eta_value
        self._values["eta"].set_full_text(eta_text)
        self._values["limit"].set_full_text(_duration_cn(job.time_limit_seconds))
        self._values["node"].set_full_text(job.node_list or "—")
        # The label already says "GPU", so avoid repeating it in the value.
        gres_text = _job_gres_label(job.gres or "").replace(" GPU", "")
        self._values["gres"].set_full_text(gres_text or "—")
        if job.progress_updated_ts:
            self._values["progress_updated"].set_full_text(
                _ago(job.progress_updated_ts)
            )
            self._values["progress_updated"].setToolTip(
                f"日志进度值最近一次变化：{_clock(job.progress_updated_ts)}\n"
                "长时间未变化可能表示预处理、I/O 等待或任务异常，"
                "仅凭本机日志无法确定。"
            )
        else:
            self._values["progress_updated"].set_full_text("—")
            self._values["progress_updated"].setToolTip(
                "尚未在日志中解析到进度变化。"
            )
        self._values["exit"].set_full_text(job.exit_code or "—")
        self.note.setText(_eta_explanation_cn(job))

    def _request_detail(self) -> None:
        if self.job is not None:
            self.detail_requested.emit(self.job.job_id)


class MonitorWindow(QMainWindow):
    refresh_requested = Signal()
    connect_requested = Signal()
    settings_requested = Signal()
    pause_requested = Signal(bool)
    hidden = Signal()

    _NAV_ITEMS = [
        ("overview", "概览", "Ctrl+1"),
        ("jobs", "我的任务", "Ctrl+2"),
        ("gpu", "GPU 资源", "Ctrl+3"),
        ("events", "事件", "Ctrl+4"),
    ]

    def __init__(self, service: MonitorService, demo: bool = False) -> None:
        super().__init__()
        self.service = service
        self.demo = demo
        self._allow_close = False
        self._job_by_id: dict[str, Job] = {}
        self._last_snapshot: Snapshot | None = None
        self._last_success_ts: float | None = service.status.last_success_ts
        self._last_error = ""
        self._error_kind = ""
        self._stale = False
        self._paused = False
        self._refreshing = False
        self._job_filter = "all"
        self._job_sort = "job_id"
        self._search_text = ""
        self._loading = True
        self._job_history: list[Job] = []
        self._job_layout: list[tuple[str, str]] = []
        self._restore_selected_job = ""
        self._pending_splitter_state = None
        self._gpu_grids: list[tuple[QGridLayout, list[GpuCard]]] = []
        self.gpu_cards: list[GpuCard] = []
        self._stat_tiles: dict[str, StatTile] = {}
        self._event_records: list[dict] = []
        self._shortcuts: list[QShortcut] = []
        self._overview_narrow: bool | None = None
        self._overview_rows: list[OverviewJobRow] = []

        self.setWindowTitle("slurm-pulse")
        self.resize(1280, 800)
        self.setMinimumSize(860, 580)
        self.setStyleSheet(_QSS)
        self._build_ui()
        self._restore_ui_state()
        self._load_history()
        self._show_loading_state()
        self.show_page("jobs", animate=False)

        self._tick_timer = QTimer(self)
        self._tick_timer.setInterval(1000)
        self._tick_timer.timeout.connect(self._tick)
        self._tick_timer.start()

    # ------------------------------------------------------------ ui state
    def _restore_ui_state(self) -> None:
        if not _ui_state_enabled():
            return
        settings = _ui_settings()
        geometry = settings.value("ui/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        if settings.value("ui/maximized", False, type=bool):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

        filter_key = str(settings.value("ui/job_filter", "all") or "all")
        index = self.filter_combo.findData(filter_key)
        if index >= 0:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(index)
            self.filter_combo.blockSignals(False)
            self._job_filter = filter_key

        sort_key = str(settings.value("ui/job_sort", "job_id") or "job_id")
        index = self.job_sort_combo.findData(sort_key)
        if index >= 0:
            self.job_sort_combo.blockSignals(True)
            self.job_sort_combo.setCurrentIndex(index)
            self.job_sort_combo.blockSignals(False)
            self._job_sort = sort_key

        splitter_state = settings.value("ui/job_splitter")
        if splitter_state is not None:
            self._pending_splitter_state = splitter_state
        self._restore_selected_job = str(settings.value("ui/selected_job", "") or "")

    def _save_ui_state(self) -> None:
        if not _ui_state_enabled():
            return
        settings = _ui_settings()
        settings.setValue("ui/geometry", self.saveGeometry())
        settings.setValue("ui/maximized", self.isMaximized())
        settings.setValue(
            "ui/job_filter", str(self.filter_combo.currentData() or "all")
        )
        settings.setValue(
            "ui/job_sort", str(self.job_sort_combo.currentData() or "job_id")
        )
        settings.setValue("ui/job_splitter", self.job_splitter.saveState())
        settings.setValue(
            "ui/selected_job",
            self._selected_job_id() or self._restore_selected_job,
        )
        settings.sync()

    def apply_glass_mode(self) -> None:
        enabled = glass_enabled()
        for surface in self.findChildren(GlassSurface):
            surface.set_glass_enabled(enabled)
        for button in self.nav._buttons.values():
            button.setProperty("glass", "true" if enabled else "false")
            button.style().unpolish(button)
            button.style().polish(button)
        self.nav.update()

    # ---------------------------------------------------------------- layout
    def _build_ui(self) -> None:
        central = Backdrop()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(22, 14, 22, 10)
        layout.setSpacing(10)

        self.top_bar = self._build_top_bar()
        layout.addWidget(self.top_bar)

        nav_shell = GlassSurface(radius=14, tint=QColor(231, 226, 216, 202))
        nav_layout = QHBoxLayout(nav_shell)
        nav_layout.setContentsMargins(4, 4, 4, 4)
        nav_layout.setSpacing(0)
        self.nav = SegmentedNav(self._NAV_ITEMS)
        self.nav.changed.connect(self.show_page)
        nav_layout.addWidget(self.nav)
        nav_row = QHBoxLayout()
        nav_row.setContentsMargins(2, 0, 0, 0)
        nav_row.addWidget(nav_shell, 0, Qt.AlignmentFlag.AlignLeft)
        nav_row.addStretch(1)
        layout.addLayout(nav_row)

        self.error_banner = QLabel("")
        self.error_banner.setObjectName("staleBanner")
        self.error_banner.setWordWrap(True)
        self.error_banner.setVisible(False)
        layout.addWidget(self.error_banner)

        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_overview_page())
        self.pages.addWidget(self._build_jobs_page())
        self.pages.addWidget(self._build_gpu_page())
        self.pages.addWidget(self._build_events_page())
        self._page_index = {
            key: index for index, (key, _label, _hint) in enumerate(self._NAV_ITEMS)
        }
        layout.addWidget(self.pages, 1)

        self.status_label = QLabel("")
        self.status_label.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        self.footer = QLabel("只读 SSH · 日志仅在本机显示")
        self.footer.setStyleSheet(f"color: {MUTED}; font-size: 8.5pt;")
        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(4, 0, 4, 0)
        footer_row.addWidget(self.status_label, 1)
        footer_row.addWidget(self.footer)
        layout.addLayout(footer_row)

        self.setCentralWidget(central)
        self._add_shortcut("F5", lambda: self.refresh_requested.emit())
        self._add_shortcut("Ctrl+F", self._focus_search)
        self._add_shortcut("Ctrl+,", lambda: self.settings_requested.emit())
        for index, (key, _label, _hint) in enumerate(self._NAV_ITEMS, 1):
            self._add_shortcut(f"Ctrl+{index}", lambda page=key: self.show_page(page))
        self._relayout_overview()

    def _add_shortcut(self, sequence: str, slot) -> None:
        shortcut = QShortcut(QKeySequence(sequence), self)
        shortcut.activated.connect(slot)
        self._shortcuts.append(shortcut)

    def _build_top_bar(self) -> QWidget:
        bar = GlassSurface(radius=18)
        bar.setFixedHeight(64)
        row = QHBoxLayout(bar)
        row.setContentsMargins(16, 9, 12, 9)
        row.setSpacing(12)
        row.addWidget(BrandMark(), 0, Qt.AlignmentFlag.AlignVCenter)

        brand = QVBoxLayout()
        brand.setSpacing(0)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title = QLabel("slurm-pulse")
        title.setObjectName("appTitle")
        title_row.addWidget(title)
        self.demo_badge = QLabel("演示数据")
        self.demo_badge.setObjectName("demoChip")
        self.demo_badge.setToolTip("当前没有连接任何服务器，界面中的数据都是模拟的。")
        self.demo_badge.setVisible(self.demo)
        title_row.addWidget(self.demo_badge)
        title_row.addStretch(1)
        brand.addLayout(title_row)
        self.cluster_label = ElidedLabel("未连接")
        self.cluster_label.setObjectName("appSubtitle")
        self.cluster_label.setMaximumWidth(260)
        brand.addWidget(self.cluster_label)
        row.addLayout(brand, 1)

        self.conn_pill = ConnectionPill()
        row.addWidget(self.conn_pill, 0, Qt.AlignmentFlag.AlignVCenter)

        self._toolbar_divider = _divider(vertical=True)
        self._toolbar_divider.setFixedHeight(24)
        row.addWidget(self._toolbar_divider, 0, Qt.AlignmentFlag.AlignVCenter)
        self.last_success_label = QLabel("更新于 —")
        self.last_success_label.setObjectName("toolbarMeta")
        self.last_success_label.setToolTip("尚未成功采集。")
        row.addWidget(self.last_success_label)
        self.refresh_label = QLabel("每 30 秒刷新")
        self.refresh_label.setObjectName("toolbarMeta")
        row.addWidget(self.refresh_label)

        self._toolbar_divider_right = _divider(vertical=True)
        self._toolbar_divider_right.setFixedHeight(24)
        row.addWidget(self._toolbar_divider_right, 0, Qt.AlignmentFlag.AlignVCenter)
        self.pause_button = QPushButton("暂停")
        self.pause_button.setObjectName("toolButton")
        self.pause_button.setToolTip("暂停自动刷新；当前数据会保留")
        self.pause_button.clicked.connect(
            lambda _checked=False: self.pause_requested.emit(not self._paused)
        )
        row.addWidget(self.pause_button)
        refresh = QPushButton("刷新")
        refresh.setObjectName("toolButton")
        refresh.setToolTip("立即刷新  (F5)")
        refresh.clicked.connect(lambda _checked=False: self.refresh_requested.emit())
        row.addWidget(refresh)
        connect = QPushButton("连接")
        connect.setObjectName("toolButton")
        connect.setToolTip("连接服务器或修改 SSH 设置")
        connect.clicked.connect(
            lambda _checked=False: self.connect_requested.emit()
        )
        row.addWidget(connect)
        settings = QPushButton("设置")
        settings.setObjectName("toolButton")
        settings.setToolTip("设置  (Ctrl+,)")
        settings.clicked.connect(
            lambda _checked=False: self.settings_requested.emit()
        )
        row.addWidget(settings)
        return bar

    def _build_overview_page(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        host = QWidget()
        host.setObjectName("pageHost")
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 2, 4, 0)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("概览")
        title.setObjectName("pageTitle")
        title_col.addWidget(title)
        hint = QLabel("连接状态、任务进度与 GPU 占用的当前快照")
        hint.setObjectName("pageHint")
        title_col.addWidget(hint)
        header.addLayout(title_col)
        header.addStretch(1)
        self.overview_freshness = QLabel("尚未采集")
        self.overview_freshness.setObjectName("freshness")
        self.overview_freshness.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom
        )
        header.addWidget(self.overview_freshness)
        layout.addLayout(header)

        stats_panel = QFrame()
        stats_panel.setObjectName("contentPanel")
        stats_row = QHBoxLayout(stats_panel)
        stats_row.setContentsMargins(8, 5, 8, 5)
        stats_row.setSpacing(0)
        tiles = (
            ("running", "运行中"),
            ("pending", "排队中"),
            ("terminal", "最近结束"),
            ("failed", "最近失败"),
            ("gpu", "GPU 已分配"),
        )
        for index, (key, label) in enumerate(tiles):
            tile = StatTile(key, label)
            tile.clicked_key.connect(self._on_stat_clicked)
            self._stat_tiles[key] = tile
            stats_row.addWidget(tile, 1)
            if index < len(tiles) - 1:
                line = _divider(vertical=True)
                line.setFixedHeight(36)
                stats_row.addWidget(line, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(stats_panel)

        self.overview_grid = QGridLayout()
        self.overview_grid.setContentsMargins(0, 0, 0, 0)
        self.overview_grid.setHorizontalSpacing(12)
        self.overview_grid.setVerticalSpacing(12)
        self.overview_left = QWidget()
        left_layout = QVBoxLayout(self.overview_left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(12)
        left_layout.addWidget(self._build_overview_running_panel())
        left_layout.addWidget(self._build_overview_pending_panel())
        left_layout.addStretch(1)
        self.overview_right = QWidget()
        right_layout = QVBoxLayout(self.overview_right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(12)
        right_layout.addWidget(self._build_overview_gpu_panel())
        right_layout.addWidget(self._build_overview_recent_panel())
        right_layout.addStretch(1)
        layout.addLayout(self.overview_grid)
        layout.addStretch(1)
        scroll.setWidget(host)
        return scroll

    def _build_overview_running_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel.setMinimumHeight(168)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        title = QLabel("运行中的任务")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        self.overview_running_count = QLabel("")
        self.overview_running_count.setObjectName("panelCount")
        header.addWidget(self.overview_running_count)
        header.addStretch(1)
        all_jobs = QPushButton("查看全部")
        all_jobs.setObjectName("linkButton")
        all_jobs.setCursor(Qt.CursorShape.PointingHandCursor)
        all_jobs.clicked.connect(lambda _checked=False: self._open_jobs("running"))
        header.addWidget(all_jobs)
        layout.addLayout(header)
        layout.addWidget(_divider())
        self.overview_running_body = QVBoxLayout()
        self.overview_running_body.setSpacing(2)
        layout.addLayout(self.overview_running_body, 1)
        layout.addWidget(_divider())
        note = QLabel(
            "ETA 区分“日志预测”与“Slurm 时限”；没有可靠依据时显示“暂不可估算”。"
        )
        note.setObjectName("inlineNote")
        note.setWordWrap(True)
        note.setContentsMargins(2, 1, 2, 0)
        layout.addWidget(note)
        return panel

    def _build_overview_pending_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel.setMinimumHeight(128)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        title = QLabel("排队中")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        self.overview_pending_count = QLabel("")
        self.overview_pending_count.setObjectName("panelCount")
        header.addWidget(self.overview_pending_count)
        header.addStretch(1)
        link = QPushButton("查看排队")
        link.setObjectName("linkButton")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda _checked=False: self._open_jobs("pending"))
        header.addWidget(link)
        layout.addLayout(header)
        layout.addWidget(_divider())
        self.overview_pending_body = QVBoxLayout()
        self.overview_pending_body.setSpacing(2)
        layout.addLayout(self.overview_pending_body, 1)
        layout.addWidget(_divider())
        note = QLabel("Slurm 预计开始时间不是完成时间；没有开始时间时不猜测。")
        note.setObjectName("inlineNote")
        note.setWordWrap(True)
        note.setContentsMargins(2, 1, 2, 0)
        layout.addWidget(note)
        return panel

    def _build_overview_gpu_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel.setMinimumHeight(196)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        title = QLabel("GPU 资源")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        self.overview_gpu_summary = QLabel("")
        self.overview_gpu_summary.setObjectName("panelCount")
        header.addWidget(self.overview_gpu_summary)
        header.addStretch(1)
        link = QPushButton("打开")
        link.setObjectName("linkButton")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda _checked=False: self.show_page("gpu"))
        header.addWidget(link)
        layout.addLayout(header)
        layout.addWidget(_divider())
        self.overview_gpu_note = QLabel("")
        self.overview_gpu_note.setObjectName("inlineNote")
        self.overview_gpu_note.setWordWrap(True)
        self.overview_gpu_note.setVisible(False)
        layout.addWidget(self.overview_gpu_note)
        self.overview_gpu_body = QVBoxLayout()
        self.overview_gpu_body.setSpacing(2)
        layout.addLayout(self.overview_gpu_body, 1)
        layout.addWidget(_divider())
        note = QLabel(
            "Slurm 已分配不等于 GPU 正在计算；利用率低也不代表资源可提交。"
        )
        note.setObjectName("inlineNote")
        note.setWordWrap(True)
        note.setContentsMargins(2, 1, 2, 0)
        layout.addWidget(note)
        return panel

    def _build_overview_recent_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("contentPanel")
        panel.setMinimumHeight(136)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(7)
        header = QHBoxLayout()
        title = QLabel("最近结束")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        self.overview_recent_count = QLabel("")
        self.overview_recent_count.setObjectName("panelCount")
        header.addWidget(self.overview_recent_count)
        header.addStretch(1)
        link = QPushButton("查看任务")
        link.setObjectName("linkButton")
        link.setCursor(Qt.CursorShape.PointingHandCursor)
        link.clicked.connect(lambda _checked=False: self._open_jobs("terminal"))
        header.addWidget(link)
        layout.addLayout(header)
        layout.addWidget(_divider())
        self.overview_recent_body = QVBoxLayout()
        self.overview_recent_body.setSpacing(2)
        layout.addLayout(self.overview_recent_body, 1)
        return panel

    def _build_jobs_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(12)

        page_header = QHBoxLayout()
        page_header.setSpacing(12)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("我的任务")
        title.setObjectName("pageTitle")
        title_col.addWidget(title)
        self.job_count_label = QLabel("尚未采集")
        self.job_count_label.setObjectName("pageHint")
        title_col.addWidget(self.job_count_label)
        page_header.addLayout(title_col)
        page_header.addStretch(1)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("搜索任务名或 JobID")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(220)
        self.search_edit.textChanged.connect(self._on_search_changed)
        page_header.addWidget(self.search_edit, 0, Qt.AlignmentFlag.AlignVCenter)
        self.filter_combo = SoftComboBox()
        for label, key in (
            ("全部任务", "all"),
            ("运行中", "running"),
            ("排队中", "pending"),
            ("已完成", "completed"),
            ("失败", "failed"),
            ("已结束", "terminal"),
        ):
            self.filter_combo.addItem(label, key)
        self.filter_combo.setFixedWidth(118)
        self.filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        page_header.addWidget(self.filter_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.job_sort_combo = SoftComboBox()
        for label, key in (
            ("JobID ↑", "job_id"),
            ("JobID ↓", "job_id_desc"),
            ("最近开始", "recent"),
        ):
            self.job_sort_combo.addItem(label, key)
        self.job_sort_combo.setFixedWidth(104)
        self.job_sort_combo.setToolTip("任务组内排序；自动刷新不会因进度变化重排")
        self.job_sort_combo.currentIndexChanged.connect(self._on_sort_changed)
        page_header.addWidget(self.job_sort_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.detail_button = QPushButton("打开详情")
        self.detail_button.setObjectName("detailButton")
        self.detail_button.setToolTip("查看选中任务的日志、事件、退出码与 ETA 依据 (Enter)")
        self.detail_button.setEnabled(False)
        self.detail_button.clicked.connect(lambda: self._open_detail())
        page_header.addWidget(self.detail_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(page_header)

        self.job_table = self._make_table(
            ["任务", "JobID", "状态", "进度", "预计剩余", "已运行", "节点 / GPU"],
            stretch_column=0,
        )
        table_header = self.job_table.horizontalHeader()
        widths = {1: 78, 2: 88, 3: 170, 4: 172, 5: 128, 6: 150}
        for column, width in widths.items():
            table_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Interactive
            )
            self.job_table.setColumnWidth(column, width)
        table_header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.job_table.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.job_table.setWordWrap(False)
        self.job_table.itemDoubleClicked.connect(self._on_job_double_clicked)
        self.job_table.itemSelectionChanged.connect(self._on_job_selected)
        self.job_table.cellClicked.connect(lambda _row, _col: self._on_job_selected())
        enter = QShortcut(QKeySequence(Qt.Key.Key_Return), self.job_table)
        enter.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        enter.activated.connect(self._open_detail)
        self._shortcuts.append(enter)

        self.job_panel = JobSidePanel()
        self.job_panel.detail_requested.connect(self._open_detail)
        self.job_panel.closed.connect(self._hide_job_panel)
        self.job_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.job_splitter.setChildrenCollapsible(False)
        self.job_splitter.setHandleWidth(10)
        self.job_splitter.addWidget(self.job_table)
        self.job_splitter.addWidget(self.job_panel)
        self.job_splitter.setStretchFactor(0, 1)
        self.job_splitter.setStretchFactor(1, 0)
        self.job_panel.setVisible(False)

        self.job_empty = QFrame()
        self.job_empty.setObjectName("emptySurface")
        empty_layout = QVBoxLayout(self.job_empty)
        empty_layout.setContentsMargins(40, 40, 40, 40)
        empty_layout.setSpacing(6)
        empty_layout.addStretch(1)
        self.job_empty_title = QLabel("暂无任务")
        self.job_empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.job_empty_title.setObjectName("emptyTitle")
        empty_layout.addWidget(self.job_empty_title)
        self.job_empty_hint = QLabel("用 sbatch 或 srun 提交后会自动出现。")
        self.job_empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.job_empty_hint.setWordWrap(True)
        self.job_empty_hint.setObjectName("emptyHint")
        empty_layout.addWidget(self.job_empty_hint)
        empty_layout.addStretch(1)

        self.job_stack = QStackedWidget()
        self.job_stack.addWidget(self.job_splitter)
        self.job_stack.addWidget(self.job_empty)
        layout.addWidget(self.job_stack, 1)
        return page

    def _build_gpu_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("GPU 资源")
        title.setObjectName("pageTitle")
        title_col.addWidget(title)
        hint = QLabel(
            "按节点分组。Slurm 分配状态与 nvidia-smi 利用率分开显示；"
            "低利用率不代表这张卡可以提交任务。"
        )
        hint.setObjectName("pageHint")
        hint.setWordWrap(True)
        title_col.addWidget(hint)
        header.addLayout(title_col, 1)
        nodes_link = QPushButton("节点分配 ↓")
        nodes_link.setObjectName("linkButton")
        nodes_link.setCursor(Qt.CursorShape.PointingHandCursor)
        nodes_link.setToolTip("跳到页面底部的 scontrol 节点分配表")
        nodes_link.clicked.connect(self._scroll_to_nodes)
        header.addWidget(nodes_link, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.viewport().setAutoFillBackground(False)
        self.gpu_scroll = scroll
        self.gpu_host = QWidget()
        self.gpu_host.setObjectName("pageHost")
        self.gpu_outer = QVBoxLayout(self.gpu_host)
        self.gpu_outer.setContentsMargins(0, 2, 4, 0)
        self.gpu_outer.setSpacing(18)
        self.gpu_groups_host = QWidget()
        self.gpu_groups_host.setObjectName("gpuHost")
        self.gpu_groups_layout = QVBoxLayout(self.gpu_groups_host)
        self.gpu_groups_layout.setContentsMargins(0, 0, 0, 0)
        self.gpu_groups_layout.setSpacing(22)
        self.gpu_outer.addWidget(self.gpu_groups_host)
        self.node_panel = self._build_node_panel()
        self.gpu_outer.addWidget(self.node_panel)
        self.gpu_outer.addStretch(1)
        scroll.setWidget(self.gpu_host)
        layout.addWidget(scroll, 1)
        return page

    def _build_node_panel(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("contentPanel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(18, 15, 18, 16)
        layout.setSpacing(8)
        header = QHBoxLayout()
        title = QLabel("节点分配")
        title.setObjectName("panelTitle")
        header.addWidget(title)
        header.addStretch(1)
        self.node_count_label = QLabel("")
        self.node_count_label.setObjectName("panelCount")
        header.addWidget(self.node_count_label)
        layout.addLayout(header)
        hint = QLabel(
            "来自 scontrol show node，反映 Slurm 分配与节点状态，不代表实时进程；"
            "集群未返回 GresUsed 时显示“分配未知”。"
        )
        hint.setObjectName("panelSub")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.node_table = self._make_table(
            ["节点", "状态", "GPU", "空闲", "CPU", "内存", "GRES"],
            stretch_column=6,
        )
        node_header = self.node_table.horizontalHeader()
        widths = {0: 128, 2: 160, 3: 52, 4: 168, 5: 214}
        for column, width in widths.items():
            node_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.Interactive
            )
            self.node_table.setColumnWidth(column, width)
        self.node_table.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self.node_table.setMinimumHeight(120)
        layout.addWidget(self.node_table)
        return panel

    def _scroll_to_nodes(self) -> None:
        self.gpu_scroll.ensureWidgetVisible(self.node_panel, 0, 16)

    def _build_events_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 2, 0, 0)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title = QLabel("事件")
        title.setObjectName("pageTitle")
        title_col.addWidget(title)
        hint = QLabel("只记录本机观察到的任务状态变化和 GPU 空转提醒。")
        hint.setObjectName("pageHint")
        title_col.addWidget(hint)
        header.addLayout(title_col, 1)
        self.event_count_label = QLabel("")
        self.event_count_label.setObjectName("freshness")
        header.addWidget(self.event_count_label, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(header)

        self.event_view = QTextBrowser()
        self.event_view.setObjectName("eventView")
        self.event_view.setOpenLinks(False)
        self.event_view.setOpenExternalLinks(False)
        self.event_view.document().setDocumentMargin(18)
        self.event_view.document().setDefaultFont(
            QFont("Microsoft YaHei UI", 10)
        )
        layout.addWidget(self.event_view, 1)
        return page

    def _make_table(self, headers: list[str], stretch_column: int | None = None) -> QTableWidget:
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(48)
        table.setShowGrid(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setAlternatingRowColors(False)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.setMouseTracking(True)
        table.setCornerButtonEnabled(False)
        table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = table.horizontalHeader()
        header.setFixedHeight(36)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setMinimumSectionSize(40)
        header.setSectionsClickable(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setStretchLastSection(stretch_column is None)
        if stretch_column is not None:
            header.setSectionResizeMode(stretch_column, QHeaderView.ResizeMode.Stretch)
        return table

    def _refresh_job_history(self) -> None:
        if self.demo:
            self._job_history = []
            return
        try:
            self._job_history = self.service.recent_jobs(40)
        except Exception:  # noqa: BLE001 - history must never break the window
            self._job_history = []

    def _merged_jobs(self, snapshot: Snapshot) -> tuple[list[Job], list[Job]]:
        live = list(snapshot.my_jobs)
        live_ids = {job.job_id for job in live}
        history = [job for job in self._job_history if job.job_id not in live_ids]
        return live, history

    @staticmethod
    def _terminal_key(job: Job):
        end = job.end_epoch
        if end is not None:
            return (1, float(end))
        try:
            return (0, float(int(job.job_id)))
        except (TypeError, ValueError):
            return (0, 0.0)

    def _load_history(self) -> None:
        self._refresh_job_history()
        self._reload_events()
        self._render_overview()

    def _show_loading_state(self) -> None:
        self.job_empty_title.setText("正在连接并加载任务…")
        self.job_empty_hint.setText("首次采集可能需要几秒钟。")
        self.job_stack.setCurrentWidget(self.job_empty)
        self._clear_gpu_groups()
        self._gpu_placeholder("正在加载 GPU 数据…", "首次采集可能需要几秒钟。")
        self._empty_row(self.node_table, "正在加载节点信息…")
        self._size_node_table()
        for tile in self._stat_tiles.values():
            tile.set_value("—", "正在连接")
        self.overview_freshness.setText("正在连接…")
        self.overview_freshness.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")

    # --------------------------------------------------------------- status
    def set_service(self, service: MonitorService) -> None:
        self.service = service
        self.demo = service.demo
        self.demo_badge.setVisible(self.demo)
        self._last_success_ts = service.status.last_success_ts
        self._load_history()
        self._tick()

    def set_status(self, text: str, error: bool = False) -> None:
        self.status_label.setText(text)
        color = RED if error else MUTED
        self.status_label.setStyleSheet(f"color: {color}; font-size: 8.5pt;")

    def update_snapshot(self, snapshot: Snapshot, events: list[Event]) -> None:
        self._loading = False
        self._last_snapshot = snapshot
        self._last_success_ts = snapshot.timestamp or time.time()
        self._last_error = ""
        self._error_kind = ""
        self._stale = False
        self.error_banner.setVisible(False)
        self.demo_badge.setVisible(bool(self.demo or snapshot.demo))

        host = snapshot.host or "unknown"
        self.cluster_label.set_full_text(f"{snapshot.user}@{host}")
        self.conn_pill.set_state(
            "已连接", GREEN, "SSH 连接正常，最近一次采集成功。"
        )
        self.set_status("监控中 · 自动刷新正常")
        self.footer.setText("只读 SSH · 日志仅在本机显示")

        self._refresh_job_history()
        self._fill_gpus(snapshot)
        self._fill_jobs(snapshot)
        self._fill_nodes(snapshot)
        self._render_overview()
        self._reload_events()
        self._tick()

    def set_connection_error(self, message: str, kind: str = "") -> None:
        message = redact_secrets(
            message,
            self.service.config.ssh.password,
            self.service.config.notify.bark_key,
        )
        self._last_error = message
        self._error_kind = kind
        self._stale = True
        labels = {
            "host_key_unknown": "主机密钥未信任",
            "host_key_changed": "主机密钥已变化",
            "auth": "认证失败",
            "timeout": "连接超时",
            "dns": "主机名解析失败",
            "refused": "SSH 端口拒绝连接",
        }
        self.conn_pill.set_state(labels.get(kind, "采集失败"), RED, message)
        hint = error_hint(kind)
        if self._last_success_ts is not None:
            last = _clock(self._last_success_ts)
            self.error_banner.setText(
                f"数据已过期：{message}\n"
                f"最近成功采集 {last}（{_ago(self._last_success_ts)}）。建议：{hint}"
            )
            self.set_status("采集失败，正在保留最后一次成功数据", error=True)
            self.footer.setText(
                "屏幕上的状态是最后一次成功采集的快照，不代表当前实时状态。"
            )
        else:
            self.error_banner.setText(f"尚未成功连接：{message}\n建议：{hint}")
            self.set_status("采集失败，尚未获取实时数据", error=True)
            self.footer.setText("尚未获取实时数据；本机历史不代表当前集群状态。")
        self.error_banner.setVisible(True)

        if self._last_snapshot is None:
            self._loading = False
            user = self.service.config.ssh.user
            host = self.service.config.ssh.host
            self.cluster_label.set_full_text(
                f"{user}@{host}" if user else (host or "未连接")
            )
            self._refresh_job_history()
            self._clear_gpu_groups()
            self._gpu_placeholder("尚未成功采集 GPU 数据", message)
            self._empty_row(self.node_table, "尚未成功采集节点信息。")
            self._size_node_table()
            self._reload_events()
            if self._job_history:
                # Events and task history persist across restarts; show them
                # but keep every freshness cue explicit.
                placeholder = Snapshot(
                    timestamp=time.time(),
                    host=self.service.config.ssh.host,
                    user=self.service.config.ssh.user,
                )
                self._fill_jobs(placeholder)
                self.set_status("采集失败，显示本机历史任务", error=True)
                self.footer.setText(
                    "任务列表来自本机历史记录，不代表当前集群状态。"
                )
            else:
                self.job_empty_title.setText("尚未成功采集任务")
                self.job_empty_hint.setText(message)
                self.job_stack.setCurrentWidget(self.job_empty)
            self._render_overview()
        else:
            # Keep the last data, but make it visibly stale in GPU cards and
            # on the overview.
            self._fill_gpus(self._last_snapshot)
            self._render_overview()
        self._tick()

    def set_refreshing(self, active: bool) -> None:
        """Keep old data on screen and mark that a poll is in flight."""
        self._refreshing = active
        if active:
            self._set_refresh_text("刷新中…", ACCENT)
            self.set_status("采集中… · 显示上一次成功数据")
            if not self._paused:
                self.footer.setText("只读 SSH · 日志仅在本机显示")
        else:
            self._tick()

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        if not paused:
            self._refreshing = False
        self.pause_button.setText("继续" if paused else "暂停")
        self.pause_button.setToolTip(
            "恢复自动刷新" if paused else "暂停自动刷新；当前数据会保留"
        )
        self.pause_button.setProperty("paused", "true" if paused else "false")
        self.pause_button.style().unpolish(self.pause_button)
        self.pause_button.style().polish(self.pause_button)
        if paused:
            self.set_status("自动刷新已暂停 · 保留当前数据")
            self.footer.setText(
                "手动暂停：数据不会自动更新；点“继续”或使用托盘菜单恢复。"
            )
        else:
            self.set_status("正在恢复自动刷新…")
            self.footer.setText("只读 SSH · 日志仅在本机显示")
        self._tick()

    def _set_refresh_text(self, text: str, color: str = "") -> None:
        self.refresh_label.setText(text)
        if color:
            self.refresh_label.setStyleSheet(
                f"color: {color}; font-size: 8.5pt; font-weight: 600;"
            )
        else:
            self.refresh_label.setStyleSheet("")

    def _tick(self) -> None:
        now = time.time()
        last = self._last_success_ts or self.service.status.last_success_ts
        if last is None:
            self.last_success_label.setText("更新于 —")
            self.last_success_label.setToolTip("尚未成功采集。")
            self.overview_freshness.setText("尚未采集")
            self.overview_freshness.setStyleSheet(
                f"color: {MUTED}; font-size: 9pt;"
            )
        else:
            self.last_success_label.setText(
                f"更新于 {time.strftime('%H:%M', time.localtime(last))}"
            )
            self.last_success_label.setToolTip(
                f"最近成功采集：{_clock(last)}（{_ago(last, now)}）"
            )
            if self._paused:
                self.overview_freshness.setText(
                    f"已暂停刷新 · 数据停留在 "
                    f"{time.strftime('%H:%M:%S', time.localtime(last))}"
                )
                self.overview_freshness.setStyleSheet(
                    f"color: {AMBER}; font-size: 9pt; font-weight: 600;"
                )
            elif self._last_error or self._stale:
                self.overview_freshness.setText(
                    f"数据已过期 · {_ago(last, now)}"
                )
                self.overview_freshness.setStyleSheet(
                    f"color: {AMBER}; font-size: 9pt; font-weight: 600;"
                )
            else:
                self.overview_freshness.setText(
                    f"数据更新于 {time.strftime('%H:%M:%S', time.localtime(last))}"
                    f" · {_ago(last, now)}"
                )
                self.overview_freshness.setStyleSheet(
                    f"color: {MUTED}; font-size: 9pt;"
                )
        if self._paused:
            self._set_refresh_text("已暂停刷新", AMBER)
            return
        interval = max(5, self.service.config.monitor.poll_interval)
        if self._refreshing:
            self._set_refresh_text("刷新中…", ACCENT)
        elif self.service.status.last_attempt_ts:
            remaining = max(
                0, int(interval - (now - self.service.status.last_attempt_ts))
            )
            self._set_refresh_text(f"{remaining} 秒后刷新")
        else:
            self._set_refresh_text(f"每 {interval} 秒刷新")

        if self._last_error:
            return
        if (
            last is not None
            and now - last > self.service.stale_after_seconds
            and not self._stale
        ):
            self._stale = True
            self.conn_pill.set_state(
                "数据已过期",
                AMBER,
                "已经超过预期刷新时间没有成功采集；屏幕上的数据是旧快照。",
            )
            self.error_banner.setText(
                f"数据已过期：已经超过 "
                f"{int(self.service.stale_after_seconds)} 秒没有成功采集。"
                "程序仍在尝试刷新；请检查网络或 SSH 连接。"
            )
            self.error_banner.setVisible(True)
            self.set_status("数据已过期", error=True)
            if self._last_snapshot is not None:
                self._fill_gpus(self._last_snapshot)
                self._render_overview()
            self._tick()

    # ---------------------------------------------------------------- jobs
    def _on_stat_clicked(self, key: str) -> None:
        if key == "gpu":
            self.show_page("gpu")
            return
        mapping = {
            "running": "running",
            "pending": "pending",
            "terminal": "terminal",
            "failed": "failed",
        }
        self._open_jobs(mapping.get(key, "all"))

    # ------------------------------------------------------------ navigation
    def show_page(self, key: str, *, animate: bool = True) -> None:
        index = self._page_index.get(key)
        if index is None:
            return
        self.pages.setCurrentIndex(index)
        if self.nav.current_key() != key:
            self.nav.set_current(key, animate=animate, emit=False)
        if key == "gpu":
            QTimer.singleShot(0, self._relayout_gpu_grids)

    def _focus_search(self) -> None:
        self.show_page("jobs")
        self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_edit.selectAll()

    def _open_jobs(self, filter_key: str = "all", job_id: str | None = None) -> None:
        self.show_page("jobs")
        index = self.filter_combo.findData(filter_key)
        if index >= 0:
            self.filter_combo.blockSignals(True)
            self.filter_combo.setCurrentIndex(index)
            self.filter_combo.blockSignals(False)
            self._job_filter = filter_key
        self._search_text = ""
        self.search_edit.blockSignals(True)
        self.search_edit.clear()
        self.search_edit.blockSignals(False)
        snapshot = self._jobs_snapshot()
        if snapshot is not None:
            self._fill_jobs(snapshot)
        if job_id:
            self._select_job(job_id)

    def _focus_job(self, job_id: str) -> None:
        self._open_jobs("all", job_id)

    def _select_job(self, job_id: str) -> None:
        for row in range(self.job_table.rowCount()):
            item = self.job_table.item(row, 0)
            if item is None:
                continue
            if str(item.data(Qt.UserRole) or "") != job_id:
                continue
            self.job_table.selectRow(row)
            self.job_table.scrollToItem(
                item, QAbstractItemView.ScrollHint.PositionAtCenter
            )
            self._on_job_selected()
            return

    def _jobs_snapshot(self) -> Snapshot | None:
        if self._last_snapshot is not None:
            return self._last_snapshot
        if self._job_history:
            return Snapshot(
                timestamp=self._last_success_ts or time.time(),
                host=self.service.config.ssh.host,
                user=self.service.config.ssh.user,
            )
        return None

    def _relayout_overview(self) -> None:
        if not hasattr(self, "overview_grid"):
            return
        narrow = self.width() < 1060
        if narrow == self._overview_narrow:
            return
        self._overview_narrow = narrow
        self.overview_grid.removeWidget(self.overview_left)
        self.overview_grid.removeWidget(self.overview_right)
        if narrow:
            self.overview_grid.addWidget(self.overview_left, 0, 0)
            self.overview_grid.addWidget(self.overview_right, 1, 0)
            self.overview_grid.setColumnStretch(0, 1)
            self.overview_grid.setColumnStretch(1, 0)
        else:
            self.overview_grid.addWidget(self.overview_left, 0, 0)
            self.overview_grid.addWidget(self.overview_right, 0, 1)
            self.overview_grid.setColumnStretch(0, 3)
            self.overview_grid.setColumnStretch(1, 2)
        self.overview_grid.invalidate()

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
                continue
            child = item.layout()
            if child is not None:
                MonitorWindow._clear_layout(child)

    def _overview_empty(self, layout, title: str, hint: str) -> None:
        box = QVBoxLayout()
        box.setContentsMargins(10, 10, 10, 8)
        box.setSpacing(2)
        title_label = QLabel(title)
        title_label.setStyleSheet(
            f"color: {TEXT_SECOND}; font-size: 9.5pt; font-weight: 500;"
        )
        box.addWidget(title_label)
        hint_label = QLabel(hint)
        hint_label.setObjectName("inlineNote")
        hint_label.setWordWrap(True)
        box.addWidget(hint_label)
        layout.addLayout(box)

    def _render_overview(self) -> None:
        if not hasattr(self, "overview_running_body"):
            return
        snapshot = self._last_snapshot
        live: list[Job] = []
        history: list[Job] = []
        if snapshot is not None:
            live, history = self._merged_jobs(snapshot)
        else:
            history = list(self._job_history)
        running = snapshot.running_jobs if snapshot is not None else []
        pending = snapshot.pending_jobs if snapshot is not None else []
        terminal = sorted(
            [job for job in live + history if job.is_terminal],
            key=self._terminal_key,
        )
        recent = list(reversed(terminal))[:4]
        failed = [
            job for job in terminal if job.state_normalized != "COMPLETED"
        ]
        gpus = snapshot.gpus if snapshot is not None else []
        nodes = snapshot.nodes if snapshot is not None else []
        allocation_known = any(gpu.allocated is not None for gpu in gpus)
        allocated = sum(1 for gpu in gpus if gpu.allocated is True)
        free = sum(
            1 for gpu in gpus if not gpu.processes and gpu.allocated is False
        )

        if snapshot is not None:
            self._stat_tiles["running"].set_value(
                str(len(running)), "Slurm 状态运行中"
            )
            self._stat_tiles["pending"].set_value(
                str(len(pending)), "等待资源分配"
            )
            self._stat_tiles["terminal"].set_value(
                str(len(terminal)), "本机最近记录"
            )
            self._stat_tiles["failed"].set_value(
                str(len(failed)), "失败 / 超时 / 取消"
            )
            if gpus:
                value = f"{allocated} / {len(gpus)}" if allocation_known else f"— / {len(gpus)}"
                if allocation_known:
                    hint = f"共 {len(gpus)} 张 · {free} 空闲"
                else:
                    hint = "Slurm 未报告逐卡分配"
                self._stat_tiles["gpu"].set_value(value, hint)
            elif nodes:
                total = sum(node.gpu_total for node in nodes)
                known = bool(nodes) and all(
                    node.allocation_known for node in nodes if node.gpu_total
                )
                used = sum(node.gpu_used for node in nodes)
                value = f"{used} / {total}" if known and total else f"— / {total}"
                hint = "来自节点表" if total else "节点未报告 GPU"
                self._stat_tiles["gpu"].set_value(value, hint)
            else:
                self._stat_tiles["gpu"].set_value("—", "此主机不可见 GPU")
        else:
            unavailable = "未连接" if self._last_error else "正在采集"
            self._stat_tiles["running"].set_value("—", unavailable)
            self._stat_tiles["pending"].set_value("—", unavailable)
            if history:
                self._stat_tiles["terminal"].set_value(
                    str(len(terminal)), "本机历史记录"
                )
                self._stat_tiles["failed"].set_value(
                    str(len(failed)), "本机历史记录"
                )
            else:
                self._stat_tiles["terminal"].set_value("—", "尚未采集")
                self._stat_tiles["failed"].set_value("—", "尚未采集")
            self._stat_tiles["gpu"].set_value("—", "尚未采集")

        self._clear_layout(self.overview_running_body)
        self._overview_rows = []
        self.overview_running_count.setText(
            f"{len(running)} 个" if snapshot is not None else ""
        )
        if snapshot is None:
            self._overview_empty(
                self.overview_running_body,
                "尚未采集运行任务",
                "连接成功后会自动刷新；本机历史任务仍在“我的任务”中。",
            )
        elif not running:
            self._overview_empty(
                self.overview_running_body,
                "当前没有运行中的任务",
                "用 sbatch 或 srun 提交后会自动出现在这里。",
            )
        else:
            for job in running[:5]:
                row = OverviewJobRow(job)
                row.activated.connect(self._focus_job)
                self._overview_rows.append(row)
                self.overview_running_body.addWidget(row)
            if len(running) > 5:
                more = QLabel(f"还有 {len(running) - 5} 个运行中的任务")
                more.setObjectName("inlineNote")
                more.setContentsMargins(10, 4, 0, 0)
                self.overview_running_body.addWidget(more)
        self.overview_running_body.addStretch(1)

        self._clear_layout(self.overview_pending_body)
        self.overview_pending_count.setText(
            f"{len(pending)} 个" if snapshot is not None else ""
        )
        if snapshot is None:
            self._overview_empty(
                self.overview_pending_body,
                "尚未采集排队任务",
                "连接成功后会自动刷新。",
            )
        elif not pending:
            self._overview_empty(
                self.overview_pending_body,
                "当前没有排队中的任务",
                "提交任务后，这里会显示等待原因和 Slurm 预计开始时间。",
            )
        else:
            for job in pending[:3]:
                row = OverviewJobRow(job)
                row.activated.connect(self._focus_job)
                self.overview_pending_body.addWidget(row)
            if len(pending) > 3:
                more = QLabel(f"还有 {len(pending) - 3} 个排队中的任务")
                more.setObjectName("inlineNote")
                more.setContentsMargins(10, 4, 0, 0)
                self.overview_pending_body.addWidget(more)
        self.overview_pending_body.addStretch(1)

        self._clear_layout(self.overview_gpu_body)
        notes: list[str] = []
        if self._stale and snapshot is not None:
            notes.append("数据已过期，以下为最后一次成功采集的结果。")
        if gpus:
            self.overview_gpu_summary.setText(
                f"{len(gpus)} 张 · 已分配 {allocated}" if allocation_known else f"{len(gpus)} 张"
            )
            by_node: dict[str, list[Gpu]] = {}
            for gpu in gpus:
                by_node.setdefault(
                    gpu.node or (snapshot.host if snapshot else "") or "unknown", []
                ).append(gpu)
            hot_total = 0
            low_total = 0
            for node_name in sorted(by_node)[:3]:
                items = by_node[node_name]
                node_known = any(gpu.allocated is not None for gpu in items)
                node_allocated = sum(1 for gpu in items if gpu.allocated is True)
                node_free = sum(
                    1
                    for gpu in items
                    if not gpu.processes and gpu.allocated is False
                )
                node_unknown = sum(1 for gpu in items if gpu.allocated is None)
                node_low = sum(
                    1
                    for gpu in items
                    if gpu.allocated is True and gpu.processes and gpu.is_idle
                )
                hot_total += sum(
                    1
                    for gpu in items
                    if gpu.temperature_known and gpu.temperature_c >= 85
                )
                low_total += node_low
                row = GpuNodeSummaryRow(
                    node_name,
                    len(items),
                    node_allocated,
                    node_free,
                    node_low,
                    node_unknown,
                    node_known,
                )
                row.activated.connect(lambda _node: self.show_page("gpu"))
                self.overview_gpu_body.addWidget(row)
            if len(by_node) > 3:
                more = QLabel(f"还有 {len(by_node) - 3} 个节点")
                more.setObjectName("inlineNote")
                more.setContentsMargins(10, 4, 0, 0)
                self.overview_gpu_body.addWidget(more)
            if hot_total:
                notes.append(f"{hot_total} 张卡温度 ≥ 85°C")
            if low_total:
                notes.append(f"{low_total} 张已分配卡利用率偏低")
            if not allocation_known:
                notes.append(
                    "Slurm 未返回逐卡分配，无法判断哪些卡空闲。"
                )
        elif nodes:
            total = sum(node.gpu_total for node in nodes)
            self.overview_gpu_summary.setText(f"{total} 张 · 来自节点表")
            for node in nodes[:3]:
                if not node.gpu_total:
                    continue
                row = GpuNodeSummaryRow(
                    node.name,
                    node.gpu_total,
                    node.gpu_used,
                    node.gpu_free,
                    0,
                    0 if node.allocation_known else node.gpu_total,
                    node.allocation_known,
                )
                row.activated.connect(lambda _node: self.show_page("gpu"))
                self.overview_gpu_body.addWidget(row)
            if not total:
                self._overview_empty(
                    self.overview_gpu_body,
                    "节点未报告 GPU",
                    "scontrol 没有返回 GPU 资源信息。",
                )
        else:
            self.overview_gpu_summary.setText("")
            self._overview_empty(
                self.overview_gpu_body,
                "GPU 数据不可见",
                "登录节点可能看不到 GPU；节点分配仍可在 GPU 页查看。",
            )
        if notes:
            self.overview_gpu_note.setText(" · ".join(notes))
            self.overview_gpu_note.setStyleSheet(
                f"color: {AMBER}; font-size: 8.5pt;"
            )
            self.overview_gpu_note.setVisible(True)
        else:
            self.overview_gpu_note.setVisible(False)
        self.overview_gpu_body.addStretch(1)

        self._clear_layout(self.overview_recent_body)
        self.overview_recent_count.setText(
            f"{len(terminal)} 个" if terminal else ""
        )
        if not recent:
            self._overview_empty(
                self.overview_recent_body,
                "暂无已结束任务",
                "任务完成后会保留最近 8 条记录。",
            )
        else:
            for job in recent:
                row = OverviewRecentRow(job)
                row.activated.connect(self._focus_job)
                self.overview_recent_body.addWidget(row)
        self.overview_recent_body.addStretch(1)

    # ---------------------------------------------------------------- events
    def _reload_events(self) -> None:
        try:
            records = self.service.recent_events(200)
        except Exception:  # noqa: BLE001 - events must never break the window
            records = []
        self._event_records = records
        self._render_events()

    @staticmethod
    def _day_label(stamp: float) -> str:
        day = time.strftime("%Y-%m-%d", time.localtime(stamp))
        today = time.strftime("%Y-%m-%d")
        yesterday = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        if day == today:
            return f"今天 · {day}"
        if day == yesterday:
            return f"昨天 · {day}"
        return time.strftime("%m 月 %d 日", time.localtime(stamp))

    @staticmethod
    def _event_tone(event: dict) -> str:
        """Status tone for the dot in front of an event title."""
        title = str(event.get("title") or "")
        if any(word in title for word in ("失败", "超时", "OOM", "故障")):
            return RED
        if any(word in title for word in ("取消", "抢占", "未在计算")):
            return AMBER
        if "完成" in title:
            return GREEN
        if "开始" in title:
            return ACCENT
        return SLATE

    def _render_events(self) -> None:
        records = self._event_records
        self.event_count_label.setText(f"{len(records)} 条" if records else "")
        if not records:
            self.event_view.setHtml(
                f"""<div style="margin-top:70px; text-align:center;
                color:{TEXT_SECOND}; font-size:12pt; font-weight:600;">暂无事件</div>
                <div style="margin-top:6px; text-align:center; color:{MUTED};
                font-size:9.5pt;">任务开始、完成、失败或显卡空转时会出现在这里。</div>"""
            )
            return

        groups: list[tuple[str, list[dict]]] = []
        for event in records:
            stamp = float(event.get("ts") or 0.0)
            day = time.strftime("%Y-%m-%d", time.localtime(stamp))
            if not groups or groups[-1][0] != day:
                groups.append((day, []))
            groups[-1][1].append(event)

        parts = [
            f"<div style=\"font-family:'Microsoft YaHei UI'; font-size:10pt; color:{TEXT};\">"
        ]
        for index, (_, events) in enumerate(groups):
            stamp = float(events[0].get("ts") or 0.0)
            if index:
                # Small explicit spacer: Qt ignores margins on some table blocks.
                parts.append("<p style=\"margin:16px 0 0 0; font-size:2pt;\">&nbsp;</p>")
            parts.append(
                f"""<table width="100%" cellspacing="0" cellpadding="8">
                <tr>
                <td bgcolor="{ACCENT_SOFT}">
                <span style="color:{ACCENT_DARK}; font-size:10.5pt; font-weight:600;">
                {html.escape(self._day_label(stamp))}</span>
                </td>
                <td bgcolor="{ACCENT_SOFT}" align="right">
                <span style="color:{MUTED}; font-size:9pt;">{len(events)} 条</span>
                </td>
                </tr></table>"""
            )
            for event in events:
                event_stamp = float(event.get("ts") or 0.0)
                title = html.escape(str(event.get("title") or ""))
                body = str(event.get("body") or "")
                body = html.escape(body[:600]).replace("\n", "<br>")
                clock = time.strftime("%H:%M", time.localtime(event_stamp))
                parts.append(
                    f"""<div style="margin:14px 2px 0 2px;">
                    <span style="color:{self._event_tone(event)}; font-size:9pt;">●</span>
                    <span style="color:{MUTED}; font-size:9pt;
                    font-family:'Cascadia Mono','Consolas',monospace;">&nbsp;&nbsp;{clock}</span>
                    <span style="color:{TEXT}; font-size:11pt; font-weight:600;">
                    &nbsp;&nbsp;{title}</span>
                    <div style="color:{TEXT_SECOND}; font-size:10pt; margin:5px 0 0 18px;
                    line-height:155%;">{body}</div></div>"""
                )
        parts.append("</div>")
        self.event_view.setHtml("".join(parts))

    def _size_node_table(self) -> None:
        rows = max(1, self.node_table.rowCount())
        # Header + rows + frame and a little room for a horizontal scrollbar
        # on narrow windows.
        height = 36 + rows * 48 + 18
        self.node_table.setFixedHeight(min(332, max(128, height)))

    def _on_filter_changed(self, _index: int) -> None:
        self._job_filter = str(self.filter_combo.currentData() or "all")
        snapshot = self._jobs_snapshot()
        if snapshot is not None:
            self._fill_jobs(snapshot, preserve_scroll=False)

    def _on_sort_changed(self, _index: int) -> None:
        self._job_sort = str(self.job_sort_combo.currentData() or "job_id")
        snapshot = self._jobs_snapshot()
        if snapshot is not None:
            self._fill_jobs(snapshot, preserve_scroll=False)

    def _on_search_changed(self, text: str) -> None:
        self._search_text = text.strip().lower()
        snapshot = self._jobs_snapshot()
        if snapshot is not None:
            self._fill_jobs(snapshot, preserve_scroll=False)

    def set_job_filter(self, key: str) -> None:
        index = self.filter_combo.findData(key)
        if index >= 0:
            self.filter_combo.setCurrentIndex(index)

    def set_search_text(self, text: str) -> None:
        self.search_edit.setText(text)

    def _job_matches(self, job: Job) -> bool:
        state = job.state_normalized
        if self._job_filter == "running" and not job.is_running:
            return False
        if self._job_filter == "pending" and not job.is_pending:
            return False
        if self._job_filter == "completed" and state != "COMPLETED":
            return False
        if self._job_filter == "failed" and not (job.is_terminal and state != "COMPLETED"):
            return False
        if self._job_filter == "terminal" and not job.is_terminal:
            return False
        if self._search_text:
            haystack = f"{job.job_id} {job.display_name}".lower()
            if self._search_text not in haystack:
                return False
        return True

    def _job_id_key(self, job: Job):
        try:
            return (0, int(job.job_id))
        except ValueError:
            return (1, job.job_id)

    def _sort_jobs(self, jobs: list[Job]) -> list[Job]:
        """Stable within-group ordering; progress ticks never change it."""
        if self._job_sort == "recent":
            def recent_key(job: Job):
                if job.is_pending:
                    epoch = job.submit_epoch
                elif job.is_terminal:
                    epoch = job.end_epoch or job.start_epoch or job.submit_epoch
                else:
                    epoch = job.start_epoch or job.submit_epoch
                return (epoch or 0.0, self._job_id_key(job))

            return sorted(jobs, key=recent_key, reverse=True)
        ordered = sorted(jobs, key=self._job_id_key)
        if self._job_sort == "job_id_desc":
            ordered.reverse()
        return ordered

    def _fill_jobs(self, snapshot: Snapshot, *, preserve_scroll: bool = True) -> None:
        selected = self._selected_job_id()
        restored = False
        if not selected and self._restore_selected_job:
            selected = self._restore_selected_job
            restored = True
        self._restore_selected_job = ""
        scroll = self.job_table.verticalScrollBar().value()
        panel_open = not self.job_panel.isHidden()

        live, history = self._merged_jobs(snapshot)
        self._job_by_id = {job.job_id: job for job in history}
        self._job_by_id.update({job.job_id: job for job in live})

        terminal = sorted(
            [job for job in live + history if job.is_terminal],
            key=self._terminal_key,
        )[-8:]
        groups: list[tuple[str, str, list[Job]]] = [
            ("运行中", "运行中", self._sort_jobs([job for job in live if job.is_running])),
            ("排队中", "排队中", self._sort_jobs([job for job in live if job.is_pending])),
            ("已结束", "最近结束", self._sort_jobs(terminal)),
        ]
        groups = [(title, label, [job for job in jobs if self._job_matches(job)]) for title, label, jobs in groups]
        groups = [group for group in groups if group[2]]
        shown = sum(len(jobs) for _title, _label, jobs in groups)
        total = len(live) + len(history)
        if self._search_text or self._job_filter != "all":
            self.job_count_label.setText(f"显示 {shown} / {total} 个任务")
        elif history:
            if self._last_snapshot is None:
                self.job_count_label.setText(
                    f"未连接 · {len(history)} 条本机历史"
                )
            else:
                self.job_count_label.setText(
                    f"{len(live)} 个任务 · {len(history)} 条本机历史"
                )
        else:
            self.job_count_label.setText(f"{len(live)} 个任务")

        if not live and not history:
            self._job_layout = []
            self.job_table.blockSignals(True)
            self.job_table.clearSpans()
            self.job_table.setRowCount(0)
            self.job_table.blockSignals(False)
            self._hide_job_panel()
            self.detail_button.setEnabled(False)
            if self._search_text or self._job_filter != "all":
                self.job_stack.setCurrentWidget(self.job_splitter)
                self._empty_row(self.job_table, "没有符合筛选条件的任务。")
            else:
                self.job_empty_title.setText("暂无任务")
                self.job_empty_hint.setText("用 sbatch 或 srun 提交后会自动出现。")
                self.job_stack.setCurrentWidget(self.job_empty)
            return
        if not groups:
            self._job_layout = []
            self.job_table.blockSignals(True)
            self.job_table.clearSpans()
            self.job_table.setRowCount(0)
            self.job_table.blockSignals(False)
            self._hide_job_panel()
            self.detail_button.setEnabled(False)
            self.job_stack.setCurrentWidget(self.job_splitter)
            self._empty_row(self.job_table, "没有符合筛选条件的任务。清空搜索或切换筛选试试。")
            return

        layout: list[tuple[str, str, object]] = []
        for _title, label, jobs in groups:
            layout.append(("group", label, f"{label}（{len(jobs)}）"))
            for job in jobs:
                layout.append(("job", job.job_id, job))
        signature = [(kind, key) for kind, key, _payload in layout]
        visible_ids = {key for kind, key, _payload in layout if kind == "job"}

        job_stack_changed = self.job_stack.currentWidget() is not self.job_splitter
        if (
            not job_stack_changed
            and signature == self._job_layout
            and self.job_table.rowCount() == len(layout)
        ):
            self._update_job_rows(layout)
            if selected and selected in visible_ids:
                job = self._job_by_id[selected]
                if not self.job_panel.isHidden():
                    self.job_panel.show_job(job)
                self.detail_button.setEnabled(True)
            return

        table = self.job_table
        table.blockSignals(True)
        table.clearSpans()
        table.setRowCount(0)
        for kind, _key, payload in layout:
            if kind == "group":
                tip = "已结束任务最多显示最近 8 条" if str(payload).startswith("最近结束") else ""
                self._add_group_row(table, str(payload), tip)
            else:
                self._add_job_row(payload)
        self.job_stack.setCurrentWidget(self.job_splitter)
        self._job_layout = signature

        if selected and selected in visible_ids:
            self._restore_selection(table, selected, 0)
            table.blockSignals(False)
            self.job_panel.show_job(self._job_by_id[selected])
            if (panel_open or restored) and self.width() >= 1080:
                self._show_job_panel()
            elif self.job_panel.isHidden():
                self._apply_job_column_visibility()
            self.detail_button.setEnabled(True)
        else:
            table.blockSignals(False)
            self._hide_job_panel()
            self.detail_button.setEnabled(False)

        if preserve_scroll:
            bar = table.verticalScrollBar()
            bar.setValue(min(scroll, bar.maximum()))

    def _update_job_rows(self, layout: list[tuple[str, str, object]]) -> None:
        for row, (kind, _key, payload) in enumerate(layout):
            if kind == "group":
                item = self.job_table.item(row, 0)
                if item is not None and item.text() != str(payload):
                    item.setText(str(payload))
            else:
                self._update_job_row(row, payload)

    def _add_group_row(self, table: QTableWidget, text: str, tooltip: str = "") -> None:
        row = table.rowCount()
        table.insertRow(row)
        item = _item(text)
        item.setBackground(QColor(SURFACE_HOVER))
        item.setForeground(QColor(TEXT_SECOND))
        item.setToolTip(tooltip)
        font = item.font()
        font.setPointSizeF(8.5)
        font.setWeight(QFont.Weight.DemiBold)
        item.setFont(font)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        table.setSpan(row, 0, 1, table.columnCount())
        table.setItem(row, 0, item)
        table.setRowHeight(row, 32)

    def _add_job_row(self, job: Job) -> None:
        table = self.job_table
        row = table.rowCount()
        table.insertRow(row)
        self._update_job_row(row, job)
        table.setRowHeight(row, 48)

    def _update_job_row(self, row: int, job: Job) -> None:
        table = self.job_table
        state = job.state_normalized

        name_item = table.item(row, 0) or _item("")
        name_item.setText(job.display_name)
        name_font = name_item.font()
        name_font.setPointSizeF(9.5)
        name_font.setWeight(QFont.Weight.Medium)
        name_item.setFont(name_font)
        name_item.setForeground(QColor(TEXT))
        name_item.setData(Qt.UserRole, job.job_id)
        name_item.setToolTip(job.display_name)
        table.setItem(row, 0, name_item)

        id_item = table.item(row, 1) or _item("")
        id_item.setText(job.job_id)
        id_item.setFont(mono_font(9.0))
        id_item.setForeground(QColor(TEXT_SECOND))
        table.setItem(row, 1, id_item)

        state_item = table.item(row, 2) or _item("")
        state_item.setText(_state_text(job))
        state_item.setForeground(QColor(_state_color(state)))
        state_font = state_item.font()
        state_font.setPointSizeF(9.0)
        state_font.setWeight(QFont.Weight.DemiBold)
        state_item.setFont(state_font)
        state_item.setToolTip(f"{job.state or state} · Job {job.job_id}")
        table.setItem(row, 2, state_item)

        if job.has_progress:
            fraction = min(1.0, max(0.0, job.progress_fraction or 0.0))
            progress_text = f"{fraction * 100:.0f}%"
            progress_tip = job.progress_text or progress_text
            mode = "bar"
        elif job.is_pending:
            fraction = None
            progress_text = "等待开始"
            progress_tip = "任务排队中，尚未产生日志进度。"
            mode = "text"
        elif job.is_terminal:
            fraction = None
            progress_text = "已结束"
            progress_tip = "任务已结束，不再显示进度。"
            mode = "text"
        else:
            fraction = None
            progress_text = "暂无可解析进度"
            progress_tip = "日志中暂无可解析的进度（tqdm / Epoch x/y / step x/y）。"
            mode = "text"

        current = table.cellWidget(row, 3)
        if isinstance(current, _ProgressCell) and current.mode == mode:
            current.set_value(fraction, progress_text)
        else:
            table.setCellWidget(row, 3, _ProgressCell(fraction, progress_text))
        progress_item = table.item(row, 3) or _item("")
        progress_item.setToolTip(progress_tip)
        table.setItem(row, 3, progress_item)

        eta_value, eta_source, eta_tone = _eta_parts(job)
        eta_tip = _eta_explanation_cn(job)
        eta_cell = table.cellWidget(row, 4)
        if isinstance(eta_cell, _EtaCell):
            eta_cell.set_state(eta_value, eta_source, eta_tone)
        else:
            eta_cell = _EtaCell(eta_value, eta_source, eta_tone)
            table.setCellWidget(row, 4, eta_cell)
        eta_cell.setToolTip(eta_tip)
        eta_item = table.item(row, 4) or _item("")
        eta_item.setToolTip(eta_tip)
        table.setItem(row, 4, eta_item)

        duration = table.item(row, 5) or _item("")
        duration.setText(_duration_cn(job.elapsed_seconds))
        duration.setTextAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        duration.setForeground(QColor(TEXT_SECOND))
        table.setItem(row, 5, duration)

        node_primary = job.node_list or "—"
        node_secondary = _job_gres_label(job.gres or "")
        node_tip = f"节点: {job.node_list or '—'}\nGPU/GRES: {job.gres or '—'}"
        node_cell = table.cellWidget(row, 6)
        if isinstance(node_cell, _TwoLineCell):
            node_cell.set_texts(node_primary, node_secondary)
        else:
            node_cell = _TwoLineCell(node_primary, node_secondary)
            table.setCellWidget(row, 6, node_cell)
        node_cell.setToolTip(node_tip)
        node_item = table.item(row, 6) or _item("")
        node_item.setToolTip(node_tip)
        table.setItem(row, 6, node_item)

    def _on_job_selected(self) -> None:
        if hasattr(self, "detail_button"):
            self.detail_button.setEnabled(bool(self._selected_job_id()))
        if not self.job_table.selectedItems():
            self._hide_job_panel()
            return
        job_id = self._selected_job_id()
        job = self._job_by_id.get(job_id)
        if job is None:
            self._hide_job_panel()
            return
        if self.width() < 1080:
            self._hide_job_panel()
            return
        self.job_panel.show_job(job)
        self._show_job_panel()

    def _show_job_panel(self) -> None:
        if not self.job_panel.isHidden():
            return
        if self.width() < 1080:
            return
        self.job_panel.setVisible(True)
        self._apply_job_column_visibility()
        if self._pending_splitter_state is not None:
            self.job_splitter.restoreState(self._pending_splitter_state)
            self._pending_splitter_state = None
            return
        total = self.job_splitter.width() or max(900, self.width() - 80)
        panel_width = min(340, max(280, total // 3))
        self.job_splitter.setSizes([max(520, total - panel_width), panel_width])

    def _hide_job_panel(self) -> None:
        if not self.job_panel.isHidden():
            self.job_panel.setVisible(False)
        self._apply_job_column_visibility()

    def _apply_job_column_visibility(self) -> None:
        compact = self.width() < 940 or not self.job_panel.isHidden()
        for column in (5, 6):
            self.job_table.setColumnHidden(column, compact)

    def _on_job_double_clicked(self, item: QTableWidgetItem) -> None:
        job_item = self.job_table.item(item.row(), 0)
        if job_item is None:
            return
        job_id = str(job_item.data(Qt.UserRole) or "")
        if job_id:
            self._open_detail(job_id)

    def _selected_job_id(self) -> str:
        row = self.job_table.currentRow()
        if row < 0:
            return ""
        item = self.job_table.item(row, 0)
        return str(item.data(Qt.UserRole) or "") if item else ""

    def _open_detail(self, job_id: str | None = None) -> None:
        job = self._job_by_id.get(job_id or self._selected_job_id())
        if job is None:
            return
        JobDetailDialog(self.service, job, self).exec()

    # ----------------------------------------------------------------- GPUs
    def _clear_gpu_groups(self) -> None:
        self.gpu_cards = []
        self._gpu_grids = []
        while self.gpu_groups_layout.count():
            item = self.gpu_groups_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
                continue
            child = item.layout()
            if child is not None:
                self._clear_layout(child)

    def _gpu_placeholder(self, title: str, hint: str) -> None:
        """Quiet notice used by loading, error and no-GPU states."""
        card = QFrame()
        card.setObjectName("emptySurface")
        card.setFixedWidth(560)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(32, 26, 32, 26)
        card_layout.setSpacing(6)
        title_label = QLabel(title)
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setObjectName("emptyTitle")
        card_layout.addWidget(title_label)
        hint_label = QLabel(hint)
        hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_label.setWordWrap(True)
        hint_label.setObjectName("emptyHint")
        hint_label.setMinimumHeight(
            max(38, hint_label.heightForWidth(560 - 64))
        )
        card_layout.addWidget(hint_label)
        self.gpu_groups_layout.addWidget(
            card, 0, Qt.AlignmentFlag.AlignHCenter
        )

    def _fill_gpus(self, snapshot: Snapshot) -> None:
        self._clear_gpu_groups()
        if not snapshot.gpus:
            self._gpu_placeholder(
                "此主机不可见 GPU",
                "如果这是登录节点，下方“节点分配”仍然显示 Slurm 分配；"
                "也可以把 ssh.host 指向一台能执行 nvidia-smi 的 GPU 节点。",
            )
            return

        jobs = {job.job_id: job for job in snapshot.my_jobs + snapshot.all_jobs}
        by_node: dict[str, list[Gpu]] = {}
        for gpu in snapshot.gpus:
            by_node.setdefault(gpu.node or snapshot.host or "unknown", []).append(gpu)

        for node in sorted(by_node):
            gpus = sorted(by_node[node], key=lambda item: item.index)
            group = QWidget()
            group_layout = QVBoxLayout(group)
            group_layout.setContentsMargins(0, 0, 0, 0)
            group_layout.setSpacing(10)

            allocated = sum(1 for gpu in gpus if gpu.allocated is True)
            free = sum(
                1 for gpu in gpus if not gpu.processes and gpu.allocated is False
            )
            unknown = sum(
                1
                for gpu in gpus
                if gpu.allocated is None or not gpu.utilization_known
            )
            heading = QHBoxLayout()
            heading.setSpacing(10)
            node_label = QLabel(node)
            node_label.setStyleSheet(
                f"color: {TEXT}; font-size: 12pt; font-weight: 600;"
            )
            heading.addWidget(node_label)
            summary_parts = [f"{len(gpus)} 张", f"已分配 {allocated}", f"空闲 {free}"]
            if unknown:
                summary_parts.append(f"未知 {unknown}")
            summary = QLabel(" · ".join(summary_parts))
            summary.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
            heading.addWidget(summary)
            heading.addStretch(1)
            group_layout.addLayout(heading)
            group_layout.addWidget(_divider())

            grid_host = QWidget()
            grid = QGridLayout(grid_host)
            grid.setContentsMargins(0, 2, 0, 0)
            grid.setSpacing(12)
            cards: list[GpuCard] = []
            for gpu in gpus:
                process = gpu.processes[0] if gpu.processes else None
                job = jobs.get(process.job_id) if process and process.job_id else None
                card = GpuCard(
                    gpu,
                    snapshot.host,
                    job,
                    idle_count=self.service.gpu_idle_count(gpu.node, gpu.index),
                    idle_samples=self.service.config.monitor.idle_samples,
                    stale=self._stale,
                )
                cards.append(card)
                self.gpu_cards.append(card)
            group_layout.addWidget(grid_host)
            self.gpu_groups_layout.addWidget(group)
            self._gpu_grids.append((grid, cards))

        self.gpu_groups_layout.addStretch(1)
        self._relayout_gpu_grids()
        # The scroll viewport only reaches its final width after Qt's layout
        # pass; relayout once more so cards use the full window width.
        QTimer.singleShot(0, self._relayout_gpu_grids)

    def _relayout_gpu_grids(self) -> None:
        if not self._gpu_grids:
            return
        # Use the stable window width: a hidden page reports a small viewport
        # width, which used to leave the cards stuck in two columns.
        width = max(420, self.width() - 56)
        columns = max(1, min(4, (width - 20) // 272))
        card_width = max(
            250, min(440, (width - 20 - (columns - 1) * 12) // columns)
        )
        for grid, cards in self._gpu_grids:
            while grid.count():
                grid.takeAt(0)
            for index, card in enumerate(cards):
                card.setMaximumWidth(card_width)
                grid.addWidget(card, index // columns, index % columns)
            for column in range(4):
                grid.setColumnStretch(column, 1 if column < columns else 0)

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        width = self.width()
        if hasattr(self, "refresh_label"):
            self.refresh_label.setVisible(width >= 940)
        if hasattr(self, "_toolbar_divider_right"):
            self._toolbar_divider_right.setVisible(width >= 940)
        if hasattr(self, "job_panel") and width < 1080:
            self._hide_job_panel()
        if hasattr(self, "job_table"):
            self._apply_job_column_visibility()
        self._relayout_overview()
        self._relayout_gpu_grids()

    # ---------------------------------------------------------------- nodes
    def _fill_nodes(self, snapshot: Snapshot) -> None:
        self.node_table.clearSpans()
        self.node_table.setRowCount(0)
        self.node_count_label.setText(
            f"{len(snapshot.nodes)} 个节点" if snapshot.nodes else ""
        )
        if not snapshot.nodes:
            self._empty_row(
                self.node_table,
                "没有 scontrol 节点信息。请确认 squeue / scontrol 可用。",
            )
            self._size_node_table()
            return
        for node in snapshot.nodes:
            row = self.node_table.rowCount()
            self.node_table.insertRow(row)
            name = _item(node.name)
            font = name.font()
            font.setPointSizeF(9.5)
            font.setWeight(QFont.Weight.Medium)
            name.setFont(font)
            self.node_table.setItem(row, 0, name)

            state_item = _item(_node_state_label(node.state))
            state_item.setForeground(QColor(_node_state_color(node.state)))
            state_font = state_item.font()
            state_font.setPointSizeF(9.0)
            state_font.setWeight(QFont.Weight.DemiBold)
            state_item.setFont(state_font)
            self.node_table.setItem(row, 1, state_item)

            if node.gpu_total and node.gpu_count_known:
                gpu_fraction = node.gpu_used / node.gpu_total
                gpu_cell = _ProgressCell(
                    gpu_fraction,
                    f"{node.gpu_used} / {node.gpu_total}",
                    ACCENT,
                    value_width=52,
                )
                tooltip = f"Slurm 已分配 GPU: {node.gpu_used} / {node.gpu_total}"
                if not node.allocation_known and node.gpu_used:
                    tooltip += "\n具体卡号未报告，无法对应到单张 GPU"
                gpu_cell.setToolTip(tooltip)
                self.node_table.setCellWidget(row, 2, gpu_cell)
            elif node.gpu_total:
                unknown = _ProgressCell(None, "分配未知")
                unknown.setToolTip(
                    "scontrol 未报告可用的 GresUsed / AllocTRES GPU 数量，"
                    "因此无法判断已分配几卡、哪几张卡空闲。"
                )
                self.node_table.setCellWidget(row, 2, unknown)
            else:
                self.node_table.setCellWidget(row, 2, _ProgressCell(None, "无 GPU"))

            free_item = _item(
                str(node.gpu_free) if node.gpu_count_known else "—"
            )
            free_item.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            free_item.setForeground(QColor(TEXT_SECOND))
            self.node_table.setItem(row, 3, free_item)

            if node.cpu_total:
                cpu_fraction = node.cpu_alloc / node.cpu_total
                self.node_table.setCellWidget(
                    row,
                    4,
                    _ProgressCell(
                        cpu_fraction,
                        f"{node.cpu_alloc} / {node.cpu_total}",
                        _bar_color(cpu_fraction),
                        value_width=62,
                    ),
                )
            else:
                self.node_table.setCellWidget(row, 4, _ProgressCell(None, "—"))

            if node.mem_total_mib:
                mem_fraction = node.mem_alloc_mib / node.mem_total_mib
                mem_cell = _ProgressCell(
                    mem_fraction,
                    _memory_pair(node.mem_alloc_mib, node.mem_total_mib),
                    _bar_color(mem_fraction),
                    value_width=116,
                )
                self.node_table.setCellWidget(row, 5, mem_cell)
            else:
                self.node_table.setCellWidget(row, 5, _ProgressCell(None, "—"))

            gres_item = _item(_friendly_gres(node.gres_used_raw))
            if _friendly_gres(node.gres_used_raw) == "—":
                gres_item.setToolTip(
                    "scontrol 未报告 GresUsed；Slurm 没有提供逐卡分配信息。"
                )
            self.node_table.setItem(row, 6, gres_item)
            self.node_table.setRowHeight(row, 48)
        self._size_node_table()

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _empty_row(table: QTableWidget, text: str) -> None:
        table.clearSpans()
        table.setRowCount(1)
        table.setSpan(0, 0, 1, table.columnCount())
        item = _item(text)
        item.setForeground(QColor(MUTED))
        table.setItem(0, 0, item)

    @staticmethod
    def _selected_key(table: QTableWidget, column: int) -> str:
        row = table.currentRow()
        if row < 0:
            return ""
        item = table.item(row, column)
        return str(item.data(Qt.UserRole) or "") if item else ""

    @staticmethod
    def _restore_selection(table: QTableWidget, key: str, column: int) -> None:
        if not key:
            return
        for row in range(table.rowCount()):
            item = table.item(row, column)
            if item and str(item.data(Qt.UserRole) or "") == key:
                table.selectRow(row)
                return

    def prepare_quit(self) -> None:
        self._allow_close = True

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._save_ui_state()
        if self._allow_close:
            event.accept()
            return
        event.ignore()
        if _ui_state_enabled():
            settings = _ui_settings()
            if not settings.value("ui/close_hint_shown", False, type=bool):
                box = QMessageBox(self)
                box.setWindowTitle("slurm-pulse")
                box.setIcon(QMessageBox.Icon.Information)
                box.setText("slurm-pulse 仍在系统托盘中运行")
                lookback = self.service.config.monitor.lookback_hours
                box.setInformativeText(
                    "关闭窗口不会停止监控；任务完成时仍会通知。\n"
                    "要完全退出，请使用托盘菜单中的“退出”。\n\n"
                    "程序退出或电脑休眠期间不会采集；恢复后会通过 sacct "
                    f"补采最近 {lookback} 小时内结束的任务，更早的终态无法补推。"
                )
                box.setStandardButtons(QMessageBox.StandardButton.Ok)
                box.button(QMessageBox.StandardButton.Ok).setText("留在托盘")
                dont_show = QCheckBox("不再提示")
                box.setCheckBox(dont_show)
                box.exec()
                if dont_show.isChecked():
                    settings.setValue("ui/close_hint_shown", True)
                    settings.sync()
        self.hide()
        self.hidden.emit()


def _node_state_color(state: str) -> str:
    text = (state or "").upper()
    if text.startswith(("DOWN", "DRAIN", "FAIL", "NOT_RESPONDING")):
        return RED
    if text.startswith("IDLE"):
        return GREEN
    if text.startswith(("MIXED", "ALLOCATED", "COMPLETING")):
        return ACCENT
    return TEXT_SECOND


class JobDetailDialog(QDialog):
    """Task metadata, log tail, local events and the ETA rationale."""

    def __init__(self, service: MonitorService, job: Job, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = service
        self.job = job
        self.setWindowTitle(f"任务详情 · {job.display_name} ({job.job_id})")
        self.resize(940, 660)
        self.setStyleSheet(_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(12)

        title_row = QHBoxLayout()
        title_col = QVBoxLayout()
        title_col.setSpacing(1)
        eyebrow = QLabel("任务详情")
        eyebrow.setObjectName("pageHint")
        title_col.addWidget(eyebrow)
        title = QLabel(job.display_name)
        title.setStyleSheet(f"font-size: 16pt; font-weight: 600; color: {TEXT};")
        title.setWordWrap(True)
        title_col.addWidget(title)
        meta_line = [f"Job {job.job_id}"]
        if job.user:
            meta_line.append(job.user)
        if job.partition:
            meta_line.append(job.partition)
        subtitle = QLabel("  ".join(meta_line))
        subtitle.setObjectName("sideMeta")
        title_col.addWidget(subtitle)
        title_row.addLayout(title_col, 1)
        state = QLabel(_state_text(job))
        state.setStyleSheet(
            f"color: {_state_color(job.state_normalized)}; font-size: 9.5pt; font-weight: 600;"
        )
        title_row.addWidget(state, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(title_row)

        meta = QFrame()
        meta.setObjectName("summaryBar")
        meta_layout = QGridLayout(meta)
        meta_layout.setContentsMargins(16, 12, 16, 12)
        meta_layout.setHorizontalSpacing(24)
        meta_layout.setVerticalSpacing(10)
        values = [
            ("节点", job.node_list or "—"),
            ("GPU / GRES", _job_gres_label(job.gres or "") or "—"),
            ("已运行", _duration_cn(job.elapsed_seconds)),
            ("最近进度变化", (
                f"{_ago(job.progress_updated_ts)}（{_clock(job.progress_updated_ts)}）"
                if job.progress_updated_ts
                else "—"
            )),
            ("时限", _duration_cn(job.time_limit_seconds)),
            ("开始时间", _friendly_time(job.start_time)),
            ("退出码", job.exit_code or "—"),
            ("日志文件", job.stdout_path or "—"),
        ]
        for index, (label, value) in enumerate(values):
            row, column = divmod(index, 3)
            cell = QVBoxLayout()
            cell.setSpacing(0)
            name = QLabel(label)
            name.setObjectName("factLabel")
            cell.addWidget(name)
            value_label = QLabel(value)
            value_label.setObjectName("factValue")
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            cell.addWidget(value_label)
            meta_layout.addLayout(cell, row, column)
        layout.addWidget(meta)

        eta_box = QFrame()
        eta_box.setObjectName("summaryBar")
        eta_layout = QVBoxLayout(eta_box)
        eta_layout.setContentsMargins(16, 12, 16, 12)
        eta_layout.setSpacing(3)
        eta_value, eta_source, _eta_tone = _eta_parts(job)
        eta_title = QLabel(f"预计剩余  {eta_value}")
        eta_title.setStyleSheet(f"color: {TEXT}; font-size: 10.5pt; font-weight: 600;")
        eta_layout.addWidget(eta_title)
        eta_source_label = QLabel(eta_source)
        eta_source_label.setObjectName("factLabel")
        eta_layout.addWidget(eta_source_label)
        eta_note = QLabel(_eta_explanation_cn(job))
        eta_note.setWordWrap(True)
        eta_note.setObjectName("sideNote")
        eta_layout.addWidget(eta_note)
        if job.progress_updated_ts:
            progress_note = (
                f"进度值最近一次变化于 {_clock(job.progress_updated_ts)}"
                f"（{_ago(job.progress_updated_ts)}）。"
                "长时间未变化可能表示预处理、I/O 等待或任务异常；"
                "仅凭本机日志无法确定是否卡住。"
            )
        else:
            progress_note = (
                "尚未从日志解析到进度变化，仅凭本机日志无法判断任务是否卡住。"
            )
        progress_note_label = QLabel(progress_note)
        progress_note_label.setWordWrap(True)
        progress_note_label.setObjectName("sideNote")
        eta_layout.addWidget(progress_note_label)
        layout.addWidget(eta_box)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        log_layout.setContentsMargins(0, 10, 0, 0)
        log_layout.setSpacing(6)
        self.log_path = QLabel(job.stdout_path or "scontrol 未提供 StdOut 路径")
        self.log_path.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
        self.log_path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        log_layout.addWidget(self.log_path)
        self.log_status = QLabel("")
        self.log_status.setWordWrap(True)
        self.log_status.setStyleSheet(f"color: {AMBER}; font-size: 9.5pt;")
        log_layout.addWidget(self.log_status)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setFont(QFont("Cascadia Mono", 10))
        log_layout.addWidget(self.text, 1)
        self.tabs.addTab(log_tab, "日志尾部")

        events_tab = QWidget()
        events_layout = QVBoxLayout(events_tab)
        events_layout.setContentsMargins(0, 10, 0, 0)
        self.events_text = QPlainTextEdit()
        self.events_text.setReadOnly(True)
        self.events_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.events_text.setStyleSheet(f"QPlainTextEdit {{ color: {TEXT}; font-size: 10pt; }}")
        events_layout.addWidget(self.events_text, 1)
        self.tabs.addTab(events_tab, "状态事件")
        layout.addWidget(self.tabs, 1)

        note = QLabel("日志和事件只在本机显示，不会发送到 Bark；Bark 通知正文不含日志内容。")
        note.setStyleSheet(f"color: {MUTED}; font-size: 9pt;")
        layout.addWidget(note)

        actions = QHBoxLayout()
        actions.addStretch(1)
        refresh = QPushButton("刷新日志")
        refresh.clicked.connect(self.reload)
        close = QPushButton("关闭")
        close.clicked.connect(self.accept)
        actions.addWidget(refresh)
        actions.addWidget(close)
        layout.addLayout(actions)
        self._load_events()
        self.reload()

    def _load_events(self) -> None:
        events = self.service.events_for_job(self.job.job_id)
        if not events:
            self.events_text.setPlainText("本机尚未记录该任务的状态事件。")
            return
        lines = []
        for event in reversed(events):
            stamp = time.strftime("%m-%d %H:%M", time.localtime(event["ts"]))
            lines.append(f"{stamp}   {event['title']}\n{event['body']}\n")
        self.events_text.setPlainText("\n".join(lines))

    def reload(self) -> None:
        self.log_status.setText("")
        if not self.job.stdout_path:
            self.text.setPlainText("scontrol 没有提供 StdOut 路径，无法读取日志。")
            self.log_status.setText("提示：任务可能尚未开始，或提交时没有设置输出文件。")
            return
        if self.job.is_terminal:
            self.log_status.setText("任务已结束；下面显示最后一次可读取的日志尾部。")
        self.text.setPlainText("读取中…")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            text = self.service.fetch_log_text(self.job)
            self.text.setPlainText(text or "(日志为空、文件不存在，或当前用户无权限读取)")
            if not text:
                self.log_status.setText("日志为空或不可读；请检查 StdOut 路径和文件权限。")
        except Exception as exc:  # noqa: BLE001 - shown in the dialog
            self.text.setPlainText(
                f"读取失败：{exc}\n\n"
                "可操作：确认 VPN/SSH 连接正常；任务结束后日志文件可能已被清理；"
                "如果文件在共享存储上，请检查当前用户权限。"
            )
            self.log_status.setText("SSH 或文件读取失败，数据可能已过期。")
        finally:
            QApplication.restoreOverrideCursor()


# Kept as a descriptive alias for older imports.
LogDialog = JobDetailDialog


def _probe_ssh(cfg: AppConfig, parent: QWidget | None = None) -> list[tuple[str, bool, str]]:
    """Connect with the given config and return remote environment checks."""
    if not cfg.ssh.password:
        value, _result = load_password_secret(cfg)
        if value:
            cfg.ssh.password = Secret(value)
    callback = None
    if parent is not None:
        callback = lambda host, fingerprint, key_type, path: _confirm_host_key(  # noqa: E731
            parent, host, fingerprint, key_type, path
        )
    ssh = SSHClientWrapper(
        cfg.ssh,
        known_hosts_path=cfg.known_hosts_path,
        host_key_callback=callback,
    )
    try:
        return check_remote_environment(ssh)
    finally:
        ssh.close()


def _confirm_host_key(
    parent: QWidget,
    host: str,
    fingerprint: str,
    key_type: str,
    known_hosts_path: str,
) -> bool:
    box = QMessageBox(parent)
    box.setWindowTitle("确认 SSH 主机密钥")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(f"首次连接到 {host}，需要核对主机密钥。")
    box.setInformativeText(
        f"服务器地址与端口：{host}\n"
        f"密钥类型：{key_type}\n"
        f"SHA256 指纹：{fingerprint}\n\n"
        "请通过独立渠道（集群文档、管理员、已有终端）核对指纹。\n"
        "只有确认一致后才应信任；不要仅因为弹窗出现就点击信任。"
    )
    box.setDetailedText(
        f"信任后会保存到：{known_hosts_path}\n\n"
        "也可以手动执行 ssh-keyscan 并把输出追加到该文件。\n"
        "如果这是已有服务器但指纹发生变化，请先向管理员核实，再删除旧记录后重连。"
    )
    trust = box.addButton("信任并记住", QMessageBox.ButtonRole.AcceptRole)
    cancel = box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is trust


def _check_hint(name: str, detail: str) -> str:
    text = f"{name} {detail}".lower()
    if "主机密钥" in name or "host key" in text:
        return "核对 SHA256 指纹后再信任；密钥变化必须先向管理员核实，并删除旧记录。"
    if "ssh" in text:
        return "检查 VPN/网络、端口、用户名、私钥或已保存的密码。"
    if "nvidia" in text or "gpu" in text:
        return "登录节点可能看不到 GPU；可以把 ssh.host 指向 GPU 节点，或检查 nvidia-smi 是否安装。"
    if "squeue" in text or "scontrol" in text or "slurm version" in text:
        return "确认登录 shell 已加载 Slurm 模块（例如 module load slurm），并且命令在 PATH 中。"
    if "sacct" in text:
        return "sacct 缺失只会影响短任务补采；运行中任务仍可监控。"
    if "log" in text:
        return "检查家目录和日志文件权限；hidepid 或 ACL 可能阻止读取进程信息。"
    if "bark" in text:
        return "检查 Bark key、服务器地址和网络；日志不会发送到 Bark。"
    return "查看上方详细信息，修复后重新测试。"


class ConnectDialog(QDialog):
    """First-run connection dialog: connect -> test capabilities -> notify."""

    def __init__(
        self,
        config: AppConfig,
        parent: QWidget | None = None,
        *,
        allow_demo: bool = False,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.allow_demo = allow_demo
        self.demo_requested = False
        self.session_password = ""
        self.session_bark_key = ""
        self.delete_password_requested = False
        self.setWindowTitle("连接到服务器")
        self.resize(640, 680)
        self.setStyleSheet(_QSS)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 20, 26, 18)
        layout.setSpacing(9)

        title = QLabel("连接到服务器")
        title.setObjectName("dialogTitle")
        layout.addWidget(title)
        hint = QLabel(
            "填写你在 MobaXterm 里使用的 SSH 主机。slurm-pulse 只读取 Slurm 和 GPU 状态，"
            "不会在服务器上安装任何东西，也不会提交或取消任务。"
        )
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        step1 = QLabel("1 · 连接信息")
        step1.setObjectName("stepTitle")
        layout.addWidget(step1)
        form = QFormLayout()
        form.setSpacing(7)
        self.host = QLineEdit(config.ssh.host)
        self.host.setPlaceholderText("例如 10.0.0.12 或 login.hpc.edu.cn")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(config.ssh.port)
        self.user = QLineEdit(config.ssh.user)
        self.user.setPlaceholderText("你的集群用户名")
        self.key_path = QLineEdit(config.ssh.key_path)
        self.key_path.setPlaceholderText("可选，例如 ~/.ssh/id_ed25519")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("可选；默认不保存，仅本次会话使用")
        self.remember_password = QCheckBox("记住密码（保存到系统凭据管理器）")
        self.remember_password.setChecked(False)
        self.add_saved_password_note = QLabel()
        self.add_saved_password_note.setObjectName("dialogHint")
        self.add_saved_password_note.setWordWrap(True)
        password_row = QWidget()
        password_layout = QHBoxLayout(password_row)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.setSpacing(6)
        password_layout.addWidget(self.password, 1)
        self.delete_password_button = QPushButton("删除已保存凭据")
        self.delete_password_button.clicked.connect(self._delete_saved_password)
        password_layout.addWidget(self.delete_password_button)
        self.strict_host_key = QCheckBox("严格校验主机密钥（要求 known_hosts 已有记录）")
        self.strict_host_key.setChecked(config.ssh.strict_host_key)
        self.strict_host_key.setToolTip(
            "不勾选时，首次连接会要求你核对 SHA256 指纹并保存；密钥变化始终拒绝。"
        )
        form.addRow("主机", self.host)
        form.addRow("端口", self.port)
        form.addRow("用户名", self.user)
        form.addRow("私钥路径", self.key_path)
        form.addRow("密码", password_row)
        form.addRow("", self.remember_password)
        form.addRow("", self.add_saved_password_note)
        form.addRow("", self.strict_host_key)
        host_key_hint = QLabel(
            "不勾选时，首次连接需核对 SHA256 指纹并保存；主机密钥变化始终拒绝。"
        )
        host_key_hint.setObjectName("dialogHint")
        host_key_hint.setWordWrap(True)
        form.addRow("", host_key_hint)
        layout.addLayout(form)

        step2 = QLabel("2 · 测试 SSH 与远端能力")
        step2.setObjectName("stepTitle")
        layout.addWidget(step2)
        self.results = QPlainTextEdit()
        self.results.setReadOnly(True)
        self.results.setMaximumHeight(170)
        self.results.setStyleSheet(f"QPlainTextEdit {{ color: {TEXT}; font-size: 9.5pt; }}")
        self.results.setPlainText(
            "填写信息后点“测试连接”。这里会逐项显示 SSH、Slurm、GPU、日志读取和 Bark 状态。"
        )
        layout.addWidget(self.results)
        test_row = QHBoxLayout()
        self.test_button = QPushButton("测试连接")
        self.test_button.clicked.connect(self._test)
        test_row.addWidget(self.test_button)
        test_bark = QPushButton("测试 Bark")
        test_bark.clicked.connect(self._test_bark)
        test_row.addWidget(test_bark)
        test_row.addStretch(1)
        layout.addLayout(test_row)

        step3 = QLabel("3 · Bark 通知（可选，可跳过）")
        step3.setObjectName("stepTitle")
        layout.addWidget(step3)
        notify_form = QFormLayout()
        notify_form.setSpacing(7)
        self.bark_key = QLineEdit()
        self.bark_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.bark_key.setPlaceholderText("留空则使用已保存的 key；输入新 key 会保存到系统凭据管理器")
        self.bark_server = QLineEdit(config.notify.bark_server)
        self.bark_status = QLabel()
        self.bark_status.setObjectName("dialogHint")
        self.bark_status.setWordWrap(True)
        self.delete_bark_button = QPushButton("删除已保存 Bark Key")
        self.delete_bark_button.clicked.connect(self._delete_saved_bark_key)
        notify_form.addRow("Bark key", self.bark_key)
        notify_form.addRow("Bark server", self.bark_server)
        notify_form.addRow("", self.bark_status)
        notify_form.addRow("", self.delete_bark_button)
        layout.addLayout(notify_form)
        notify_note = QLabel(
            "默认通知只包含任务名、ID、状态和耗时；节点、分区、退出码、用户名等"
            "需要在设置中明确开启。通知不包含日志或任何认证信息。"
        )
        notify_note.setObjectName("dialogHint")
        notify_note.setWordWrap(True)
        layout.addWidget(notify_note)

        step4 = QLabel("4 · 开始监控")
        step4.setObjectName("stepTitle")
        layout.addWidget(step4)
        start_hint = QLabel("SSH 未通过时不会保存配置；Slurm/GPU 等能力缺失会逐项提示。")
        start_hint.setObjectName("dialogHint")
        start_hint.setWordWrap(True)
        layout.addWidget(start_hint)

        layout.addStretch(1)
        actions = QHBoxLayout()
        if allow_demo:
            demo = QPushButton("先看演示（无需服务器）")
            demo.setToolTip("使用模拟数据预览界面，不连接任何服务器；Bark 可稍后在设置中配置。")
            demo.clicked.connect(self._request_demo)
            actions.addWidget(demo)
        actions.addStretch(1)
        cancel = QPushButton("退出")
        cancel.clicked.connect(self.reject)
        actions.addWidget(cancel)
        connect = QPushButton("连接并开始")
        connect.setObjectName("primary")
        connect.setDefault(True)
        connect.clicked.connect(self._connect)
        actions.addWidget(connect)
        layout.addLayout(actions)

        for field in (self.host, self.user, self.password):
            field.returnPressed.connect(self._connect)
        self._refresh_credential_note()

    def _refresh_credential_note(self) -> None:
        status = keyring_status()
        account = credential_account(
            self.host.text().strip(), self.port.value(), self.user.text().strip()
        )
        self.add_saved_password_note.setText(
            f"{status.message}\n保存范围：{account}（仅该服务器、端口和用户名）。"
        )
        saved_password = False
        password_result = None
        if self.host.text().strip() and self.user.text().strip():
            saved_password, password_result = secret_exists(APP_SERVICE, account)
        if password_result is not None and not password_result.ok:
            self.add_saved_password_note.setText(
                self.add_saved_password_note.text()
                + f"\n密码读取失败：{password_result.message}"
            )
        elif saved_password:
            self.add_saved_password_note.setText(
                self.add_saved_password_note.text() + "\n当前有已保存密码。"
            )
        saved, result = secret_exists(APP_SERVICE, BARK_ACCOUNT)
        if saved:
            self.bark_status.setText("Bark Key：已保存在系统凭据库（本机 slurm-pulse 全局）；留空则继续使用。")
        elif result.ok:
            self.bark_status.setText("Bark Key：尚未保存。")
        else:
            self.bark_status.setText(f"Bark Key：{result.message}")
        self.delete_password_button.setEnabled(status.available)
        self.delete_bark_button.setEnabled(status.available)

    def _delete_saved_password(self) -> None:
        cfg = self._edited_config()
        if cfg is None:
            return
        result = delete_password_secret(cfg)
        if result.ok:
            self.config.ssh.password = Secret("")
            self.session_password = ""
            self.delete_password_requested = True
            self.password.clear()
            QMessageBox.information(self, "已删除", result.message)
        else:
            QMessageBox.warning(self, "删除失败", result.message)
        self._refresh_credential_note()

    def _delete_saved_bark_key(self) -> None:
        result = delete_bark_key_secret(self.config)
        if result.ok:
            self.session_bark_key = ""
            self.bark_key.clear()
            QMessageBox.information(self, "已删除", result.message)
        else:
            QMessageBox.warning(self, "删除失败", result.message)
        self._refresh_credential_note()

    def _edited_config(self) -> AppConfig | None:
        host = self.host.text().strip()
        user = self.user.text().strip()
        if not host or not user:
            QMessageBox.warning(self, "缺少信息", "请先填写主机和用户名。")
            return None
        cfg = deepcopy(self.config)
        cfg.ssh.host = host
        cfg.ssh.port = self.port.value()
        cfg.ssh.user = user
        cfg.ssh.key_path = self.key_path.text().strip()
        cfg.ssh.strict_host_key = self.strict_host_key.isChecked()
        old_account = credential_account(
            self.config.ssh.host, self.config.ssh.port, self.config.ssh.user
        )
        new_account = credential_account(cfg.ssh.host, cfg.ssh.port, cfg.ssh.user)
        if self.password.text():
            cfg.ssh.password = Secret(self.password.text())
        elif new_account != old_account:
            # A session password belongs only to the old host/port/user.
            cfg.ssh.password = Secret("")
        bark_text = self.bark_key.text().strip()
        if bark_text:
            cfg.notify.bark_key = Secret(bark_text)
        elif not cfg.notify.bark_key:
            saved_key, _result = load_bark_key_secret(cfg)
            if saved_key:
                cfg.notify.bark_key = Secret(saved_key)
        cfg.notify.bark_server = self.bark_server.text().strip() or "https://api.day.app"
        return cfg

    def _probe(self, cfg: AppConfig) -> list[tuple[str, bool, str]] | None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return _probe_ssh(cfg, self)
        except Exception as exc:  # noqa: BLE001 - shown in the dialog
            message = redact_secrets(
                str(exc), self.password.text(), self.bark_key.text()
            )
            self._render_checks(
                [
                    ("SSH 连接", False, message),
                    ("Slurm 命令", False, "未检查：SSH 连接未建立"),
                    ("GPU 命令", False, "未检查：SSH 连接未建立"),
                    ("日志读取", False, "未检查：SSH 连接未建立"),
                ]
            )
            return None
        finally:
            QApplication.restoreOverrideCursor()

    def _render_checks(self, checks: list[tuple[str, bool, str]]) -> None:
        lines: list[str] = []
        for name, ok, detail in checks:
            lines.append(f"[{'OK  ' if ok else 'FAIL'}] {name}\n  {detail}")
            if not ok:
                lines.append(f"  建议: {_check_hint(name, detail)}")
        self.results.setPlainText("\n".join(lines))

    def _test(self) -> None:
        cfg = self._edited_config()
        if cfg is None:
            return
        checks = self._probe(cfg)
        if checks is None:
            return
        if cfg.notify.bark_key:
            ok, detail = BarkNotifier(cfg.notify).test()
            checks = list(checks) + [("Bark 通知", ok, detail)]
        self._render_checks(checks)
        self.results.appendPlainText("\n测试完成。SSH 未通过时不会保存配置；其他能力缺失会逐项提示。")

    def _test_bark(self) -> None:
        cfg = self._edited_config()
        if cfg is None:
            return
        if not cfg.notify.bark_key:
            QMessageBox.warning(self, "Bark 未配置", "请先填写 Bark key。")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ok, detail = BarkNotifier(cfg.notify).test()
        finally:
            QApplication.restoreOverrideCursor()
        if ok:
            QMessageBox.information(
                self,
                "Bark",
                "测试通知已发送，请查看 iPhone。\n\n"
                "这只说明 Bark 通知渠道可用，不代表当前服务器监控或 SSH 连接正常；"
                "请在主界面查看连接与采集状态。",
            )
        else:
            QMessageBox.warning(self, "Bark 测试失败", f"{detail}\n\n建议：{_check_hint('Bark 通知', detail)}")

    def _connect(self) -> None:
        cfg = self._edited_config()
        if cfg is None:
            return
        checks = self._probe(cfg)
        if checks is None:
            return
        self._render_checks(checks)
        ssh_failed = [name for name, ok, _ in checks if not ok and "SSH" in name]
        if ssh_failed:
            QMessageBox.critical(
                self,
                "SSH 未连通",
                "SSH 连接或主机密钥校验未通过，无法开始监控。\n"
                "请查看下方测试结果中的指纹和错误说明，修复后重试。",
            )
            return
        failed = [name for name, ok, _ in checks if not ok]
        if failed:
            answer = QMessageBox.warning(
                self,
                "部分能力未通过",
                "SSH 已连通，但以下检查未通过：\n"
                + "\n".join(failed)
                + "\n\nGPU/短任务补采等能力可能受限。仍然开始监控吗？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        password_text = self.password.text()
        remember = self.remember_password.isChecked()
        if password_text:
            result = save_password_secret(cfg, password_text, remember=remember)
            if not result.ok:
                QMessageBox.critical(
                    self,
                    "保存凭据失败",
                    result.message
                    + "\n\n如果只想本次会话使用，请取消勾选“记住密码”后重试。",
                )
                return
            self.session_password = password_text
        else:
            self.session_password = ""

        bark_text = self.bark_key.text().strip()
        if bark_text:
            bark_result = save_bark_key_secret(cfg, bark_text)
            if not bark_result.ok:
                answer = QMessageBox.question(
                    self,
                    "无法保存 Bark Key",
                    bark_result.message + "\n\n是否仅在本次会话使用该 Bark Key？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                cfg.notify.bark_key = Secret(bark_text)
                self.session_bark_key = bark_text
            else:
                self.session_bark_key = ""
        try:
            save_config(cfg)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"无法写入配置文件：\n{exc}")
            return
        self.accept()

    def done(self, result: int) -> None:  # noqa: N802 - Qt API
        self.password.clear()
        self.bark_key.clear()
        super().done(result)

    def _request_demo(self) -> None:
        self.demo_requested = True
        self.accept()


class AboutDialog(QDialog):
    """Version information plus a redacted report for bug reports."""

    def __init__(
        self,
        config: AppConfig,
        parent: QWidget | None = None,
        *,
        status=None,
        demo: bool = False,
    ) -> None:
        super().__init__(parent)
        self.config = config
        self.status = status
        self.demo = demo
        self.setWindowTitle("关于 slurm-pulse")
        self.resize(720, 620)
        self.setStyleSheet(_QSS)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(12)
        header.addWidget(BrandMark(), 0, Qt.AlignmentFlag.AlignTop)
        title_col = QVBoxLayout()
        title_col.setSpacing(2)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title = QLabel("slurm-pulse")
        title.setObjectName("dialogTitle")
        title_row.addWidget(title)
        version = QLabel(f"v{__version__}")
        version.setObjectName("demoChip")
        title_row.addWidget(version)
        title_row.addStretch(1)
        title_col.addLayout(title_row)
        subtitle = QLabel("Windows 托盘式 Slurm GPU 监控 · MIT License")
        subtitle.setObjectName("dialogHint")
        title_col.addWidget(subtitle)
        title_col.addWidget(
            QLabel(f"数据目录：{display_path(config.state_dir)}")
        )
        header.addLayout(title_col, 1)
        layout.addLayout(header)

        intro = QLabel(
            "遇到问题时，可以复制或保存下面的诊断信息。它只包含版本、配置概况和状态，"
            "不包含密码、私钥或 Bark Key；默认隐藏服务器地址和用户名。"
        )
        intro.setObjectName("dialogHint")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self.include_identity = QCheckBox("在诊断信息中包含服务器地址和用户名")
        self.include_identity.setChecked(False)
        self.include_identity.toggled.connect(self._refresh_report)
        layout.addWidget(self.include_identity)

        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setStyleSheet(
            f"QPlainTextEdit {{ color: {TEXT}; font-size: 9pt; "
            f"font-family: {MONO_STACK}; }}"
        )
        layout.addWidget(self.report, 1)

        actions = QHBoxLayout()
        copy = QPushButton("复制诊断信息")
        copy.clicked.connect(self._copy_report)
        self.copy_button = copy
        actions.addWidget(copy)
        save = QPushButton("保存诊断文件…")
        save.clicked.connect(self._save_report)
        actions.addWidget(save)
        actions.addStretch(1)
        close = QPushButton("关闭")
        close.setObjectName("primary")
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        layout.addLayout(actions)

        self._refresh_report()

    def _refresh_report(self) -> None:
        self.report.setPlainText(
            build_diagnostics(
                self.config,
                include_identity=self.include_identity.isChecked(),
                status=self.status,
                demo=self.demo,
            )
        )

    def _copy_report(self) -> None:
        QApplication.clipboard().setText(self.report.toPlainText())
        self.copy_button.setText("已复制")
        QTimer.singleShot(1500, lambda: self.copy_button.setText("复制诊断信息"))

    def _save_report(self) -> None:
        default_name = time.strftime("slurm-pulse-diagnostics-%Y%m%d-%H%M%S.txt")
        path, _selected = QFileDialog.getSaveFileName(
            self,
            "保存诊断信息",
            str(Path.home() / default_name),
            "Text files (*.txt);;All files (*.*)",
        )
        if not path:
            return
        try:
            Path(path).write_text(self.report.toPlainText(), encoding="utf-8-sig")
        except OSError as exc:
            QMessageBox.warning(self, "保存失败", f"无法写入诊断文件：\n{exc}")
            return
        QMessageBox.information(self, "已保存", f"诊断信息已写入：\n{path}")


class SettingsDialog(QDialog):
    saved = Signal()

    def __init__(self, config: AppConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.session_password = ""
        self.session_bark_key = ""
        self.delete_password_requested = False
        self.delete_bark_requested = False
        self.setWindowTitle("slurm-pulse 设置")
        self.resize(680, 640)
        self.setStyleSheet(_QSS)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 16)
        layout.setSpacing(10)

        eyebrow = QLabel("设置")
        eyebrow.setObjectName("pageHint")
        title = QLabel("连接与通知")
        title.setObjectName("dialogTitle")
        subtitle = QLabel(
            "SSH 密码和 Bark Key 只保存在系统凭据管理器，不会写入 config.toml；"
            "不勾选“记住”时仅在本次会话使用。"
        )
        subtitle.setObjectName("pageHint")
        subtitle.setWordWrap(True)
        layout.addWidget(eyebrow)
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.host = QLineEdit(config.ssh.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(config.ssh.port)
        self.user = QLineEdit(config.ssh.user)
        self.key_path = QLineEdit(config.ssh.key_path)
        self.key_path.setPlaceholderText("例如 ~/.ssh/id_ed25519，可留空")
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("留空则继续使用已保存的密码或 SSH key")
        self.remember_password = QCheckBox("记住密码（保存到系统凭据管理器）")
        self.remember_password.setChecked(False)
        self.saved_password_note = QLabel()
        self.saved_password_note.setObjectName("dialogHint")
        self.saved_password_note.setWordWrap(True)
        self.strict_host_key = QCheckBox("严格校验主机密钥（不弹首次确认）")
        self.strict_host_key.setChecked(config.ssh.strict_host_key)
        self.poll_interval = QSpinBox()
        self.poll_interval.setRange(5, 600)
        self.poll_interval.setSuffix(" 秒")
        self.poll_interval.setValue(config.monitor.poll_interval)
        self.bark_key = QLineEdit()
        self.bark_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.bark_key.setPlaceholderText("留空则继续使用已保存的 key；输入新 key 会保存到系统凭据管理器")
        self.bark_status = QLabel()
        self.bark_status.setObjectName("dialogHint")
        self.bark_status.setWordWrap(True)
        self.bark_server = QLineEdit(config.notify.bark_server)
        self.on_start = QCheckBox("任务开始运行时通知")
        self.on_start.setChecked(config.notify.on_job_start)
        self.on_end = QCheckBox("任务完成/失败/取消时通知")
        self.on_end.setChecked(config.notify.on_job_end)
        self.on_idle = QCheckBox("显卡被占用但长时间空转时通知")
        self.on_idle.setChecked(config.notify.on_gpu_idle)
        self.include_details = QCheckBox("通知中包含节点、分区、退出码等详情")
        self.include_details.setChecked(config.notify.include_details)
        self.reduce_transparency = QCheckBox("减少透明效果（实色界面）")
        self.reduce_transparency.setChecked(not glass_enabled())

        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        self.tabs = tabs

        conn_tab = QWidget()
        conn_layout = QVBoxLayout(conn_tab)
        conn_layout.setContentsMargins(0, 14, 0, 0)
        conn_layout.setSpacing(10)
        conn_form = QFormLayout()
        conn_form.setVerticalSpacing(9)
        conn_form.addRow("SSH host", self.host)
        conn_form.addRow("端口", self.port)
        conn_form.addRow("用户名", self.user)
        conn_form.addRow("私钥路径", self.key_path)
        password_row = QWidget()
        password_layout = QHBoxLayout(password_row)
        password_layout.setContentsMargins(0, 0, 0, 0)
        password_layout.setSpacing(6)
        password_layout.addWidget(self.password, 1)
        self.delete_password_button = QPushButton("删除已保存凭据")
        self.delete_password_button.clicked.connect(self._delete_saved_password)
        password_layout.addWidget(self.delete_password_button)
        conn_form.addRow("密码", password_row)
        conn_form.addRow("", self.remember_password)
        conn_form.addRow("", self.saved_password_note)
        conn_form.addRow("主机密钥", self.strict_host_key)
        host_key_hint = QLabel(
            "不勾选时，首次连接需人工确认 SHA256 指纹；勾选后只接受 known_hosts 已有密钥。"
        )
        host_key_hint.setObjectName("dialogHint")
        host_key_hint.setWordWrap(True)
        conn_form.addRow("", host_key_hint)
        conn_layout.addLayout(conn_form)
        security_note = QLabel(
            "未知主机密钥首次连接会要求核对 SHA256 指纹；密钥变化始终拒绝。\n"
            f"已信任密钥保存在：{config.known_hosts_path}"
        )
        security_note.setObjectName("dialogHint")
        security_note.setWordWrap(True)
        security_note.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        conn_layout.addWidget(security_note)
        test_ssh = QPushButton("测试 SSH")
        test_ssh.clicked.connect(self._test_ssh)
        conn_test = QHBoxLayout()
        conn_test.addWidget(test_ssh)
        conn_test.addStretch(1)
        conn_layout.addLayout(conn_test)
        conn_layout.addStretch(1)
        tabs.addTab(conn_tab, "连接")

        monitor_tab = QWidget()
        monitor_layout = QVBoxLayout(monitor_tab)
        monitor_layout.setContentsMargins(0, 14, 0, 0)
        monitor_layout.setSpacing(10)
        monitor_form = QFormLayout()
        monitor_form.setVerticalSpacing(9)
        monitor_form.addRow("刷新间隔", self.poll_interval)
        monitor_form.addRow("界面", self.reduce_transparency)
        appearance_hint = QLabel(
            "关闭工具栏与导航的玻璃质感，改为完整实色界面；布局和功能不变。"
        )
        appearance_hint.setObjectName("dialogHint")
        appearance_hint.setWordWrap(True)
        monitor_form.addRow("", appearance_hint)
        monitor_layout.addLayout(monitor_form)
        sleep_note = QLabel(
            "程序退出或电脑休眠期间不会采集；恢复后会通过 sacct "
            f"补采最近 {config.monitor.lookback_hours} 小时内结束的任务，"
            "更早的终态无法补推。"
        )
        sleep_note.setObjectName("dialogHint")
        sleep_note.setWordWrap(True)
        monitor_layout.addWidget(sleep_note)
        monitor_layout.addStretch(1)
        tabs.addTab(monitor_tab, "监控")

        notify_tab = QWidget()
        notify_layout = QVBoxLayout(notify_tab)
        notify_layout.setContentsMargins(0, 14, 0, 0)
        notify_layout.setSpacing(10)
        notify_form = QFormLayout()
        notify_form.setVerticalSpacing(9)
        notify_form.addRow("Bark key", self.bark_key)
        notify_form.addRow("", self.bark_status)
        notify_form.addRow("Bark server", self.bark_server)
        notify_form.addRow("", self.on_start)
        notify_form.addRow("", self.on_end)
        notify_form.addRow("", self.on_idle)
        notify_form.addRow("详情", self.include_details)
        self.delete_bark_button = QPushButton("删除已保存 Bark Key")
        self.delete_bark_button.clicked.connect(self._delete_saved_bark_key)
        notify_form.addRow("", self.delete_bark_button)
        notify_layout.addLayout(notify_form)
        bark_note = QLabel(
            "默认只发送任务名、ID、状态和耗时；勾选“详情”后才发送节点、分区和退出码。\n"
            "通知不包含用户名、服务器地址、目录、命令、日志或认证信息。\n"
            "Bark 测试成功只表示通知渠道可用，不代表服务器监控正常。"
        )
        bark_note.setObjectName("dialogHint")
        bark_note.setWordWrap(True)
        notify_layout.addWidget(bark_note)
        test_bark = QPushButton("测试 Bark")
        test_bark.clicked.connect(self._test_bark)
        bark_test = QHBoxLayout()
        bark_test.addWidget(test_bark)
        bark_test.addStretch(1)
        notify_layout.addLayout(bark_test)
        notify_layout.addStretch(1)
        tabs.addTab(notify_tab, "通知")

        layout.addWidget(tabs, 1)

        actions = QHBoxLayout()
        about = QPushButton("关于 / 诊断")
        about.clicked.connect(self._show_about)
        actions.addWidget(about)
        actions.addStretch(1)
        cancel = QPushButton("取消")
        cancel.clicked.connect(self.reject)
        save = QPushButton("保存")
        save.setObjectName("primary")
        save.clicked.connect(self._save)
        actions.addWidget(cancel)
        actions.addWidget(save)
        layout.addLayout(actions)
        self._refresh_credential_note()

    def _show_about(self) -> None:
        AboutDialog(self.config, self).exec()

    def _refresh_credential_note(self) -> None:
        status = keyring_status()
        account = credential_account(
            self.host.text().strip(), self.port.value(), self.user.text().strip()
        )
        saved_password = False
        password_result = None
        if self.host.text().strip() and self.user.text().strip():
            saved_password, password_result = secret_exists(APP_SERVICE, account)
        note = f"{status.message}\n保存范围：{account}（仅该服务器、端口和用户名）。"
        if password_result is not None and not password_result.ok:
            note += f"\n密码读取失败：{password_result.message}"
        elif saved_password:
            note += "\n当前有已保存密码。"
        self.saved_password_note.setText(note)
        saved_bark, bark_result = secret_exists(APP_SERVICE, BARK_ACCOUNT)
        if saved_bark:
            self.bark_status.setText("Bark Key：已保存在系统凭据库（本机 slurm-pulse 全局）；留空则继续使用。")
        elif bark_result.ok:
            self.bark_status.setText("Bark Key：尚未保存。")
        else:
            self.bark_status.setText(f"Bark Key：{bark_result.message}")
        self.delete_password_button.setEnabled(status.available)
        self.delete_bark_button.setEnabled(status.available)

    def _delete_saved_password(self) -> None:
        cfg = self._edited_config()
        if not cfg.ssh.host or not cfg.ssh.user:
            QMessageBox.warning(self, "缺少信息", "请先填写 SSH host 和用户名。")
            return
        result = delete_password_secret(cfg)
        if result.ok:
            self.config.ssh.password = Secret("")
            self.session_password = ""
            self.delete_password_requested = True
            self.password.clear()
            QMessageBox.information(self, "已删除", result.message)
        else:
            QMessageBox.warning(self, "删除失败", result.message)
        self._refresh_credential_note()

    def _delete_saved_bark_key(self) -> None:
        result = delete_bark_key_secret(self.config)
        if result.ok:
            self.session_bark_key = ""
            self.delete_bark_requested = True
            self.bark_key.clear()
            QMessageBox.information(self, "已删除", result.message)
        else:
            QMessageBox.warning(self, "删除失败", result.message)
        self._refresh_credential_note()

    def _edited_config(self) -> AppConfig:
        cfg = deepcopy(self.config)
        cfg.ssh.host = self.host.text().strip()
        cfg.ssh.port = self.port.value()
        cfg.ssh.user = self.user.text().strip()
        cfg.ssh.key_path = self.key_path.text().strip()
        cfg.ssh.strict_host_key = self.strict_host_key.isChecked()
        old_account = credential_account(
            self.config.ssh.host, self.config.ssh.port, self.config.ssh.user
        )
        new_account = credential_account(cfg.ssh.host, cfg.ssh.port, cfg.ssh.user)
        if self.password.text():
            cfg.ssh.password = Secret(self.password.text())
        elif new_account != old_account:
            cfg.ssh.password = Secret("")
        cfg.monitor.poll_interval = self.poll_interval.value()
        bark_text = self.bark_key.text().strip()
        if bark_text:
            cfg.notify.bark_key = Secret(bark_text)
        elif not cfg.notify.bark_key:
            saved_key, _result = load_bark_key_secret(cfg)
            if saved_key:
                cfg.notify.bark_key = Secret(saved_key)
        cfg.notify.bark_server = self.bark_server.text().strip() or "https://api.day.app"
        cfg.notify.on_job_start = self.on_start.isChecked()
        cfg.notify.on_job_end = self.on_end.isChecked()
        cfg.notify.on_gpu_idle = self.on_idle.isChecked()
        cfg.notify.include_details = self.include_details.isChecked()
        return cfg

    def _test_ssh(self) -> None:
        cfg = self._edited_config()
        if not cfg.ssh.host or not cfg.ssh.user:
            QMessageBox.warning(self, "缺少信息", "请先填写 SSH host 和用户名。")
            return
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            checks = _probe_ssh(cfg, self)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            message = redact_secrets(str(exc), self.password.text(), self.bark_key.text())
            QMessageBox.critical(
                self,
                "SSH 测试失败",
                f"{message}\n\n建议：{error_hint(getattr(exc, 'kind', 'remote'))}",
            )
            return
        finally:
            QApplication.restoreOverrideCursor()
        text = "\n".join(
            f"{'OK  ' if ok else 'FAIL'}  {name}: {detail}\n  建议：{_check_hint(name, detail)}"
            for name, ok, detail in checks
        )
        QMessageBox.information(self, "SSH 测试结果", text)

    def _test_bark(self) -> None:
        cfg = self._edited_config()
        notifier = BarkNotifier(cfg.notify)
        if not notifier.enabled:
            QMessageBox.warning(self, "Bark 未配置", "尚未保存 Bark Key。")
            return
        ok, detail = notifier.test()
        if ok:
            QMessageBox.information(
                self,
                "Bark",
                "测试通知已发送，请查看 iPhone。\n\n"
                "这只说明 Bark 通知渠道可用，不代表当前服务器监控或 SSH 连接正常；"
                "请在主界面查看连接与采集状态。",
            )
        else:
            QMessageBox.warning(self, "Bark 测试失败", detail)

    def _save(self) -> None:
        cfg = self._edited_config()
        if not cfg.ssh.host or not cfg.ssh.user:
            QMessageBox.warning(self, "缺少信息", "请先填写 SSH host 和用户名。")
            return
        password_text = self.password.text()
        remember = self.remember_password.isChecked()
        if password_text:
            result = save_password_secret(cfg, password_text, remember=remember)
            if not result.ok:
                QMessageBox.critical(
                    self,
                    "保存凭据失败",
                    result.message
                    + "\n\n如果只想本次会话使用，请取消勾选“记住密码”后重试。",
                )
                return
            self.session_password = password_text
        else:
            self.session_password = ""

        bark_text = self.bark_key.text().strip()
        if bark_text:
            bark_result = save_bark_key_secret(cfg, bark_text)
            if not bark_result.ok:
                answer = QMessageBox.question(
                    self,
                    "无法保存 Bark Key",
                    bark_result.message + "\n\n是否仅在本次会话使用该 Bark Key？",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
                cfg.notify.bark_key = Secret(bark_text)
                self.session_bark_key = bark_text
            else:
                self.session_bark_key = ""
        try:
            save_config(cfg)
        except OSError as exc:
            QMessageBox.critical(self, "保存失败", f"无法写入配置文件:\n{exc}")
            return
        reduce_transparency = self.reduce_transparency.isChecked()
        set_glass_enabled(not reduce_transparency)
        if _ui_state_enabled():
            settings = _ui_settings()
            settings.setValue("ui/reduce_transparency", reduce_transparency)
            settings.sync()
        parent = self.parent()
        if isinstance(parent, MonitorWindow):
            parent.apply_glass_mode()
        self.saved.emit()
        self.accept()

    def done(self, result: int) -> None:  # noqa: N802 - Qt API
        self.password.clear()
        self.bark_key.clear()
        super().done(result)
