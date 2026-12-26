"use strict";
/* Article2VR page. Python (ui/web_window.py) holds everything; this only shows it and sends the clicks.
   Titles, links and logs always go in as text (K.h), never as HTML. The article itself is shown by Python's
   own browser views, placed on top of .a-stage. */
{
const { h, fill, icon, btn, seg, sw, input, find, bar, field, dialog, menu, toast, empty } = K;
let bridge = null, frame = null, draw = () => {}, now = "read";
let S = null, R = null, B = null, H = null, U = null, W = null;
const act = (name, args) => bridge && bridge.act(name, JSON.stringify(args || {}));
const same = new Map();                                   // redraw a part only when what it shows has changed
const changed = (key, value) => { const s = JSON.stringify(value); if (same.get(key) === s) return false; same.set(key, s); return true; };
const reset = (...keys) => keys.forEach(k => same.delete(k));
let wanted = null;
const typing = el => el.contains(document.activeElement) && /INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName) && !/checkbox|range/.test(document.activeElement.type);
const select = (opts, value, fn, name) => h("select.in", { "aria-label":name, onchange:e => { e.target.blur(); fn(e.target.value); } },
  opts.map(o => { const [v, t] = Array.isArray(o) ? o : [o, o]; const x = h("option", { value:v }, t); if (String(v) === String(value)) x.selected = true; return x; }));
const ask = (title, text, yes, fn, keep = "Keep") => dialog(title, h("p", text), [[keep], [yes, fn, "danger"]]);
const open = (page) => frame.go(page);

/* ---------- where the browser views go ---------- */
let stageSent = "";
function placeStage() {
  const el = now === "read" && document.querySelector(".a-stage.full");
  const covered = document.querySelector(".veil,.menu,.log");
  let rect = null;
  if (el && !covered) { const r = el.getBoundingClientRect(); rect = [Math.round(r.left) + 1, Math.round(r.top) + 1, Math.round(r.width) - 2, Math.round(r.height) - 2]; }
  const s = JSON.stringify(rect);
  if (s !== stageSent && bridge) { stageSent = s; act("stage", { rect }); }
}
new MutationObserver(placeStage).observe(document.body, { childList:true, subtree:true });
addEventListener("resize", placeStage); setInterval(placeStage, 200);

/* ---------- read ---------- */
let urlBox = null, urlSeen = null, findBox = null;
const look = (key, value) => act("look", { key, value });
function typePanel() {
  const s = R.style, out = h("span.num.small", s.reader_text_size + " px");
  return [h("h3", "Letters"), select(R.fonts, s.reader_font, v => look("reader_font", v), "Letters"),
    h("h3", "Size"), h("div.line", h("input", { type:"range", min:14, max:28, value:s.reader_text_size, "aria-label":"Size", oninput:e => { out.textContent = e.target.value + " px"; wanted = +e.target.value; look("reader_text_size", wanted); } }), out),
    h("h3", "Space between lines"), seg(["Compact", "Normal", "Relaxed"], s.reader_line_spacing, v => look("reader_line_spacing", v), "Space between lines"),
    h("h3", "Width"), seg([["S", "Narrow"], ["M", "Middle"], ["L", "Wide"]], s.reader_content_width, v => look("reader_content_width", v), "Width"),
    h("h3", "Paper"), seg([["Warm Paper", "Paper"], "White", "Sepia", ["Dark", "Night"]], s.reader_theme, v => look("reader_theme", v), "Paper"),
    h("h3", "On this page"), h("div", R.toc.length ? R.toc.map(([t, id, on]) => h("button.a-toc" + (on ? ".on" : ""), { type:"button", onclick:() => act("heading", { id }) }, t)) : h("span.soft", "No section headings")),
    h("p.soft.small", "Select words to highlight them. The highlights go to the top of the note.")];
}
const fetchNow = () => act("fetch", { url:urlBox.value });
const signIn = () => { const link = input(R ? R.url : "", { name:"Link", hint:"https://" });
  dialog("Sign in to a site", h("div", h("p", "The site opens in the live page. You sign in there, once. Article2VR never sees your password. Then press Read again."), field("Page of the site", link)),
    [["Cancel"], ["Open the site", () => act("fetch", { url:link.value }), "main-b"]]); };
