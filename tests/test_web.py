"""The new window, driven through its page, with a small local web server and a temp folder. No internet.
Run: set QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu, then .venv\\Scripts\\python.exe tests\\test_web.py [folder for screenshots]"""
import ctypes
import json
import os
import shutil
import sys
import threading
import time
from pathlib import Path

from PySide6 import QtWebEngineWidgets  # noqa: F401  (before the application)

_HERE = os.path.dirname(os.path.abspath(__file__))
_src = open(os.path.join(_HERE, "test_fixes.py"), encoding="utf-8").read().split('if __name__ == "__main__":')[0]
_src = _src.replace('os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")', "pass")          # the page needs a real window
__file__ = os.path.join(_HERE, "test_fixes.py")
exec(compile(_src, __file__, "exec"), globals())
# named here so the code check on GitHub knows them; they come from test_fixes.py
TMP, H, AppDatabase, ThreadingHTTPServer, app = (globals()[n] for n in ("TMP", "H", "AppDatabase", "ThreadingHTTPServer", "app"))

from PySide6.QtCore import Qt  # noqa: E402

from Article2VR.ui import web_window as ww  # noqa: E402

SHOTS = sys.argv[1] if len(sys.argv) > 1 else ""
assert str(ww.PAGES_CACHE_DIR).startswith(str(TMP))
srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{srv.server_address[1]}"


def pump(cond, secs=15.0):
    end = time.time() + secs
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return cond()


database = AppDatabase(TMP / "app_data.db")
database.save_settings({"output_dir": str(TMP / "out"), "download_images": True})
w = ww.WebWindow(database)
w.setAttribute(Qt.WA_ShowWithoutActivating)        # never takes the typing from whoever is at the PC
w.setWindowFlag(Qt.Tool)
w.move(-4000, 0)
w.resize(1360, 900)
w.show()
assert pump(lambda: w._ready, 30), "the page did not start"


def js(code):
    got = []
    w.page_.runJavaScript(code, 0, got.append)
    assert pump(lambda: bool(got), 10), code
    return got[0]


def shown(code, secs=15):
    end = time.time() + secs
    while time.time() < end:
        if js(code):
            return
        pump(lambda: False, 0.2)
    log = TMP / "logs" / "silent.log"
    print(log.read_text(encoding="utf-8")[-1500:] if log.is_file() else "no log", js("document.querySelector('.main').innerText.slice(0,900)"), flush=True)
    raise AssertionError("not on the page: " + code)


def settle(secs=0.6):
    pump(lambda: False, secs)


def act(name, **args):
    w.bridge.act(name, json.dumps(args))
    settle(0.3)


def has(text):
    return f"document.querySelector('.main').innerText.includes({json.dumps(text)})"


def click(label):
    assert js(f"(() => {{ const b = [...document.querySelectorAll('button')].find(x => x.textContent.trim() === {json.dumps(label)} && !x.disabled); if (b) b.click(); return !!b; }})()"), label
    settle()


def nav(label):
    assert js(f"(() => {{ const b = [...document.querySelectorAll('.side button')].find(x => x.title === {json.dumps(label)}); if (b) b.click(); return !!b; }})()"), label
    settle()


def shot(name):
    if SHOTS:
        settle(2.5)
        w.grab().save(os.path.join(SHOTS, name + ".png"))


