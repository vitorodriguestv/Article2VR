from __future__ import annotations
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from Article2VR.core import APP_VERSION
from Article2VR.core.db import AppDatabase
from Article2VR.core.fonts import FONT_NAMES, download_all_fonts, get_installed_fonts_count
from Article2VR.core.paths import APP_ROOT, PAGES_CACHE_DIR, create_shortcuts, open_path_in_explorer
from Article2VR.ui.widgets import BaseDialog, SmartTableWidget, VisualTemplateBuilderDialog, stop_thread
from Article2VR.core import errlog


class FontDownloadThread(QThread):
    progress = Signal(int, str)
    done = Signal(int, list)

    def run(self) -> None:
        ok, errs = download_all_fonts(
            progress_cb=lambda p, m: self.progress.emit(p, m), cancel_check=self.isInterruptionRequested
        )
        self.done.emit(ok, errs)


class SettingsDialog(BaseDialog):
    def __init__(self, db: AppDatabase, settings: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.db = db
        self.settings = dict(settings)
        self._font_thread: FontDownloadThread | None = None

        self.setWindowTitle("Settings")
        self.resize(740, 560)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        self._build_general_tab()
        self._build_reading_tab()
        self._build_markdown_tab()
        self._build_site_rules_tab()
        self._build_cache_backup_tab()

        # Footer with version + Save/Cancel
        foot = QHBoxLayout()
        ver_lbl = QLabel(f"App Version: v{APP_VERSION} (Portable)")
        ver_lbl.setStyleSheet("color: #9ca3af; font-weight: 600;")
        foot.addWidget(ver_lbl)
        foot.addStretch(1)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        foot.addWidget(btns)
        root.addLayout(foot)

    def _build_general_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        # Output folder & Direct-to-Vault presets
        grp_out = QGroupBox("Output && Direct-to-Vault Presets")
        fl = QFormLayout(grp_out)

        out_row = QHBoxLayout()
        self.edit_out_dir = QLineEdit(str(self.settings.get("output_dir", "")))
        btn_browse = QPushButton("Browse...")
        btn_browse.clicked.connect(self._browse_out_dir)
        btn_open_out = QPushButton("Open Folder")
        btn_open_out.clicked.connect(lambda: open_path_in_explorer(self.edit_out_dir.text()))
        out_row.addWidget(self.edit_out_dir, 1)
        out_row.addWidget(btn_browse)
        out_row.addWidget(btn_open_out)
        fl.addRow("Output Folder:", out_row)

        preset_row = QHBoxLayout()
        self.cmb_presets = QComboBox()
        self._reload_presets_combo()
        self.cmb_presets.currentIndexChanged.connect(self._on_preset_selected)
        btn_add_p = QPushButton("+ Add Preset")
        btn_add_p.clicked.connect(self._add_preset)
        btn_del_p = QPushButton("Remove")
        btn_del_p.clicked.connect(self._remove_preset)
        preset_row.addWidget(self.cmb_presets, 1)
        preset_row.addWidget(btn_add_p)
        preset_row.addWidget(btn_del_p)
        fl.addRow("Vault Presets:", preset_row)
        lay.addWidget(grp_out)

        # Naming & Overwrite
        grp_name = QGroupBox("Filename && Overwrite Policy")
        fl2 = QFormLayout(grp_name)

        self._filename_mode = str(self.settings.get("filename_mode", "template"))
        self._filename_template = str(self.settings.get("filename_template", "{title} - {domain} - {date}"))

        self.chk_keep_slug = QCheckBox("Keep original weblink name (use URL slug as filename)")
        self.chk_keep_slug.setChecked(self._filename_mode == "url_slug")
        self.chk_keep_slug.toggled.connect(self._on_keep_slug_toggled)
        fl2.addRow(self.chk_keep_slug)

        tpl_row = QHBoxLayout()
        self.lbl_tpl_summary = QLabel()
        self.lbl_tpl_summary.setStyleSheet("color: #fbbf24;")
        self._refresh_tpl_summary()
        self.btn_tpl = QPushButton("Template Builder...")
        self.btn_tpl.clicked.connect(self._open_template_builder)
        tpl_row.addWidget(self.lbl_tpl_summary, 1)
        tpl_row.addWidget(self.btn_tpl)
        fl2.addRow("Filename Rule:", tpl_row)

        self.cmb_overwrite = QComboBox()
        self.cmb_overwrite.addItems(["suffix", "skip", "overwrite"])
        self.cmb_overwrite.setCurrentText(str(self.settings.get("overwrite_policy", "suffix")))
        fl2.addRow("If File Exists:", self.cmb_overwrite)
        lay.addWidget(grp_name)

        # Ergonomics & Shortcuts
        grp_misc = QGroupBox("Workflow && Portable Tools")
        vl = QVBoxLayout(grp_misc)
        self.chk_strip_utm = QCheckBox("Automatically strip tracking parameters (utm_*, fbclid, gclid) on paste")
        self.chk_strip_utm.setChecked(bool(self.settings.get("strip_tracking_params", True)))
        self.chk_clipboard = QCheckBox("Smart Clipboard URL Detector (auto-fill URL bar when focusing app)")
        self.chk_clipboard.setChecked(bool(self.settings.get("clipboard_watcher", False)))
        vl.addWidget(self.chk_strip_utm)
        vl.addWidget(self.chk_clipboard)

        act_row = QHBoxLayout()
        btn_sc = QPushButton("Create Desktop && Start Menu Shortcuts")
        btn_sc.clicked.connect(self._create_shortcuts)
        btn_app_dir = QPushButton("Open App Folder")
        btn_app_dir.clicked.connect(lambda: open_path_in_explorer(APP_ROOT))
        act_row.addWidget(btn_sc)
        act_row.addWidget(btn_app_dir)
        act_row.addStretch(1)
        vl.addLayout(act_row)
        lay.addWidget(grp_misc)
        lay.addStretch(1)

        self.tabs.addTab(tab, "General")

    def _build_reading_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        grp_blk = QGroupBox("Pop-up, Cookie Banner && Junk Blockers")
        vl = QVBoxLayout(grp_blk)
        self.chk_cookie_blk = QCheckBox("Enable Pop-up && Cookie Consent Blocker (strips GDPR/cookie modals)")
        self.chk_cookie_blk.setChecked(bool(self.settings.get("cookie_blocker_enabled", True)))
        self.chk_junk_blk = QCheckBox("Enable Built-in Junk Blocker (newsletter popups, social bars, related boxes)")
        self.chk_junk_blk.setChecked(bool(self.settings.get("junk_blocker_enabled", True)))
        vl.addWidget(self.chk_cookie_blk)
        vl.addWidget(self.chk_junk_blk)
        lay.addWidget(grp_blk)

        grp_auth = QGroupBox("Authenticated Sites (Browser Cookies)")
        fl = QFormLayout(grp_auth)
        self.cmb_browser = QComboBox()
        self.cmb_browser.addItems(["none", "chrome", "edge", "firefox", "brave"])
        self.cmb_browser.setCurrentText(str(self.settings.get("browser_cookies", "none")))
        fl.addRow("Browser Cookies:", self.cmb_browser)

        cf_row = QHBoxLayout()
        self.edit_cookies_file = QLineEdit(str(self.settings.get("cookies_file", "")))
        self.edit_cookies_file.setPlaceholderText("Optional Netscape cookies.txt file...")
        btn_cf = QPushButton("Browse...")
        btn_cf.clicked.connect(self._browse_cookies_file)
        cf_row.addWidget(self.edit_cookies_file, 1)
        cf_row.addWidget(btn_cf)
        fl.addRow("Cookies File:", cf_row)
        lay.addWidget(grp_auth)

        grp_pdf_fonts = QGroupBox("Offline Editorial Fonts && PDF Export")
        fl2 = QFormLayout(grp_pdf_fonts)
        self.cmb_pdf_theme = QComboBox()
        self.cmb_pdf_theme.addItems(["Warm Paper", "White"])
        self.cmb_pdf_theme.setCurrentText(str(self.settings.get("pdf_theme", "Warm Paper")))
        fl2.addRow("PDF Paper Background:", self.cmb_pdf_theme)

        font_row = QHBoxLayout()
        self.lbl_fonts = QLabel(f"Installed locally: {get_installed_fonts_count()} / {len(FONT_NAMES)}")
        self.btn_dl_fonts = QPushButton("Download / Refresh Offline Fonts")
        self.btn_dl_fonts.clicked.connect(self._download_fonts)
        font_row.addWidget(self.lbl_fonts, 1)
        font_row.addWidget(self.btn_dl_fonts)
        fl2.addRow("Local Fonts:", font_row)
        lay.addWidget(grp_pdf_fonts)
        lay.addStretch(1)

        self.tabs.addTab(tab, "Blockers && Cookies")

    def _build_markdown_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        grp_md = QGroupBox("Obsidian Markdown && Highlights")
        fl = QFormLayout(grp_md)
        self.chk_fm = QCheckBox("Include YAML Frontmatter")
        self.chk_fm.setChecked(bool(self.settings.get("include_frontmatter", True)))
        fl.addRow(self.chk_fm)

        self.chk_takeaways = QCheckBox("Add > [!quote] Key Takeaways callout from inline highlights")
        self.chk_takeaways.setChecked(bool(self.settings.get("include_key_takeaways", True)))
        fl.addRow(self.chk_takeaways)

        self.edit_tags = QLineEdit(str(self.settings.get("default_tags", "article, article2vr")))
        fl.addRow("Default Tags:", self.edit_tags)

        self.edit_extra_yaml = QPlainTextEdit(str(self.settings.get("extra_yaml", "")))
        self.edit_extra_yaml.setMaximumHeight(72)
        self.edit_extra_yaml.setPlaceholderText("Optional extra YAML lines, e.g. status: inbox")
        fl.addRow("Extra YAML:", self.edit_extra_yaml)
        lay.addWidget(grp_md)

        grp_img = QGroupBox("Local Images && Optimization")
        fl2 = QFormLayout(grp_img)
        self.chk_dl_img = QCheckBox("Download article images locally into attachments/<slug>/")
        self.chk_dl_img.setChecked(bool(self.settings.get("download_images", True)))
        fl2.addRow(self.chk_dl_img)

        self.chk_opt_img = QCheckBox("Optimize / resize downloaded images")
        self.chk_opt_img.setChecked(bool(self.settings.get("optimize_images", True)))
        fl2.addRow(self.chk_opt_img)

        self.cmb_img_fmt = QComboBox()
        self.cmb_img_fmt.addItems(["webp", "jpg", "original"])
        self.cmb_img_fmt.setCurrentText(str(self.settings.get("image_format", "webp")))
        fl2.addRow("Image Format:", self.cmb_img_fmt)

        self.spn_img_q = QSpinBox()
        self.spn_img_q.setRange(30, 100)
        self.spn_img_q.setValue(int(self.settings.get("image_quality", 85)))
        fl2.addRow("Quality (30–100):", self.spn_img_q)

        self.spn_img_w = QSpinBox()
        self.spn_img_w.setRange(400, 4000)
        self.spn_img_w.setSingleStep(100)
        self.spn_img_w.setValue(int(self.settings.get("image_max_width", 1600)))
        fl2.addRow("Max Width (px):", self.spn_img_w)
        lay.addWidget(grp_img)
        lay.addStretch(1)

        self.tabs.addTab(tab, "Markdown && Images")

    def _build_site_rules_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(8)

        top = QHBoxLayout()
        self.edit_rule_filter = QLineEdit()
        self.edit_rule_filter.setPlaceholderText("Filter site rules by domain or selector...")
        self.edit_rule_filter.textChanged.connect(self._reload_site_rules)
        btn_add = QPushButton("+ Add Rule")
        btn_add.clicked.connect(self._add_manual_rule)
        btn_del = QPushButton("Delete Selected")
        btn_del.clicked.connect(self._delete_selected_rules)
        top.addWidget(self.edit_rule_filter, 1)
        top.addWidget(btn_add)
        top.addWidget(btn_del)
        lay.addLayout(top)

        self.tbl_rules = SmartTableWidget(["Enabled", "Domain", "CSS Selector", "Created"], "settings_rules_tbl", self.db)
        self.tbl_rules.itemChanged.connect(self._on_rule_item_changed)
        lay.addWidget(self.tbl_rules, 1)

        self._reload_site_rules()
        self.tabs.addTab(tab, "Site Rules")

    def _build_cache_backup_tab(self) -> None:
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setSpacing(10)

        grp_c = QGroupBox("Offline Snapshot Cache")
        fl = QFormLayout(grp_c)
        self.spn_ret = QSpinBox()
        self.spn_ret.setRange(1, 365)
        self.spn_ret.setValue(int(self.settings.get("cache_retention_days", 30)))
        fl.addRow("Keep Snapshots (days):", self.spn_ret)

        c_row = QHBoxLayout()
        self.lbl_cache_stats = QLabel(self._cache_stats_text())
        btn_clr = QPushButton("Clear Cache Now")
        btn_clr.clicked.connect(self._clear_cache)
        c_row.addWidget(self.lbl_cache_stats, 1)
        c_row.addWidget(btn_clr)
        fl.addRow("Cache Size:", c_row)
        lay.addWidget(grp_c)

        grp_b = QGroupBox("JSON Backup && Restore")
        bh = QHBoxLayout(grp_b)
        btn_exp = QPushButton("Export Settings && Site Rules (JSON)...")
        btn_exp.clicked.connect(self._export_backup)
        btn_imp = QPushButton("Import Backup (JSON)...")
        btn_imp.clicked.connect(self._import_backup)
        bh.addWidget(btn_exp)
        bh.addWidget(btn_imp)
        bh.addStretch(1)
        lay.addWidget(grp_b)
        lay.addStretch(1)

        self.tabs.addTab(tab, "Cache && Backup")

    # --- Helpers ---
    def _reload_presets_combo(self) -> None:
        self.cmb_presets.blockSignals(True)
        self.cmb_presets.clear()
        presets = self.settings.get("output_presets", [])
        for p in presets:
            self.cmb_presets.addItem(f"{p['name']}  ({p['path']})", p)
        self.cmb_presets.blockSignals(False)

    def _on_preset_selected(self) -> None:
        data = self.cmb_presets.currentData()
        if isinstance(data, dict) and data.get("path"):
            self.edit_out_dir.setText(data["path"])

    def _add_preset(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Choose Preset Output Folder", self.edit_out_dir.text())
        if not folder:
            return
        name, ok = QInputDialog.getText(self, "Preset Name", "Enter a name for this Vault/Output preset:")
        if not ok or not name.strip():
            return
        presets = list(self.settings.get("output_presets", []))
        presets.append({"name": name.strip(), "path": folder})
        self.settings["output_presets"] = presets
        self._reload_presets_combo()
        self.cmb_presets.setCurrentIndex(self.cmb_presets.count() - 1)
        self.edit_out_dir.setText(folder)

    def _remove_preset(self) -> None:
        idx = self.cmb_presets.currentIndex()
        presets = list(self.settings.get("output_presets", []))
        if idx < 0 or len(presets) <= 1:
            return
        presets.pop(idx)
        self.settings["output_presets"] = presets
        self._reload_presets_combo()

    def _browse_out_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Output Folder", self.edit_out_dir.text())
        if folder:
            self.edit_out_dir.setText(folder)

    def _browse_cookies_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Select cookies.txt", "", "Text Files (*.txt);;All Files (*)")
        if path:
            self.edit_cookies_file.setText(path)

    def done(self, result: int) -> None:
        """Every way out of this window (Save, Cancel, X, Esc) stops a font download first."""
        stop_thread(self._font_thread, 500)
        self._font_thread = None
        super().done(result)

    def _refresh_tpl_summary(self) -> None:
        if self._filename_mode == "url_slug":
            self.lbl_tpl_summary.setText("Keep original weblink name (URL slug)")
        else:
            self.lbl_tpl_summary.setText(f"Template: {self._filename_template}")

    def _on_keep_slug_toggled(self, checked: bool) -> None:
        self._filename_mode = "url_slug" if checked else "template"
        self._refresh_tpl_summary()

    def _open_template_builder(self) -> None:
        dlg = VisualTemplateBuilderDialog(self._filename_mode, self._filename_template, self)
        if dlg.exec():
            self._filename_mode, self._filename_template = dlg.result_values()
            self.chk_keep_slug.blockSignals(True)
            self.chk_keep_slug.setChecked(self._filename_mode == "url_slug")
            self.chk_keep_slug.blockSignals(False)
            self._refresh_tpl_summary()

    def _create_shortcuts(self) -> None:
        created = create_shortcuts()
        if created:
            QMessageBox.information(self, "Shortcuts Created", "Created shortcuts:\n" + "\n".join(created))
        else:
            QMessageBox.warning(self, "Shortcuts", "Could not create Windows shortcuts.")

    def _download_fonts(self) -> None:
        self.btn_dl_fonts.setEnabled(False)
        self.btn_dl_fonts.setText("Downloading...")
        self._font_thread = FontDownloadThread(self)
        self._font_thread.progress.connect(self._on_fonts_progress)
        self._font_thread.done.connect(self._on_fonts_done)
        self._font_thread.start()

    def _on_fonts_progress(self, pct: int, msg: str) -> None:
        if self._font_thread is not None:  # None: the window was closed, a late message has nowhere to go
            self.lbl_fonts.setText(f"{msg} ({pct}%)")

    def _on_fonts_done(self, ok: int, errs: list) -> None:
        if self._font_thread is None:
            return
        self.btn_dl_fonts.setEnabled(True)
        self.btn_dl_fonts.setText("Download / Refresh Offline Fonts")
        self.lbl_fonts.setText(f"Installed locally: {get_installed_fonts_count()} / {len(FONT_NAMES)}")
        if errs:
            QMessageBox.warning(self, "Fonts", f"Downloaded {ok}/{len(FONT_NAMES)} fonts.\nSome failed:\n" + "\n".join(errs[:4]))

    def _reload_site_rules(self) -> None:
        q = self.edit_rule_filter.text().strip().lower()
        rules = self.db.get_site_rules()
        self.tbl_rules.blockSignals(True)
        self.tbl_rules.setSortingEnabled(False)
        self.tbl_rules.setRowCount(0)
        for r in rules:
            if q and q not in r["domain"].lower() and q not in r["selector"].lower():
                continue
            row = self.tbl_rules.rowCount()
            self.tbl_rules.insertRow(row)
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Checked if r["enabled"] else Qt.CheckState.Unchecked)
            chk.setData(Qt.ItemDataRole.UserRole, r["id"])
            self.tbl_rules.setItem(row, 0, chk)
            self.tbl_rules.setItem(row, 1, QTableWidgetItem(r["domain"]))
            self.tbl_rules.setItem(row, 2, QTableWidgetItem(r["selector"]))
            self.tbl_rules.setItem(row, 3, QTableWidgetItem(r["created_at"]))
        self.tbl_rules.setSortingEnabled(True)
        self.tbl_rules.blockSignals(False)

    def _on_rule_item_changed(self, item: QTableWidgetItem) -> None:
        if item.column() == 0:
            rid = item.data(Qt.ItemDataRole.UserRole)
            if rid is not None:
                self.db.toggle_site_rule(int(rid), item.checkState() == Qt.CheckState.Checked)

    def _add_manual_rule(self) -> None:
        domain, ok = QInputDialog.getText(self, "Add Site Rule", "Domain (e.g. nytimes.com):")
        if not ok or not domain.strip():
            return
        sel, ok2 = QInputDialog.getText(self, "Add Site Rule", "CSS Selector (e.g. .newsletter-box):")
        if not ok2 or not sel.strip():
            return
        self.db.add_site_rule(domain.strip(), sel.strip(), "Manual")
        self._reload_site_rules()

    def _delete_selected_rules(self) -> None:
        ids: list[int] = []
        for idx in self.tbl_rules.selectionModel().selectedRows():
            it = self.tbl_rules.item(idx.row(), 0)
            if it and it.data(Qt.ItemDataRole.UserRole) is not None:
                ids.append(int(it.data(Qt.ItemDataRole.UserRole)))
        if ids:
            self.db.delete_site_rules(ids)
            self._reload_site_rules()

    def _cache_stats_text(self) -> str:
        files = list(PAGES_CACHE_DIR.glob("*.json.gz")) if PAGES_CACHE_DIR.exists() else []
        total_kb = sum(f.stat().st_size for f in files) / 1024.0
        return f"{len(files)} cached snapshots ({total_kb:.1f} KB)"

    def _clear_cache(self) -> None:
        if PAGES_CACHE_DIR.exists():
            for f in PAGES_CACHE_DIR.glob("*.json.gz"):
                try:
                    f.unlink()
                except Exception as _e:
                    errlog.log("ui/settings_dialog.py:SettingsDialog._clear_cache", _e)
        self.lbl_cache_stats.setText(self._cache_stats_text())

    def _export_backup(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export Backup JSON", "Article2VR_backup.json", "JSON (*.json)")
        if path:
            try:
                self.db.export_backup_json(Path(path))
            except OSError as exc:
                QMessageBox.warning(self, "Backup", f"Could not save the backup:\n{exc}")
                return
            QMessageBox.information(self, "Backup Exported", f"Saved backup to:\n{path}")

    def _import_backup(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Import Backup JSON", "", "JSON (*.json)")
        if path:
            try:
                n_set, n_rules = self.db.import_backup_json(Path(path))
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Backup", f"Could not read this backup. Nothing was changed.\n{exc}")
                return
            QMessageBox.information(self, "Backup Imported", f"Imported {n_set} settings and {n_rules} site rules.")
            self.accept()

    def _on_save(self) -> None:
        self.settings.update({
            "output_dir": self.edit_out_dir.text().strip(),
            "filename_mode": self._filename_mode,
            "filename_template": self._filename_template,
            "overwrite_policy": self.cmb_overwrite.currentText(),
            "strip_tracking_params": self.chk_strip_utm.isChecked(),
            "clipboard_watcher": self.chk_clipboard.isChecked(),
            "cookie_blocker_enabled": self.chk_cookie_blk.isChecked(),
            "junk_blocker_enabled": self.chk_junk_blk.isChecked(),
            "browser_cookies": self.cmb_browser.currentText(),
            "cookies_file": self.edit_cookies_file.text().strip(),
            "pdf_theme": self.cmb_pdf_theme.currentText(),
            "include_frontmatter": self.chk_fm.isChecked(),
            "include_key_takeaways": self.chk_takeaways.isChecked(),
            "default_tags": self.edit_tags.text().strip(),
            "extra_yaml": self.edit_extra_yaml.toPlainText().strip(),
            "download_images": self.chk_dl_img.isChecked(),
            "optimize_images": self.chk_opt_img.isChecked(),
            "image_format": self.cmb_img_fmt.currentText(),
            "image_quality": self.spn_img_q.value(),
            "image_max_width": self.spn_img_w.value(),
            "cache_retention_days": self.spn_ret.value(),
        })
        self.db.save_settings(self.settings)
        self.accept()