const read = ctx => {
  const top = h("div"), bar2 = h("div.line"), stage = h("div.a-stage"), side = h("aside.a-type"), foot = h("div.a-status"), finder = h("div.line.a-find", { hidden:true });
  reset("top", "load", "bar", "stage", "side", "size", "foot"); urlSeen = null;
  urlBox = input("", { hint:"Paste an article link and press Enter", name:"Article link", enter:fetchNow, on:v => act("url", { url:v }) });
  const readBtn = h("div");
  let words = "";
  findBox = input("", { type:"search", hint:"Find in the article", on:v => { words = v; act("find", { text:v }); }, enter:() => act("find", { text:words }) });
  const closeFind = () => { finder.hidden = true; findBox.value = ""; act("find", { text:"" }); };
  findBox.addEventListener("keydown", e => { if (e.key === "Escape") closeFind(); });
  fill(finder, findBox, btn("Back", () => act("find", { text:words, back:true })), btn("Next", () => act("find", { text:words })), btn("", closeFind, { icon:"x", name:"Close", kind:"quiet" }));
  const page = h("div.page.a-readpage", h("div.a-url", icon("link"), urlBox, readBtn), bar2, finder, h("div.a-main", stage, side), foot);
  draw = () => {
    if (!R) return;
    const has = R.article;
    if (changed("top", [has, R.exporting])) fill(top, ctx.top("Read", btn("Sign in to a site", signIn, { icon:"sign" }), btn("Open folder", () => act("output"), { icon:"folder" }),
      btn("Save note", () => act("save", { what:"md" }), { icon:"down", kind:"main-b", off:!has || R.exporting }),
      btn("", e => menu(e, [["Save as PDF", () => act("save", { what:"pdf" })], ["Save note and PDF", () => act("save", { what:"both" })]]), { icon:"more", name:"More ways to save", off:!has || R.exporting })));
    if (R.url !== urlSeen && (document.activeElement !== urlBox || urlSeen === null || R.loading)) { urlBox.value = R.url; urlSeen = R.url; }
    if (changed("load", R.loading)) fill(readBtn, btn(R.loading ? "Stop" : "Read", () => R.loading ? act("fetch") : fetchNow(), { kind:"main-b" }));
    if (changed("bar", [R.view, R.raw, R.zap, R.remember, R.cookies, R.rules_here, R.live, has])) fill(bar2,
      seg([[0, "Live page"], [1, "Reader"], [2, "Note"]], R.view, v => act("show", { view:v }), "View"),
      R.view === 0 && [btn(R.zap ? "Stop zapping" : "Zap", () => act("zap", { on:!R.zap }), { icon:"wand", kind:R.zap ? "main-b" : "", title:"Click what does not belong. W takes a bigger piece, S a smaller one.", off:!R.live }),
        btn("Undo", () => act("unzap"), { icon:"undo", off:!R.live }),
        btn("Bring all back", () => R.rules_here ? ask("Bring everything back?", `The ${R.rules_here} rules saved for this site go too.`, "Bring back", () => act("restore")) : act("restore"), { off:!R.live && !R.rules_here }),
        sw("Remember for this site", R.remember, on => act("remember", { on })), sw("Block cookie banners", R.cookies, on => act("cookies", { on }))],
      R.view === 2 && [seg([[false, "Rendered"], [true, "Markdown"]], R.raw, v => act("raw", { raw:v }), "Note as"), btn("Copy", () => act("md", { what:"copy" }), { icon:"copy", off:!has }), btn("Refresh from the live page", () => act("md", { what:"refresh" }), { off:!has, kind:"quiet" })],
      h("span.grow"),
      btn("Find", () => { finder.hidden = false; findBox.focus(); }, { icon:"find", kind:"quiet", off:!has && !R.live }),
      R.view === 0 && btn("Read again", () => act("reextract"), { icon:"refresh", kind:"quiet", off:!R.live }));
    const full = R.view === 0 ? R.live : has;
    if (changed("stage", [full, R.view])) { stage.classList.toggle("full", full); fill(stage, full ? null : empty(R.view === 0 ? "Paste a link to read" : "Nothing read yet", R.view === 0 ? "Article2VR takes the article out of the page and leaves the rest." : "Paste a link and press Enter.")); }
    side.hidden = R.view !== 1 || !has;
    if (!typing(side) && changed("side", [{ ...R.style, reader_text_size:0 }, R.toc, R.fonts])) fill(side, typePanel());
    const size = side.querySelector("input[type=range]");
    if (wanted === R.style.reader_text_size) wanted = null;  // older answers do not pull the slider back
    if (size && wanted === null && changed("size", R.style.reader_text_size) && +size.value !== R.style.reader_text_size) { size.value = R.style.reader_text_size; size.nextElementSibling.textContent = R.style.reader_text_size + " px"; }
    fill(foot, h("span.grow.cut", S && S.status || ""), has && h("span.cut", `${R.title} (${R.words.toLocaleString("en-GB")} words, ${R.minutes} min)`));
    placeStage();
  };
  draw();
  return [top, page];
};

