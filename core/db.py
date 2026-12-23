from __future__ import annotations
import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from Article2VR.core import errlog
from Article2VR.core.paths import DB_PATH, DEFAULT_OUTPUT_DIR, PAGES_CACHE_DIR


DEFAULT_SETTINGS: dict[str, Any] = {
    "output_dir": DEFAULT_OUTPUT_DIR,
    "output_presets": [
        {"name": "Default (Desktops)", "path": DEFAULT_OUTPUT_DIR},
    ],
    "active_preset": "Default (Desktops)",
    "filename_mode": "template",  # "template" | "url_slug"
    "filename_template": "{title} - {domain} - {date}",
    "overwrite_policy": "suffix",  # "suffix" | "skip" | "overwrite"
    "export_format": "obsidian",  # "obsidian" | "markdown" | "pdf" | "both"
    "download_images": True,
    "optimize_images": True,
    "image_format": "webp",  # "webp" | "jpg" | "original"
    "image_quality": 85,
    "image_max_width": 1600,
    "include_frontmatter": True,
    "include_key_takeaways": True,
    "default_tags": "article, article2vr",
    "extra_yaml": "",
    "reader_font": "Lato",
    "reader_text_size": 20,
    "reader_line_spacing": "Relaxed",  # "Compact" | "Normal" | "Relaxed"
    "reader_content_width": "M",  # "S" | "M" | "L"
    "reader_theme": "Warm Paper",  # "Warm Paper" | "White" | "Sepia" | "Dark"
    "pdf_theme": "Warm Paper",  # "Warm Paper" | "White"
    "cookie_blocker_enabled": True,
    "junk_blocker_enabled": True,
    "browser_cookies": "none",  # "none" | "chrome" | "edge" | "firefox" | "brave"
    "cookies_file": "",
    "clipboard_watcher": False,
    "strip_tracking_params": True,
    "cache_retention_days": 30,
    "font_check_mode": "startup_days",  # "startup_days" | "every_startup" | "manual"
    "font_check_days": 30,
    "last_font_check": "",
}


