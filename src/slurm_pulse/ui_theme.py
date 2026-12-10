"""Central design tokens and the lightweight "glass" surface used by the UI.

Qt on Windows cannot reproduce Apple's native Liquid Glass material: there is
no public API for real backdrop refraction or live lensing.  This module keeps
the effect honest -- a static translucent tint, a fine edge highlight and a
soft shadow for the control layer -- while every content surface stays fully
opaque.  Set ``SLURM_PULSE_GLASS=0`` to force the solid fallback.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QWidget

# ---------------------------------------------------------------- palette
# Warm paper background, white content surfaces, ink text and one restrained
# slate-blue accent.  Status hues only appear on status text and dots.
BG = "#F4F1EA"
BG_TOP = "#FBF8F2"
BG_BOTTOM = "#EFEAE1"
SURFACE = "#FFFFFF"
SURFACE_SOFT = "#FBF9F5"
SURFACE_HOVER = "#F8F5EF"
SURFACE_PRESSED = "#F1EDE5"
BORDER = "#E5E0D6"
BORDER_STRONG = "#D8D1C4"
BORDER_SOFT = "#F0ECE4"
HAIRLINE = "#EDE8DF"
TEXT = "#26241F"
TEXT_SECOND = "#5E594F"
MUTED = "#8B8477"
ACCENT = "#4A6582"
ACCENT_DARK = "#3C536B"
ACCENT_SOFT = "#E9EEF4"
ACCENT_LINE = "#C7D3DF"
GREEN = "#4A785B"
AMBER = "#9E7128"
ORANGE = "#95592C"
RED = "#A94F47"
BAR_BG = "#EDE8DE"
SLATE = "#6B7883"
PURPLE = "#76688A"
BLUE = ACCENT

STATE_RUNNING = "#3C6C71"
STATE_PENDING = AMBER
STATE_COMPLETED = GREEN
STATE_FAILED = RED
STATE_CANCELLED = "#8A7A5D"

# ---------------------------------------------------------------- materials
GLASS_TINT = QColor(255, 252, 246, 226)
GLASS_TINT_STRONG = QColor(255, 253, 249, 240)
GLASS_SHADOW = QColor(58, 52, 42, 54)
_GLASS_ENABLED = os.environ.get("SLURM_PULSE_GLASS", "1").strip().lower() not in {
    "0",
    "off",
    "false",
    "no",
}


def glass_enabled() -> bool:
    return _GLASS_ENABLED


def set_glass_enabled(enabled: bool) -> None:
    """Runtime switch used by the settings dialog ("减少透明效果")."""
    global _GLASS_ENABLED
    _GLASS_ENABLED = bool(enabled)


RADIUS_SURFACE = 12
RADIUS_GLASS = 16
RADIUS_CONTROL = 8
SPACE_PAGE = 22
SPACE_SECTION = 14

FONT_STACK = (
    '"Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "Noto Sans CJK SC", sans-serif'
)
MONO_STACK = '"Cascadia Mono", "Consolas", "SF Mono", "Courier New", monospace'


def mono_font(size: float = 9.0, weight: QFont.Weight = QFont.Weight.Normal) -> QFont:
    """Tabular-friendly font for JobIDs, percentages and clock times."""
    font = QFont()
    font.setFamilies(["Cascadia Mono", "Consolas", "Courier New"])
    font.setPointSizeF(size)
    font.setWeight(weight)
    return font


_ASSET_DIR = Path(__file__).resolve().parent / "assets"
_logo_pixmap: QPixmap | None = None


def logo_pixmap() -> QPixmap:
    """Application logo, loaded once from the packaged asset."""
    global _logo_pixmap
    if _logo_pixmap is None:
        _logo_pixmap = QPixmap(str(_ASSET_DIR / "logo.png"))
    return _logo_pixmap


def app_icon() -> QIcon:
    return QIcon(logo_pixmap())


# -------------------------------------------------------------------- QSS
_QSS = f"""
QWidget {{
    font-family: {FONT_STACK};
    font-size: 10pt;
    color: {TEXT};
}}
QMainWindow, QDialog {{ background: {BG}; }}
QLabel {{ background: transparent; }}
QWidget#pageHost, QWidget#gpuHost {{ background: transparent; }}
QStackedWidget {{ background: transparent; }}
QScrollArea {{ background: transparent; border: none; }}