/* ---------- batch ---------- */
let links = "", format = "Obsidian MD";
const batch = ctx => {
  const top = h("div"), list = h("div.a-list"); reset("btop", "list");
  const area = input(links, { rows:5, hint:"https://example.com/article-1\nhttps://example.com/article-2", name:"Links", cls:"a-links", on:v => links = v });
  batch.area = area;
  const add = () => { if (!links.trim()) return toast("Paste a link first"); act("batch_add", { text:links, format }); links = ""; area.value = ""; };
  draw = () => {
    if (!B) return;
    const on = B.running && !B.paused;
    if (changed("btop", [on, B.running])) fill(top, ctx.top("Batch", btn(on ? "Pause" : B.running ? "Go on" : "Start", () => act("batch", { what:on ? "pause" : "start" }), { icon:on ? "pause" : "play", kind:"main-b" }),
      btn("Stop", () => act("batch", { what:"stop" }), { icon:"stop" }), btn("Clear done", () => act("batch", { what:"clear" }))));
    if (!changed("list", B.items)) return;
    fill(list, B.items.length ? B.items.map(it => h("div.a-item" + (it.state === "Error" ? ".bad" : it.state === "Fetching" ? ".now" : ""),
        h("div.grow", h("b.cut", it.title || it.url), h("span.soft.small.cut.url", it.title ? it.url : ""), h("span.soft.small", [it.format, it.output].filter(Boolean).join(", "))),
        h("span.small", it.status), btn("", () => act("batch_remove", { row:it.row, url:it.url }), { icon:"x", name:"Take out", kind:"quiet", off:it.state === "Fetching" })))
      : empty("Nothing in the list", "Paste links above, one per line, and add them."));
  };
  draw();
  return [top, ctx.page(area, h("div.line", { style:"margin:12px 0 20px" }, btn("Import .txt", () => act("batch_import"), { icon:"doc" }),
    select([["Obsidian MD", "Note"], ["Styled PDF", "PDF"], ["Both (MD + PDF)", "Note and PDF"]], format, v => format = v, "Save as"), btn("Add to the list", add, { icon:"plus" })), list)];
};

