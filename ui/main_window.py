from __future__ import annotations
import json
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QDateTime, QEvent, QMarginsF, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPageLayout, QPageSize, QPixmap, QShortcut
from PySide6.QtNetwork import QNetworkCookie
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInterceptor
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QStatusBar,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from Article2VR.core import APP_NAME
from Article2VR.core.cookie_blocker import build_blocker_css, should_block_network_host
from Article2VR.core.db import AppDatabase
from Article2VR.core.exporter import (
    build_base_filename,
    build_extraction_report,
    export_markdown_file,
    html_to_markdown,
    resolve_output_path,
)
from Article2VR.core.fetcher import (
    ArticleData,
    clean_url,
    extract_article_from_html,
    extract_domain,
    fetch_and_extract_article,
    load_snapshot,
)
from Article2VR.core.fonts import FONT_NAMES, download_all_fonts, get_font_css_family, get_installed_fonts_count
from Article2VR.core.paths import ASSETS_DIR, CACHE_DIR, LOGS_DIR, WEB_PROFILE_DIR, append_log, open_path_in_explorer
from Article2VR.ui.reader_template import CONTENT_WIDTHS, LINE_HEIGHTS, THEMES, build_article_html, build_live_zapper_js, build_obsidian_preview_html
from Article2VR.ui.settings_dialog import SettingsDialog
from Article2VR.ui.styles import apply_dark_titlebar, build_stylesheet
from Article2VR.ui.widgets import BaseDialog, FindBar, SmartTableWidget, TypographySidebar, stop_thread
from Article2VR.core import errlog


class CookieAdInterceptor(QWebEngineUrlRequestInterceptor):
    """Blocks cookie consent (CMP) scripts and ad networks at the Chromium network layer before they load."""
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.block_cookies = True
        self.block_ads = True

    def interceptRequest(self, info) -> None:
        host = info.requestUrl().host()
        if should_block_network_host(host, block_cookies=self.block_cookies, block_ads=self.block_ads):
            info.block(True)


class LoginPopupDialog(BaseDialog):
    """Handles window.open / OAuth / Sign-In popups while sharing Article2VR's persistent Chromium profile."""
    def __init__(self, profile: QWebEngineProfile, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign In")
        self.resize(520, 680)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.view = QWebEngineView(self)
        self.page = QWebEnginePage(profile, self.view)
        self.page.windowCloseRequested.connect(self.accept)
        self.view.setPage(self.page)
        lay.addWidget(self.view)


class ArticleWebPage(QWebEnginePage):
    event_received = Signal(str, object)

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._popups: list[LoginPopupDialog] = []
        self.zap_mode: bool = False

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if self.zap_mode and is_main_frame:
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)

    def createWindow(self, _type):
        if self.zap_mode:
            return None
        dlg = LoginPopupDialog(self.profile(), self.parent())
        self._popups.append(dlg)
        dlg.finished.connect(lambda _r, d=dlg: self._popups.remove(d) if d in self._popups else None)
        dlg.show()
        return dlg.page

    def javaScriptConsoleMessage(self, level, message: str, lineNumber: int, sourceID: str) -> None:
        if message.startswith("A2VR_EVENT:"):
            raw = message[len("A2VR_EVENT:"):]
            try:
                data = json.loads(raw)
                self.event_received.emit(str(data.get("type", "")), data.get("payload"))
            except Exception as _e:
                errlog.log("ui/main_window.py:ArticleWebPage.javaScriptConsoleMessage", _e)


class BatchFetchWorker(QThread):
    finished_ok = Signal(object)
    finished_err = Signal(str)

    def __init__(self, url: str, settings: dict[str, Any], site_selectors: list[str], parent=None) -> None:
        super().__init__(parent)
        self.url = url
        self.settings = dict(settings)
        self.site_selectors = list(site_selectors)

    def run(self) -> None:
        try:
            article = fetch_and_extract_article(
                self.url, self.settings, site_selectors=self.site_selectors, cancel_check=self.isInterruptionRequested
            )
            self.finished_ok.emit(article)
        except Exception as exc:
            self.finished_err.emit(str(exc))