ok = False
try:
    shown(has("Paste a link to read"))
    assert not w.stage.isVisible()
    shot("1-empty")

    act("fetch", url=BASE + "/one")
    assert pump(lambda: w.current_article is not None, 40), "the article was not read"
    shown(has("Title /one"))
    assert pump(lambda: w.stage.isVisible() and w.stage.width() > 600), (w.stage.isVisible(), w.stage.geometry())
    assert js("!document.querySelector('.a-type').offsetParent && !document.querySelector('.a-find').offsetParent"), "hidden parts show"
    shot("2-live")

    click("Reader")
    assert w.preview_tabs.currentIndex() == 1
    shown(has("On this page"))
    act("look", key="reader_theme", value="Dark")
    act("look", key="reader_text_size", value=23)
    assert database.get_settings()["reader_theme"] == "Dark" and database.get_settings()["reader_text_size"] == 23
    shot("3-reader")

    click("Note")
    shown(has("Markdown"))
    assert pump(lambda: "Title /one" in w.txt_md_preview.toPlainText())
    click("Markdown")
    assert w.txt_md_preview.isVisible()
    shot("4-note")

    act("save", what="md")
    assert pump(lambda: list((TMP / "out").glob("*.md")), 30), "no note saved"
    shown("!!document.querySelector('.toast')")
    act("save", what="pdf")
    assert pump(lambda: list((TMP / "out").glob("*.pdf")), 40), "no PDF saved"

    # a question or a menu is never under the browser view
    click("Sign in to a site")
    assert pump(lambda: not w.stage.isVisible()), "the view covers the question"
    click("Cancel")
    assert pump(lambda: w.stage.isVisible())

    act("zap", on=True)
    assert w.btn_zap.isChecked() and w.preview_tabs.currentIndex() == 0
    shown(has("Stop zapping"))
    act("zap", on=False)

    nav("Batch")
    nav("Read")
    shown("[...document.querySelectorAll('.a-url button')].some(b => b.textContent === 'Read')")
    click("Sign in to a site")
    w._on_escape_pressed()
    shown("!document.querySelector('.veil')")
    nav("Batch")
    assert not w.stage.isVisible()
    act("batch_add", text=f"{BASE}/two\n{BASE}/three", format="Obsidian MD")
    act("batch_add", text=f"{BASE}/out", format="Styled PDF")
    shown(has("/out"))
    act("batch_remove", row=2, url=f"{BASE}/out")
    assert [i["row"] for i in w._batch_items] == [0, 1]
    act("batch", what="start")
    assert pump(lambda: not w._batch_running and all(i["status"] == "Done" for i in w._batch_items), 60), w._batch_items
    shown(has("Done"))
    shot("5-batch")
    act("batch", what="clear")
    assert not w._batch_items

    nav("History")
    shown(has("Title /two"))
    rows = database.list_history()
    two = next(r for r in rows if r["title"] == "Title /two")
    assert js("(() => { const r = [...document.querySelectorAll('.a-hist tbody tr')].find(x => x.innerText.includes('Title /two')); r.click(); return 1; })()")
    settle()
    shown(has("History Entry Report"))
    assert js("(() => { const r = document.querySelector('.a-hist tbody tr.on'); return !!r && r.isConnected; })()")
    assert js("(() => { const r = document.querySelector('.a-hist tbody tr:not(.on)'); r.click(); return r.isConnected; })()"), "the row was rebuilt on a click"
    settle()
    shot("6-history")
    act("hist", what="load", id=two["id"])
    assert w.current_article.title == "Title /two"
    shown(has("On this page"))
    nav("History")
    act("hist_delete", ids=[two["id"]])
    assert len(database.list_history()) == len(rows) - 1
    js("(() => { const f = document.querySelector('.find'); f.value = 'nothing like this'; f.dispatchEvent(new Event('input')); return 1; })()")
    shown(has("Nothing found"))

    nav("Site rules")
    act("rule_add", domain="example.com", selector=".promo-box")
    act("rule_add", domain="example.com", selector="div")
    assert len(database.get_site_rules()) == 1
    shown(has(".promo-box"))
    rid = database.get_site_rules()[0]["id"]
    act("rule_toggle", id=rid, on=False)
    assert not database.get_site_rules()[0]["enabled"]
    act("rule_delete", id=rid)
    assert not database.get_site_rules()

    nav("Settings")
    shown(has("Where notes go"))
    for bad in ("", "1e400", "abc"):
        act("set", key="image_quality", value=bad)
    act("set", key="image_quality", value="300")
    act("set", key="overwrite_policy", value="skip")
    act("set", key="pdf_theme", value="nonsense")
    act("set", key="window_geometry", value="x")
    s = database.get_settings()
    assert s["image_quality"] == 100 and s["overwrite_policy"] == "skip" and s["pdf_theme"] != "nonsense" and "window_geometry" not in s
    shot("7-settings")
    # a click under way keeps its button, even when the page has something new to draw
    js("(() => { document.querySelector('.set input.in').focus(); window.b0 = [...document.querySelectorAll('.set button')][0]; return 1; })()")
    act("set", key="overwrite_policy", value="overwrite")
    js("(() => { b0.dispatchEvent(new PointerEvent('pointerdown', { bubbles:true })); document.activeElement.blur(); return 1; })()")
    settle()
    assert js("b0.isConnected")
    js("(() => { b0.dispatchEvent(new PointerEvent('pointerup', { bubbles:true })); return 1; })()")
    shown("!b0.isConnected")

    act("theme", theme="dark")
    assert database.get_ui_state("web_theme") == "dark"
    shown("document.documentElement.dataset.theme === 'dark'")
    nav("Read")
    shot("8-dark")

    log = TMP / "logs" / "silent.log"
    errors = log.read_text(encoding="utf-8") if log.is_file() else ""
    assert "web" not in errors, errors[-2000:]
    w.close()
    ok = True
    print("web window: all checks passed", flush=True)
except Exception:
    import traceback
    traceback.print_exc(file=sys.stdout)
    sys.stdout.flush()
shutil.rmtree(TMP, ignore_errors=True)
ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), 0 if ok else 1)