QTabWidget::pane {{ border: none; background: transparent; top: 0px; }}
QTabBar::tab {{ background: transparent; padding: 7px 0px; margin-right: 24px;
                color: {TEXT_SECOND}; font-size: 9.5pt; font-weight: 500;
                border: none; border-bottom: 2px solid transparent; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QTabBar::tab:hover {{ color: {TEXT}; }}

QTableWidget {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px;
                gridline-color: transparent; selection-background-color: #EEEAE1;
                selection-color: {TEXT}; outline: none; }}
QTableWidget:focus {{ border: 1px solid #AFC3D4; }}
QTableWidget::item {{ padding: 0px 12px; border-bottom: 1px solid {HAIRLINE}; }}
QTableWidget::item:hover {{ background: {SURFACE_HOVER}; }}
QTableWidget::item:selected {{ background: #EEEAE1; color: {TEXT}; }}
QHeaderView::section {{ background: #F7F4EE; color: {TEXT_SECOND}; font-weight: 500;
                        font-size: 9pt; border: none; border-bottom: 1px solid {BORDER};
                        padding: 0px 12px; }}
QTableCornerButton::section {{ background: #F7F4EE; border: none; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #D6D0C4; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #C2BAAB; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: #D6D0C4; border-radius: 4px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: #C2BAAB; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0px; height: 0px; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QPushButton {{ padding: 6px 14px; border-radius: {RADIUS_CONTROL}px;
               border: 1px solid {BORDER}; background: {SURFACE};
               color: {TEXT}; font-size: 9.5pt; }}
QPushButton:hover {{ background: {SURFACE_HOVER}; border-color: {BORDER_STRONG}; }}
QPushButton:pressed {{ background: {SURFACE_PRESSED}; }}
QPushButton:focus {{ border: 1px solid {ACCENT_LINE}; }}
QPushButton:disabled {{ color: {MUTED}; background: {SURFACE_SOFT}; }}
QPushButton#primary {{ background: {ACCENT}; color: #FFFFFF; border: 1px solid {ACCENT};
                       font-weight: 600; padding: 7px 16px; }}
QPushButton#primary:hover {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; }}
QPushButton#primary:pressed {{ background: #33475D; }}
QPushButton#primary:disabled {{ background: #AAB8C4; border-color: #AAB8C4; }}
QPushButton#ghostButton {{ background: transparent; border: none; color: {TEXT_SECOND};
                           padding: 6px 10px; }}
QPushButton#ghostButton:hover {{ background: {SURFACE_PRESSED}; color: {TEXT}; }}
QPushButton#ghostButton:focus {{ border: 1px solid {ACCENT_LINE}; }}
QPushButton#toolButton {{ background: transparent; border: 1px solid transparent;
                          color: {TEXT_SECOND}; padding: 6px 11px; }}
QPushButton#toolButton:hover {{ background: rgba(255, 255, 255, 165);
                                border-color: rgba(255, 255, 255, 190); color: {TEXT}; }}
QPushButton#toolButton:pressed {{ background: rgba(255, 255, 255, 110); }}
QPushButton#toolButton:focus {{ border: 1px solid {ACCENT_LINE}; color: {TEXT}; }}
QPushButton#toolButton[paused="true"] {{ background: #F3E5CC; border-color: #E0C79B;
                                        color: #8A5A12; font-weight: 600; }}
QPushButton#toolButton[paused="true"]:hover {{ background: #EDDCBE; }}
QPushButton#linkButton {{ background: transparent; border: none; color: {ACCENT};
                          padding: 2px 0px; text-align: left; font-size: 9pt; }}
QPushButton#linkButton:hover {{ color: {ACCENT_DARK}; }}
QPushButton#linkButton:focus {{ color: {ACCENT_DARK}; border: none;
                                text-decoration: underline; }}
