"""What Hub2VR needs from Article2VR. Not used when Article2VR runs on its own.

Article2VR uses Qt's browser engine (QtWebEngine). It needs nothing set
before the hub's QApplication (checked with PySide6 6.12.1 on Python 3.14).
Run Article2VR either alone or inside Hub2VR, never both at once: both would
use the same browser profile folder (cache\\web_profile).
"""
from Article2VR.core import APP_NAME
from Article2VR.core.paths import ASSETS_DIR, ensure_dirs
from Article2VR.ui.main_window import MainWindow

NAME = APP_NAME
ICON = str(ASSETS_DIR / "app_icon.png")


def create_widget() -> MainWindow:
    """Build the page. Its startup work (history, font check) starts by itself."""
    ensure_dirs()
    return MainWindow(standalone=False)


def is_busy(widget: MainWindow) -> bool:
    return widget.is_busy()


def show_settings(widget: MainWindow) -> None:
    widget.show_settings()


def shutdown(widget: MainWindow, confirm: bool = True) -> bool:
    """Stop work and save. Inside the hub this also releases the browser profile,
    so after it returns True the hub deletes the page (widget.deleteLater())."""
    return widget.shutdown(confirm)
