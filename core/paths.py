from __future__ import annotations
import os
import sys
import subprocess
from pathlib import Path
from datetime import datetime
from Article2VR.core import errlog

APP_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = APP_ROOT / "assets"
FONTS_DIR = ASSETS_DIR / "fonts"
CACHE_DIR = APP_ROOT / "cache"
PAGES_CACHE_DIR = CACHE_DIR / "pages"
IMAGES_CACHE_DIR = CACHE_DIR / "images"
WEB_PROFILE_DIR = CACHE_DIR / "web_profile"
LOGS_DIR = APP_ROOT / "logs"
DB_PATH = APP_ROOT / "app_data.db"

DEFAULT_OUTPUT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "Article2VR")


def ensure_dirs() -> None:
    for d in (ASSETS_DIR, FONTS_DIR, CACHE_DIR, PAGES_CACHE_DIR, IMAGES_CACHE_DIR, WEB_PROFILE_DIR, LOGS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def get_daily_log_path() -> Path:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    return LOGS_DIR / f"{datetime.now().strftime('%d-%m-%y')}.log"


def append_log(message: str) -> None:
    try:
        ts = datetime.now().strftime("%H:%M:%S")
        with open(get_daily_log_path(), "a", encoding="utf-8") as f:
            f.write(f"[{ts}] {message}\n")
    except Exception as _e:
        errlog.log("core/paths.py:append_log", _e)


def open_path_in_explorer(path: str | Path) -> None:
    p = Path(path)
    if not p.exists():
        p = p.parent
    if not p.exists():
        return
    if sys.platform == "win32":
        if p.is_file():
            subprocess.Popen(["explorer", "/select,", str(p)])
        else:
            os.startfile(str(p))
    else:
        subprocess.Popen(["xdg-open", str(p)])


def _get_win_special_folder(csidl: int) -> Path | None:
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        res = ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        if res == 0 and buf.value:
            return Path(buf.value)
    except Exception as _e:
        errlog.log("core/paths.py:_get_win_special_folder", _e)
    return None


def create_shortcuts() -> list[str]:
    created: list[str] = []
    if sys.platform != "win32":
        return created
    # Own environment (.venv in the app folder) since the Hub2VR retirement (19/12/2026).
    pythonw = APP_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    target = str(pythonw if pythonw.exists() else Path(sys.executable))
    args = f'"{APP_ROOT / "app.py"}"'
    icon = str(ASSETS_DIR / "app_icon.ico")
    workdir = str(APP_ROOT)

    desktop = _get_win_special_folder(0x0010) or (Path.home() / "Desktop")
    start_menu = _get_win_special_folder(0x0002)
    destinations = [desktop / "Article2VR.lnk"]
    if start_menu and start_menu.exists():
        destinations.append(start_menu / "Article2VR.lnk")

    for lnk in destinations:
        # The paths go as environment values, so an apostrophe or a $ in a folder name is never read as code.
        ps_lines = [
            '$s = (New-Object -COM WScript.Shell).CreateShortcut($env:A2VR_LNK)',
            '$s.TargetPath = $env:A2VR_TARGET',
            '$s.Arguments = $env:A2VR_ARGS',
            '$s.WorkingDirectory = $env:A2VR_WORKDIR',
            '$s.IconLocation = $env:A2VR_ICON',
            '$s.Description = "Article2VR - Portable Web Article Reader & Exporter"',
            '$s.Save()',
        ]
        ps = "; ".join(ps_lines)
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                check=True,
                creationflags=0x08000000,
                env={**os.environ, "A2VR_LNK": str(lnk), "A2VR_TARGET": target, "A2VR_ARGS": args,
                     "A2VR_WORKDIR": workdir, "A2VR_ICON": icon},
            )
            created.append(str(lnk))
        except Exception as _e:
            errlog.log("core/paths.py:create_shortcuts", _e)
    return created