/* ---------- history ---------- */
const COLS = [["title", "Title"], ["domain", "Site"], ["export_status", "Status"], ["word_count", "Words"], ["fetched_at", "Read"], ["url", "Link"]];
let search = "", domain = "", sort = null, chosen = new Set(), anchor = null, cols = null;
const findHist = () => act("hist_find", { search, domain });
const del = ids => ask(ids.length > 1 ? `Delete ${ids.length} entries?` : "Delete this entry?", "The saved copy goes too. Your notes and PDFs stay.", "Delete", () => { act("hist_delete", { ids }); chosen.clear(); });
const history = ctx => {
  const top = h("div"), tools = h("div.line"), out = h("div"), report = h("div.a-report", { hidden:true }); reset("tools", "table", "report"); chosen = new Set();
  const f = find("Title, site or author", v => { search = v; findHist(); }); f.value = search;
  const colMenu = (ev, key) => {
    const i = cols.findIndex(c => c[0] === key), save = () => { act("hist_columns", { columns:cols }); draw(); };
    const move = d => { const [c] = cols.splice(i, 1); cols.splice(i + d, 0, c); save(); };
    menu(ev, [i > 0 && ["Move left", () => move(-1)], i < cols.length - 1 && ["Move right", () => move(1)], ...cols.map(c => [(c[1] ? "Hide " : "Show ") + COLS.find(x => x[0] === c[0])[1], () => { if (c[1] && cols.filter(x => x[1]).length === 1) return; c[1] = !c[1]; save(); }])].filter(Boolean));
  };
  draw = () => {
    if (!H) return;
    if (!cols) cols = (Array.isArray(H.columns) && H.columns.length === COLS.length) ? H.columns : COLS.map(c => [c[0], true]);
    domain = H.domain;
    if (changed("tools", [H.domains, H.domain])) fill(tools, select([["", "All sites"], ...H.domains.map(d => [d, d])], domain, v => { domain = v; findHist(); }, "Site"));
    const rows = [...H.rows];
    if (sort) rows.sort((a, b) => sort[1] * (sort[0] === "word_count" ? a[sort[0]] - b[sort[0]] : String(a[sort[0]]).localeCompare(String(b[sort[0]]))));
    const ids = rows.map(r => r.id);
    const had = chosen.size;
    chosen.forEach(id => { if (!ids.includes(id)) chosen.delete(id); });
    if (had > 1 && chosen.size === 1) act("hist_select", { id:[...chosen][0] });
    const pickRow = (e, r) => {
      if (e.shiftKey && anchor !== null && ids.includes(anchor)) { const a = ids.indexOf(anchor), b = ids.indexOf(r.id); chosen = new Set(ids.slice(Math.min(a, b), Math.max(a, b) + 1)); }
      else if (e.ctrlKey) { chosen.has(r.id) ? chosen.delete(r.id) : chosen.add(r.id); anchor = r.id; }
      else { chosen = new Set([r.id]); anchor = r.id; }
      showReport(); draw();
    };
    const showReport = () => { if (chosen.size === 1) act("hist_select", { id:[...chosen][0] }); };
    const go = (what, r) => act("hist", { what, id:r.id });
    const rowMenu = (e, r) => { e.preventDefault(); if (!chosen.has(r.id)) { chosen = new Set([r.id]); showReport(); draw(); }
      menu(e, [["Read the saved copy", () => go("load", r)], ["Open the live page", () => go("live", r)], r.md && ["Open the note", () => go("md", r)], r.pdf && ["Open the PDF", () => go("pdf", r)], ["Copy link", () => go("copy", r)], null, ["Delete", () => del([...chosen])]].filter(x => x !== false)); };
    const shown = cols.filter(c => c[1]).map(c => c[0]);
    if (changed("table", [rows, shown, sort])) fill(out, rows.length ? h("table.tbl.a-hist", { tabindex:0, onkeydown:e => { if (e.key === "Delete" && chosen.size) del([...chosen]); if (e.key === "Enter" && chosen.size) act("hist", { what:"load", id:[...chosen][0] }); } },
        h("thead", h("tr", shown.map(k => h("th", { onclick:() => { sort = sort && sort[0] === k ? [k, -sort[1]] : [k, 1]; draw(); }, oncontextmenu:e => colMenu(e, k) }, COLS.find(c => c[0] === k)[1] + (sort && sort[0] === k ? (sort[1] > 0 ? " (up)" : " (down)") : ""))))),
        h("tbody", rows.map(r => h("tr", { "data-id":r.id, onclick:e => pickRow(e, r), ondblclick:() => go("load", r), oncontextmenu:e => rowMenu(e, r) },
          shown.map(k => h("td", k === "word_count" ? r[k].toLocaleString("en-GB") : String(r[k] ?? "")))))))
      : empty(search || domain ? "Nothing found" : "Nothing read yet", search || domain ? "Try a word from the title, or the site." : "Articles you read appear here."));
    out.querySelectorAll("tbody tr").forEach(tr => tr.classList.toggle("on", chosen.has(+tr.dataset.id)));
    report.hidden = chosen.size !== 1 || !H.report; report.textContent = H.report;
  };
  findHist(); draw();
  const one = () => chosen.size ? [...chosen][0] : (toast("Choose an article first"), null);
  return [ctx.top("History", tools, f, btn("Read", () => { const id = one(); id !== null && act("hist", { what:"load", id }); }, { icon:"doc", kind:"main-b" }),
    btn("Delete", () => { one() !== null && del([...chosen]); }, { icon:"x" }), btn("Clear all", () => ask("Clear the history?", "The saved copies go too. Your notes and PDFs stay.", "Clear all", () => act("hist_clear")))), ctx.page(out, report)];
};

