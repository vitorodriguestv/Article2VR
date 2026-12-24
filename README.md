# Article2VR

A local desktop reader for web articles. Paste a link, remove the clutter, read it your way, and export clean Markdown or PDF. No AI, no cloud, no account.

![Article2VR](docs/screenshot.png)

## Features
- **Article Preview:** a live Chromium view with a persistent login, so paid sites keep working. Cookie banners and ads are blocked.
- **Zap Elements:** click anything to remove it before export. Remember the rule per site.
- **Reader Mode:** three-step text extraction (trafilatura, readability, BeautifulSoup). Eight offline fonts, text size, line spacing, content width, four canvases and a table of contents.
- **Markdown export** with local images (Obsidian friendly), **PDF export**, or both. Filename templates.
- **Batch Queue** and **History** with saved page snapshots.

## Run it
Windows, Python 3.14.
1. Double-click `Launch.bat`. The first run creates a `.venv` and installs the packages (`Setup.bat`).
2. Optional: run `Create_Shortcut.bat` for Desktop and Start Menu shortcuts.
3. Problems? Run `Launch_Debug.bat` to see the console.
4. The old window: `Launch_Classic.bat`.

Built with PySide6 (Qt WebEngine), trafilatura, readability-lxml, BeautifulSoup and markdownify.

## Data
All data stays in the app folder (`app_data.db`, `cache`, `logs`) and is ignored by git.

## Licence
MIT