class AppDatabase:
    def __init__(self, db_path: Path = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        p = str(self.db_path.resolve()).lower()
        self._cloud = any(k in p for k in ("onedrive", "dropbox", "icloud", "google drive"))
        # FULL in cloud folders: each commit reaches the disk before OneDrive reads it.
        self._sync_pragma = "PRAGMA synchronous=FULL;" if self._cloud else "PRAGMA synchronous=NORMAL;"
        self._set_journal_mode()
        self._init_schema()

    def _set_journal_mode(self) -> None:
        """OneDrive guard (from TL2VR): WAL files synced mid-write can be damaged
        or duplicated as conflict copies, so cloud-synced paths use DELETE.
        The journal mode is stored in the database file, so it is set once here."""
        cloud = self._cloud
        conn = sqlite3.connect(str(self.db_path), timeout=60.0)
        try:
            conn.execute("PRAGMA busy_timeout=60000;")
            conn.execute("PRAGMA journal_mode=DELETE;" if cloud else "PRAGMA journal_mode=WAL;")
            conn.execute(self._sync_pragma)
        except sqlite3.Error as exc:
            errlog.log("core/db.py:AppDatabase._set_journal_mode", exc)
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=60.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=60000;")
        conn.execute(self._sync_pragma)
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def _run(self, fn):
        last_err = None
        for attempt in range(5):
            try:
                conn = self._connect()
                try:
                    with conn:  # commits; does not close
                        return fn(conn)
                finally:
                    conn.close()
            except sqlite3.OperationalError as exc:
                last_err = exc
                if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                    time.sleep(0.12 * (attempt + 1))
                    continue
                raise
        if last_err:
            raise last_err

    def _init_schema(self) -> None:
        def _setup(conn: sqlite3.Connection):
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT NOT NULL,
                    canonical_url TEXT,
                    domain TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT DEFAULT '',
                    site_name TEXT DEFAULT '',
                    published TEXT DEFAULT '',
                    word_count INTEGER DEFAULT 0,
                    reading_time INTEGER DEFAULT 1,
                    fetched_at TEXT NOT NULL,
                    last_export_md TEXT DEFAULT '',
                    last_export_pdf TEXT DEFAULT '',
                    export_status TEXT DEFAULT 'Previewed',
                    snapshot_file TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_history_url ON history(url);
                CREATE INDEX IF NOT EXISTS idx_history_domain ON history(domain);

                CREATE TABLE IF NOT EXISTS site_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    domain TEXT NOT NULL,
                    selector TEXT NOT NULL,
                    enabled INTEGER DEFAULT 1,
                    note TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(domain, selector)
                );

                CREATE TABLE IF NOT EXISTS ui_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
            """)
        self._run(_setup)

    # --- Settings ---
    def get_settings(self) -> dict[str, Any]:
        def _q(conn):
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            out = dict(DEFAULT_SETTINGS)
            for r in rows:
                try:
                    out[r["key"]] = json.loads(r["value"])
                except Exception:
                    out[r["key"]] = r["value"]
            return out
        return self._run(_q)

    def set_setting(self, key: str, value: Any) -> None:
        def _w(conn):
            conn.execute(
                "INSERT INTO settings(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
        self._run(_w)

    def save_settings(self, data: dict[str, Any]) -> None:
        def _w(conn):
            for k, v in data.items():
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES(?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, json.dumps(v, ensure_ascii=False)),
                )
        self._run(_w)

    # --- UI State ---
    def get_ui_state(self, key: str, default: Any = None) -> Any:
        def _q(conn):
            row = conn.execute("SELECT value FROM ui_state WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["value"])
            except Exception:
                return default
        return self._run(_q)

    def set_ui_state(self, key: str, value: Any) -> None:
        def _w(conn):
            conn.execute(
                "INSERT INTO ui_state(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False)),
            )
        self._run(_w)

    # --- History ---
    def upsert_history(
        self,
        url: str,
        canonical_url: str,
        domain: str,
        title: str,
        author: str = "",
        site_name: str = "",
        published: str = "",
        word_count: int = 0,
        reading_time: int = 1,
        snapshot_file: str = "",
    ) -> int:
        now = datetime.now().strftime("%d-%m-%y %H:%M")

        def _w(conn):
            row = conn.execute(
                "SELECT id, last_export_md, last_export_pdf, export_status FROM history "
                "WHERE url = ? OR (canonical_url != '' AND canonical_url = ?) ORDER BY id DESC LIMIT 1",
                (url, canonical_url or url),
            ).fetchone()
            if row:
                conn.execute(
                    """UPDATE history
                       SET url=?, canonical_url=?, domain=?, title=?, author=?, site_name=?,
                           published=?, word_count=?, reading_time=?, fetched_at=?, snapshot_file=?
                       WHERE id=?""",
                    (
                        url, canonical_url, domain, title, author, site_name,
                        published, word_count, reading_time, now, snapshot_file, row["id"],
                    ),
                )
                return int(row["id"])
            cur = conn.execute(
                """INSERT INTO history
                   (url, canonical_url, domain, title, author, site_name, published,
                    word_count, reading_time, fetched_at, snapshot_file)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    url, canonical_url, domain, title, author, site_name,
                    published, word_count, reading_time, now, snapshot_file,
                ),
            )
            return int(cur.lastrowid)

        return self._run(_w)

    def update_history_export(self, history_id: int, md_path: str = "", pdf_path: str = "", status: str = "") -> None:
        def _w(conn):
            row = conn.execute("SELECT last_export_md, last_export_pdf FROM history WHERE id = ?", (history_id,)).fetchone()
            if not row:
                return
            new_md = md_path or row["last_export_md"]
            new_pdf = pdf_path or row["last_export_pdf"]
            if not status:
                if new_md and new_pdf:
                    status_val = "MD + PDF"
                elif new_md:
                    status_val = "Markdown"
                elif new_pdf:
                    status_val = "PDF"
                else:
                    status_val = "Previewed"
            else:
                status_val = status
            conn.execute(
                "UPDATE history SET last_export_md=?, last_export_pdf=?, export_status=? WHERE id=?",
                (new_md, new_pdf, status_val, history_id),
            )
        self._run(_w)

    def list_history(self, search: str = "", domain: str = "", limit: int = 500) -> list[dict[str, Any]]:
        def _q(conn):
            sql = "SELECT * FROM history WHERE 1=1"
            params: list[Any] = []
            if search:
                sql += " AND (title LIKE ? OR url LIKE ? OR domain LIKE ? OR author LIKE ?)"
                like = f"%{search}%"
                params.extend([like, like, like, like])
            if domain and domain != "All Domains":
                sql += " AND domain = ?"
                params.append(domain)
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(limit)
            return [dict(r) for r in conn.execute(sql, params).fetchall()]
        return self._run(_q)

    def list_history_domains(self) -> list[str]:
        def _q(conn):
            rows = conn.execute("SELECT DISTINCT domain FROM history ORDER BY domain COLLATE NOCASE").fetchall()
            return [r["domain"] for r in rows if r["domain"]]
        return self._run(_q)

    def delete_history_items(self, ids: list[int]) -> None:
        if not ids:
            return
        def _w(conn):
            marks = ",".join("?" for _ in ids)
            rows = conn.execute(f"SELECT snapshot_file FROM history WHERE id IN ({marks})", ids).fetchall()
            for r in rows:
                sf = r["snapshot_file"]
                if sf:
                    p = PAGES_CACHE_DIR / sf
                    if p.exists():
                        try:
                            p.unlink()
                        except Exception as _e:
                            errlog.log("core/db.py:AppDatabase.delete_history_items._w", _e)
            conn.execute(f"DELETE FROM history WHERE id IN ({marks})", ids)
        self._run(_w)

    def clear_history(self) -> None:
        def _w(conn):
            conn.execute("DELETE FROM history")
        self._run(_w)
        if PAGES_CACHE_DIR.exists():
            for f in PAGES_CACHE_DIR.glob("*.json.gz"):
                try:
                    f.unlink()
                except Exception as _e:
                    errlog.log("core/db.py:AppDatabase.clear_history", _e)

    def prune_old_snapshots(self, retention_days: int) -> int:
        if retention_days <= 0 or not PAGES_CACHE_DIR.exists():
            return 0
        cutoff = time.time() - (retention_days * 86400)
        removed = 0
        for f in PAGES_CACHE_DIR.glob("*.json.gz"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except Exception as _e:
                errlog.log("core/db.py:AppDatabase.prune_old_snapshots", _e)
        return removed

    # --- Site Rules (Element Zapper) ---
    BARE_TAG_BLACKLIST = {
        "html", "body", "div", "span", "p", "a", "img", "section", "article",
        "main", "header", "footer", "aside", "nav", "ul", "ol", "li", "figure",
        "h1", "h2", "h3", "h4", "h5", "h6", "iframe", "video", "form", "button",
    }

    def add_site_rule(self, domain: str, selector: str, note: str = "", enabled: bool = True) -> bool:
        now = datetime.now().strftime("%d-%m-%y %H:%M")
        domain = domain.lower().strip()
        selector = selector.strip()
        if not domain or not selector:
            return False
        # Never allow bare tag selectors (e.g. "div") that would hide the entire page!
        if selector.lower() in self.BARE_TAG_BLACKLIST:
            return False
        def _w(conn):
            conn.execute(
                """INSERT INTO site_rules(domain, selector, enabled, note, created_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(domain, selector) DO UPDATE SET enabled=excluded.enabled, note=excluded.note""",
                (domain, selector, 1 if enabled else 0, note, now),
            )
        self._run(_w)
        return True

    def get_site_rules(self, domain: str | None = None, enabled_only: bool = False) -> list[dict[str, Any]]:
        def _q(conn):
            sql = "SELECT * FROM site_rules WHERE 1=1"
            params: list[Any] = []
            if domain:
                sql += " AND domain = ?"
                params.append(domain.lower().strip())
            if enabled_only:
                sql += " AND enabled = 1"
            sql += " ORDER BY domain COLLATE NOCASE, id DESC"
            rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
            if enabled_only:
                rows = [r for r in rows if (r.get("selector") or "").strip().lower() not in self.BARE_TAG_BLACKLIST]
            return rows
        return self._run(_q)

    def toggle_site_rule(self, rule_id: int, enabled: bool) -> None:
        def _w(conn):
            conn.execute("UPDATE site_rules SET enabled = ? WHERE id = ?", (1 if enabled else 0, rule_id))
        self._run(_w)

    def delete_site_rules_for_domain(self, domain: str) -> int:
        domain = domain.lower().strip()
        if not domain:
            return 0
        def _w(conn):
            cur = conn.execute("DELETE FROM site_rules WHERE domain = ?", (domain,))
            return cur.rowcount
        return int(self._run(_w) or 0)

    def delete_site_rules(self, ids: list[int]) -> None:
        if not ids:
            return
        def _w(conn):
            marks = ",".join("?" for _ in ids)
            conn.execute(f"DELETE FROM site_rules WHERE id IN ({marks})", ids)
        self._run(_w)

    # --- JSON Backup / Restore ---
    def export_backup_json(self, out_path: Path) -> None:
        payload = {
            "app": "Article2VR",
            "exported_at": datetime.now().strftime("%d-%m-%y %H:%M"),
            "settings": self.get_settings(),
            "site_rules": self.get_site_rules(),
        }
        out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    def import_backup_json(self, in_path: Path) -> tuple[int, int]:
        """Only settings the app knows, each with a value of the right kind. ValueError when the file is not a backup."""
        payload = json.loads(in_path.read_text(encoding="utf-8-sig"))
        if not isinstance(payload, dict) or not ("settings" in payload or "site_rules" in payload):
            raise ValueError("This file is not an Article2VR backup.")
        raw = payload.get("settings")
        settings = {k: v for k, v in raw.items() if self._valid_setting(k, v)} if isinstance(raw, dict) else {}
        if settings:
            self.save_settings(settings)
        rules = payload.get("site_rules")
        imported_rules = 0
        for r in rules if isinstance(rules, list) else []:
            if not isinstance(r, dict) or not isinstance(r.get("domain"), str) or not isinstance(r.get("selector"), str):
                continue
            if self.add_site_rule(r["domain"], r["selector"], str(r.get("note") or ""), enabled=bool(r.get("enabled", 1))):
                imported_rules += 1
        return len(settings), imported_rules

    @staticmethod
    def _valid_setting(key: str, value: Any) -> bool:
        if key not in DEFAULT_SETTINGS or type(value) is not type(DEFAULT_SETTINGS[key]):
            return False
        if key == "output_presets":
            return all(isinstance(p, dict) and isinstance(p.get("name"), str) and isinstance(p.get("path"), str) for p in value)
        return True