/* ---------- site rules ---------- */
let ruleWords = "";
const rules = ctx => {
  const out = h("div"); reset("rules");
  const addRule = () => { const a = input("", { hint:"example.com", name:"Site" }), b = input("", { hint:".promo-box", name:"What to remove" });
    dialog("Add a rule", h("div", field("Site", a), field("What to remove (CSS selector)", b)), [["Cancel"], ["Add", () => { if (!a.value.trim() || !b.value.trim()) { toast("Fill in both boxes"); return false; } act("rule_add", { domain:a.value, selector:b.value }); }, "main-b"]]); };
  draw = () => {
    if (!U) return;
    const list = U.rules.filter(r => (r.domain + " " + r.selector).toLowerCase().includes(ruleWords));
    if (!changed("rules", list)) return;
    fill(out, list.length ? h("table.tbl", h("thead", h("tr", ["On", "Site", "What is removed", "Saved", ""].map(t => h("th", t)))),
        h("tbody", list.map(r => h("tr", h("td", sw("", !!r.enabled, on => act("rule_toggle", { id:r.id, on }), "Use this rule")), h("td", r.domain), h("td", r.selector), h("td", r.created_at),
          h("td", btn("Delete", () => { act("rule_delete", { id:r.id }); toast("Rule deleted", () => act("rule_add", { domain:r.domain, selector:r.selector, note:r.note, enabled:!!r.enabled })); }))))))
      : empty("No rules", "Zap something with Remember for this site on, or add one."));
  };
  draw();
  const f = find("Site or rule", v => { ruleWords = v.toLowerCase(); draw(); }); f.value = ruleWords;
  return [ctx.top("Site rules", f, btn("Add rule", addRule, { icon:"plus" })), ctx.page(out)];
};

