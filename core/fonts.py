from __future__ import annotations
import re
from pathlib import Path
from typing import Callable
import requests

from Article2VR.core.paths import FONTS_DIR, append_log
from Article2VR.core import errlog

# 8 popular 100% open-source fonts (SIL OFL / Apache 2.0), including Lato and Roboto
FONT_SPECS: dict[str, dict[str, str]] = {
    "Lato": {
        "css_family": "'Lato', 'Segoe UI', sans-serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Lato:ital,wght@0,400;0,700;1,400&display=swap",
        "file_prefix": "Lato",
    },
    "Roboto": {
        "css_family": "'Roboto', 'Segoe UI', sans-serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Roboto:ital,wght@0,400;0,500;0,700;1,400&display=swap",
        "file_prefix": "Roboto",
    },
    "Inter": {
        "css_family": "'Inter', 'Segoe UI', sans-serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap",
        "file_prefix": "Inter",
    },
    "Open Sans": {
        "css_family": "'Open Sans', 'Segoe UI', sans-serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Open+Sans:ital,wght@0,400;0,600;0,700;1,400&display=swap",
        "file_prefix": "OpenSans",
    },
    "Merriweather": {
        "css_family": "'Merriweather', Georgia, serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Merriweather:ital,wght@0,400;0,700;1,400&display=swap",
        "file_prefix": "Merriweather",
    },
    "Lora": {
        "css_family": "'Lora', Georgia, serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Lora:ital,wght@0,400;0,600;0,700;1,400&display=swap",
        "file_prefix": "Lora",
    },
    "Source Serif": {
        "css_family": "'Source Serif 4', Georgia, serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Source+Serif+4:ital,opsz,wght@0,8..60,400;0,8..60,600;0,8..60,700;1,8..60,400&display=swap",
        "file_prefix": "SourceSerif4",
    },
    "Literata": {
        "css_family": "'Literata', Georgia, serif",
        "google_css": "https://fonts.googleapis.com/css2?family=Literata:ital,opsz,wght@0,7..72,400;0,7..72,600;0,7..72,700;1,7..72,400&display=swap",
        "file_prefix": "Literata",
    },
}

FONT_NAMES: list[str] = list(FONT_SPECS.keys())


def get_installed_fonts_count() -> int:
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    count = 0
    for spec in FONT_SPECS.values():
        if (FONTS_DIR / f"{spec['file_prefix']}.css").exists():
            count += 1
    return count


def download_all_fonts(
    progress_cb: Callable[[int, str], None] | None = None, cancel_check: Callable[[], bool] | None = None
) -> tuple[int, list[str]]:
    """Downloads local .woff2/.ttf font faces into assets/fonts/ for 100% offline preview & PDF export."""
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    ok = 0
    errors: list[str] = []
    total = len(FONT_SPECS)

    for idx, (name, spec) in enumerate(FONT_SPECS.items(), start=1):
        if cancel_check and cancel_check():
            return ok, errors
        prefix = spec["file_prefix"]
        css_file = FONTS_DIR / f"{prefix}.css"
        if progress_cb:
            progress_cb(int((idx - 1) / total * 100), f"Downloading font: {name}...")
        try:
            r = requests.get(spec["google_css"], headers=headers, timeout=15)
            r.raise_for_status()
            css_text = r.text
            urls = re.findall(r"url\((https://[^)]+)\)", css_text)
            local_css = css_text
            for u_idx, font_url in enumerate(urls):
                ext = ".woff2" if ".woff2" in font_url else ".ttf"
                fname = f"{prefix}_{u_idx}{ext}"
                fpath = FONTS_DIR / fname
                if cancel_check and cancel_check():
                    return ok, errors
                if not fpath.exists():
                    fr = requests.get(font_url, headers=headers, timeout=20)
                    fr.raise_for_status()
                    fpath.write_bytes(fr.content)
                local_css = local_css.replace(font_url, f"__LOCAL_FONT__:{fname}")
            css_file.write_text(local_css, encoding="utf-8")
            ok += 1
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            append_log(f"[Fonts] Failed to download {name}: {exc}")

    if progress_cb:
        progress_cb(100, f"Fonts ready ({ok}/{total})")
    return ok, errors


def _resolve_local_file_uris(css_text: str) -> str:
    """Resolves __LOCAL_FONT__:fname (or legacy file:///) to valid file:/// URIs inside assets/fonts/."""
    def _repl_token(m):
        fpath = (FONTS_DIR / m.group(1)).resolve()
        return f"url('{fpath.as_uri()}')" if fpath.exists() else m.group(0)

    out = re.sub(r"url\(__LOCAL_FONT__:([^)]+)\)", _repl_token, css_text)

    def _repl_file(m):
        fname = Path(m.group(1).strip("'\"")).name
        fpath = (FONTS_DIR / fname).resolve()
        return f"url('{fpath.as_uri()}')" if fpath.exists() else m.group(0)

    out = re.sub(r"url\((file:///[^)]+)\)", _repl_file, out)
    return out


def build_all_font_face_css() -> tuple[str, list[str]]:
    """Returns (local_file_uri_css, remote_google_css_links) for all 8 fonts."""
    local_parts: list[str] = []
    remote_links: list[str] = []
    for spec in FONT_SPECS.values():
        css_file = FONTS_DIR / f"{spec['file_prefix']}.css"
        if css_file.exists():
            try:
                raw = css_file.read_text(encoding="utf-8")
                local_parts.append(_resolve_local_file_uris(raw))
                continue
            except Exception as _e:
                errlog.log("core/fonts.py:build_all_font_face_css", _e)
        remote_links.append(spec["google_css"])
    return "\n".join(local_parts), remote_links


def get_font_css_family(selected_font: str) -> str:
    spec = FONT_SPECS.get(selected_font, FONT_SPECS["Lato"])
    return spec["css_family"]