QPushButton#navButton {{ background: transparent; border: 1px solid transparent;
                         color: {TEXT_SECOND}; padding: 7px 22px;
                         font-size: 9.5pt; font-weight: 500;
                         border-radius: 9px; }}
QPushButton#navButton:hover {{ color: {TEXT}; }}
QPushButton#navButton:checked {{ color: {TEXT}; font-weight: 600; }}
QPushButton#navButton[glass="false"]:checked {{ color: {ACCENT_DARK}; }}
QPushButton#navButton:focus {{ border: 1px solid {ACCENT_LINE}; }}
QPushButton#statTile {{ background: transparent; border: 1px solid transparent;
                        border-radius: 9px; padding: 10px 12px; text-align: left; }}
QPushButton#statTile:hover {{ background: {SURFACE_HOVER}; }}
QPushButton#statTile:pressed {{ background: {SURFACE_PRESSED}; }}
QPushButton#statTile:focus {{ border: 1px solid {ACCENT_LINE}; }}
QPushButton#overviewRow {{ background: transparent; border: 1px solid transparent;
                           border-radius: 9px; padding: 0px; text-align: left; }}
QPushButton#overviewRow:hover {{ background: {SURFACE_HOVER}; }}
QPushButton#overviewRow:pressed {{ background: {SURFACE_PRESSED}; }}
QPushButton#overviewRow:focus {{ border: 1px solid {ACCENT_LINE}; }}
QPushButton#detailButton {{ padding: 6px 12px; font-size: 9pt; font-weight: 500;
                            color: {ACCENT}; border: 1px solid {ACCENT_LINE};
                            background: {SURFACE}; border-radius: 8px; }}
QPushButton#detailButton:hover {{ background: {ACCENT_SOFT}; }}
QPushButton#detailButton:pressed {{ background: {SURFACE_PRESSED}; }}
QPushButton#detailButton:disabled {{ color: {MUTED}; border-color: {BORDER};
                                     background: transparent; }}