/* ---------- settings ---------- */
const settings = ctx => {
  const box = h("div.set"); reset("set");
  const page = ctx.page(box);
  let down = false;                                        // a click that is under way: its button must not be drawn again
  box.addEventListener("pointerdown", () => { down = true; const up = () => { if (down) { down = false; setTimeout(draw); } }; for (const k of ["pointerup", "pointercancel"]) addEventListener(k, up, { once:true }); });
  box.addEventListener("focusout", () => { if (!down) setTimeout(draw); });
  draw = () => {
    if (!W || down || typing(box) || !changed("set", W)) return;
    const v = W.values, set = (key, value) => act("set", { key, value });
    const onoff = (key, label, hint) => h("div.f", h("span", label), sw("", v[key], on => set(key, on), label), hint && h("span.hint", hint));
    const text = (key, label, hint, o = {}) => { const e = input(v[key], { name:label, rows:o.rows, type:o.type, hint:o.hint }); e.addEventListener("change", () => set(key, e.value)); return field(label, e, hint); };
    const choose = (key, label, opts) => field(label, h("div", seg(opts, v[key], x => set(key, x), label)));
    const path = (key, label, extra) => { const e = input(v[key], { name:label }); e.addEventListener("change", () => set(key, e.value));
      return field(label, h("div.line", e, btn("Browse", () => act("browse", { key })), extra)); };
    const current = W.presets.findIndex(p => p.path === v.output_dir);
    const section = (title, ...rows) => h("section", h("h2", title), rows);
    const addPlace = () => { const name = input("", { name:"Name", hint:"Articles" }); dialog("Add a saved place", h("div", field("Name", name), h("p.soft", "Then you choose the folder.")), [["Cancel"], ["Choose the folder", () => act("preset_add", { name:name.value }), "main-b"]]); };
    fill(box,
      section("Where notes go", path("output_dir", "Folder", btn("Open", () => act("output"))),
        field("Saved places", h("div.line", select([[-1, "Choose a place"], ...W.presets.map((p, i) => [i, p.name + "  (" + p.path + ")"])], current, i => W.presets[i] && set("output_dir", W.presets[i].path), "Saved places"),
          btn("Add place", addPlace), btn("Remove", () => current < 0 ? toast("Choose a place first") : W.presets.length < 2 ? toast("The last place stays") : act("preset_remove", { index:current })))),
        field("File name", h("div.line", h("span", W.naming), btn("Change", () => act("naming"))), "Example: " + W.sample),
        choose("overwrite_policy", "If the file exists", [["suffix", "Keep both"], ["skip", "Skip"], ["overwrite", "Replace"]])),
      section("Links", onoff("strip_tracking_params", "Take tracking out of links"), onoff("clipboard_watcher", "Fill in a copied link", "When you come back to the window.")),
      section("What to block", onoff("cookie_blocker_enabled", "Cookie banners and pop-ups"), onoff("junk_blocker_enabled", "Newsletter boxes and share bars")),
      section("Sites with a login", choose("browser_cookies", "Browser", [["none", "None"], ["chrome", "Chrome"], ["edge", "Edge"], ["firefox", "Firefox"], ["brave", "Brave"]]), path("cookies_file", "Cookies file")),
      section("The note", onoff("include_frontmatter", "Details at the top"), onoff("include_key_takeaways", "Highlights as key takeaways"), text("default_tags", "Tags"), text("extra_yaml", "Extra lines", "For example status: inbox", { rows:3 })),
      section("Pictures", onoff("download_images", "Keep them on the PC"), onoff("optimize_images", "Make them smaller"), choose("image_format", "Kind", [["webp", "WebP"], ["jpg", "JPG"], ["original", "As they are"]]),
        text("image_quality", "Quality (30 to 100)", null, { type:"number" }), text("image_max_width", "Widest, in pixels", null, { type:"number" })),
      section("PDF and fonts", choose("pdf_theme", "Paper", [["Warm Paper", "Warm paper"], ["White", "White"]]), field("Fonts on this PC", h("div.line", h("span", W.fonts), btn("Refresh fonts", () => act("fonts"), { off:W.downloading })))),
      section("Saved copies", text("cache_retention_days", "Keep for, in days", null, { type:"number" }), field("Now", h("div.line", h("span", W.cache), btn("Clear now", () => ask("Clear the saved copies?", "History stays; articles are read from the web again. Your notes and PDFs stay.", "Clear", () => act("cache_clear")))))),
      section("Safety copy", field("Settings and site rules", h("div.line", btn("Export", () => act("backup", { what:"export" })), btn("Import", () => act("backup", { what:"import" })))),
        field("Article2VR " + W.version, h("div.line", btn("Create shortcuts", () => act("shortcuts")), btn("Open app folder", () => act("app_folder"))))));
  };
  draw();
  return [ctx.top("Settings"), page];
};

