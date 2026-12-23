from __future__ import annotations
import atexit
import os
import sys
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction, QKeyEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from Article2VR.core.exporter import sanitize_filename
from Article2VR.core.fonts import FONT_NAMES
from Article2VR.ui.styles import apply_dark_titlebar
from Article2VR.core import errlog


class BaseDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        apply_dark_titlebar(self)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)


class FindBar(QFrame):
    find_next = Signal(str)
    find_prev = Signal(str)
    closed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setStyleSheet(
            "FindBar { background-color: #20232a; border: 1px solid #343844; border-radius: 6px; }"
        )
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 5, 8, 5)
        lay.setSpacing(6)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Find in article...")
        self.edit.returnPressed.connect(lambda: self.find_next.emit(self.edit.text()))
        self.edit.textChanged.connect(lambda t: self.find_next.emit(t))
        lay.addWidget(self.edit, 1)

        btn_prev = QPushButton("Prev")
        btn_prev.clicked.connect(lambda: self.find_prev.emit(self.edit.text()))
        btn_next = QPushButton("Next")
        btn_next.clicked.connect(lambda: self.find_next.emit(self.edit.text()))
        btn_close = QPushButton("✕")
        btn_close.setFixedWidth(28)
        btn_close.clicked.connect(self.hide_bar)

        lay.addWidget(btn_prev)
        lay.addWidget(btn_next)
        lay.addWidget(btn_close)
        self.hide()

    def open_bar(self) -> None:
        self.show()
        self.edit.setFocus()
        self.edit.selectAll()

    def hide_bar(self) -> None:
        self.hide()
        self.closed.emit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide_bar()
            return
        super().keyPressEvent(event)


_STILL_RUNNING: set = set()


def _leave_at_once() -> None:
    """At the end of the program: a job still stuck on a slow site would crash Python's own clean-up, so skip that."""
    if any(t.isRunning() for t in _STILL_RUNNING):
        for s in (sys.stdout, sys.stderr):
            if s is not None:
                s.flush()
        os._exit(0)


def stop_thread(thread, wait_ms: int = 3000) -> None:
    """Ask a background job to stop and wait a little. One that is stuck on a slow site is let go: it keeps no window,
    its answer is ignored, and it is not destroyed while it runs (that would crash the app)."""
    if thread is None or not thread.isRunning():
        return
    thread.requestInterruption()
    thread.blockSignals(True)
    if not thread.wait(wait_ms):
        thread.setParent(None)
        for t in [t for t in _STILL_RUNNING if t.isFinished()]:
            _STILL_RUNNING.discard(t)
        if not _STILL_RUNNING:
            atexit.unregister(_leave_at_once)
            atexit.register(_leave_at_once)
        _STILL_RUNNING.add(thread)


class SmartTableWidget(QTableWidget):
    def __init__(self, columns: list[str], state_key: str, db=None, parent: QWidget | None = None) -> None:
        super().__init__(0, len(columns), parent)
        self._columns = list(columns)
        self._state_key = state_key
        self._db = db
        self.setHorizontalHeaderLabels(self._columns)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setSortingEnabled(True)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(28)

        hdr = self.horizontalHeader()
        hdr.setSectionsMovable(True)
        hdr.setSectionsClickable(True)
        hdr.setStretchLastSection(True)
        hdr.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._show_header_menu)
        hdr.sectionResized.connect(self._save_layout)
        hdr.sectionMoved.connect(self._save_layout)

        self._restore_layout()

    def _show_header_menu(self, pos) -> None:
        hdr = self.horizontalHeader()
        menu = QMenu(self)
        for idx, name in enumerate(self._columns):
            act = QAction(name, menu)
            act.setCheckable(True)
            act.setChecked(not hdr.isSectionHidden(idx))
            act.toggled.connect(lambda checked, i=idx: self._toggle_col(i, checked))
            menu.addAction(act)
        menu.exec(hdr.mapToGlobal(pos))

    def _toggle_col(self, idx: int, visible: bool) -> None:
        self.horizontalHeader().setSectionHidden(idx, not visible)
        self._save_layout()

    def _save_layout(self) -> None:
        if not self._db:
            return
        hdr = self.horizontalHeader()
        state = {
            "widths": [hdr.sectionSize(i) for i in range(len(self._columns))],
            "hidden": [hdr.isSectionHidden(i) for i in range(len(self._columns))],
            "visual": [hdr.visualIndex(i) for i in range(len(self._columns))],
        }
        try:
            self._db.set_ui_state(self._state_key, state)
        except Exception as _e:
            errlog.log("ui/widgets.py:SmartTableWidget._save_layout", _e)

    def _restore_layout(self) -> None:
        if not self._db:
            return
        try:
            state = self._db.get_ui_state(self._state_key)
        except Exception:
            state = None
        if not isinstance(state, dict):
            return
        hdr = self.horizontalHeader()
        widths = state.get("widths", [])
        hidden = state.get("hidden", [])
        for i in range(min(len(self._columns), len(widths))):
            if widths[i] > 20:
                hdr.resizeSection(i, int(widths[i]))
        for i in range(min(len(self._columns), len(hidden))):
            hdr.setSectionHidden(i, bool(hidden[i]))