QLineEdit, QSpinBox, QComboBox {{ background: {SURFACE}; border: 1px solid {BORDER};
                                  border-radius: {RADIUS_CONTROL}px; padding: 6px 10px;
                                  min-height: 20px;
                                  selection-background-color: #DCE5EC; }}
QComboBox {{ padding-right: 26px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0px; border: none; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {{ border-color: {ACCENT_LINE}; }}
QComboBox::drop-down {{ width: 0px; border: none; }}
QComboBox::down-arrow {{ image: none; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; color: {TEXT};
                               border: 1px solid {BORDER};
                               selection-background-color: #EEEAE1;
                               selection-color: {TEXT}; outline: none; padding: 4px; }}
QComboBox QAbstractItemView::item {{ min-height: 26px; padding: 3px 8px; border-radius: 4px; }}
QComboBox QAbstractItemView::item:hover {{ background: {SURFACE_HOVER}; }}
QComboBox QAbstractItemView::item:selected {{ background: #EEEAE1; color: {TEXT}; }}
QCheckBox {{ spacing: 8px; }}

QPlainTextEdit, QTextBrowser {{ background: {SURFACE}; border: 1px solid {BORDER};
                                border-radius: {RADIUS_SURFACE}px; padding: 10px 12px;
                                selection-background-color: #DCE5EC; }}
QTextBrowser#eventView {{ padding: 0px; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QSplitter::handle {{ background: transparent; width: 12px; }}
QToolTip {{ background: #35322D; color: #FFFDF8; border: none; padding: 6px 8px;
            border-radius: 5px; font-size: 9pt; }}
QMenu {{ background: {SURFACE}; color: {TEXT}; border: 1px solid {BORDER}; padding: 6px; }}
QMenu::item {{ padding: 6px 22px 6px 14px; border-radius: 5px; }}
QMenu::item:selected {{ background: #EEEAE1; }}

QLabel#dialogTitle {{ font-size: 16pt; font-weight: 600; color: {TEXT}; }}
QLabel#dialogHint {{ color: {TEXT_SECOND}; font-size: 9.5pt; }}
QLabel#stepTitle {{ font-size: 10.5pt; font-weight: 600; color: {TEXT}; }}
QLabel#appTitle {{ font-size: 13pt; font-weight: 600; color: {TEXT}; }}
QLabel#appSubtitle {{ font-size: 9pt; color: {MUTED}; }}
QLabel#pageTitle {{ font-size: 16pt; font-weight: 600; color: {TEXT}; }}
QLabel#pageHint {{ font-size: 9.5pt; color: {TEXT_SECOND}; }}
QLabel#freshness {{ font-size: 9pt; color: {MUTED}; }}
QLabel#sectionTitle {{ font-size: 10pt; font-weight: 600; color: {TEXT}; }}
QLabel#panelTitle {{ font-size: 11.5pt; font-weight: 600; color: {TEXT}; }}
QLabel#panelSub {{ font-size: 9pt; color: {MUTED}; }}
QLabel#panelCount {{ font-size: 9pt; color: {MUTED}; }}
QLabel#emptyTitle {{ font-size: 12pt; font-weight: 600; color: {TEXT}; }}
QLabel#emptyHint {{ font-size: 9.5pt; color: {MUTED}; }}
QLabel#statValue {{ font-family: {MONO_STACK}; font-size: 21pt; font-weight: 600;
                    color: {TEXT}; }}
QLabel#statLabel {{ font-size: 9pt; color: {TEXT_SECOND}; }}
QLabel#statHint {{ font-size: 8.5pt; color: {MUTED}; }}
QLabel#connText {{ font-size: 9.5pt; font-weight: 500; }}
QLabel#toolbarMeta {{ font-size: 9pt; color: {MUTED}; }}

QFrame#contentPanel {{ background: {SURFACE}; border: 1px solid {BORDER};
                       border-radius: {RADIUS_SURFACE}px; }}
QFrame#softPanel {{ background: {SURFACE_SOFT}; border: 1px solid {BORDER};
                    border-radius: {RADIUS_SURFACE}px; }}
QFrame#emptySurface {{ background: {SURFACE}; border: 1px solid {BORDER};
                       border-radius: {RADIUS_SURFACE}px; }}
QFrame#sidePanel {{ background: {SURFACE_SOFT}; border: 1px solid {BORDER};
                    border-radius: {RADIUS_SURFACE}px; }}
QFrame#vDivider {{ background: {HAIRLINE}; border: none; }}
QFrame#gpuCard {{ background: {SURFACE}; border: 1px solid {BORDER};
                  border-radius: 11px; }}
QFrame#gpuCard[state="stale"] {{ background: #FAF7F0; border-color: {BORDER_STRONG}; }}
QFrame#gpuCard:hover {{ border-color: {BORDER_STRONG}; }}

QLabel#gpuCardTitle {{ font-size: 11pt; font-weight: 600; color: {TEXT}; }}
QLabel#gpuCardName {{ font-size: 8.5pt; color: {MUTED}; }}
QLabel#gpuMetricLabel {{ font-size: 9pt; color: {MUTED}; }}
QLabel#gpuMetricValue {{ font-size: 9pt; font-weight: 500; color: {TEXT}; }}
QLabel#gpuOwner {{ font-size: 10pt; font-weight: 500; color: {TEXT}; }}
QLabel#gpuOwnerSub {{ font-size: 8.5pt; color: {MUTED}; }}
QLabel#gpuFooter {{ font-size: 8.5pt; color: {MUTED}; }}

QLabel#sideTitle {{ font-size: 13pt; font-weight: 600; color: {TEXT}; }}
QLabel#sideMeta {{ font-size: 9pt; color: {MUTED}; }}
QLabel#factLabel {{ font-size: 9pt; color: {MUTED}; }}
QLabel#factValue {{ font-size: 9.5pt; color: {TEXT}; }}
QLabel#sideNote {{ font-size: 9pt; color: {TEXT_SECOND}; }}