class MarkdownExportWorker(QThread):
    """Writes one note and downloads its pictures away from the window, so a slow site never freezes it."""
    finished_export = Signal(object, str, object, str)  # path or None, text, numbers, error

    def __init__(self, article: ArticleData, body_html: str, settings: dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.article, self.body_html, self.settings = article, body_html, dict(settings)

    def run(self) -> None:
        try:
            path, text, stats = export_markdown_file(
                self.article, self.body_html, self.settings, flavor="obsidian", cancel_check=self.isInterruptionRequested
            )
            self.finished_export.emit(path, text, stats, "")
        except Exception as exc:
            self.finished_export.emit(None, "", {}, str(exc) or type(exc).__name__)


class SilentFontBootstrap(QThread):
    finished_fonts = Signal(int)

    def run(self) -> None:
        ok, _ = download_all_fonts(cancel_check=self.isInterruptionRequested)
        self.finished_fonts.emit(ok)


class MainWindow(QMainWindow):
    def __init__(self, db: AppDatabase | None = None, standalone: bool = True) -> None:
        super().__init__()
        # standalone=False: shown as a page inside Hub2VR, which owns the window.
        self.standalone = standalone
        self._shut_down = False
        self.db = db if db is not None else AppDatabase()
        # On this window, not only the application, so the look travels with the page.
        self.setStyleSheet(build_stylesheet())
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.settings = self.db.get_settings()

        # Ensure saved font is one of the 8 valid open-source fonts
        if self.settings.get("reader_font") not in FONT_NAMES:
            self.settings["reader_font"] = FONT_NAMES[0]
            self.db.set_setting("reader_font", FONT_NAMES[0])

        self.current_article: ArticleData | None = None
        self.current_history_id: int | None = None
        self.zapped_count: int = 0
        self.highlights_count: int = 0
        self.last_export_stats: dict[str, Any] | None = None
        self._is_loading_live: bool = False
        self._old_threads: list[QThread] = []
        self._font_boot: SilentFontBootstrap | None = None
        self._reader_token: str = ""
        self._exporting: bool = False
        self._last_clipboard_url: str = ""

        # Persistent Chromium profile for in-app paid site logins (e.g. jn.pt)
        WEB_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        self.web_profile = QWebEngineProfile("Article2VRProfile", self)
        self.web_profile.setPersistentStoragePath(str(WEB_PROFILE_DIR))
        self.web_profile.setCachePath(str(WEB_PROFILE_DIR / "http_cache"))
        self.web_profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        self.web_profile.setHttpUserAgent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
        self.net_interceptor = CookieAdInterceptor(self)
        self.net_interceptor.block_cookies = bool(self.settings.get("cookie_blocker_enabled", True))
        self.net_interceptor.block_ads = bool(self.settings.get("junk_blocker_enabled", True))
        self.web_profile.setUrlRequestInterceptor(self.net_interceptor)
        self._sync_cookies_file_to_chromium()

        # Batch queue state
        self._batch_items: list[dict[str, Any]] = []
        self._batch_running: bool = False
        self._batch_paused: bool = False
        self._batch_active: dict[str, Any] | None = None  # the item in work; one at a time, also after Stop and Start
        self._batch_worker: QThread | None = None
        self._batch_pdf = None          # stops the PDF of the queue item being done
        self._pdf_jobs: list = []       # what stops each PDF made in a page of its own
        self._pdf_no: int = 0

        self.setWindowTitle(APP_NAME)
        icon_path = ASSETS_DIR / "app_icon.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self._build_ui()
        self._setup_shortcuts()
        if self.standalone:
            self._restore_window_geometry()
        self._restore_splitters()
        self._reload_history_table()

        pruned = self.db.prune_old_snapshots(int(self.settings.get("cache_retention_days", 30)))
        if pruned:
            self._log(f"Pruned {pruned} expired offline snapshot(s).")

        if get_installed_fonts_count() < len(FONT_NAMES):
            self._log("Downloading open-source offline fonts into assets/fonts/...")
            self._font_boot = SilentFontBootstrap(self)
            self._font_boot.finished_fonts.connect(
                lambda n: None if self._shut_down else self._log(f"Offline fonts ready ({n}/{len(FONT_NAMES)} installed).")
            )
            self._font_boot.start()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.standalone:
            apply_dark_titlebar(self)
        else:
            # Inside Hub2VR: take the focus when the page is shown, so its shortcuts work at once.
            focus = QApplication.focusWidget()
            if focus is None or not (focus is self or self.isAncestorOf(focus)):
                self.setFocus()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        # isVisible: inside Hub2VR, only while Article2VR's page is the one shown.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.isVisible():
            self._check_clipboard_url()

    # ------------------------------------------------------------------ UI Build
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(10, 8, 10, 6)
        outer.setSpacing(8)

        # 1. Clean Header Bar (removed Output dropdown S2 & Filename Rule button)
        hdr = QHBoxLayout()
        hdr.setSpacing(8)

        lbl_logo = QLabel()
        pix = QPixmap(str(ASSETS_DIR / "app_icon.png"))
        if not pix.isNull():
            lbl_logo.setPixmap(pix.scaled(26, 26, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        hdr.addWidget(lbl_logo)

        lbl_title = QLabel(APP_NAME)
        lbl_title.setStyleSheet("font-size: 13pt; font-weight: 700; color: #f5f6f8;")
        hdr.addWidget(lbl_title)
        hdr.addStretch(1)

        btn_open_out = QPushButton("Open Output")
        btn_open_out.clicked.connect(lambda: open_path_in_explorer(self.settings.get("output_dir", ".")))
        hdr.addWidget(btn_open_out)

        btn_settings = QPushButton("Settings")
        btn_settings.clicked.connect(self._open_settings)
        hdr.addWidget(btn_settings)

        outer.addLayout(hdr)

        # 2. Main Tabs: Reader | Batch Queue | History
        self.main_tabs = QTabWidget()
        outer.addWidget(self.main_tabs, 1)

        self._build_reader_tab()
        self._build_batch_tab()
        self._build_history_tab()

        # Status Bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.status_bar.showMessage("Ready — paste an article URL to begin. Log in directly inside Article Preview for paid sites.")

    def _build_reader_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(6, 8, 6, 6)
        lay.setSpacing(8)

        # Row A: URL Bar + Fetch/Stop + Sync from Preview + Cookie Blocker
        url_row = QHBoxLayout()
        url_row.setSpacing(6)

        self.edit_url = QLineEdit()
        self.edit_url.setPlaceholderText("Paste article URL (https://...) and press Enter...")
        self.edit_url.returnPressed.connect(self._on_fetch_clicked)
        url_row.addWidget(self.edit_url, 1)

        self.btn_fetch = QPushButton("Fetch Article")
        self.btn_fetch.setProperty("accent", True)
        self.btn_fetch.setMinimumWidth(116)
        self.btn_fetch.clicked.connect(self._on_fetch_clicked)
        url_row.addWidget(self.btn_fetch)

        self.btn_sync_dom = QPushButton("Re-Extract")
        self.btn_sync_dom.setToolTip("Re-extract Reader Mode && Obsidian Markdown from the current live Article Preview (e.g. after logging in)")
        self.btn_sync_dom.clicked.connect(self._extract_from_live_preview)
        url_row.addWidget(self.btn_sync_dom)

        self.btn_cookie_blk = QPushButton("Cookie Blocker")
        self.btn_cookie_blk.setCheckable(True)
        self.btn_cookie_blk.setChecked(bool(self.settings.get("cookie_blocker_enabled", True)))
        self.btn_cookie_blk.setToolTip("Automatically hide GDPR / cookie consent banners && pop-ups")
        self.btn_cookie_blk.toggled.connect(self._on_cookie_blocker_toggled)
        url_row.addWidget(self.btn_cookie_blk)

        lay.addLayout(url_row)

        # Row B: Element Zapper + Export Actions
        act_row = QHBoxLayout()
        act_row.setSpacing(6)

        self.btn_zap = QPushButton("Zap Elements")
        self.btn_zap.setCheckable(True)
        self.btn_zap.setToolTip("Zap unwanted blocks in Article Preview (impacts Reader Mode && Obsidian Markdown). W/Up widens, S/Down narrows.")
        self.btn_zap.toggled.connect(self._on_zap_toggled)
        act_row.addWidget(self.btn_zap)

        self.chk_remember_site = QCheckBox("Remember for site")
        self.chk_remember_site.setChecked(bool(self.db.get_ui_state("remember_site_checked", False)))
        self.chk_remember_site.setToolTip("Save zapped CSS selectors per domain in SQLite site rules")
        self.chk_remember_site.toggled.connect(self._on_remember_site_toggled)
        act_row.addWidget(self.chk_remember_site)

        btn_undo_zap = QPushButton("Undo Zap")
        btn_undo_zap.clicked.connect(lambda: self.live_view.page().runJavaScript("window.A2VR_LIVE && window.A2VR_LIVE.undoZap();"))
        act_row.addWidget(btn_undo_zap)

        btn_restore_zap = QPushButton("Restore")
        btn_restore_zap.setToolTip("Restore all zapped elements && clear saved site rules for this domain")
        btn_restore_zap.clicked.connect(self._on_restore_clicked)
        act_row.addWidget(btn_restore_zap)

        act_row.addStretch(1)

        btn_exp_md = QPushButton("Export .md")
        btn_exp_md.clicked.connect(self._export_markdown_clicked)
        act_row.addWidget(btn_exp_md)

        btn_exp_pdf = QPushButton("Export .pdf")
        btn_exp_pdf.clicked.connect(self._export_pdf_clicked)
        act_row.addWidget(btn_exp_pdf)

        btn_exp_both = QPushButton("Export Both (MD + PDF)")
        btn_exp_both.setProperty("accent", True)
        btn_exp_both.clicked.connect(self._export_both_clicked)
        act_row.addWidget(btn_exp_both)

        lay.addLayout(act_row)

        # Row C: Main Horizontal Splitter (3 Preview Tabs | Right Typography Sidebar)
        self.h_splitter = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(self.h_splitter, 1)

        left_wrap = QWidget()
        left_lay = QVBoxLayout(left_wrap)
        left_lay.setContentsMargins(0, 0, 0, 0)
        left_lay.setSpacing(4)

        self.find_bar = FindBar()
        self.find_bar.find_next.connect(self._on_find_next)
        self.find_bar.find_prev.connect(self._on_find_prev)
        self.find_bar.closed.connect(self._on_find_closed)
        left_lay.addWidget(self.find_bar)

        self.preview_tabs = QTabWidget()
        self.preview_tabs.currentChanged.connect(self._on_preview_tab_changed)
        left_lay.addWidget(self.preview_tabs, 1)

        # Tab 1: Article Preview (Exact Chrome-like live Chromium view with persistent login + Zapper)
        self.live_view = QWebEngineView()
        self.live_page = ArticleWebPage(self.web_profile, self.live_view)
        self.live_page.event_received.connect(self._on_live_event)
        self.live_view.setPage(self.live_page)
        self.live_view.loadProgress.connect(self._on_live_load_progress)
        self.live_view.loadFinished.connect(self._on_live_load_finished)
        self._render_welcome_canvas(self.live_view)
        self.preview_tabs.addTab(self.live_view, "Article Preview")

        # Tab 2: Reader Mode (Warm paper + 8 open-source fonts + typography sidebar + highlights)
        self.reader_view = QWebEngineView()
        self.reader_page = ArticleWebPage(self.reader_view)
        self.reader_page.event_received.connect(self._on_reader_event)
        self.reader_view.setPage(self.reader_page)
        rs = self.reader_view.settings()
        rs.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        rs.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        self._render_welcome_canvas(self.reader_view)
        self.preview_tabs.addTab(self.reader_view, "Reader Mode")

        # Tab 3: Obsidian Markdown (Rendered Preview with images + Raw .md toggle)
        md_tab = QWidget()
        md_lay = QVBoxLayout(md_tab)
        md_lay.setContentsMargins(6, 6, 6, 6)
        md_lay.setSpacing(6)

        md_bar = QHBoxLayout()
        self.btn_md_rendered = QPushButton("Rendered")
        self.btn_md_rendered.setCheckable(True)
        self.btn_md_rendered.setChecked(True)
        self.btn_md_rendered.clicked.connect(lambda: self._switch_md_view(True))

        self.btn_md_raw = QPushButton("Raw .md")
        self.btn_md_raw.setCheckable(True)
        self.btn_md_raw.clicked.connect(lambda: self._switch_md_view(False))

        btn_ref_md = QPushButton("Refresh from Live DOM")
        btn_ref_md.clicked.connect(self._refresh_markdown_preview)
        btn_copy_md = QPushButton("Copy .md")
        btn_copy_md.clicked.connect(self._copy_markdown_to_clipboard)

        md_bar.addWidget(self.btn_md_rendered)
        md_bar.addWidget(self.btn_md_raw)
        md_bar.addSpacing(8)
        md_bar.addWidget(btn_ref_md)
        md_bar.addWidget(btn_copy_md)
        md_bar.addStretch(1)
        md_lay.addLayout(md_bar)

        self.md_web_view = QWebEngineView()
        ms = self.md_web_view.settings()
        ms.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        ms.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        md_lay.addWidget(self.md_web_view, 1)

        self.txt_md_preview = QPlainTextEdit()
        self.txt_md_preview.setReadOnly(True)
        self.txt_md_preview.setStyleSheet(
            "background-color: #ffffff; color: #1a1c20; font-family: Consolas, monospace; "
            "font-size: 10pt; border: 1px solid #d1d5db; padding: 10px;"
        )
        self.txt_md_preview.hide()
        md_lay.addWidget(self.txt_md_preview, 1)
        self.preview_tabs.addTab(md_tab, "Obsidian Markdown")

        self.h_splitter.addWidget(left_wrap)

        # Right Typography & TOC Sidebar
        self.sidebar = TypographySidebar(self.settings)
        self.sidebar.style_changed.connect(self._on_sidebar_style_changed)
        self.sidebar.heading_clicked.connect(self._on_toc_heading_clicked)
        self.h_splitter.addWidget(self.sidebar)
        self.h_splitter.setStretchFactor(0, 1)
        self.h_splitter.setStretchFactor(1, 0)

        self.main_tabs.addTab(tab, "Reader")

    def _build_batch_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)

        lbl = QLabel("Paste multiple article URLs (one per line) or import a .txt link list:")
        lbl.setStyleSheet("color: #cbd1dc;")
        lay.addWidget(lbl)

        self.txt_batch_urls = QPlainTextEdit()
        self.txt_batch_urls.setMaximumHeight(105)
        self.txt_batch_urls.setPlaceholderText("https://example.com/article-1\nhttps://example.com/article-2")
        lay.addWidget(self.txt_batch_urls)

        bar = QHBoxLayout()
        btn_imp = QPushButton("Import .txt...")
        btn_imp.clicked.connect(self._import_batch_txt)
        bar.addWidget(btn_imp)

        self.cmb_batch_fmt = QComboBox()
        self.cmb_batch_fmt.addItems(["Obsidian MD", "Styled PDF", "Both (MD + PDF)"])
        bar.addWidget(self.cmb_batch_fmt)

        btn_add = QPushButton("Add to Queue")
        btn_add.clicked.connect(self._add_batch_urls)
        bar.addWidget(btn_add)

        bar.addStretch(1)

        self.btn_batch_start = QPushButton("Start Batch")
        self.btn_batch_start.setProperty("accent", True)
        self.btn_batch_start.clicked.connect(self._start_batch)
        bar.addWidget(self.btn_batch_start)

        self.btn_batch_pause = QPushButton("Pause")
        self.btn_batch_pause.setCheckable(True)
        self.btn_batch_pause.toggled.connect(self._toggle_batch_pause)
        bar.addWidget(self.btn_batch_pause)

        btn_stop = QPushButton("Stop")
        btn_stop.setProperty("danger", True)
        btn_stop.clicked.connect(self._stop_batch)
        bar.addWidget(btn_stop)

        btn_clear = QPushButton("Clear Done")
        btn_clear.clicked.connect(self._clear_done_batch)
        bar.addWidget(btn_clear)

        lay.addLayout(bar)

        self.tbl_batch = SmartTableWidget(["URL", "Title", "Format", "Status", "Output"], "batch_tbl", self.db)
        self.tbl_batch.setSortingEnabled(False)  # the queue runs in this order, and rows are found by number
        lay.addWidget(self.tbl_batch, 1)

        self.main_tabs.addTab(tab, "Batch Queue")

    def _build_history_tab(self) -> None:
        """3-way resizable vertical split: History (top) | Extraction Report (middle) | Activity Log (bottom)."""
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        self.history_v_splitter = QSplitter(Qt.Orientation.Vertical)
        lay.addWidget(self.history_v_splitter, 1)

        # Pane 1 (Top): History Table
        hist_pane = QWidget()
        h_lay = QVBoxLayout(hist_pane)
        h_lay.setContentsMargins(0, 0, 0, 4)
        h_lay.setSpacing(6)

        bar = QHBoxLayout()
        self.edit_hist_search = QLineEdit()
        self.edit_hist_search.setPlaceholderText("Search history by title, URL, author, or domain...")
        self.edit_hist_search.textChanged.connect(self._reload_history_table)
        bar.addWidget(self.edit_hist_search, 1)

        self.cmb_hist_domain = QComboBox()
        self.cmb_hist_domain.setMinimumWidth(160)
        self.cmb_hist_domain.currentIndexChanged.connect(self._reload_history_table)
        bar.addWidget(self.cmb_hist_domain)

        btn_load = QPushButton("Load in Reader")
        btn_load.setProperty("accent", True)
        btn_load.clicked.connect(self._load_selected_history)
        bar.addWidget(btn_load)

        btn_del = QPushButton("Delete Selected")
        btn_del.clicked.connect(self._delete_selected_history)
        bar.addWidget(btn_del)

        btn_clr = QPushButton("Clear All")
        btn_clr.clicked.connect(self._clear_all_history)
        bar.addWidget(btn_clr)
        h_lay.addLayout(bar)

        self.tbl_history = SmartTableWidget(
            ["Title", "Domain", "Status", "Words", "Fetched", "URL"],
            "history_tbl",
            self.db,
        )
        self.tbl_history.itemDoubleClicked.connect(lambda _: self._load_selected_history())
        self.tbl_history.itemSelectionChanged.connect(self._on_history_selection_changed)
        self.tbl_history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tbl_history.customContextMenuRequested.connect(self._history_context_menu)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tbl_history, self._delete_selected_history)
        h_lay.addWidget(self.tbl_history, 1)
        self.history_v_splitter.addWidget(hist_pane)

        # Pane 2 (Middle): Extraction Report
        rep_pane = QWidget()
        r_lay = QVBoxLayout(rep_pane)
        r_lay.setContentsMargins(0, 4, 0, 4)
        r_lay.setSpacing(4)
        lbl_rep = QLabel("Extraction Report")
        lbl_rep.setStyleSheet("font-weight: 600; color: #cbd1dc;")
        r_lay.addWidget(lbl_rep)
        self.txt_report = QPlainTextEdit()
        self.txt_report.setReadOnly(True)
        self.txt_report.setStyleSheet(
            "background-color: #16181d; color: #d6dae2; font-family: Consolas, monospace; font-size: 9.5pt; padding: 8px;"
        )
        r_lay.addWidget(self.txt_report, 1)
        self.history_v_splitter.addWidget(rep_pane)

        # Pane 3 (Bottom): Activity Log
        log_pane = QWidget()
        l_lay = QVBoxLayout(log_pane)
        l_lay.setContentsMargins(0, 4, 0, 0)
        l_lay.setSpacing(4)
        log_bar = QHBoxLayout()
        lbl_lg = QLabel("Activity Log")
        lbl_lg.setStyleSheet("font-weight: 600; color: #cbd1dc;")
        log_bar.addWidget(lbl_lg)
        log_bar.addStretch(1)
        btn_copy_log = QPushButton("Copy")
        btn_copy_log.clicked.connect(lambda: QApplication.clipboard().setText(self.txt_log.toPlainText()))
        btn_clr_log = QPushButton("Clear")
        btn_clr_log.clicked.connect(lambda: self.txt_log.clear())
        btn_open_logs = QPushButton("Open Logs Folder")
        btn_open_logs.clicked.connect(lambda: open_path_in_explorer(LOGS_DIR))
        log_bar.addWidget(btn_copy_log)
        log_bar.addWidget(btn_clr_log)
        log_bar.addWidget(btn_open_logs)
        l_lay.addLayout(log_bar)

        self.txt_log = QPlainTextEdit()
        self.txt_log.setReadOnly(True)
        self.txt_log.setStyleSheet("font-family: Consolas, monospace; font-size: 9pt; background: #14161b;")
        l_lay.addWidget(self.txt_log, 1)
        self.history_v_splitter.addWidget(log_pane)

        self.main_tabs.addTab(tab, "History")

    # ------------------------------------------------------------------ Shortcuts & Geometry
    def _setup_shortcuts(self) -> None:
        def add(keys, slot):
            # Only while Article2VR (or something in it) has the focus, so keys never reach other apps.
            QShortcut(QKeySequence(keys), self, slot, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        add("Ctrl+F", self._open_find_bar)
        add("Ctrl+L", self._focus_url)
        add("Escape", self._on_escape_pressed)

    def _focus_url(self) -> None:
        self.edit_url.setFocus()
        self.edit_url.selectAll()

    def _active_web_view(self) -> QWebEngineView:
        idx = self.preview_tabs.currentIndex()
        if idx == 0:
            return self.live_view
        if idx == 2 and self.md_web_view.isVisible():
            return self.md_web_view
        return self.reader_view

    def _open_find_bar(self) -> None:
        self.main_tabs.setCurrentIndex(0)
        self.find_bar.open_bar()

    def _on_find_next(self, text: str) -> None:
        self._active_web_view().findText(text)

    def _on_find_prev(self, text: str) -> None:
        self._active_web_view().findText(text, QWebEnginePage.FindFlag.FindBackward)

    def _on_find_closed(self) -> None:
        self.live_view.findText("")
        self.reader_view.findText("")
        self.md_web_view.findText("")

    def _on_escape_pressed(self) -> None:
        if self.find_bar.isVisible():
            self.find_bar.hide_bar()
            return
        if self.btn_zap.isChecked():
            self.btn_zap.setChecked(False)
            return
        if self._is_loading_live:
            self.live_view.stop()
            self._is_loading_live = False
            self._reset_fetch_button()

    def _restore_window_geometry(self) -> None:
        geom = self.db.get_ui_state("window_geometry")
        if isinstance(geom, str) and geom:
            try:
                self.restoreGeometry(QByteArray.fromBase64(geom.encode("ascii")))
            except Exception:
                self.resize(1320, 840)
        else:
            self.resize(1320, 840)

        screen = self.screen() or QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            fg = self.frameGeometry()
            w = min(fg.width(), avail.width())
            h = min(fg.height(), avail.height())
            x = max(avail.left(), min(fg.left(), avail.right() - w))
            y = max(avail.top(), min(fg.top(), avail.bottom() - h))
            self.setGeometry(x, y, w, h)

        if self.db.get_ui_state("window_maximized", False):
            self.showMaximized()

    def _restore_splitters(self) -> None:
        h_sizes = self.db.get_ui_state("h_splitter_sizes")
        if isinstance(h_sizes, list) and len(h_sizes) == 2:
            self.h_splitter.setSizes([int(s) for s in h_sizes])
        else:
            self.h_splitter.setSizes([1020, 280])

        hist_sizes = self.db.get_ui_state("history_v_splitter_sizes")
        if isinstance(hist_sizes, list) and len(hist_sizes) == 3:
            self.history_v_splitter.setSizes([int(s) for s in hist_sizes])
        else:
            self.history_v_splitter.setSizes([380, 200, 180])

    def is_busy(self) -> bool:
        """True while the Batch Queue runs or a background fetch is still working."""
        return self._batch_running or any(t.isRunning() for t in self._old_threads)

    def show_settings(self) -> None:
        self._open_settings()

    def closeEvent(self, event) -> None:
        # Closing on its own asks nothing, as before 0.14.
        self.shutdown(confirm=False)
        super().closeEvent(event)

    def shutdown(self, confirm: bool = True) -> bool:
        """Stop work and save. False if the user chose not to quit."""
        if self._shut_down:
            return True
        if confirm and self.is_busy():
            reply = QMessageBox.question(
                self, APP_NAME, "The Batch Queue is still running. Stop it and quit?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return False
        self._shut_down = True
        self._batch_running = False
        self._batch_paused = False
        for cancel in list(self._pdf_jobs):
            cancel()
        for t in [*self._old_threads, self._font_boot]:
            if t is not None and t.isRunning():
                t.requestInterruption()
        for t in [*self._old_threads, self._font_boot]:
            stop_thread(t, 3000)
        self._old_threads.clear()
        self._save_ui_state()
        self._release_web_engine()
        return True

    def _release_web_engine(self) -> None:
        """Delete the pages that use Article2VR's profile before the profile.
        Qt warns and may lose browser data (sign-ins) if the profile goes first."""
        try:
            for dlg in list(self.live_page._popups):
                dlg.close()
                dlg.deleteLater()
            self.live_view.stop()
            self.live_view.deleteLater()  # also deletes its page and any sign-in pop-ups
            self.web_profile.deleteLater()  # queued after the view, so it goes last
        except Exception as _e:
            errlog.log("ui/main_window.py:MainWindow._release_web_engine", _e)

    def _save_ui_state(self) -> None:
        try:
            if self.standalone:
                self.db.set_ui_state("window_maximized", self.isMaximized())
                if not self.isMaximized():
                    self.db.set_ui_state("window_geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))
            self.db.set_ui_state("h_splitter_sizes", self.h_splitter.sizes())
            self.db.set_ui_state("history_v_splitter_sizes", self.history_v_splitter.sizes())
            for p in (CACHE_DIR / "reader_preview.html", CACHE_DIR / "obsidian_preview.html", *CACHE_DIR.glob("batch_pdf*.html")):
                p.unlink(missing_ok=True)
        except Exception as _e:
            errlog.log("ui/main_window.py:MainWindow.closeEvent", _e)

    # ------------------------------------------------------------------ Helpers
    def _log(self, msg: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S")
        self.txt_log.appendPlainText(f"[{ts}] {msg}")
        append_log(msg)

    def _open_settings(self) -> None:
        dlg = SettingsDialog(self.db, self.settings, self)
        if dlg.exec():
            self._apply_settings()

    def _apply_settings(self) -> None:
        self.settings = self.db.get_settings()
        self.btn_cookie_blk.blockSignals(True)
        self.btn_cookie_blk.setChecked(bool(self.settings.get("cookie_blocker_enabled", True)))
        self.btn_cookie_blk.blockSignals(False)
        self.net_interceptor.block_cookies = bool(self.settings.get("cookie_blocker_enabled", True))
        self.net_interceptor.block_ads = bool(self.settings.get("junk_blocker_enabled", True))
        self._sync_cookies_file_to_chromium()
        self._inject_live_zapper()
        if self.current_article:
            self._render_reader_mode()
        self._log("Settings saved.")

    def _check_clipboard_url(self) -> None:
        if not self.settings.get("clipboard_watcher", False):
            return
        txt = (QApplication.clipboard().text() or "").strip()
        if txt and txt != self._last_clipboard_url and re.match(r"^https?://[^\s]+$", txt):
            self._last_clipboard_url = txt
            self.edit_url.setText(txt)
            self.status_bar.showMessage("Detected article URL from clipboard — press Enter to fetch.", 4000)

    def _render_welcome_canvas(self, view: QWebEngineView) -> None:
        view.setHtml("""<!DOCTYPE html><html><head><style>
        body { margin:0; background:#faf8f5; color:#5c5953; font-family:'Segoe UI',sans-serif;
               display:flex; align-items:center; justify-content:center; height:100vh; }
        .box { text-align:center; max-width:480px; padding:32px; }
        h1 { color:#1e2024; font-family:Georgia,serif; font-size:28px; margin-bottom:10px; }
        p { font-size:14px; line-height:1.6; }
        .pill { display:inline-block; margin-top:12px; background:#f59e0b; color:#181a1f;
                font-weight:700; font-size:12px; padding:5px 12px; border-radius:999px; }
        </style></head><body><div class="box">
        <h1>Article2VR</h1>
        <p>Paste any web article link above. <b>Article Preview</b> opens the live Chrome view (log in to paid sites &amp; Zap unwanted blocks),
        <b>Reader Mode</b> lets you customize typography, and <b>Obsidian Markdown</b> updates live from your cleaned page.</p>
        <span class="pill">Portable · Zero AI · Persistent Login</span>
        </div></body></html>""")

    # ------------------------------------------------------------------ Live Chrome Preview & Extraction
    def _on_fetch_clicked(self) -> None:
        if self._is_loading_live:
            self.live_view.stop()
            self._is_loading_live = False
            self._reset_fetch_button()
            self.status_bar.showMessage("Stopped loading.", 3000)
            return

        raw = self.edit_url.text().strip()
        if not raw:
            return
        cleaned = clean_url(raw, strip_tracking=bool(self.settings.get("strip_tracking_params", True)))
        self.edit_url.setText(cleaned)

        self._is_loading_live = True
        self.btn_zap.setChecked(False)
        self.btn_fetch.setText("Stop")
        self.btn_fetch.setProperty("accent", False)
        self.btn_fetch.setProperty("danger", True)
        self.btn_fetch.style().unpolish(self.btn_fetch)
        self.btn_fetch.style().polish(self.btn_fetch)
        self.setWindowTitle(f"{APP_NAME} - Loading...")
        self.status_bar.showMessage(f"Opening in Article Preview: {cleaned}")
        self._log(f"Opening live preview: {cleaned}")
        self.live_view.load(QUrl(cleaned))

    def _reset_fetch_button(self) -> None:
        self.btn_fetch.setText("Fetch Article")
        self.btn_fetch.setProperty("danger", False)
        self.btn_fetch.setProperty("accent", True)
        self.btn_fetch.style().unpolish(self.btn_fetch)
        self.btn_fetch.style().polish(self.btn_fetch)
        if not self._batch_running:
            self.setWindowTitle(APP_NAME)

    def _on_live_load_progress(self, pct: int) -> None:
        if self._is_loading_live:
            self.setWindowTitle(f"{APP_NAME} - {pct}% Loading")

    def _on_live_load_finished(self, ok: bool) -> None:
        self._is_loading_live = False
        self._reset_fetch_button()
        cur_url = self.live_view.url().toString()
        if not cur_url or cur_url.startswith("about:") or cur_url.startswith("data:"):
            return
        if not ok:
            self._log(f"Page load warning/incomplete: {cur_url}")
        self.edit_url.setText(cur_url)
        self._inject_live_zapper()
        # Give JS-heavy sites a brief moment to settle, then extract live DOM into Reader Mode & Obsidian MD
        QTimer.singleShot(350, self._extract_from_live_preview)

    def _inject_live_zapper(self) -> None:
        cur_url = self.live_view.url().toString()
        if not cur_url or cur_url.startswith("about:") or cur_url.startswith("data:"):
            return
        dom = extract_domain(cur_url)
        site_sels = [r["selector"] for r in self.db.get_site_rules(domain=dom, enabled_only=True)]
        # Pass site_selectors ONLY to JS applySavedSiteRules() so the Content-Protection Guard
        # prevents generic/utility selectors from ever hiding the main article body.
        blocker_css = build_blocker_css(
            block_cookies=bool(self.settings.get("cookie_blocker_enabled", True)),
            block_junk=bool(self.settings.get("junk_blocker_enabled", True)),
            site_selectors=None,
        )
        self.live_view.page().runJavaScript(build_live_zapper_js(blocker_css, site_selectors=site_sels))

    def _extract_from_live_preview(self) -> None:
        if self._shut_down:
            return
        cur_url = self.live_view.url().toString()
        if not cur_url or cur_url.startswith("about:") or cur_url.startswith("data:"):
            return
        dom = extract_domain(cur_url)
        site_sels = [r["selector"] for r in self.db.get_site_rules(domain=dom, enabled_only=True)]

        def _on_html(full_html: str) -> None:
            if self._shut_down or not full_html or len(str(full_html)) < 80:
                return
            try:
                article = extract_article_from_html(str(full_html), cur_url, self.settings, site_selectors=site_sels)
                self.current_article = article
                self.current_history_id = self.db.upsert_history(
                    url=article.url,
                    canonical_url=article.canonical_url,
                    domain=article.domain,
                    title=article.title,
                    author=article.author,
                    site_name=article.site_name,
                    published=article.published,
                    word_count=article.word_count,
                    reading_time=article.reading_time,
                    snapshot_file=article.snapshot_file,
                )
                self._reload_history_table()
                self._render_reader_mode()
                self._refresh_markdown_preview()
                self._update_report_view()
                self._log(
                    f"Extracted '{article.title}' ({article.engine_used}, {article.word_count} words, "
                    f"cookies blocked: {article.cookies_blocked})"
                )
                self.status_bar.showMessage(
                    f"Ready: {article.title}  ·  {article.word_count:,} words  ·  {article.reading_time} min read",
                    6000,
                )
            except Exception as exc:
                self._log(f"Extraction error: {exc}")

        self.live_view.page().runJavaScript(
            "window.A2VR_LIVE ? window.A2VR_LIVE.getFullHtml() : document.documentElement.outerHTML",
            _on_html,
        )

    def _sync_cookies_file_to_chromium(self) -> None:
        """Imports Netscape cookies.txt (if configured in Settings) directly into Chromium's cookie store."""
        cf = str(self.settings.get("cookies_file", "")).strip()
        if not cf or not Path(cf).is_file():
            return
        try:
            import http.cookiejar
            mj = http.cookiejar.MozillaCookieJar(cf)
            mj.load(ignore_discard=True, ignore_expires=True)
            store = self.web_profile.cookieStore()
            count = 0
            for c in mj:
                qc = QNetworkCookie(c.name.encode("utf-8"), (c.value or "").encode("utf-8"))
                qc.setDomain(c.domain)
                qc.setPath(c.path or "/")
                qc.setSecure(bool(c.secure))
                # Kept as the site set them: a page's own scripts must not read an HttpOnly sign-in cookie.
                qc.setHttpOnly(bool(c.has_nonstandard_attr("HttpOnly")))
                if c.expires and c.expires > datetime.now().timestamp():
                    qc.setExpirationDate(QDateTime.fromSecsSinceEpoch(int(c.expires)))
                store.setCookie(qc)
                count += 1
            if count:
                append_log(f"[Cookies] Imported {count} cookies from cookies.txt into Article Preview.")
        except Exception as exc:
            append_log(f"[Cookies] Failed to import cookies.txt into Chromium: {exc}")

    def _render_reader_mode(self) -> None:
        if not self.current_article:
            return
        site_sels = [r["selector"] for r in self.db.get_site_rules(domain=self.current_article.domain, enabled_only=True)]
        self._reader_token = secrets.token_hex(8)
        html_doc = build_article_html(self.current_article, self.settings, site_sels, token=self._reader_token)
        preview_file = CACHE_DIR / "reader_preview.html"
        preview_file.write_text(html_doc, encoding="utf-8")
        self.reader_view.load(QUrl.fromLocalFile(str(preview_file.resolve())))

    def _reader_body(self, callback) -> None:
        """callback(html) with the text now in Reader Mode, highlights included; '' while this article is still loading there."""
        self.reader_view.page().runJavaScript(
            f"window.A2VR && window.A2VR.token === {json.dumps(self._reader_token)} ? window.A2VR.getCleanBodyHtml() : ''",
            callback,
        )

    def _on_cookie_blocker_toggled(self, enabled: bool) -> None:
        self.settings["cookie_blocker_enabled"] = enabled
        self.db.set_setting("cookie_blocker_enabled", enabled)
        self.net_interceptor.block_cookies = enabled
        cur_url = self.live_view.url().toString()
        if cur_url and cur_url.startswith("http"):
            self.live_view.reload()

    def _on_restore_clicked(self) -> None:
        cur_url = self.live_view.url().toString()
        dom = extract_domain(cur_url) if cur_url and cur_url.startswith("http") else (
            self.current_article.domain if self.current_article else ""
        )
        removed_rules = 0
        if dom:
            removed_rules = self.db.delete_site_rules_for_domain(dom)
        self.live_view.page().runJavaScript("window.A2VR_LIVE && window.A2VR_LIVE.restoreAllZaps();")
        if removed_rules:
            self._log(f"Restored page & cleared {removed_rules} saved site rule(s) for {dom}.")
            self.status_bar.showMessage(f"Cleared {removed_rules} site rule(s) for {dom} — reloading...", 4000)
            if cur_url and cur_url.startswith("http"):
                self.live_view.reload()
        else:
            self.status_bar.showMessage("Restored zapped elements.", 3000)

    def _on_remember_site_toggled(self, checked: bool) -> None:
        self.db.set_ui_state("remember_site_checked", checked)
        if not checked or not self.current_article:
            return
        domain = self.current_article.domain

        def _save_existing(selectors):
            if not isinstance(selectors, list):
                return
            saved = 0
            skipped = 0
            for sel in selectors:
                if sel:
                    self.db.add_site_rule(domain, str(sel), "Zapper")
                    saved += 1
                else:
                    skipped += 1
            if saved or skipped:
                msg = f"Saved {saved} zapped rule(s) for {domain}."
                if skipped:
                    msg += f" {skipped} element(s) can't be remembered on this site (no stable id or class)."
                self._log(msg)
                self.status_bar.showMessage(msg, 6000)

        self.live_view.page().runJavaScript(
            "window.A2VR_LIVE ? window.A2VR_LIVE.getZappedSelectors() : []",
            _save_existing,
        )

    def _on_zap_toggled(self, enabled: bool) -> None:
        self.live_page.zap_mode = enabled
        if enabled:
            self.preview_tabs.setCurrentIndex(0)  # Zapping happens in Article Preview
            self._inject_live_zapper()
        js = f"window.A2VR_LIVE && window.A2VR_LIVE.setZapMode({'true' if enabled else 'false'});"
        self.live_view.page().runJavaScript(js)
        if enabled:
            self.status_bar.showMessage("Element Zapper active in Article Preview — click blocks to remove. W/S widens/narrows, Esc exits.")
        else:
            self.status_bar.showMessage("Element Zapper off.", 2500)

    def _on_live_event(self, ev_type: str, payload: Any) -> None:
        if ev_type == "zapped" and isinstance(payload, dict):
            self.zapped_count = int(payload.get("count", self.zapped_count + 1))
            sel = str(payload.get("selector", ""))
            if sel and self.chk_remember_site.isChecked() and self.current_article:
                self.db.add_site_rule(self.current_article.domain, sel, "Zapper")
                self._log(f"Saved site rule for {self.current_article.domain}: {sel}")
            elif not sel and self.chk_remember_site.isChecked() and self.current_article:
                # No id, stable class or unique attribute: the element has no selector to save.
                msg = "This element can't be remembered on this site (no stable id or class); it is removed for this page only."
                self._log(f"{self.current_article.domain}: {msg}")
                self.status_bar.showMessage(msg, 6000)
            # Immediately reflect zapped DOM in Reader Mode & Obsidian Markdown!
            self._extract_from_live_preview()
        elif ev_type in ("zap_undo", "zap_restored") and isinstance(payload, dict):
            self.zapped_count = int(payload.get("count", 0))
            self._extract_from_live_preview()

    def _on_reader_event(self, ev_type: str, payload: Any) -> None:
        if ev_type == "toc" and isinstance(payload, list):
            self.sidebar.set_toc(payload)
        elif ev_type == "toc_active" and isinstance(payload, dict):
            self.sidebar.set_active_heading(str(payload.get("id", "")))
        elif ev_type == "highlight_changed" and isinstance(payload, dict):
            self.highlights_count = int(payload.get("count", 0))
            self._refresh_markdown_preview()
            self._update_report_view()

    def _on_sidebar_style_changed(self, state: dict[str, Any]) -> None:
        self.settings.update(state)
        self.db.save_settings(state)
        if not self.current_article:
            return
        font_name = state["reader_font"]
        theme = THEMES.get(state["reader_theme"], THEMES["Warm Paper"])
        payload = {
            "fontFamily": get_font_css_family(font_name),
            "textSize": int(state["reader_text_size"]),
            "lineHeight": LINE_HEIGHTS.get(state["reader_line_spacing"], "1.88"),
            "maxWidth": CONTENT_WIDTHS.get(state["reader_content_width"], "720px"),
            "theme": theme,
        }
        js = f"window.A2VR && window.A2VR.applyStyle({json.dumps(payload)});"
        self.reader_view.page().runJavaScript(js)

    def _on_toc_heading_clicked(self, hid: str) -> None:
        self.preview_tabs.setCurrentIndex(1)
        self.reader_view.page().runJavaScript(f"window.A2VR && window.A2VR.scrollToHeading({json.dumps(hid)});")

    def _on_preview_tab_changed(self, idx: int) -> None:
        if idx == 2 and self.current_article:
            self._refresh_markdown_preview()

    def _refresh_markdown_preview(self) -> None:
        if not self.current_article:
            return
        article = self.current_article

        def _cb(html_body):
            if self._shut_down or self.current_article is not article:
                return
            md_text, _ = html_to_markdown(
                article,
                str(html_body or article.reader_html),
                self.settings,
                flavor="obsidian",
                download_assets=False,
            )
            self.txt_md_preview.setPlainText(md_text)
            obs_file = CACHE_DIR / "obsidian_preview.html"
            obs_file.write_text(build_obsidian_preview_html(md_text), encoding="utf-8")
            self.md_web_view.load(QUrl.fromLocalFile(str(obs_file.resolve())))

        self._reader_body(_cb)

    def _switch_md_view(self, rendered: bool) -> None:
        self.btn_md_rendered.setChecked(rendered)
        self.btn_md_raw.setChecked(not rendered)
        self.md_web_view.setVisible(rendered)
        self.txt_md_preview.setVisible(not rendered)

    def _copy_markdown_to_clipboard(self) -> None:
        if not self.txt_md_preview.toPlainText().strip():
            self._refresh_markdown_preview()
        QApplication.clipboard().setText(self.txt_md_preview.toPlainText())
        self.status_bar.showMessage("Copied Markdown to clipboard.", 3000)

    def _update_report_view(self) -> None:
        if not self.current_article:
            return
        rep = build_extraction_report(
            self.current_article,
            zapped_count=self.zapped_count,
            highlights_count=self.highlights_count,
            export_stats=self.last_export_stats,
        )
        self.txt_report.setPlainText(rep)

    # ------------------------------------------------------------------ Exporting (MD, PDF, Both)
    def _notify_export_saved(self, title: str, saved_path: Path) -> None:
        box = QMessageBox(self)
        box.setWindowTitle(title)
        box.setText(f"Saved to:\n{saved_path}")
        box.setIcon(QMessageBox.Icon.Information)
        btn_open = box.addButton("Open Folder", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        apply_dark_titlebar(box)
        box.exec()
        if box.clickedButton() == btn_open:
            open_path_in_explorer(saved_path)

    def _export_markdown_clicked(self) -> None:
        if not self.current_article:
            QMessageBox.information(self, "Export", "Fetch an article first.")
            return
        self._run_markdown_export(notify=True)

    def _run_markdown_export(self, notify: bool = True, done_cb=None) -> None:
        if not self.current_article:
            return
        if self._exporting:
            self.status_bar.showMessage("An export is still running.", 4000)
            return
        article, history_id = self.current_article, self.current_history_id
        self._exporting = True
        self.status_bar.showMessage("Saving Markdown and pictures...")

        def _saved(out_path, md_text, stats, error):
            if self._shut_down:
                return
            self._exporting = False
            if error:
                self._log(f"Markdown export error: {error}")
                self.status_bar.showMessage("Markdown export failed.", 5000)
                QMessageBox.warning(self, "Export Error", error)
            else:
                shown = self.current_article is article
                if shown:
                    self.last_export_stats = stats
                if out_path is None:
                    self._log("Markdown export skipped (file already exists).")
                    self.status_bar.showMessage("Markdown skipped: the file already exists.", 5000)
                else:
                    if shown:
                        self.txt_md_preview.setPlainText(md_text)
                        obs_file = CACHE_DIR / "obsidian_preview.html"
                        obs_file.write_text(
                            build_obsidian_preview_html(md_text, base_dir=str(out_path.parent)),
                            encoding="utf-8",
                        )
                        self.md_web_view.load(QUrl.fromLocalFile(str(obs_file.resolve())))
                    if history_id:
                        self.db.update_history_export(history_id, md_path=str(out_path))
                        self._reload_history_table()
                    self._log(f"Exported Markdown: {out_path}")
                    self.status_bar.showMessage(f"Saved Markdown: {out_path.name}", 5000)
                    if notify:
                        self._notify_export_saved("Markdown Exported", out_path)
                self._update_report_view()
                if done_cb:
                    done_cb()

        def _cb(html_body):
            if self._shut_down:
                return
            self._start_md_worker(article, str(html_body or article.reader_html), _saved)

        self._reader_body(_cb)

    def _start_md_worker(self, article: ArticleData, body_html: str, on_saved) -> QThread:
        worker = MarkdownExportWorker(article, body_html, self.settings, self)
        worker.finished_export.connect(on_saved)
        self._keep_thread(worker)
        return worker

    def _keep_thread(self, worker: QThread) -> None:
        self._old_threads.append(worker)
        worker.finished.connect(lambda t=worker: self._old_threads.remove(t) if t in self._old_threads else None)
        worker.start()

    def _export_pdf_clicked(self) -> None:
        if not self.current_article:
            QMessageBox.information(self, "Export PDF", "Fetch an article first.")
            return
        self._run_pdf_export(notify=True)

    def _pdf_target(self, article: ArticleData) -> Path | None:
        out_dir = Path(str(self.settings.get("output_dir", ".")))
        policy = str(self.settings.get("overwrite_policy", "suffix"))
        return resolve_output_path(out_dir, build_base_filename(article, self.settings), ".pdf", policy)

    def _pdf_layout(self) -> QPageLayout:
        cw = str(self.settings.get("reader_content_width", "M"))
        margin_mm = {"S": 24.0, "M": 16.0, "L": 10.0}.get(cw, 16.0)
        return QPageLayout(
            QPageSize(QPageSize.PageSizeId.A4),
            QPageLayout.Orientation.Portrait,
            QMarginsF(margin_mm, 16.0, margin_mm, 16.0),
            QPageLayout.Unit.Millimeter,
        )

    def _save_pdf(self, data, target: Path, history_id: int | None) -> str:
        """Write the PDF. Returns '' or the reason it failed."""
        if not data or len(data) == 0:
            return "the PDF came out empty"
        try:
            target.write_bytes(bytes(data))
        except OSError as exc:  # open in a PDF reader, folder gone, disk full
            return str(exc)
        if history_id:
            self.db.update_history_export(history_id, pdf_path=str(target))
            self._reload_history_table()
        self._log(f"Exported PDF: {target}")
        return ""

    def _run_pdf_export(self, notify: bool = True, done_cb=None) -> None:
        """PDF of what Reader Mode shows, highlights included."""
        if not self.current_article:
            return
        article, history_id = self.current_article, self.current_history_id

        def _failed(why: str) -> None:
            self._log(f"PDF export error: {why}")
            QMessageBox.warning(self, "Export Error", f"The PDF was not saved: {why}")
            if done_cb:
                done_cb()

        try:
            target = self._pdf_target(article)
        except OSError as exc:
            _failed(str(exc))
            return
        if target is None:
            self._log("PDF export skipped (file already exists).")
            self.status_bar.showMessage("PDF skipped: the file already exists.", 5000)
            if done_cb:
                done_cb()
            return

        orig_theme = str(self.settings.get("reader_theme", "Warm Paper"))
        pdf_theme_name = str(self.settings.get("pdf_theme", "Warm Paper"))
        need_swap = orig_theme != pdf_theme_name

        def _theme(name: str) -> None:
            t = THEMES.get(name, THEMES["Warm Paper"])
            self.reader_view.page().runJavaScript(f"window.A2VR && window.A2VR.applyStyle({json.dumps({'theme': t})});")

        if need_swap:
            _theme(pdf_theme_name)

        def _after_pdf(data: QByteArray) -> None:
            if self._shut_down:
                return
            if need_swap:
                _theme(orig_theme)
            why = self._save_pdf(data, target, history_id)
            if why:
                _failed(why)
                return
            self.status_bar.showMessage(f"Saved PDF: {target.name}", 5000)
            if notify:
                self._notify_export_saved("PDF Exported", target)
            if done_cb:
                done_cb()

        def _print() -> None:
            if self._shut_down:
                return
            if self.current_article is not article:  # another article was opened in between
                if need_swap:
                    _theme(orig_theme)
                self._export_pdf_apart(article, history_id, notify)
            else:
                self.reader_view.page().printToPdf(_after_pdf, self._pdf_layout())

        QTimer.singleShot(120 if need_swap else 10, _print)

    def _export_pdf_apart(self, article: ArticleData, history_id: int | None, notify: bool) -> None:
        """PDF of an article that is no longer the one in Reader Mode."""
        def _done(state: str, text: str) -> None:
            if state == "error":
                self._log(f"PDF export error: {text}")
                QMessageBox.warning(self, "Export Error", f"The PDF was not saved: {text}")
            elif state == "ok":
                self.status_bar.showMessage(f"Saved PDF: {text}", 5000)
                if notify:
                    self._notify_export_saved("PDF Exported", Path(str(self.settings.get("output_dir", "."))) / text)
            else:
                self.status_bar.showMessage("PDF skipped: the file already exists.", 5000)

        self._export_batch_pdf(article, history_id, _done)

    def _export_batch_pdf(self, article: ArticleData, history_id: int | None, done):
        """PDF in a page of its own: Reader Mode stays as it is. done(state, text): 'ok', 'skipped', 'error' or 'stopped'.
        Returns what stops it, or None when it ended at once."""
        try:
            target = self._pdf_target(article)
            if target is None:
                done("skipped", "PDF skipped")
                return
            site_sels = [r["selector"] for r in self.db.get_site_rules(domain=article.domain, enabled_only=True)]
            look = {**self.settings, "reader_theme": str(self.settings.get("pdf_theme", "Warm Paper"))}
            self._pdf_no += 1
            src = CACHE_DIR / f"batch_pdf_{self._pdf_no}.html"
            src.write_text(build_article_html(article, look, site_sels), encoding="utf-8")
        except OSError as exc:
            done("error", str(exc))
            return
        page = QWebEnginePage(self)
        for attr in (
            QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
            QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
        ):
            page.settings().setAttribute(attr, True)
        job = {"ended": False, "printing": False}

        def _end(state: str, text: str) -> None:
            if job["ended"]:
                return
            job["ended"] = True
            self._pdf_jobs.remove(_cancel)
            page.triggerAction(QWebEnginePage.WebAction.Stop)
            page.deleteLater()
            src.unlink(missing_ok=True)
            if not self._shut_down:
                done(state, text)

        def _cancel() -> None:
            _end("stopped", "")

        self._pdf_jobs.append(_cancel)

        def _printed(data) -> None:
            if job["ended"] or self._shut_down:
                return
            why = self._save_pdf(data, target, history_id)
            _end("error" if why else "ok", why or target.name)

        def _print() -> None:  # after the pictures; after 45 s with the ones that came
            if not job["printing"] and not job["ended"] and not self._shut_down:
                job["printing"] = True
                page.printToPdf(_printed, self._pdf_layout())

        page.loadFinished.connect(lambda _ok: QTimer.singleShot(200, _print))
        QTimer.singleShot(45000, _print)
        QTimer.singleShot(90000, lambda: _end("error", "the PDF took too long"))
        page.load(QUrl.fromLocalFile(str(src.resolve())))
        return _cancel

    def _export_both_clicked(self) -> None:
        if not self.current_article:
            QMessageBox.information(self, "Export Both", "Fetch an article first.")
            return
        article, history_id = self.current_article, self.current_history_id

        def _pdf() -> None:
            if self.current_article is article:
                self._run_pdf_export(notify=True)
            else:
                self._export_pdf_apart(article, history_id, True)

        self._run_markdown_export(notify=False, done_cb=_pdf)

    # ------------------------------------------------------------------ Batch Queue
    def _import_batch_txt(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import URLs (.txt)", "", "Text Files (*.txt);;All Files (*)")
        if path:
            content = Path(path).read_text(encoding="utf-8", errors="ignore")
            cur = self.txt_batch_urls.toPlainText().strip()
            self.txt_batch_urls.setPlainText((cur + "\n" + content).strip() if cur else content)

    def _add_batch_urls(self) -> None:
        lines = [ln.strip() for ln in self.txt_batch_urls.toPlainText().splitlines() if ln.strip()]
        if not lines:
            return
        fmt = self.cmb_batch_fmt.currentText()
        strip_t = bool(self.settings.get("strip_tracking_params", True))
        for raw in lines:
            u = clean_url(raw, strip_tracking=strip_t)
            row = self.tbl_batch.rowCount()
            self.tbl_batch.insertRow(row)
            self.tbl_batch.setItem(row, 0, QTableWidgetItem(u))
            self.tbl_batch.setItem(row, 1, QTableWidgetItem("—"))
            self.tbl_batch.setItem(row, 2, QTableWidgetItem(fmt))
            self.tbl_batch.setItem(row, 3, QTableWidgetItem("Queued"))
            self.tbl_batch.setItem(row, 4, QTableWidgetItem(""))
            self._batch_items.append({"url": u, "format": fmt, "status": "Queued", "row": row})
        self.txt_batch_urls.clear()
        self._log(f"Added {len(lines)} URL(s) to Batch Queue.")

    def _start_batch(self) -> None:
        stopping = self._batch_active is not None and self._batch_active["stopped"]  # goes back to Queued in a moment
        if self._batch_running or not (stopping or any(it["status"] == "Queued" for it in self._batch_items)):
            return
        self._batch_running = True
        self._batch_paused = False
        self.btn_batch_pause.setChecked(False)
        self._process_next_batch_item()

    def _batch_cell(self, item: dict[str, Any], col: int, text: str) -> None:
        cell = self.tbl_batch.item(item["row"], col)
        if cell is not None:
            cell.setText(text)

    def _toggle_batch_pause(self, paused: bool) -> None:
        self._batch_paused = paused
        if not paused and self._batch_running:
            self._process_next_batch_item()

    def _stop_batch(self) -> None:
        self._batch_running = False
        self._batch_paused = False
        if self._batch_active is not None:
            self._batch_active["stopped"] = True  # back to Queued as soon as its job lets go
            if self._batch_worker is not None and self._batch_worker.isRunning():
                self._batch_worker.requestInterruption()
            if self._batch_pdf is not None:
                self._batch_pdf()
        self.setWindowTitle(APP_NAME)
        self.status_bar.showMessage("Batch stopped.", 3000)

    def _clear_done_batch(self) -> None:
        if self._batch_running:
            return
        remaining = [it for it in self._batch_items if it["status"] not in ("Done", "Error")]
        self.tbl_batch.setRowCount(0)
        self._batch_items = []
        for it in remaining:
            r = self.tbl_batch.rowCount()
            self.tbl_batch.insertRow(r)
            self.tbl_batch.setItem(r, 0, QTableWidgetItem(it["url"]))
            self.tbl_batch.setItem(r, 1, QTableWidgetItem("—"))
            self.tbl_batch.setItem(r, 2, QTableWidgetItem(it["format"]))
            self.tbl_batch.setItem(r, 3, QTableWidgetItem(it["status"]))
            self.tbl_batch.setItem(r, 4, QTableWidgetItem(""))
            it["row"] = r
            self._batch_items.append(it)

    def _process_next_batch_item(self) -> None:
        if self._shut_down or not self._batch_running or self._batch_paused or self._batch_active is not None:
            return
        total = len(self._batch_items)
        done_count = sum(1 for it in self._batch_items if it["status"] in ("Done", "Error"))
        nxt = next((it for it in self._batch_items if it["status"] == "Queued"), None)
        if not nxt:
            self._batch_running = False
            self.setWindowTitle(APP_NAME)
            self.status_bar.showMessage("Batch queue finished!", 5000)
            self._log("Batch queue complete.")
            return

        pct = int((done_count / max(1, total)) * 100)
        self.setWindowTitle(f"{APP_NAME} - {pct}% Batch")
        nxt["status"] = "Fetching"
        nxt["stopped"] = False
        self._batch_active = nxt
        self._batch_cell(nxt, 3, "Fetching...")

        dom = extract_domain(nxt["url"])
        site_sels = [r["selector"] for r in self.db.get_site_rules(domain=dom, enabled_only=True)]
        worker = BatchFetchWorker(nxt["url"], self.settings, site_sels, self)
        fmt = nxt["format"]
        outputs: list[str] = []

        def _end(status: str, text: str) -> None:
            if self._shut_down:
                return
            if nxt["stopped"] and status != "Done":
                status = text = "Queued"  # Start Batch does it again
            nxt["status"] = status
            self._batch_cell(nxt, 3, text)
            self._batch_cell(nxt, 4, ", ".join(outputs))
            self._batch_active = self._batch_worker = self._batch_pdf = None
            self._reload_history_table()
            QTimer.singleShot(150, self._process_next_batch_item)

        def _ok(article: ArticleData) -> None:
            if self._shut_down:
                return
            if nxt["stopped"]:
                _end("Queued", "Queued")
                return
            self._batch_cell(nxt, 1, article.title)
            hid = self.db.upsert_history(
                url=article.url,
                canonical_url=article.canonical_url,
                domain=article.domain,
                title=article.title,
                author=article.author,
                site_name=article.site_name,
                published=article.published,
                word_count=article.word_count,
                reading_time=article.reading_time,
                snapshot_file=article.snapshot_file,
            )

            def _pdf_done(state: str, text: str) -> None:
                if state == "stopped":
                    outputs.clear()
                    _end("Queued", "Queued")
                    return
                if state == "error":
                    _end("Error", f"Error: {text[:60]}")
                    return
                outputs.append(text)
                _end("Done", "Done")

            def _pdf() -> None:
                if fmt in ("Styled PDF", "Both (MD + PDF)"):
                    self._batch_pdf = self._export_batch_pdf(article, hid, _pdf_done)
                else:
                    _end("Done", "Done")

            def _md_done(path, _text, _stats, error) -> None:
                if self._shut_down:
                    return
                if error:
                    _end("Error", f"Error: {error[:60]}")
                    return
                if path is None:
                    outputs.append("MD skipped")
                else:
                    outputs.append(path.name)
                    nxt["md"] = path.name  # stopped before the PDF: the next start does not write the Markdown again
                    self.db.update_history_export(hid, md_path=str(path))
                if nxt["stopped"] and fmt == "Both (MD + PDF)":
                    outputs.clear()
                    _end("Queued", "Queued")
                    return
                _pdf()

            if nxt.get("md"):
                outputs.append(nxt["md"])
                _pdf()
            elif fmt in ("Obsidian MD", "Both (MD + PDF)"):
                self._batch_cell(nxt, 3, "Saving...")
                self._batch_worker = self._start_md_worker(article, article.reader_html, _md_done)
            else:
                _pdf()

        worker.finished_ok.connect(_ok)
        worker.finished_err.connect(lambda msg: _end("Error", f"Error: {msg[:60]}"))
        self._batch_worker = worker
        self._keep_thread(worker)

    # ------------------------------------------------------------------ History
    def _reload_history_table(self) -> None:
        cur_dom = self.cmb_hist_domain.currentText() or "All Domains"
        domains = ["All Domains"] + self.db.list_history_domains()
        self.cmb_hist_domain.blockSignals(True)
        self.cmb_hist_domain.clear()
        self.cmb_hist_domain.addItems(domains)
        if cur_dom in domains:
            self.cmb_hist_domain.setCurrentText(cur_dom)
        self.cmb_hist_domain.blockSignals(False)

        rows = self.db.list_history(
            search=self.edit_hist_search.text().strip(),
            domain=self.cmb_hist_domain.currentText(),
        )
        self.tbl_history.setSortingEnabled(False)
        self.tbl_history.setRowCount(0)
        for r in rows:
            idx = self.tbl_history.rowCount()
            self.tbl_history.insertRow(idx)
            it_title = QTableWidgetItem(r["title"])
            it_title.setData(Qt.ItemDataRole.UserRole, r)
            it_title.setToolTip(r["title"])
            self.tbl_history.setItem(idx, 0, it_title)
            self.tbl_history.setItem(idx, 1, QTableWidgetItem(r["domain"]))
            self.tbl_history.setItem(idx, 2, QTableWidgetItem(r["export_status"]))
            self.tbl_history.setItem(idx, 3, QTableWidgetItem(f"{r['word_count']:,}"))
            self.tbl_history.setItem(idx, 4, QTableWidgetItem(r["fetched_at"]))
            it_url = QTableWidgetItem(r["url"])
            it_url.setToolTip(r["url"])
            self.tbl_history.setItem(idx, 5, it_url)
        self.tbl_history.setSortingEnabled(True)

    def _selected_history_record(self) -> dict[str, Any] | None:
        rows = self.tbl_history.selectionModel().selectedRows()
        if not rows:
            return None
        it = self.tbl_history.item(rows[0].row(), 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _on_history_selection_changed(self) -> None:
        rec = self._selected_history_record()
        if not rec:
            return
        lines = [
            "History Entry Report",
            "=" * 48,
            f"Title        : {rec.get('title', '—')}",
            f"Domain       : {rec.get('domain', '—')}",
            f"Author       : {rec.get('author') or '—'}",
            f"Published    : {rec.get('published') or '—'}",
            f"Word Count   : {rec.get('word_count', 0):,} words (~{rec.get('reading_time', 1)} min read)",
            f"Fetched At   : {rec.get('fetched_at', '—')}",
            f"Export Status: {rec.get('export_status', 'Previewed')}",
            f"URL          : {rec.get('url', '—')}",
        ]
        if rec.get("last_export_md"):
            lines.append(f"Markdown File: {rec['last_export_md']}")
        if rec.get("last_export_pdf"):
            lines.append(f"PDF File     : {rec['last_export_pdf']}")
        self.txt_report.setPlainText("\n".join(lines))

    def _load_selected_history(self) -> None:
        rec = self._selected_history_record()
        if not rec:
            return
        self.main_tabs.setCurrentIndex(0)
        self.edit_url.setText(rec["url"])
        snap = load_snapshot(rec.get("snapshot_file", ""))
        if snap:
            self.current_article = snap
            self.current_history_id = int(rec["id"])
            self.zapped_count = 0
            self.highlights_count = 0
            self._render_reader_mode()
            self._refresh_markdown_preview()
            self._update_report_view()
            self.preview_tabs.setCurrentIndex(1)
            self.status_bar.showMessage(f"Loaded offline snapshot in Reader Mode: {snap.title}", 4000)
            self._log(f"Loaded offline snapshot from History: {snap.title}")
        else:
            self._on_fetch_clicked()

    def _history_context_menu(self, pos) -> None:
        rec = self._selected_history_record()
        if not rec:
            return
        menu = QMenu(self)
        act_load = menu.addAction("Load Offline Snapshot (Reader Mode)")
        act_live = menu.addAction("Open Live in Article Preview")
        menu.addSeparator()
        act_md = menu.addAction("Open Exported Markdown")
        act_md.setEnabled(bool(rec.get("last_export_md") and Path(rec["last_export_md"]).exists()))
        act_pdf = menu.addAction("Open Exported PDF")
        act_pdf.setEnabled(bool(rec.get("last_export_pdf") and Path(rec["last_export_pdf"]).exists()))
        act_copy = menu.addAction("Copy URL")
        menu.addSeparator()
        act_del = menu.addAction("Delete Entry")

        chosen = menu.exec(self.tbl_history.viewport().mapToGlobal(pos))
        if chosen == act_load:
            self._load_selected_history()
        elif chosen == act_live:
            self.main_tabs.setCurrentIndex(0)
            self.preview_tabs.setCurrentIndex(0)
            self.edit_url.setText(rec["url"])
            self._on_fetch_clicked()
        elif chosen == act_md:
            open_path_in_explorer(rec["last_export_md"])
        elif chosen == act_pdf:
            open_path_in_explorer(rec["last_export_pdf"])
        elif chosen == act_copy:
            QApplication.clipboard().setText(rec["url"])
        elif chosen == act_del:
            self._delete_selected_history()

    def _delete_selected_history(self) -> None:
        ids = []
        for idx in self.tbl_history.selectionModel().selectedRows():
            it = self.tbl_history.item(idx.row(), 0)
            rec = it.data(Qt.ItemDataRole.UserRole) if it else None
            if rec:
                ids.append(int(rec["id"]))
        if ids:
            self.db.delete_history_items(ids)
            self._reload_history_table()

    def _clear_all_history(self) -> None:
        reply = QMessageBox.question(
            self,
            "Clear History",
            "Clear all link history and offline snapshots?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.db.clear_history()
            self._reload_history_table()
