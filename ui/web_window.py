"""The new Article2VR window (Kit2VR look): a web page on top of the classic window.

The classic MainWindow is built as before but never shown: it stays the engine (its fields hold what is typed, its
methods fetch, zap, save and export). This class shows that state in the page and passes the page's clicks to it, so
both windows behave the same. The three browser views (live page, reader, note) are the classic ones, moved on top of
the place the page keeps free for them. `python app.py --classic` opens the old look.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QFileDialog, QVBoxLayout, QWidget

from Article2VR.core import APP_VERSION, errlog
from Article2VR.core.exporter import sanitize_filename
from Article2VR.core.fetcher import extract_domain
from Article2VR.core.fonts import FONT_NAMES, get_installed_fonts_count
from Article2VR.core.paths import APP_ROOT, LOGS_DIR, PAGES_CACHE_DIR, create_shortcuts, open_path_in_explorer
from Article2VR.ui.main_window import MainWindow
from Article2VR.ui.settings_dialog import FontDownloadThread
from Article2VR.ui.widgets import VisualTemplateBuilderDialog, stop_thread

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# The settings the page may change: key -> kind, or the allowed words.
SETTINGS = {
    "output_dir": str, "overwrite_policy": ("suffix", "skip", "overwrite"), "strip_tracking_params": bool,
    "clipboard_watcher": bool, "cookie_blocker_enabled": bool, "junk_blocker_enabled": bool,
    "browser_cookies": ("none", "chrome", "edge", "firefox", "brave"), "cookies_file": str,
    "pdf_theme": ("Warm Paper", "White"), "include_frontmatter": bool, "include_key_takeaways": bool,
    "default_tags": str, "extra_yaml": str, "download_images": bool, "optimize_images": bool,
    "image_format": ("webp", "jpg", "original"), "image_quality": (30, 100), "image_max_width": (400, 4000),
    "cache_retention_days": (1, 365),
}


class Bridge(QObject):
    """The only door between the page and Python."""
    push = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    @Slot(str, str)
    def act(self, name: str, args: str):
        # after the page's call has returned: some actions open a question and wait for the answer.
        QTimer.singleShot(0, lambda: self.window.web_call(name, args))


class _Page(QWebEnginePage):
    """The page never navigates away."""

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        return url.isLocalFile() and url.toLocalFile().replace("\\", "/").endswith("/web/index.html")

    def javaScriptConsoleMessage(self, level, message, line, source):
        errlog.log(f"web/{source.rsplit('/', 1)[-1] or 'app.js'}:{line}", RuntimeError(message))


class WebWindow(MainWindow):
    def __init__(self, db=None, standalone: bool = True) -> None:
        self._ready = False
        self._timer = None
        self._last: dict[str, str] = {}
        self._web_page = "read"
        self._hist = ("", "")               # search, domain
        self._web_fonts: FontDownloadThread | None = None
        self._font_text = ""
        super().__init__(db, standalone)

        saved_sizes = {k: self.db.get_ui_state(k) for k in ("h_splitter_sizes", "history_v_splitter_sizes")}
        defaults = {"h_splitter_sizes": [1020, 280], "history_v_splitter_sizes": [380, 200, 180]}
        self._kept_sizes = {k: v or defaults[k] for k, v in saved_sizes.items()}

        # The browser views first: they leave the classic widgets before those are hidden for good.
        self.stage = QWidget(self)
        lay = QVBoxLayout(self.stage)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.preview_tabs)
        self.preview_tabs.tabBar().hide()
        self.preview_tabs.setDocumentMode(True)
        self.preview_tabs.setStyleSheet("QTabWidget::pane { border: 0; }")
        md_lay = self.preview_tabs.widget(2).layout()
        md_lay.setContentsMargins(0, 0, 0, 0)
        md_bar = md_lay.itemAt(0).layout()                  # its buttons are drawn by the page
        for i in range(md_bar.count()):
            if md_bar.itemAt(i).widget():
                md_bar.itemAt(i).widget().hide()
        self.stage.hide()

        old = self.takeCentralWidget()                      # the classic widgets: kept, never shown
        old.setParent(self)
        old.hide()
        self.statusBar().hide()

        self.view = QWebEngineView(self)
        self.page_ = _Page(self.view)
        self.page_.setBackgroundColor(QColor("#121315" if self.theme() == "dark" else "#ffffff"))
        self.view.setPage(self.page_)
        self.bridge = Bridge(self)
        self.channel = QWebChannel(self.page_)
        self.channel.registerObject("bridge", self.bridge)
        self.page_.setWebChannel(self.channel)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.view.load(QUrl.fromLocalFile(str(WEB_DIR / "index.html")))
        self.setCentralWidget(self.view)
        self.stage.raise_()

        self._timer = QTimer(self)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self._push)
        self._timer.start()

    def theme(self) -> str:
        return "dark" if self.db.get_ui_state("web_theme", "light") == "dark" else "light"

    # ------------------------------------------------------------------ Where the classic window needs help
    def shutdown(self, confirm: bool = True) -> bool:
        if not super().shutdown(confirm):
            return False
        if self._timer:
            self._timer.stop()
        stop_thread(self._web_fonts, 500)
        return True

    def _save_ui_state(self) -> None:
        super()._save_ui_state()
        for key, value in getattr(self, "_kept_sizes", {}).items():     # hidden splitters have no real sizes
            self.db.set_ui_state(key, value)

    def _focus_url(self) -> None:
        self.view.setFocus()
        self._send("focus", what="url")

    def _open_find_bar(self) -> None:
        self.view.setFocus()
        self._send("focus", what="find")

    def _on_escape_pressed(self) -> None:
        if self._ready:
            self._send("escape")            # the page closes its own question, menu or find box first
        else:
            super()._on_escape_pressed()

    def web_escape(self) -> None:
        super()._on_escape_pressed()

    def _notify_export_saved(self, title: str, saved_path: Path) -> None:
        self._send("saved", text=f"{title}: {saved_path.name}", path=str(saved_path))

    # ------------------------------------------------------------------ Python -> page
    def _send(self, kind: str, **data) -> None:
        if self._ready:
            self.bridge.push.emit(json.dumps({"kind": kind, **data}, allow_nan=False, default=str))

    def _push(self) -> None:
        if not self._ready or self._shut_down:
            return
        builders = [("state", self._state)]
        extra = {"read": ("reader", self._reader_state), "batch": ("batch", self._batch_state),
                 "history": ("history", self._history_state), "rules": ("rules", self._rules_state),
                 "settings": ("settings", self._settings_state)}.get(self._web_page)
        if extra:
            builders.append(extra)
        for kind, build in builders:
            try:
                text = json.dumps({"kind": kind, **build()}, allow_nan=False, default=str)
                if self._last.get(kind) != text:
                    self._last[kind] = text
                    self.bridge.push.emit(text)
            except Exception as exc:                        # one broken part must not freeze the rest
                errlog.log(f"ui/web_window.py:_push {kind}", exc)

    def _state(self) -> dict:
        return {
            "theme": self.theme(),
            "status": self.status_bar.currentMessage(),
            "pending": sum(1 for it in self._batch_items if it["status"] not in ("Done", "Error")),
            "log": [line for line in self.txt_log.toPlainText().split("\n") if line][-200:],
        }

    def _reader_state(self) -> dict:
        url = self.live_view.url().toString()
        article = self.current_article
        live = url.startswith("http") or self._is_loading_live
        side = self.sidebar
        toc = []
        for i in range(side.toc_list.count()):
            item = side.toc_list.item(i)
            hid = item.data(Qt.ItemDataRole.UserRole)
            if hid:
                toc.append([item.text(), str(hid), item.font().bold()])
        # the same site "Bring all back" would clear: the live page's, else the article's
        domain = extract_domain(url) if url.startswith("http") else (article.domain if article else "")
        return {
            "url": self.edit_url.text(),
            "loading": self._is_loading_live,
            "live": live,
            "article": bool(article),
            "title": article.title if article else "",
            "words": article.word_count if article else 0,
            "minutes": article.reading_time if article else 0,
            "view": self.preview_tabs.currentIndex(),
            "raw": self.btn_md_raw.isChecked(),
            "zap": self.btn_zap.isChecked(),
            "remember": self.chk_remember_site.isChecked(),
            "cookies": self.btn_cookie_blk.isChecked(),
            "rules_here": len(self.db.get_site_rules(domain=domain)) if domain else 0,
            "exporting": self._exporting,
            "style": side.current_state(),
            "fonts": list(FONT_NAMES),
            "toc": toc,
        }

    def _batch_state(self) -> dict:
        items = []
        for it in self._batch_items:
            cells = [self.tbl_batch.item(it["row"], c) for c in range(5)]
            title, status, output = (cells[c].text() if cells[c] else "" for c in (1, 3, 4))
            items.append({"row": it["row"], "url": it["url"], "format": it["format"], "state": it["status"],
                          "status": status, "title": "" if title == "—" else title, "output": output})
        return {"items": items, "running": self._batch_running, "paused": self._batch_paused}

    def _history_state(self) -> dict:
        search, domain = self._hist
        domains = self.db.list_history_domains()
        if domain not in domains:
            domain = ""
        rows = self.db.list_history(search=search, domain=domain or "All Domains")
        keys = ("id", "title", "domain", "export_status", "word_count", "fetched_at", "url")
        out = []
        for r in rows:
            row = {k: r.get(k) for k in keys}
            row["md"] = bool(r.get("last_export_md") and os.path.exists(r["last_export_md"]))
            row["pdf"] = bool(r.get("last_export_pdf") and os.path.exists(r["last_export_pdf"]))
            out.append(row)
        return {"rows": out, "domains": domains, "domain": domain, "report": self.txt_report.toPlainText(),
                "columns": self.db.get_ui_state("web_history_cols")}

    def _rules_state(self) -> dict:
        return {"rules": self.db.get_site_rules()}

    def _settings_state(self) -> dict:
        s = self.settings
        files = list(PAGES_CACHE_DIR.glob("*.json.gz")) if PAGES_CACHE_DIR.exists() else []
        mode = str(s.get("filename_mode", "template"))
        template = str(s.get("filename_template", "{title} - {domain} - {date}"))
        try:
            sample = "the-quiet-harbour" if mode == "url_slug" else sanitize_filename(template.format(
                title="The Quiet Harbour", domain="example.com", author="Avery Quill", date="06-12-26",
                slug="the-quiet-harbour"))
        except (KeyError, IndexError, ValueError, AttributeError):
            sample = "The Quiet Harbour - example.com - 06-12-26"
        return {
            "values": {k: s.get(k) for k in SETTINGS},
            "presets": s.get("output_presets", []),
            "naming": "The name from the link" if mode == "url_slug" else template,
            "sample": sample + ".md",
            "fonts": self._font_text or f"{get_installed_fonts_count()} of {len(FONT_NAMES)} installed",
            "downloading": self._web_fonts is not None,
            "cache": f"{len(files)} saved copies, {sum(f.stat().st_size for f in files) / 1024:.0f} KB",
            "version": APP_VERSION,
        }

    # ------------------------------------------------------------------ page -> Python
    def web_call(self, name: str, args: str) -> None:
        if self._shut_down:
            return
        try:
            getattr(self, "web_" + name)(**json.loads(args or "{}"))
        except Exception as exc:
            errlog.log(f"ui/web_window.py:web_{name}", exc)
            self._send("toast", text=f"That did not work: {exc}")
        self._push()

    def web_ready(self) -> None:
        self._ready = True
        self._last.clear()

    def web_theme(self, theme: str) -> None:
        self.db.set_ui_state("web_theme", "dark" if theme == "dark" else "light")
        self.page_.setBackgroundColor(QColor("#121315" if theme == "dark" else "#ffffff"))

    def web_page(self, page: str) -> None:
        self._web_page = page
        self._last.pop({"read": "reader"}.get(page, page), None)        # a page just opened gets its data again
        if page != "read":
            self.stage.hide()

    def web_stage(self, rect: list | None = None) -> None:
        """Where the page keeps room for the browser views; no rect: a question or a menu is over it."""
        if rect and self._web_page == "read":
            x, y, w, h = (int(v) for v in rect)
            self.stage.setGeometry(self.view.x() + x, self.view.y() + y, max(0, w), max(0, h))
            self.stage.show()
            self.stage.raise_()
        else:
            self.stage.hide()

    # --- reading
    def web_fetch(self, url: str | None = None) -> None:
        if url is not None:
            if self._is_loading_live:
                self._on_fetch_clicked()            # stops the page still loading
            self.edit_url.setText(url)
            self.preview_tabs.setCurrentIndex(0)
        self._on_fetch_clicked()

    def web_url(self, url: str) -> None:
        self.edit_url.setText(url)

    def web_reextract(self) -> None:
        self._extract_from_live_preview()

    def web_show(self, view: int) -> None:
        self.preview_tabs.setCurrentIndex(max(0, min(2, int(view))))

    def web_raw(self, raw: bool) -> None:
        self._switch_md_view(not raw)

    def web_md(self, what: str) -> None:
        {"copy": self._copy_markdown_to_clipboard, "refresh": self._refresh_markdown_preview}[what]()

    def web_cookies(self, on: bool) -> None:
        self.btn_cookie_blk.setChecked(bool(on))

    def web_zap(self, on: bool) -> None:
        self.btn_zap.setChecked(bool(on))
        if on:
            self.live_view.setFocus()

    def web_remember(self, on: bool) -> None:
        self.chk_remember_site.setChecked(bool(on))

    def web_unzap(self) -> None:
        self.live_view.page().runJavaScript("window.A2VR_LIVE && window.A2VR_LIVE.undoZap();")

    def web_restore(self) -> None:
        self._on_restore_clicked()

    def web_look(self, key: str, value) -> None:
        side = self.sidebar
        if key == "reader_font" and value in FONT_NAMES:
            side._set_font(value)
        elif key == "reader_text_size":
            side._step_size(int(value) - side._text_size)
        elif key == "reader_line_spacing":
            side._set_line_spacing(value)
        elif key == "reader_content_width":
            side._set_content_width(value)
        elif key == "reader_theme":
            side._set_theme(value)

    def web_heading(self, id: str) -> None:
        self._on_toc_heading_clicked(id)

    def web_find(self, text: str, back: bool = False) -> None:
        if not text:
            self._on_find_closed()
        elif back:
            self._on_find_prev(text)
        else:
            self._on_find_next(text)

    def web_save(self, what: str) -> None:
        {"md": self._export_markdown_clicked, "pdf": self._export_pdf_clicked, "both": self._export_both_clicked}[what]()

    def web_output(self) -> None:
        open_path_in_explorer(self.settings.get("output_dir", "."))

    def web_reveal(self, path: str) -> None:
        open_path_in_explorer(path)

    # --- batch
    def web_batch_add(self, text: str, format: str) -> None:
        self.txt_batch_urls.setPlainText(text)
        self.cmb_batch_fmt.setCurrentText(format)
        self._add_batch_urls()

    def web_batch_import(self) -> None:
        self.txt_batch_urls.clear()
        self._import_batch_txt()
        text = self.txt_batch_urls.toPlainText()
        self.txt_batch_urls.clear()
        if text:
            self._send("links", text=text)

    def web_batch(self, what: str) -> None:
        if what == "start":
            if self._batch_paused:
                self.btn_batch_pause.setChecked(False)
            else:
                self._start_batch()
        elif what == "pause":
            self.btn_batch_pause.setChecked(True)
        elif what == "stop":
            self._stop_batch()
        elif what == "clear":
            if self._batch_running:
                self._send("toast", text="Stop the list first, then clear it.")
            else:
                self._clear_done_batch()

    def web_batch_remove(self, row: int, url: str) -> None:
        it = next((i for i in self._batch_items if i["row"] == row and i["url"] == url), None)
        if it is None or it is self._batch_active:
            return
        self._batch_items.remove(it)
        self.tbl_batch.removeRow(it["row"])
        for other in self._batch_items:                     # rows are found by number
            if other["row"] > it["row"]:
                other["row"] -= 1

    # --- history
    def web_hist_find(self, search: str, domain: str) -> None:
        self._hist = (search, domain)

    def web_hist_columns(self, columns: list) -> None:
        self.db.set_ui_state("web_history_cols", columns)

    def _record(self, id: int) -> dict | None:
        """Choose this entry in the classic table (its methods work on the chosen row)."""
        self.edit_hist_search.clear()
        self.cmb_hist_domain.setCurrentIndex(0)
        self._reload_history_table()
        for row in range(self.tbl_history.rowCount()):
            rec = self.tbl_history.item(row, 0).data(Qt.ItemDataRole.UserRole)
            if rec["id"] == id:
                self.tbl_history.clearSelection()
                self.tbl_history.selectRow(row)
                return rec
        self._send("toast", text="That entry is no longer there.")
        return None

    def web_hist_select(self, id: int) -> None:
        self._record(id)

    def web_hist(self, what: str, id: int) -> None:
        rec = self._record(id)
        if not rec:
            return
        if what == "load":
            self._load_selected_history()
            self._send("go", page="read")
        elif what == "live":
            self._send("go", page="read")
            self.web_fetch(rec["url"])
        elif what == "md" and rec.get("last_export_md"):
            open_path_in_explorer(rec["last_export_md"])
        elif what == "pdf" and rec.get("last_export_pdf"):
            open_path_in_explorer(rec["last_export_pdf"])
        elif what == "copy":
            QApplication.clipboard().setText(rec["url"])
            self._send("toast", text="Link copied.")

    def web_hist_delete(self, ids: list) -> None:
        self.db.delete_history_items([int(i) for i in ids])
        self._reload_history_table()

    def web_hist_clear(self) -> None:
        self.db.clear_history()
        self._reload_history_table()

    # --- activity log
    def web_log(self, what: str) -> None:
        if what == "copy":
            QApplication.clipboard().setText(self.txt_log.toPlainText())
            self._send("toast", text="Log copied.")
        elif what == "clear":
            self.txt_log.clear()
        elif what == "folder":
            open_path_in_explorer(LOGS_DIR)

    # --- site rules
    def web_rule_add(self, domain: str, selector: str, note: str = "Manual", enabled: bool = True) -> None:
        if not self.db.add_site_rule(domain, selector, note, enabled):
            self._send("toast", text="Not added: give a site and a selector with a class or id, not a bare tag.")

    def web_rule_toggle(self, id: int, on: bool) -> None:
        self.db.toggle_site_rule(int(id), bool(on))

    def web_rule_delete(self, id: int) -> None:
        self.db.delete_site_rules([int(id)])

    # --- settings
    def _save(self, values: dict) -> None:
        self.db.save_settings(values)
        self._apply_settings()

    def web_set(self, key: str, value) -> None:
        kind = SETTINGS.get(key)
        if kind is None:
            return
        if kind is bool:
            value = bool(value)
        elif kind is str:
            value = str(value).strip()
        elif isinstance(kind[0], int):
            self._send("redo")              # the box shows what was really saved
            try:
                value = max(kind[0], min(kind[1], int(float(value))))
            except (ValueError, OverflowError):
                return
        elif value not in kind:
            return
        self._save({key: value})

    def web_browse(self, key: str) -> None:
        if key == "output_dir":
            path = QFileDialog.getExistingDirectory(self, "Select Output Folder", str(self.settings.get(key, "")))
        elif key == "cookies_file":
            path, _ = QFileDialog.getOpenFileName(self, "Select cookies.txt", "", "Text Files (*.txt);;All Files (*)")
        else:
            return
        if path:
            self._save({key: path})

    def web_preset_add(self, name: str) -> None:
        if not name.strip():
            return
        folder = QFileDialog.getExistingDirectory(self, "Choose the folder", str(self.settings.get("output_dir", "")))
        if folder:
            presets = [*self.settings.get("output_presets", []), {"name": name.strip(), "path": folder}]
            self._save({"output_presets": presets, "output_dir": folder})

    def web_preset_remove(self, index: int) -> None:
        presets = list(self.settings.get("output_presets", []))
        if len(presets) > 1 and 0 <= index < len(presets):
            presets.pop(index)
            self._save({"output_presets": presets})

    def web_naming(self) -> None:
        dlg = VisualTemplateBuilderDialog(str(self.settings.get("filename_mode", "template")),
                                          str(self.settings.get("filename_template", "")), self)
        if dlg.exec():
            mode, template = dlg.result_values()
            self._save({"filename_mode": mode, "filename_template": template})

    def web_fonts(self) -> None:
        if self._web_fonts is not None:
            return
        self._web_fonts = FontDownloadThread(self)
        self._web_fonts.progress.connect(self._font_progress)
        self._web_fonts.done.connect(self._font_done)
        self._web_fonts.start()

    def _font_progress(self, pct: int, msg: str) -> None:
        self._font_text = f"{msg} ({pct}%)"

    def _font_done(self, ok: int, errs: list) -> None:
        self._web_fonts, self._font_text = None, ""
        self._send("toast", text=f"Fonts: {ok} of {len(FONT_NAMES)}" + (f", {len(errs)} failed" if errs else " ready"))

    def web_cache_clear(self) -> None:
        for f in PAGES_CACHE_DIR.glob("*.json.gz") if PAGES_CACHE_DIR.exists() else []:
            try:
                f.unlink()
            except OSError as exc:
                errlog.log("ui/web_window.py:web_cache_clear", exc)

    def web_backup(self, what: str) -> None:
        if what == "export":
            path, _ = QFileDialog.getSaveFileName(self, "Export Backup JSON", "Article2VR_backup.json", "JSON (*.json)")
            if path:
                self.db.export_backup_json(Path(path))
                self._send("toast", text="Backup saved.")
            return
        path, _ = QFileDialog.getOpenFileName(self, "Import Backup JSON", "", "JSON (*.json)")
        if path:
            try:
                n_set, n_rules = self.db.import_backup_json(Path(path))
            except (OSError, ValueError) as exc:
                self._send("toast", text=f"Could not read this backup. Nothing was changed. {exc}")
                return
            self._apply_settings()
            self._send("toast", text=f"Imported {n_set} settings and {n_rules} site rules.")

    def web_shortcuts(self) -> None:
        created = create_shortcuts()
        self._send("toast", text=f"Shortcuts created: {len(created)}" if created else "Could not create the shortcuts.")

    def web_app_folder(self) -> None:
        open_path_in_explorer(APP_ROOT)
