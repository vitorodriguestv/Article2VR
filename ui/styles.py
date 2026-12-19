from __future__ import annotations
import sys
from PySide6.QtWidgets import QWidget

from Article2VR.core.paths import ASSETS_DIR
from Article2VR.core import errlog


def apply_dark_titlebar(widget: QWidget) -> None:
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        val = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (Win11 / Win10 2004+) or 19 (older Win10)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception as _e:
        errlog.log("ui/styles.py:apply_dark_titlebar", _e)


def build_stylesheet() -> str:
    tick_uri = (ASSETS_DIR / "tick_black.png").resolve().as_posix()
    up_uri = (ASSETS_DIR / "arrow_up.png").resolve().as_posix()
    down_uri = (ASSETS_DIR / "arrow_down.png").resolve().as_posix()
    chev_uri = (ASSETS_DIR / "chevron_down.png").resolve().as_posix()

    return f"""
    QMainWindow, QDialog, QWidget {{
        background-color: #181a1f;
        color: #e4e6eb;
        font-family: "Segoe UI", sans-serif;
        font-size: 9.5pt;
    }}
    QMenuBar, QMenu {{
        background-color: #1f2228;
        color: #e4e6eb;
        border: 1px solid #30343e;
    }}
    QMenu::item {{
        padding: 6px 20px;
    }}
    QMenu::item:selected {{
        background-color: #f59e0b;
        color: #181a1f;
    }}
    QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QComboBox {{
        background-color: #20232a;
        color: #eceef2;
        border: 1px solid #343844;
        border-radius: 5px;
        padding: 5px 8px;
        selection-background-color: #f59e0b;
        selection-color: #181a1f;
    }}
    QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QComboBox:focus {{
        border: 1px solid #f59e0b;
    }}
    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 22px;
        border-left: 1px solid #343844;
    }}
    QComboBox::down-arrow {{
        image: url("{chev_uri}");
        width: 10px;
        height: 6px;
    }}
    QComboBox QAbstractItemView {{
        background-color: #20232a;
        color: #eceef2;
        border: 1px solid #3c4150;
        selection-background-color: #f59e0b;
        selection-color: #181a1f;
        outline: none;
    }}
    QSpinBox {{
        padding-right: 22px;
    }}
    QSpinBox::up-button, QSpinBox::down-button {{
        width: 18px;
        background-color: #262a33;
        border-left: 1px solid #343844;
    }}
    QSpinBox::up-button:hover, QSpinBox::down-button:hover {{
        background-color: #323744;
    }}
    QSpinBox::up-arrow {{
        image: url("{up_uri}");
        width: 8px;
        height: 5px;
    }}
    QSpinBox::down-arrow {{
        image: url("{down_uri}");
        width: 8px;
        height: 5px;
    }}
    QPushButton {{
        background-color: #242730;
        color: #e4e6eb;
        border: 1px solid #383d4a;
        border-radius: 5px;
        padding: 6px 14px;
        font-weight: 600;
    }}
    QPushButton:hover {{
        background-color: #2e323d;
        border-color: #4b5263;
    }}
    QPushButton:pressed {{
        background-color: #1f222a;
    }}
    QPushButton:disabled {{
        color: #6c7280;
        background-color: #1d2027;
        border-color: #2a2e38;
    }}
    QPushButton[accent="true"] {{
        background-color: #f59e0b;
        color: #181a1f;
        border: 1px solid #f59e0b;
        font-weight: 700;
    }}
    QPushButton[accent="true"]:hover {{
        background-color: #fbbf24;
        border-color: #fbbf24;
    }}
    QPushButton[danger="true"] {{
        background-color: #dc2626;
        color: #ffffff;
        border: 1px solid #dc2626;
        font-weight: 700;
    }}
    QPushButton[danger="true"]:hover {{
        background-color: #ef4444;
    }}
    QPushButton:checked {{
        background-color: #f59e0b;
        color: #181a1f;
        border: 1px solid #f59e0b;
        font-weight: 700;
    }}
    QCheckBox {{
        spacing: 7px;
        color: #e4e6eb;
    }}
    QCheckBox::indicator {{
        width: 15px;
        height: 15px;
        border-radius: 3px;
        border: 1px solid #4c5263;
        background-color: #20232a;
    }}
    QCheckBox::indicator:checked {{
        background-color: #f59e0b;
        border-color: #f59e0b;
        image: url("{tick_uri}");
    }}
    QGroupBox {{
        border: 1px solid #2e323e;
        border-radius: 6px;
        margin-top: 10px;
        padding-top: 10px;
        font-weight: 600;
        color: #d4d8e2;
    }}
    QGroupBox::title {{
        subcontrol-origin: margin;
        left: 10px;
        padding: 0 6px;
    }}
    QTabWidget::pane {{
        border: 1px solid #2c303b;
        background-color: #181a1f;
        border-radius: 4px;
    }}
    QTabBar::tab {{
        background-color: #1f2229;
        color: #9ca3af;
        border: 1px solid #2c303b;
        border-bottom: none;
        padding: 7px 14px;
        margin-right: 2px;
        border-top-left-radius: 5px;
        border-top-right-radius: 5px;
        font-weight: 500;
    }}
    QTabBar::tab:selected {{
        background-color: #262a34;
        color: #f59e0b;
        border-color: #3c4150;
        font-weight: 600;
    }}
    QTabBar::tab:hover:!selected {{
        color: #e4e6eb;
        background-color: #242832;
    }}
    QTableWidget {{
        background-color: #1b1d23;
        alternate-background-color: #1f2229;
        gridline-color: #2a2e38;
        border: 1px solid #2c303b;
        selection-background-color: #3a301c;
        selection-color: #fde68a;
    }}
    QHeaderView::section {{
        background-color: #22252d;
        color: #cbd1dc;
        padding: 6px 8px;
        border: none;
        border-right: 1px solid #2f3440;
        border-bottom: 1px solid #2f3440;
        font-weight: 600;
    }}
    QSplitter::handle {{
        background-color: #262933;
    }}
    QSplitter::handle:hover {{
        background-color: #f59e0b;
    }}
    QScrollBar:vertical {{
        background: #1b1d23;
        width: 10px;
        margin: 0px;
    }}
    QScrollBar::handle:vertical {{
        background: #3a3f4d;
        min-height: 28px;
        border-radius: 5px;
    }}
    QScrollBar::handle:vertical:hover {{
        background: #f59e0b;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
        height: 0px;
    }}
    QScrollBar:horizontal {{
        background: #1b1d23;
        height: 10px;
        margin: 0px;
    }}
    QScrollBar::handle:horizontal {{
        background: #3a3f4d;
        min-width: 28px;
        border-radius: 5px;
    }}
    QScrollBar::handle:horizontal:hover {{
        background: #f59e0b;
    }}
    QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
        width: 0px;
    }}
    QStatusBar {{
        background-color: #15171c;
        color: #9ca3af;
        border-top: 1px solid #272b35;
    }}
    """