class TypographySidebar(QFrame):
    """Dark charcoal formatting & TOC sidebar modeled directly on the visual reference."""
    style_changed = Signal(dict)
    heading_clicked = Signal(str)

    def __init__(self, settings: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("TypographySidebar")
        self.setMinimumWidth(250)
        self.setMaximumWidth(330)
        self.setStyleSheet("""
            #TypographySidebar {
                background-color: #1b1c1f;
                border-left: 1px solid #2b2e37;
            }
            QLabel[section="true"] {
                color: #8f95a3;
                font-size: 8.5pt;
                font-weight: 700;
                letter-spacing: 1px;
                margin-top: 8px;
                margin-bottom: 2px;
                background: transparent;
            }
            QPushButton[fontBtn="true"] {
                background-color: #24262b;
                color: #d4d7de;
                border: 1px solid #353842;
                border-radius: 6px;
                padding: 8px 6px;
                font-size: 9.5pt;
                font-weight: 500;
            }
            QPushButton[fontBtn="true"]:hover {
                background-color: #2d3038;
                border-color: #4b5060;
            }
            QPushButton[fontBtn="true"]:checked {
                background-color: #28241c;
                color: #fde68a;
                border: 1.5px solid #f59e0b;
                font-weight: 700;
            }
            QPushButton[segBtn="true"] {
                background-color: #24262b;
                color: #cbd1dc;
                border: 1px solid #353842;
                border-radius: 5px;
                padding: 7px 6px;
                font-size: 9pt;
                font-weight: 500;
            }
            QPushButton[segBtn="true"]:hover {
                background-color: #2e313a;
            }
            QPushButton[segBtn="true"]:checked {
                background-color: #f59e0b;
                color: #181a1f;
                border: 1px solid #f59e0b;
                font-weight: 700;
            }
            QListWidget#TocList {
                background-color: #1f2126;
                border: 1px solid #2f333e;
                border-radius: 6px;
                padding: 4px;
                color: #a9afb9;
                outline: none;
            }
            QListWidget#TocList::item {
                padding: 5px 6px;
                border-radius: 4px;
            }
            QListWidget#TocList::item:hover {
                background-color: #2a2d36;
                color: #eceef2;
            }
            QListWidget#TocList::item:selected {
                background-color: #2c281e;
                color: #fde68a;
                font-weight: 700;
            }
            QListWidget#TocList QScrollBar::handle:vertical {
                background: #f59e0b;
            }
        """)

        self._font = str(settings.get("reader_font", "Fraunces"))
        self._text_size = int(settings.get("reader_text_size", 20))
        self._line_spacing = str(settings.get("reader_line_spacing", "Relaxed"))
        self._content_width = str(settings.get("reader_content_width", "M"))
        self._theme = str(settings.get("reader_theme", "Warm Paper"))

        root = QVBoxLayout(self)
        root.setContentsMargins(14, 10, 14, 12)
        root.setSpacing(8)

        # 1. FONT (2-column grid matching screenshot)
        lbl_font = QLabel("FONT")
        lbl_font.setProperty("section", True)
        root.addWidget(lbl_font)

        font_grid = QGridLayout()
        font_grid.setSpacing(7)
        self._font_btns: dict[str, QPushButton] = {}
        for idx, fname in enumerate(FONT_NAMES):
            btn = QPushButton(fname)
            btn.setCheckable(True)
            btn.setProperty("fontBtn", True)
            btn.setChecked(fname == self._font)
            btn.clicked.connect(lambda _=False, f=fname: self._set_font(f))
            self._font_btns[fname] = btn
            font_grid.addWidget(btn, idx // 2, idx % 2)
        root.addLayout(font_grid)

        # 2. TEXT SIZE (A- | 20px | A+)
        lbl_size = QLabel("TEXT SIZE")
        lbl_size.setProperty("section", True)
        root.addWidget(lbl_size)

        size_row = QHBoxLayout()
        size_row.setSpacing(8)
        btn_minus = QPushButton("A−")
        btn_minus.setProperty("fontBtn", True)
        btn_minus.clicked.connect(lambda: self._step_size(-1))
        self._lbl_px = QLabel(f"{self._text_size}px")
        self._lbl_px.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._lbl_px.setMinimumWidth(46)
        self._lbl_px.setStyleSheet("color: #e4e6eb; font-weight: 600; background: transparent;")
        btn_plus = QPushButton("A+")
        btn_plus.setProperty("fontBtn", True)
        btn_plus.clicked.connect(lambda: self._step_size(1))
        size_row.addWidget(btn_minus, 1)
        size_row.addWidget(self._lbl_px)
        size_row.addWidget(btn_plus, 1)
        root.addLayout(size_row)

        # 3. LINE SPACING (Compact | Normal | Relaxed)
        lbl_ls = QLabel("LINE SPACING")
        lbl_ls.setProperty("section", True)
        root.addWidget(lbl_ls)

        ls_row = QHBoxLayout()
        ls_row.setSpacing(4)
        self._ls_btns: dict[str, QPushButton] = {}
        for opt in ("Compact", "Normal", "Relaxed"):
            b = QPushButton(opt)
            b.setCheckable(True)
            b.setProperty("segBtn", True)
            b.setChecked(opt == self._line_spacing)
            b.clicked.connect(lambda _=False, o=opt: self._set_line_spacing(o))
            self._ls_btns[opt] = b
            ls_row.addWidget(b, 1)
        root.addLayout(ls_row)

        # 4. CONTENT WIDTH (S | M | L)
        lbl_cw = QLabel("CONTENT WIDTH")
        lbl_cw.setProperty("section", True)
        root.addWidget(lbl_cw)

        cw_row = QHBoxLayout()
        cw_row.setSpacing(4)
        self._cw_btns: dict[str, QPushButton] = {}
        for opt in ("S", "M", "L"):
            b = QPushButton(opt)
            b.setCheckable(True)
            b.setProperty("segBtn", True)
            b.setChecked(opt == self._content_width)
            b.clicked.connect(lambda _=False, o=opt: self._set_content_width(o))
            self._cw_btns[opt] = b
            cw_row.addWidget(b, 1)
        root.addLayout(cw_row)

        # 5. PAPER / THEME
        lbl_th = QLabel("CANVAS")
        lbl_th.setProperty("section", True)
        root.addWidget(lbl_th)

        th_row = QHBoxLayout()
        th_row.setSpacing(4)
        self._th_btns: dict[str, QPushButton] = {}
        for label, key in (("Paper", "Warm Paper"), ("White", "White"), ("Sepia", "Sepia"), ("Dark", "Dark")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.setProperty("segBtn", True)
            b.setChecked(key == self._theme)
            b.clicked.connect(lambda _=False, k=key: self._set_theme(k))
            self._th_btns[key] = b
            th_row.addWidget(b, 1)
        root.addLayout(th_row)

        # 6. ON THIS PAGE (Scrollable interactive TOC)
        lbl_toc = QLabel("ON THIS PAGE")
        lbl_toc.setProperty("section", True)
        root.addWidget(lbl_toc)

        self.toc_list = QListWidget()
        self.toc_list.setObjectName("TocList")
        self.toc_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.toc_list.itemClicked.connect(self._on_toc_clicked)
        root.addWidget(self.toc_list, 1)

    def current_state(self) -> dict[str, Any]:
        return {
            "reader_font": self._font,
            "reader_text_size": self._text_size,
            "reader_line_spacing": self._line_spacing,
            "reader_content_width": self._content_width,
            "reader_theme": self._theme,
        }

    def _emit_change(self) -> None:
        self.style_changed.emit(self.current_state())

    def _set_font(self, font: str) -> None:
        self._font = font
        for k, b in self._font_btns.items():
            b.setChecked(k == font)
        self._emit_change()

    def _step_size(self, delta: int) -> None:
        new_val = max(14, min(28, self._text_size + delta))
        if new_val != self._text_size:
            self._text_size = new_val
            self._lbl_px.setText(f"{self._text_size}px")
            self._emit_change()

    def _set_line_spacing(self, opt: str) -> None:
        self._line_spacing = opt
        for k, b in self._ls_btns.items():
            b.setChecked(k == opt)
        self._emit_change()

    def _set_content_width(self, opt: str) -> None:
        self._content_width = opt
        for k, b in self._cw_btns.items():
            b.setChecked(k == opt)
        self._emit_change()

    def _set_theme(self, key: str) -> None:
        self._theme = key
        for k, b in self._th_btns.items():
            b.setChecked(k == key)
        self._emit_change()

    def set_toc(self, headings: list[dict[str, Any]]) -> None:
        self.toc_list.clear()
        if not headings:
            it = QListWidgetItem("No section headings")
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.toc_list.addItem(it)
            return
        for h in headings:
            indent = "  " * max(0, int(h.get("level", 2)) - 2)
            text = str(h.get("text", "")).strip()
            item = QListWidgetItem(f"{indent}{text}")
            item.setToolTip(text)
            item.setData(Qt.ItemDataRole.UserRole, h.get("id", ""))
            self.toc_list.addItem(item)

    def set_active_heading(self, heading_id: str) -> None:
        for i in range(self.toc_list.count()):
            item = self.toc_list.item(i)
            is_active = item.data(Qt.ItemDataRole.UserRole) == heading_id
            f = item.font()
            f.setBold(is_active)
            item.setFont(f)
            if is_active:
                self.toc_list.blockSignals(True)
                self.toc_list.setCurrentRow(i)
                self.toc_list.blockSignals(False)

    def _on_toc_clicked(self, item: QListWidgetItem) -> None:
        hid = item.data(Qt.ItemDataRole.UserRole)
        if hid:
            self.heading_clicked.emit(str(hid))


class VisualTemplateBuilderDialog(BaseDialog):
    """Clickable token filename template builder + Keep original weblink name option."""
    def __init__(self, mode: str, template: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Filename Template Builder")
        self.resize(560, 290)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        self.chk_slug_mode = QCheckBox("Keep original weblink name (use URL slug instead of template)")
        self.chk_slug_mode.setChecked(mode == "url_slug")
        self.chk_slug_mode.toggled.connect(self._update_preview)
        lay.addWidget(self.chk_slug_mode)

        lbl_tok = QLabel("Click tokens to append to filename template:")
        lbl_tok.setStyleSheet("color: #9ca3af;")
        lay.addWidget(lbl_tok)

        tok_row = QHBoxLayout()
        for label, tok in (
            ("Title", "{title}"),
            ("Domain", "{domain}"),
            ("Author", "{author}"),
            ("Date (dd-mm-yy)", "{date}"),
            ("URL Slug", "{slug}"),
        ):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, t=tok: self._insert_token(t))
            tok_row.addWidget(b)
        lay.addLayout(tok_row)

        self.edit_tpl = QLineEdit(template or "{title} - {domain} - {date}")
        self.edit_tpl.textChanged.connect(self._update_preview)
        lay.addWidget(self.edit_tpl)

        self.lbl_preview = QLabel("")
        self.lbl_preview.setStyleSheet(
            "background-color: #20232a; border: 1px solid #343844; border-radius: 5px; "
            "padding: 8px; color: #fbbf24; font-family: Consolas, monospace;"
        )
        self.lbl_preview.setWordWrap(True)
        lay.addWidget(self.lbl_preview)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self._update_preview()

    def _insert_token(self, tok: str) -> None:
        cur = self.edit_tpl.text().strip()
        if cur and not cur.endswith(("-", "_", " ")):
            self.edit_tpl.setText(f"{cur} - {tok}")
        else:
            self.edit_tpl.setText(f"{cur}{tok}")

    def _update_preview(self) -> None:
        use_slug = self.chk_slug_mode.isChecked()
        self.edit_tpl.setEnabled(not use_slug)
        if use_slug:
            sample = "the-quiet-harbour.md"
        else:
            tpl = self.edit_tpl.text()
            try:
                rendered = tpl.format(
                    title="The Quiet Harbour",
                    domain="fixturetimes.com",
                    author="Avery Quill",
                    date="06-12-26",
                    slug="the-quiet-harbour",
                )
            except Exception:
                rendered = "The Quiet Harbour - fixturetimes.com - 06-12-26"
            sample = sanitize_filename(rendered) + ".md"
        self.lbl_preview.setText(f"Live Preview:  {sample}")

    def result_values(self) -> tuple[str, str]:
        mode = "url_slug" if self.chk_slug_mode.isChecked() else "template"
        return mode, self.edit_tpl.text().strip() or "{title} - {domain} - {date}"
