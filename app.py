from __future__ import annotations
import os
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QLockFile, QObject
from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)
from PySide6.QtWidgets import QApplication, QComboBox, QMessageBox

APPS_DIR = str(Path(__file__).resolve().parent.parent)
if APPS_DIR not in sys.path:
    sys.path.insert(0, APPS_DIR)

from Article2VR.core import APP_NAME, APP_USER_MODEL_ID
from Article2VR.core.db import AppDatabase
from Article2VR.core.paths import ensure_dirs
from Article2VR.ui.main_window import MainWindow
from Article2VR.ui.styles import build_stylesheet
from Article2VR.ui.web_window import WebWindow
from Article2VR.core import errlog


class _NoWheelComboFilter(QObject):
    """Blocks accidental mouse-wheel changes on all QComboBox widgets."""
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if isinstance(obj, QComboBox) and event.type() == QEvent.Type.Wheel:
            event.ignore()
            return True
        return super().eventFilter(obj, event)


def _set_windows_app_id() -> None:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception as _e:
            errlog.log("app.py:_set_windows_app_id", _e)


def main() -> int:
    ensure_dirs()
    _set_windows_app_id()

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyle("Fusion")
    # Run alone, the whole application keeps this look (dialogs, tooltips).
    # The main window also sets it on itself, for when Hub2VR hosts it.
    app.setStyleSheet(build_stylesheet())

    # One copy at a time: Hub2VR takes the same lock before it loads Article2VR
    # (both would share the browser profile in cache\\web_profile).
    lock = QLockFile(os.path.join(tempfile.gettempdir(), "vr-article2vr.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(100):
        QMessageBox.information(None, APP_NAME, f"{APP_NAME} is already open, on its own or in Hub2VR.")
        return 0

    wheel_filter = _NoWheelComboFilter(app)
    app.installEventFilter(wheel_filter)

    db = AppDatabase()
    # --classic: the old look (Launch_Classic.bat)
    win = (MainWindow if "--classic" in sys.argv else WebWindow)(db, standalone=True)
    win.show()
    from Article2VR.ui import titleline
    lines = titleline.start(app, win, "#ff8a1f")  # noqa: F841 - the bright line on the title bars (Kit2VR)
    code = app.exec()
    # The window asked Qt to delete its web pages first and the browser profile after them: do it now, in that order.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        err_file = Path(tempfile.gettempdir()) / "article2vr-error.log"
        err_file.write_text(traceback.format_exc(), encoding="utf-8")
        raise
