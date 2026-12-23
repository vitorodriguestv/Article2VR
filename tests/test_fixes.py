"""Tests for the problems found in the review of 23/12/2026. Own temp folder and a small local web server:
never the real database, browser profile, cache or output folder.

Run: .venv\\Scripts\\python.exe tests\\test_fixes.py [part of a test name]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
TMP = Path(tempfile.mkdtemp(prefix="a2vr_test_"))

from Article2VR.core import errlog, paths  # noqa: E402

errlog._DIR, errlog._FILE = str(TMP / "logs"), str(TMP / "logs" / "silent.log")
paths.CACHE_DIR = TMP / "cache"
paths.PAGES_CACHE_DIR = paths.CACHE_DIR / "pages"
paths.IMAGES_CACHE_DIR = paths.CACHE_DIR / "images"
paths.WEB_PROFILE_DIR = paths.CACHE_DIR / "web_profile"
paths.LOGS_DIR = TMP / "logs"
paths.DB_PATH = TMP / "app_data.db"
paths.FONTS_DIR = TMP / "fonts"
paths.DEFAULT_OUTPUT_DIR = str(TMP / "out")
paths.ensure_dirs()

from PySide6.QtCore import QCoreApplication, QEvent, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from Article2VR.core import exporter, fetcher, fonts  # noqa: E402
from Article2VR.core.db import AppDatabase  # noqa: E402
from Article2VR.core.fetcher import ArticleData  # noqa: E402
from Article2VR.ui import main_window as mw, reader_template as rt, settings_dialog as sd, widgets  # noqa: E402

assert str(mw.WEB_PROFILE_DIR).startswith(str(TMP)) and str(exporter.__file__).startswith(str(HERE))
WARNED: list = []
for kind in ("warning", "information", "critical", "question"):
    setattr(QMessageBox, kind, staticmethod(lambda *a, **k: (WARNED.append(str(a[-1])), QMessageBox.StandardButton.Yes)[1]))
mw.download_all_fonts = sd.download_all_fonts = lambda **k: (0, [])
app = QApplication([])
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de0000000c49444154789c63f8cfc0000003010100c9fe92ef0000000049454e44ae426082") + bytes(400)  # the app skips pictures under 256 bytes
GATE = threading.Event(); GATE.set()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def do_GET(self):
        if "slow" in self.path:
            GATE.wait(20)
        pic = self.path.endswith(".png")
        body = PNG if pic else page(self.path).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "image/png" if pic else "text/html; charset=utf-8")
            self.end_headers(); self.wfile.write(body)
        except OSError:
            pass


def page(name):
    text = " ".join(f"This is sentence number {i} of the article {name}." for i in range(40))
    return (f"<html><head><title>Title {name}</title></head><body><article><h1>Title {name}</h1><p>{text}</p>"
            f"<p><img src='/pic{name.strip('/')}.png'></p><p>{text}</p></article></body></html>")


srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}"


def pump(ok, secs=15.0):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if ok():
            return True
        time.sleep(0.01)
    return False


def art(title="A title", body="<p>Hello</p>", url=""):
    url = url or f"https://example.com/{title}"
    return ArticleData(url=url, canonical_url=url, domain="example.com", title=title, reader_html=body)


def conf(**k):
    out = Path(tempfile.mkdtemp(dir=TMP))
    return {**AppDatabase(TMP / f"s{time.time_ns()}.db").get_settings(), "output_dir": str(out), **k}, out


def window(**k):
    db = AppDatabase(TMP / f"w{time.time_ns()}.db")
    s, out = conf(filename_template="{title}", **k)
    db.save_settings({**s, "font_check_mode": "manual"})
    return mw.MainWindow(db, standalone=True), db, out


def end(w):
    assert w.shutdown(False)
    w.deleteLater()
    for _ in range(3):
        app.processEvents(); QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


EVIL = ("<p onclick='bad()'>Keep me</p><script>bad()</script><img src='x.png' onerror='bad()'><iframe src='file:///C:/x'></iframe>"
        "<a href=' java\nscript:bad()'>L1</a><a href='https://ok.example/a:b'>L2</a><a href='page:2'>L3</a><a href='a/b:c'>L4</a>"
        "<svg><animate onbegin='bad()'/></svg><img src='file:///C:/secret.png'><img src='//server/share.png'>"
        "<img src='data:image/png;base64,AA=='><a href='data:text/html,x'>L5</a><!-- c --><meta http-equiv='refresh' content='0'>")


def test_clean_html():
    h = rt.sanitize_article_html(EVIL)
    for bad in ("bad()", "script", "iframe", "file:", "//server", "page:2", "data:text", "<!--", "<meta"):
        assert bad not in h, (bad, h)
    for good in ("Keep me", "https://ok.example/a:b", "a/b:c", "data:image/png", "L1", "L5"):
        assert good in h, (good, h)
    assert "a|b" in rt.sanitize_article_html("<table><tr><td>a|b</td></tr></table>")


def test_reader_page_has_a_policy():
    s, _ = conf()
    h = rt.build_article_html(art(body=EVIL), s, ["</style><script>bad()</script>"], token="t1")
    assert "Content-Security-Policy" in h and "</style><script>bad" not in h and "bad()'" not in h
    o = rt.build_obsidian_preview_html("[go](javascript:bad()) and [ok](https://ok.example/) and [f](file:///C:/x)", base_dir=str(TMP))
    assert "<a href='javascript" not in o and "<a href='file" not in o and "https://ok.example/" in o


def test_reader_scripts_still_work():
    w, _, _ = window()
    try:
        w.current_article = art(body="<p>First words</p><script>window.EVIL=1</script>")
        w._render_reader_mode()
        got = []
        assert pump(lambda: (w._reader_body(got.append), pump(lambda: got, 0.3))[1] and any(got))
        assert "First words" in [g for g in got if g][-1]
        ev = []
        w.reader_view.page().runJavaScript("String(window.EVIL) + (window.A2VR ? 'A2VR' : '')", ev.append)
        assert pump(lambda: ev) and ev == ["undefinedA2VR"]
        w.current_article = art("Second", "<p>Second words</p>")
        w._render_reader_mode(); w._refresh_markdown_preview()
        assert pump(lambda: "Second words" in w.txt_md_preview.toPlainText())
        assert "First words" not in w.txt_md_preview.toPlainText()
    finally:
        end(w)


def test_picture_links_and_folders():
    s, out = conf(filename_template="{title} {domain}", optimize_images=False)
    made = []
    for title, pic in (("日本語", "one"), ("中文", "two")):
        p, text, _ = exporter.export_markdown_file(art(title), f"<p>x</p><img src='{URL}/{pic}_a.png'><p>y</p>", s)
        link = text.split("![[")[1].split("]]")[0]
        assert "\\" not in link and (out / link).is_file(), (link, list(out.rglob("*")))
        made.append(link)
    assert made[0] != made[1]


def test_names():
    f, m = exporter.sanitize_filename, exporter.make_slug
    assert f("NUL").upper() != "NUL" and f("con.txt").lower() != "con.txt" and f("Console") == "Console"
    assert not f("a" * 119 + ". b", 120).endswith((".", " ")) and f("...") == "Untitled Article"
    assert m("aux") != "aux" and m("日本") == "article" and m("Hello World") == "hello-world"


def test_backup_import():
    db = AppDatabase(TMP / "imp.db"); f = TMP / "b.json"
    f.write_text(json.dumps({"settings": {"image_quality": 70, "unknown": 1, "reader_text_size": "big", "output_presets": [3]},
                             "site_rules": [{"domain": "a.com", "selector": ".x", "enabled": 0}, 5, {"domain": "b.com"}, {"domain": "c.com", "selector": ".y"}]}))
    assert db.import_backup_json(f) == (1, 2)
    s = db.get_settings()
    assert s["image_quality"] == 70 and s["reader_text_size"] == 20 and isinstance(s["output_presets"][0], dict)
    assert not db.get_site_rules(domain="a.com", enabled_only=True) and db.get_site_rules(domain="c.com", enabled_only=True)
    db.export_backup_json(f); other = AppDatabase(TMP / "imp2.db"); n, r = other.import_backup_json(f)
    assert r == 2 and other.get_settings()["image_quality"] == 70 and not other.get_site_rules(domain="a.com", enabled_only=True)
    for bad in ("[1]", "{}", "not json"):
        f.write_text(bad)
        try:
            db.import_backup_json(f); raise AssertionError(bad)
        except ValueError:
            pass


def test_domain_hides_the_password():
    assert "secret" not in fetcher.extract_domain("https://me:secret@site.example/x") and fetcher.extract_domain("https://me:secret@site.example/x") == "site.example"


def test_shortcut_with_odd_folder_names():
    if sys.platform != "win32":
        return
    import subprocess
    seen, real = [], paths.subprocess.run
    paths.subprocess.run = lambda cmd, **k: seen.append((cmd, k)) or subprocess.CompletedProcess(cmd, 0, "", "")
    try:
        paths.create_shortcuts()
    finally:
        paths.subprocess.run = real
    for cmd, k in seen:
        assert str(HERE) not in " ".join(map(str, cmd)) and k["env"]["A2VR_LNK"] and k["env"]["A2VR_TARGET"]
    assert seen


def test_fonts_stop():
    n = []
    fonts.requests, real = type("R", (), {"get": staticmethod(lambda *a, **k: n.append(1))}), fonts.requests
    try:
        assert fonts.download_all_fonts(cancel_check=lambda: True) == (0, []) and not n
    finally:
        fonts.requests = real


def test_settings_window_stops_fonts():
    db = AppDatabase(TMP / "dlg.db")
    d = sd.SettingsDialog(db, db.get_settings())

    class T(sd.FontDownloadThread):
        def run(self):
            while not self.isInterruptionRequested():
                time.sleep(0.01)
    d._font_thread = t = T(d); t.start()
    d.reject()
    assert t.isFinished() and d._font_thread is None
    d.deleteLater()


def test_export_keeps_the_window_alive():
    w, db, out = window(optimize_images=False)
    try:
        w.current_article = art("Slow one", f"<p>x</p><img src='{URL}/slow.png'>")
        GATE.clear(); done, beats = [], 0
        w._run_markdown_export(notify=False, done_cb=lambda: done.append(1))
        until = time.time() + 1.0
        while time.time() < until:
            t0 = time.time(); app.processEvents(); assert time.time() - t0 < 0.6; beats += 1; time.sleep(0.01)
        assert not done and beats > 20 and w._exporting
        w._run_markdown_export(notify=False)      # a second click does not start another
        GATE.set()
        assert pump(lambda: done) and len(list(out.glob("*.md"))) == 1 and not w._exporting
    finally:
        GATE.set(); end(w)


def test_pdf_and_theme():
    w, db, out = window(reader_theme="Sepia", pdf_theme="White")
    try:
        w.current_article = art("Paper", "<p>PDF text</p>")
        w._render_reader_mode(); pump(lambda: False, 1.0)
        done, seen, layout = [], [], w._pdf_layout
        look = lambda: w.reader_view.page().runJavaScript(  # noqa: E731
            "getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()", seen.append)
        w._pdf_layout = lambda: (look(), layout())[1]     # asked for just before printing
        w._run_pdf_export(notify=False, done_cb=lambda: done.append(1))
        assert pump(lambda: done)
        look(); pump(lambda: len(seen) > 1)
        assert seen == [rt.THEMES["White"]["bg"], rt.THEMES["Sepia"]["bg"]], seen
        assert (out / "Paper.pdf").read_bytes()[:4] == b"%PDF"
        assert w._save_pdf(b"", out / "x.pdf", None) and w._save_pdf(b"%PDF", out / "no" / "x.pdf", None)
    finally:
        end(w)


def rows(w, col=3):
    return [w.tbl_batch.item(r, col).text() for r in range(w.tbl_batch.rowCount())]


def add(w, names, fmt):
    w.txt_batch_urls.setPlainText("\n".join(f"{URL}/{n}" for n in names))
    w.cmb_batch_fmt.setCurrentText(fmt)
    w._add_batch_urls()
    assert w.tbl_batch.rowCount() >= len(names), "the queue is empty"


def test_batch_both():
    w, db, out = window(optimize_images=False)
    try:
        assert not w.tbl_batch.isSortingEnabled()
        add(w, ["one", "two"], "Both (MD + PDF)")
        w._start_batch()
        assert pump(lambda: rows(w) == ["Done", "Done"], 40), rows(w)
        assert len(list(out.glob("*.md"))) == 2 and len(list(out.glob("*.pdf"))) == 2, list(out.iterdir())
        assert "one" in "".join(p.name for p in out.glob("*.pdf"))
    finally:
        end(w)


def test_batch_stop_and_start_runs_one_at_a_time():
    w, db, out = window(download_images=False)
    live, most = [0], [0]
    real = mw.fetch_and_extract_article

    def counted(*a, **k):
        live[0] += 1; most[0] = max(most[0], live[0])
        try:
            time.sleep(0.4); return real(*a, **k)
        finally:
            live[0] -= 1
    mw.fetch_and_extract_article = counted
    try:
        add(w, ["a1", "a2", "a3"], "Obsidian MD")
        w._start_batch(); pump(lambda: live[0], 5)
        w._stop_batch(); w._start_batch()
        assert pump(lambda: rows(w) == ["Done"] * 3, 30), rows(w)
        assert most[0] == 1 and len(list(out.glob("*.md"))) == 3, (most, list(out.iterdir()))
    finally:
        mw.fetch_and_extract_article = real
        end(w)


def test_batch_error_is_shown():
    w, db, out = window(download_images=False)
    try:
        add(w, ["e1"], "Styled PDF")
        real, w._save_pdf = w._save_pdf, lambda *a: "disk full"
        w._start_batch()
        assert pump(lambda: rows(w)[0].startswith("Error"), 30) and "disk full" in rows(w)[0]
    finally:
        end(w)


def test_no_files_of_this_pc():
    bad = ["/C:/s.png", "\\\\C:\\s.png", "../../s.png", "a/../../s.png", "%2e%2e/s.png", "..\\s.png", "file:///C:/s.png", "%2FC:/s.png", "c:s.png"]
    for u in bad:
        assert not rt._safe_url(u, picture=True), u
        assert "s.png" not in rt.sanitize_article_html(f'<img src="{u}"><svg><image href="{u}"/></svg><a href="{u}">x</a>'), u
        assert "s.png'" not in rt.build_obsidian_preview_html(f"![x]({u})"), u
    for u in ("attachments/a b/1.png", "https://x.org/a/../b.png", "#part", "a..b.png"):
        assert rt._safe_url(u, picture=True), u
    base = TMP / "note's"; (base / "attachments").mkdir(parents=True); (base / "attachments" / "it's.png").write_bytes(PNG)
    (TMP / "s.png").write_bytes(PNG)
    page_ = rt.build_obsidian_preview_html("![[attachments/it's.png]]\n\n![[../s.png]]", base_dir=str(base))
    assert "it%27s.png" in page_ or "it's.png" in page_
    assert "src='file:" in page_ and "src=''" in page_ and "src='../s.png" not in page_


def test_both_keeps_its_own_article():
    w, db, out = window(optimize_images=False)
    try:
        first, second = art("First", f"<p>1</p><img src='{URL}/slow.png'>"), art("Second", "<p>2</p>")
        apart, real = [], w._export_batch_pdf
        w._export_batch_pdf = lambda a, h, d: (apart.append(a), real(a, h, d))[1]
        w._notify_export_saved = lambda *a: None
        w.current_article = first
        GATE.clear(); w._export_both_clicked(); pump(lambda: False, 0.4)
        w.current_article = second
        GATE.set()
        assert pump(lambda: (out / "First.pdf").exists(), 30) and apart == [first] and not (out / "Second.pdf").exists()
        assert pump(lambda: not w._pdf_jobs) and not list(paths.CACHE_DIR.glob("batch_pdf*"))
        # opened another one in the moment before printing
        w._run_pdf_export(notify=False); w.current_article = first
        assert pump(lambda: (out / "Second.pdf").exists(), 30) and apart == [first, second]
        # a failed Markdown makes no PDF
        w._start_md_worker = lambda a, b, saved: saved(None, "", None, "disk full")
        n = len(list(out.glob("*.pdf"))); w._export_both_clicked(); pump(lambda: False, 1.0)
        assert len(list(out.glob("*.pdf"))) == n
        # an answer that comes after the window closed
        late = []; w._start_md_worker = lambda a, b, saved: late.append(saved)
        w._run_markdown_export(notify=True, done_cb=lambda: late.append("no")); pump(lambda: late)
    finally:
        GATE.set(); end(w)
    late[0](out / "x.md", "x", None, "")
    assert len(late) == 1 and not (paths.CACHE_DIR / "obsidian_preview.html").exists()


def test_stop_cuts_the_pdf():
    w, db, out = window(download_images=False)
    try:
        add(w, ["p1"], "Both (MD + PDF)")
        w._start_batch()
        assert pump(lambda: w._batch_pdf, 30)
        w._stop_batch()
        assert rows(w) == ["Queued"] and w._batch_active is None and not w._pdf_jobs
        pump(lambda: False, 1.5)
        assert not list(out.glob("*.pdf")) and rows(w) == ["Queued"]
        w._start_batch()
        assert pump(lambda: rows(w) == ["Done"], 30)
        assert len(list(out.glob("*.pdf"))) == 1 and len(list(out.glob("*.md"))) == 1, "the Markdown is written once"
    finally:
        end(w)


def test_stop_then_start_with_one_item():
    w, db, out = window(download_images=False)
    try:
        add(w, ["slow1"], "Obsidian MD")
        GATE.clear(); w._start_batch(); pump(lambda: False, 0.3)
        w._stop_batch(); w._start_batch()
        assert w._batch_running
        GATE.set()
        assert pump(lambda: rows(w) == ["Done"], 30) and len(list(out.glob("*.md"))) == 1
    finally:
        GATE.set(); end(w)


def test_stuck_job_does_not_crash_the_exit():
    code = ("import sys,time; sys.path.insert(0, sys.argv[1])\n"
            "from PySide6.QtCore import QCoreApplication, QThread\n"
            "from Article2VR.ui.widgets import stop_thread\n"
            "class T(QThread):\n    def run(self): time.sleep(6)\n"
            "def main():\n    app = QCoreApplication([]); t = T(); t.start(); stop_thread(t, 50); print('end')\n"
            "main(); sys.exit(0)\n")
    r = subprocess.run([sys.executable, "-c", code, str(HERE.parent)], capture_output=True, text=True, timeout=40)
    assert r.returncode == 0 and "end" in r.stdout, (r.returncode, r.stderr[-300:])


def test_close_while_fetching():
    w, db, out = window(download_images=False)
    add(w, ["slow1"], "Obsidian MD")
    GATE.clear()
    w._start_batch(); pump(lambda: False, 0.3)
    t0 = time.time(); end(w)
    assert time.time() - t0 < 8
    GATE.set(); pump(lambda: False, 0.5)
    assert not list(out.glob("*.md"))


if __name__ == "__main__":
    import ctypes
    import traceback
    want = sys.argv[1:]
    tests = [(n, f) for n, f in list(globals().items()) if n.startswith("test_") and (not want or any(x in n for x in want))]
    ok = 0
    for n, f in tests:
        t0 = time.time()
        try:
            f(); ok += 1
            print(f"ok   {n} {time.time() - t0:.1f}s")
        except Exception:
            print(f"FAIL {n}"); traceback.print_exc(file=sys.stdout)
        sys.stdout.flush()
    print(f"{ok} of {len(tests)} passed"); sys.stdout.flush()
    shutil.rmtree(TMP, ignore_errors=True)
    # Ends at once: every test is done, and the browser engine needs no slow goodbye here.
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0 if ok == len(tests) else 1)