QLabel#staleBanner {{ background: #FBF4E6; border: 1px solid #E8D5B0; border-radius: 9px;
                      color: #6B5326; padding: 10px 14px; font-size: 9.5pt; }}
QLabel#demoChip {{ background: #EFE9DC; color: #6E5B3C; border-radius: 7px;
                   padding: 2px 8px; font-size: 8.5pt; font-weight: 600; }}
QLabel#inlineNote {{ font-size: 8.5pt; color: {MUTED}; }}
"""


def build_qss() -> str:
    """Return the application stylesheet (kept behind a function for tests)."""
    return _QSS


# ----------------------------------------------------------------- widgets
class Backdrop(QWidget):
    """Static warm backdrop; the only thing the glass surfaces reveal."""

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        gradient = QLinearGradient(0, 0, rect.width(), rect.height())
        gradient.setColorAt(0.0, QColor(BG_TOP))
        gradient.setColorAt(0.58, QColor(BG))
        gradient.setColorAt(1.0, QColor(BG_BOTTOM))
        painter.fillRect(rect, gradient)
        wash = QLinearGradient(QPointF(rect.width() * 0.55, 0), QPointF(rect.width(), 0))
        wash.setColorAt(0.0, QColor(74, 101, 130, 0))
        wash.setColorAt(1.0, QColor(74, 101, 130, 12))
        painter.fillRect(rect, wash)


class GlassSurface(QWidget):
    """A quiet frosted control surface with a fine edge and a soft shadow.

    It never hosts reading content: only toolbars, navigation and a few
    controls.  When ``SLURM_PULSE_GLASS=0`` it paints an opaque surface with
    the same geometry so the interface remains complete.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        radius: int = RADIUS_GLASS,
        tint: QColor | None = None,
        shadow: bool = True,
    ) -> None:
        super().__init__(parent)
        self._radius = radius
        self._tint = QColor(tint or GLASS_TINT)
        self._glass = glass_enabled()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        if shadow:
            effect = QGraphicsDropShadowEffect(self)
            effect.setBlurRadius(30)
            effect.setOffset(0, 7)
            effect.setColor(GLASS_SHADOW)
            self.setGraphicsEffect(effect)

    @property
    def glass_enabled(self) -> bool:
        return self._glass

    def set_glass_enabled(self, enabled: bool) -> None:
        if self._glass == enabled:
            return
        self._glass = enabled
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(0.5, 0.5, self.width() - 1.0, self.height() - 1.0)
        radius = float(self._radius)
        if self._glass:
            painter.setBrush(self._tint)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, radius, radius)
            path = QPainterPath()
            path.addRoundedRect(rect, radius, radius)
            painter.save()
            painter.setClipPath(path)
            sheen = QLinearGradient(
                rect.topLeft(), QPointF(rect.left(), rect.top() + rect.height() * 0.62)
            )
            sheen.setColorAt(0.0, QColor(255, 255, 255, 74))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(rect, sheen)
            painter.restore()
            edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
            edge.setColorAt(0.0, QColor(255, 255, 255, 238))
            edge.setColorAt(0.52, QColor(255, 255, 255, 132))
            edge.setColorAt(1.0, QColor(112, 102, 84, 82))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QBrush(edge), 1.0))
            painter.drawRoundedRect(
                rect.adjusted(0.5, 0.5, -0.5, -0.5), radius - 0.5, radius - 0.5
            )
        else:
            painter.setBrush(QColor(SURFACE))
            painter.setPen(QPen(QColor(BORDER), 1.0))
            painter.drawRoundedRect(rect, radius, radius)


class BrandMark(QWidget):
    """Application logo mark rendered from the packaged PNG asset."""

    def __init__(self, parent: QWidget | None = None, size: int = 28) -> None:
        super().__init__(parent)
        self.setFixedSize(size, size)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        pixmap = logo_pixmap()
        if not pixmap.isNull():
            painter.drawPixmap(self.rect(), pixmap)


class StatusDot(QWidget):
    def __init__(self, color: str = MUTED, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(9, 9)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(1.0, 1.0, 7.0, 7.0)