/* ---------- frame ---------- */
function showLog(main) {
  const old = main.querySelector(".log"); if (old) return old.remove();
  main.append(h("div.log", h("header", h("h3.grow", "Activity log"), btn("Copy", () => act("log", { what:"copy" }), { kind:"quiet" }), btn("Clear", () => act("log", { what:"clear" }), { kind:"quiet" }),
    btn("Open logs folder", () => act("log", { what:"folder" }), { kind:"quiet" }), btn("", () => main.querySelector(".log").remove(), { icon:"x", name:"Close", kind:"quiet" })), h("ol")));
  drawLog();
}
function drawLog() { const ol = document.querySelector(".log ol"); if (!ol || !S) return; fill(ol, S.log.map(line => h("li", h("span" + (/error|fail/i.test(line) ? ".bad" : ""), line)))); ol.scrollTop = ol.scrollHeight; }
const enter = (page, fn) => c => { now = page; document.getElementById("app").classList.toggle("on-read", page === "read"); act("page", { page }); const out = fn(c); setTimeout(placeStage); return out; };
const app = { id:"article", name:"Article2VR", logo:"../assets/app_icon.png",
  nav:[["", [["read", "Read", "doc"], ["batch", "Batch", "list", () => S ? S.pending : 0], ["history", "History", "clock"]]], ["Set up", [["rules", "Site rules", "wand"], ["settings", "Settings", "gear"]]]],
  pages:{ read:enter("read", read), batch:enter("batch", batch), history:enter("history", history), rules:enter("rules", rules), settings:enter("settings", settings) },
  showLog, onTheme:t => act("theme", { theme:t }) };

function receive(raw) {
  const m = JSON.parse(raw), kind = m.kind; delete m.kind;
  if (kind === "state") {
    const first = !S, pending = S && S.pending; S = m; document.documentElement.dataset.theme = m.theme;
    if (first) frame = K.frame(app, document.getElementById("app"));
    else if (pending !== m.pending) frame.refresh();
    drawLog();
  } else if (kind === "reader") R = m;
  else if (kind === "batch") B = m;
  else if (kind === "history") H = m;
  else if (kind === "rules") U = m;
  else if (kind === "settings") W = m;
  else if (kind === "go") return frame && open(m.page);
  else if (kind === "toast") return toast(m.text);
  else if (kind === "redo") reset("set");
  else if (kind === "escape") return escape();
  else if (kind === "saved") return toastOpen(m.text, m.path);
  else if (kind === "links") { links = (links.trim() ? links.trim() + "\n" : "") + m.text; if (batch.area) batch.area.value = links; return; }
  else if (kind === "focus") {
    if (now !== "read") open("read");
    if (m.what === "url") { urlBox.focus(); urlBox.select(); } else { findBox.parentElement.hidden = false; findBox.focus(); findBox.select(); }
    return;
  }
  if (S && frame) draw();
}
/* Esc: first what is open over the page, then what the window does with it (stop zapping, stop loading) */
function escape() {
  const close = document.querySelector(".veil header button"), finder = document.querySelector(".a-find:not([hidden])");
  if (document.querySelector(".menu")) document.body.dispatchEvent(new MouseEvent("mousedown", { bubbles:true }));
  else if (close) close.click();
  else if (finder) finder.querySelector("button[aria-label=Close]").click();
  else act("escape");
}
/* the kit's message has one button, "Undo": here it opens the folder */
function toastOpen(text, path) { toast(text, () => act("reveal", { path })); const b = document.querySelector(".toast button"); if (b) b.textContent = "Open"; }
new QWebChannel(qt.webChannelTransport, c => { bridge = c.objects.bridge; bridge.push.connect(receive); act("ready"); });
}
