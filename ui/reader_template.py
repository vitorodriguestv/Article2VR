from __future__ import annotations
import html
import json
import re
import secrets
from typing import Any
from urllib.parse import unquote

from bs4 import BeautifulSoup, Comment

from Article2VR.core.cookie_blocker import build_blocker_css
from Article2VR.core.fetcher import ArticleData
from Article2VR.core.fonts import build_all_font_face_css, get_font_css_family

_DANGEROUS_TAGS = [
    "script", "style", "iframe", "frame", "object", "embed", "applet", "link", "meta", "base", "form", "template",
    "noscript", "foreignobject", "animate", "animatetransform", "animatemotion", "set",
]
_LINK_ATTRS = ("href", "src", "xlink:href", "action", "formaction", "poster", "data", "background", "cite", "ping")


def _safe_url(url: str, picture: bool = False) -> bool:
    low = re.sub(r"[\x00-\x20\x7f]+", "", str(url)).lower()
    if low.startswith(("http://", "https://", "mailto:", "#")) or (picture and low.startswith("data:image/")):
        return True
    # A relative address, below the page's own folder: "/C:/x.png" and "../x.png" would reach other files on this PC.
    rel = unquote(low).replace("\\", "/")
    return ":" not in rel.split("/", 1)[0] and not rel.startswith("/") and ".." not in re.split(r"[/?#]", rel)


def sanitize_article_html(raw: str) -> str:
    """The page's own text and pictures, without anything that runs or that reaches files on this PC."""
    soup = BeautifulSoup(raw or "", "lxml")
    for c in soup.find_all(string=lambda t: isinstance(t, Comment)):
        c.extract()
    for tag in soup.find_all(_DANGEROUS_TAGS):
        tag.decompose()
    for tag in soup.find_all(True):
        for attr in list(tag.attrs):
            low = attr.lower()
            if low.startswith("on") or low in ("srcdoc", "srcset"):
                del tag.attrs[attr]
            elif low in _LINK_ATTRS and not _safe_url(tag.attrs[attr], picture=tag.name in ("img", "image")):
                del tag.attrs[attr]
    root = soup.body or soup
    return "".join(str(c) for c in root.contents)


# The reader pages are files on this PC, so the page itself forbids every script but ours and every hidden request.
_CSP = (
    "default-src 'none'; img-src http: https: data: file:; media-src http: https:; style-src 'unsafe-inline' https:; "
    "font-src file: data: https:; base-uri 'none'; form-action 'none'; script-src {script}"
)


THEMES: dict[str, dict[str, str]] = {
    "Warm Paper": {
        "bg": "#faf8f5",
        "fg": "#1e2024",
        "muted": "#6e6b65",
        "kicker": "#5c5953",
        "border": "#e6e1d6",
        "code_bg": "#f1ede5",
        "link": "#b45309",
    },
    "White": {
        "bg": "#ffffff",
        "fg": "#181a1f",
        "muted": "#646973",
        "kicker": "#525866",
        "border": "#e5e7eb",
        "code_bg": "#f3f4f6",
        "link": "#b45309",
    },
    "Sepia": {
        "bg": "#f4ecd8",
        "fg": "#2b241c",
        "muted": "#6f6252",
        "kicker": "#635544",
        "border": "#dfd3b8",
        "code_bg": "#ebe1c8",
        "link": "#9a3412",
    },
    "Dark": {
        "bg": "#1a1c20",
        "fg": "#e6e4df",
        "muted": "#9ca3af",
        "kicker": "#a1a1aa",
        "border": "#2e323c",
        "code_bg": "#242730",
        "link": "#f59e0b",
    },
}

LINE_HEIGHTS = {
    "Compact": "1.42",
    "Normal": "1.65",
    "Relaxed": "1.88",
}

CONTENT_WIDTHS = {
    "S": "580px",
    "M": "720px",
    "L": "920px",
}


def build_live_zapper_js(blocker_css: str = "", site_selectors: list[str] | None = None) -> str:
    """JavaScript injected into the live Chrome-like Article Preview page for Cookie Blocking,
    persistent Site Rules (with MutationObserver), and Shield-Based Element Zapping (works on iframes & video players)."""
    css_json = json.dumps(blocker_css or "")
    sels_json = json.dumps(list(site_selectors or []))
    return f"""
(function() {{
    const blockerCss = {css_json};
    const savedSelectors = {sels_json};

    let styleEl = document.getElementById("a2vr-blocker-style");
    if (!styleEl) {{
        styleEl = document.createElement("style");
        styleEl.id = "a2vr-blocker-style";
        (document.head || document.documentElement).appendChild(styleEl);
    }}
    styleEl.textContent = blockerCss + `
        .a2vr-zap-hover {{
            outline: 2.5px dashed #f59e0b !important;
            outline-offset: 2px !important;
            background-color: rgba(245, 158, 11, 0.16) !important;
        }}
        #a2vr-zap-shield {{
            position: fixed;
            inset: 0;
            z-index: 2147483645;
            display: none;
            background: transparent;
            cursor: crosshair;
        }}
        #a2vr-zap-pill {{
            position: fixed;
            z-index: 2147483647;
            display: none;
            background: #181a1f;
            color: #fbbf24;
            border: 1px solid #f59e0b;
            border-radius: 6px;
            padding: 4px 10px;
            font-family: "Segoe UI", sans-serif;
            font-size: 12px;
            font-weight: 600;
            pointer-events: none;
            box-shadow: 0 4px 14px rgba(0,0,0,0.45);
        }}
    `;

    function isProtectedContent(el) {{
        if (!el || el === document.body || el === document.documentElement) return true;
        const tag = (el.tagName || "").toLowerCase();
        if (tag === "main" || tag === "article") return true;
        if (el.querySelector && el.querySelector("article, main")) return true;
        const bodyLen = (document.body && document.body.innerText) ? document.body.innerText.trim().length : 0;
        if (bodyLen > 400) {{
            const elLen = (el.innerText || "").trim().length;
            if (elLen > bodyLen * 0.5) return true;
        }}
        return false;
    }}

    function applySavedSiteRules() {{
        if (!savedSelectors.length) return;
        for (const sel of savedSelectors) {{
            try {{
                const matches = Array.from(document.querySelectorAll(sel));
                // Skip overly broad/utility selectors that match too many blocks
                if (!matches.length || matches.length > 6) continue;
                for (const el of matches) {{
                    if (isProtectedContent(el)) continue;
                    el.style.setProperty("display", "none", "important");
                    el.setAttribute("data-a2vr-rule-hidden", "1");
                }}
            }} catch (e) {{}}
        }}
    }}
    applySavedSiteRules();

    if (window.A2VR_LIVE) {{
        window.A2VR_LIVE.updateSavedSelectors(savedSelectors);
        return;
    }}

    const observer = new MutationObserver(function() {{
        applySavedSiteRules();
    }});
    if (document.documentElement) {{
        observer.observe(document.documentElement, {{ childList: true, subtree: true }});
    }}

    const zapShield = document.createElement("div");
    zapShield.id = "a2vr-zap-shield";
    document.documentElement.appendChild(zapShield);

    const zapPill = document.createElement("div");
    zapPill.id = "a2vr-zap-pill";
    document.documentElement.appendChild(zapPill);

    let zapActive = false;
    let currentTarget = null;
    let narrowStack = [];
    const zapHistory = [];

    function emit(type, payload) {{
        console.log("A2VR_EVENT:" + JSON.stringify({{ type, payload }}));
    }}

    function isSpecificEnough(sel) {{
        if (!sel) return false;
        try {{
            const matches = Array.from(document.querySelectorAll(sel));
            if (!matches.length || matches.length > 4) return false;
            return !matches.some(m => isProtectedContent(m));
        }} catch (e) {{
            return false;
        }}
    }}

    function computeSelector(el) {{
        if (!el || el.nodeType !== 1) return "";
        if (el.id) {{
            const idSel = "#" + CSS.escape(el.id);
            if (isSpecificEnough(idSel)) return idSel;
        }}
        const tag = el.tagName.toLowerCase();
        if (tag === "iframe" && el.src) {{
            try {{
                const host = new URL(el.src, location.href).hostname;
                if (host) {{
                    const ifSel = `iframe[src*="${{host}}"]`;
                    if (isSpecificEnough(ifSel)) return ifSel;
                }}
            }} catch (e) {{}}
        }}
        for (const attr of ["data-testid", "data-component", "aria-label", "name"]) {{
            const val = el.getAttribute(attr);
            if (val && val.length < 60) {{
                const attrSel = `${{tag}}[${{attr}}="${{CSS.escape(val)}}"]`;
                if (isSpecificEnough(attrSel)) return attrSel;
            }}
        }}
        const classes = Array.from(el.classList || []).filter(c => c && !c.startsWith("a2vr-"));
        if (classes.length) {{
            const clsSel = tag + "." + classes.slice(0, 4).map(c => CSS.escape(c)).join(".");
            if (isSpecificEnough(clsSel)) return clsSel;
        }}
        // Anchor to nearest parent with id/classes if element's own selector is too broad
        let p = el.parentElement;
        if (p && p !== document.body && p !== document.documentElement) {{
            let prefix = "";
            if (p.id) prefix = "#" + CSS.escape(p.id);
            else {{
                const pcls = Array.from(p.classList || []).filter(c => c && !c.startsWith("a2vr-")).slice(0, 3);
                if (pcls.length) prefix = p.tagName.toLowerCase() + "." + pcls.map(c => CSS.escape(c)).join(".");
            }}
            if (prefix) {{
                const own = classes.length ? (tag + "." + classes.slice(0, 2).map(c => CSS.escape(c)).join(".")) : tag;
                const comb = prefix + " > " + own;
                if (isSpecificEnough(comb)) return comb;
            }}
        }}
        return "";
    }}

    function pickElementUnderPoint(x, y) {{
        zapShield.style.pointerEvents = "none";
        const el = document.elementFromPoint(x, y);
        zapShield.style.pointerEvents = "auto";
        return el;
    }}

    function clearHover() {{
        if (currentTarget) currentTarget.classList.remove("a2vr-zap-hover");
        zapPill.style.display = "none";
    }}

    function setHover(el, x, y) {{
        if (!el || el === document.body || el === document.documentElement || el === zapPill || el === zapShield) {{
            clearHover();
            currentTarget = null;
            return;
        }}
        if (currentTarget && currentTarget !== el) currentTarget.classList.remove("a2vr-zap-hover");
        currentTarget = el;
        currentTarget.classList.add("a2vr-zap-hover");
        const sel = computeSelector(el);
        zapPill.textContent = (sel || "(cannot be remembered on this site)") + "  ·  [W] Widen  [S] Narrow  ·  Click to Zap";
        zapPill.style.display = "block";
        if (typeof x === "number" && typeof y === "number") {{
            zapPill.style.left = Math.min(window.innerWidth - 320, Math.max(10, x + 14)) + "px";
            zapPill.style.top = Math.max(10, y - 34) + "px";
        }}
    }}

    function zapElement(el) {{
        if (!el || !el.parentNode) return;
        // Walk up to outer video player container if clicking inside JW Player / VideoJS
        const player = el.closest ? el.closest(".jwplayer, .video-js, [id*='jwplayer']") : null;
        if (player && player !== document.body && player !== document.documentElement) {{
            el = player;
        }}
        // Pause any embedded video before removing
        if (el.querySelectorAll) {{
            el.querySelectorAll("video, audio").forEach(m => {{
                try {{ m.pause(); }} catch (e) {{}}
            }});
        }}
        const selector = computeSelector(el);
        const parent = el.parentNode;
        const nextSibling = el.nextSibling;
        el.classList.remove("a2vr-zap-hover");
        el.style.setProperty("display", "none", "important");
        parent.removeChild(el);
        zapHistory.push({{ el, parent, nextSibling, selector }});
        clearHover();
        currentTarget = null;
        narrowStack = [];
        emit("zapped", {{ selector, count: zapHistory.length }});
    }}

    function undoZap() {{
        if (!zapHistory.length) return;
        const item = zapHistory.pop();
        item.el.style.removeProperty("display");
        if (item.parent) item.parent.insertBefore(item.el, item.nextSibling);
        emit("zap_undo", {{ count: zapHistory.length }});
    }}

    function restoreAllZaps() {{
        while (zapHistory.length) {{
            const item = zapHistory.pop();
            item.el.style.removeProperty("display");
            if (item.parent) item.parent.insertBefore(item.el, item.nextSibling);
        }}
        savedSelectors.length = 0;
        document.querySelectorAll("[data-a2vr-rule-hidden='1']").forEach(el => {{
            el.style.removeProperty("display");
            el.removeAttribute("data-a2vr-rule-hidden");
        }});
        emit("zap_restored", {{ count: 0 }});
    }}

    zapShield.addEventListener("mousemove", function(e) {{
        if (!zapActive) return;
        const el = pickElementUnderPoint(e.clientX, e.clientY);
        narrowStack = [];
        setHover(el, e.clientX, e.clientY);
    }});

    zapShield.addEventListener("mousedown", function(e) {{
        if (!zapActive || e.button !== 0) return;
        e.preventDefault();
        e.stopPropagation();
        const target = currentTarget || pickElementUnderPoint(e.clientX, e.clientY);
        if (target && target !== document.body && target !== document.documentElement && target !== zapPill && target !== zapShield) {{
            zapElement(target);
        }}
    }});

    zapShield.addEventListener("wheel", function(e) {{
        if (!zapActive) return;
        window.scrollBy(e.deltaX, e.deltaY);
    }}, {{ passive: true }});

    document.addEventListener("keydown", function(e) {{
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {{
            if (zapHistory.length) {{
                e.preventDefault();
                undoZap();
            }}
            return;
        }}
        if (zapActive && currentTarget) {{
            if (e.key === "w" || e.key === "W" || e.key === "ArrowUp") {{
                e.preventDefault();
                const p = currentTarget.parentElement;
                if (p && p !== document.body && p !== document.documentElement) {{
                    narrowStack.push(currentTarget);
                    setHover(p);
                }}
            }} else if (e.key === "s" || e.key === "S" || e.key === "ArrowDown") {{
                e.preventDefault();
                if (narrowStack.length) setHover(narrowStack.pop());
            }}
        }}
    }});

    window.A2VR_LIVE = {{
        setZapMode: function(enabled) {{
            zapActive = !!enabled;
            zapShield.style.display = zapActive ? "block" : "none";
            if (!zapActive) {{
                clearHover();
                currentTarget = null;
            }}
        }},
        updateSavedSelectors: function(list) {{
            savedSelectors.length = 0;
            (list || []).forEach(s => savedSelectors.push(s));
            applySavedSiteRules();
        }},
        getZappedSelectors: function() {{
            return zapHistory.map(item => item.selector || "");  // "" = cannot be remembered
        }},
        undoZap: undoZap,
        restoreAllZaps: restoreAllZaps,
        getFullHtml: function() {{
            const clone = document.documentElement.cloneNode(true);
            clone.querySelectorAll("#a2vr-zap-pill, #a2vr-zap-shield, #a2vr-blocker-style, [data-a2vr-rule-hidden='1']").forEach(n => n.remove());
            clone.querySelectorAll(".a2vr-zap-hover").forEach(n => n.classList.remove("a2vr-zap-hover"));
            return "<!DOCTYPE html>" + String.fromCharCode(10) + clone.outerHTML;
        }}
    }};
}})();
"""


def build_article_html(
    article: ArticleData,
    settings: dict[str, Any],
    site_selectors: list[str] | None = None,
    token: str = "",
) -> str:
    """token: marks this page, so a question to the page can tell that the answer comes from this article."""
    font_name = str(settings.get("reader_font", "Lato"))
    text_size = int(settings.get("reader_text_size", 20))
    line_spacing = str(settings.get("reader_line_spacing", "Relaxed"))
    content_width = str(settings.get("reader_content_width", "M"))
    theme_name = str(settings.get("reader_theme", "Warm Paper"))

    theme = THEMES.get(theme_name, THEMES["Warm Paper"])
    local_fonts_css, remote_font_links = build_all_font_face_css()
    remote_links_html = "\n".join(f'<link rel="stylesheet" href="{u}">' for u in remote_font_links)

    font_family = get_font_css_family(font_name)
    line_height = LINE_HEIGHTS.get(line_spacing, "1.88")
    max_width = CONTENT_WIDTHS.get(content_width, "720px")

    blocker_css = build_blocker_css(
        block_cookies=bool(settings.get("cookie_blocker_enabled", True)),
        block_junk=bool(settings.get("junk_blocker_enabled", True)),
        site_selectors=site_selectors,
    ).replace("</", "<\\/")
    nonce = secrets.token_urlsafe(16)
    csp = _CSP.format(script=f"'nonce-{nonce}'")
    body_html = sanitize_article_html(article.reader_html)

    kicker = html.escape((article.site_name or article.domain or "").upper())
    title = html.escape(article.title)
    meta_parts: list[str] = []
    if article.author:
        meta_parts.append(html.escape(article.author))
    if article.published:
        meta_parts.append(html.escape(article.published))
    if article.reading_time:
        meta_parts.append(f"{article.reading_time} min read")
    meta_line = " &middot; ".join(meta_parts)

    header_html = f"""
    <header id="a2vr-header">
        {f'<div class="a2vr-kicker">{kicker}</div>' if kicker else ''}
        <h1 class="a2vr-title">{title}</h1>
        {f'<div class="a2vr-meta">{meta_line}</div>' if meta_line else ''}
    </header>
    """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{csp}">
<title>{title}</title>
{remote_links_html}
<style>
{local_fonts_css}

:root {{
    --bg: {theme['bg']};
    --fg: {theme['fg']};
    --muted: {theme['muted']};
    --kicker: {theme['kicker']};
    --border: {theme['border']};
    --code-bg: {theme['code_bg']};
    --link: {theme['link']};
    --font-family: {font_family};
    --text-size: {text_size}px;
    --line-height: {line_height};
    --max-width: {max_width};
}}

* {{ box-sizing: border-box; }}

html, body {{
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--fg);
    font-family: var(--font-family);
    font-size: var(--text-size);
    line-height: var(--line-height);
    -webkit-font-smoothing: antialiased;
}}

#a2vr-container {{
    max-width: var(--max-width);
    margin: 0 auto;
    padding: 44px 36px 96px 36px;
}}

#a2vr-header {{ margin-bottom: 30px; }}

.a2vr-kicker {{
    font-family: "Inter", "Lato", "Segoe UI", sans-serif;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: var(--kicker);
    margin-bottom: 10px;
}}

.a2vr-title {{
    margin: 0 0 12px 0;
    font-size: 2.05em;
    line-height: 1.18;
    font-weight: 700;
    letter-spacing: -0.02em;
    color: var(--fg);
}}

.a2vr-meta {{
    font-family: "Inter", "Lato", "Segoe UI", sans-serif;
    font-size: 13.5px;
    color: var(--muted);
    line-height: 1.4;
}}

#a2vr-body p {{ margin: 0 0 1.05em 0; }}

#a2vr-body h1, #a2vr-body h2, #a2vr-body h3, #a2vr-body h4 {{
    color: var(--fg);
    line-height: 1.28;
    margin-top: 1.65em;
    margin-bottom: 0.55em;
    font-weight: 700;
}}

#a2vr-body h2 {{ font-size: 1.38em; }}
#a2vr-body h3 {{ font-size: 1.16em; }}

#a2vr-body a {{
    color: var(--link);
    text-decoration: underline;
    text-underline-offset: 2px;
}}

#a2vr-body img, #a2vr-body figure img {{
    max-width: 100%;
    height: auto;
    border-radius: 6px;
    display: block;
    margin: 1.2em auto;
}}

#a2vr-body figure {{ margin: 1.5em 0; }}
#a2vr-body figcaption {{
    font-family: "Inter", "Lato", "Segoe UI", sans-serif;
    font-size: 0.78em;
    color: var(--muted);
    text-align: center;
    margin-top: 6px;
}}

#a2vr-body blockquote {{
    margin: 1.4em 0;
    padding: 0.4em 1.2em;
    border-left: 3px solid #f59e0b;
    color: var(--muted);
    font-style: italic;
}}

#a2vr-body pre, #a2vr-body code {{
    font-family: "Cascadia Code", Consolas, monospace;
    background: var(--code-bg);
    border-radius: 4px;
}}
#a2vr-body code {{ padding: 2px 5px; font-size: 0.86em; }}
#a2vr-body pre {{ padding: 14px 16px; overflow-x: auto; font-size: 0.84em; line-height: 1.5; }}

#a2vr-body table {{ width: 100%; border-collapse: collapse; margin: 1.4em 0; font-size: 0.9em; }}
#a2vr-body th, #a2vr-body td {{ border: 1px solid var(--border); padding: 8px 10px; text-align: left; }}

mark.a2vr-hl {{
    background: rgba(245, 197, 66, 0.42);
    color: inherit;
    padding: 1px 2px;
    border-bottom: 2px solid #d99b1e;
    border-radius: 2px;
    cursor: pointer;
}}

#a2vr-hl-btn {{
    position: fixed;
    z-index: 2147483646;
    display: none;
    background: #181a1f;
    color: #fbbf24;
    border: 1px solid #f59e0b;
    border-radius: 6px;
    padding: 5px 11px;
    font-family: "Segoe UI", sans-serif;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 4px 12px rgba(0,0,0,0.35);
}}
#a2vr-hl-btn:hover {{ background: #f59e0b; color: #181a1f; }}

{blocker_css}

@media print {{
    #a2vr-hl-btn {{ display: none !important; }}
    #a2vr-container {{ padding: 12px 16px; }}
}}
</style>
</head>
<body>
<button id="a2vr-hl-btn" type="button">Highlight (H)</button>

<article id="a2vr-container">
    {header_html}
    <div id="a2vr-body">
        {body_html}
    </div>
</article>

<script nonce="{nonce}">
(function() {{
    const hlBtn = document.getElementById("a2vr-hl-btn");
    const bodyRoot = document.getElementById("a2vr-body");
    let tocHeadings = [];

    function emit(type, payload) {{
        console.log("A2VR_EVENT:" + JSON.stringify({{ type, payload }}));
    }}

    function applyHighlight() {{
        const sel = window.getSelection();
        if (!sel || sel.isCollapsed || !sel.rangeCount) return;
        const range = sel.getRangeAt(0);
        if (!bodyRoot.contains(range.commonAncestorContainer)) return;
        if (!sel.toString().trim()) return;
        try {{
            const mark = document.createElement("mark");
            mark.className = "a2vr-hl";
            mark.title = "Click to remove highlight";
            range.surroundContents(mark);
        }} catch (err) {{
            const mark = document.createElement("mark");
            mark.className = "a2vr-hl";
            mark.title = "Click to remove highlight";
            const frag = range.extractContents();
            mark.appendChild(frag);
            range.insertNode(mark);
        }}
        sel.removeAllRanges();
        hlBtn.style.display = "none";
        emit("highlight_changed", {{ count: document.querySelectorAll("mark.a2vr-hl").length }});
    }}

    hlBtn.addEventListener("mousedown", function(e) {{
        e.preventDefault();
        applyHighlight();
    }});

    document.addEventListener("click", function(e) {{
        if (e.target && e.target.tagName === "MARK" && e.target.classList.contains("a2vr-hl")) {{
            const mark = e.target;
            const parent = mark.parentNode;
            while (mark.firstChild) parent.insertBefore(mark.firstChild, mark);
            parent.removeChild(mark);
            parent.normalize();
            emit("highlight_changed", {{ count: document.querySelectorAll("mark.a2vr-hl").length }});
        }}
    }}, true);

    document.addEventListener("keydown", function(e) {{
        if (e.key === "h" || e.key === "H") applyHighlight();
    }});

    document.addEventListener("mouseup", function() {{
        const sel = window.getSelection();
        if (!sel || sel.isCollapsed || !sel.toString().trim()) {{
            hlBtn.style.display = "none";
            return;
        }}
        const range = sel.getRangeAt(0);
        if (!bodyRoot.contains(range.commonAncestorContainer)) {{
            hlBtn.style.display = "none";
            return;
        }}
        const rect = range.getBoundingClientRect();
        hlBtn.style.left = Math.min(window.innerWidth - 130, Math.max(10, rect.left + rect.width / 2 - 50)) + "px";
        hlBtn.style.top = Math.max(10, rect.top - 36) + "px";
        hlBtn.style.display = "block";
    }});

    function rebuildToc() {{
        const nodes = bodyRoot.querySelectorAll("h1, h2, h3");
        tocHeadings = [];
        nodes.forEach((h, idx) => {{
            const txt = (h.textContent || "").trim();
            if (!txt) return;
            if (!h.id) h.id = "a2vr-h-" + idx;
            tocHeadings.push({{
                id: h.id,
                text: txt,
                level: parseInt(h.tagName.substring(1), 10) || 2
            }});
        }});
        emit("toc", tocHeadings);
        updateActiveHeading();
    }}

    let scrollTimer = null;
    function updateActiveHeading() {{
        if (!tocHeadings.length) return;
        let activeId = tocHeadings[0].id;
        for (let i = 0; i < tocHeadings.length; i++) {{
            const el = document.getElementById(tocHeadings[i].id);
            if (!el) continue;
            if (el.getBoundingClientRect().top <= 130) activeId = tocHeadings[i].id;
            else break;
        }}
        emit("toc_active", {{ id: activeId }});
    }}

    window.addEventListener("scroll", function() {{
        if (scrollTimer) return;
        scrollTimer = setTimeout(function() {{
            scrollTimer = null;
            updateActiveHeading();
        }}, 80);
    }}, {{ passive: true }});

    window.A2VR = {{
        token: {json.dumps(token)},
        scrollToHeading: function(id) {{
            const el = document.getElementById(id);
            if (el) el.scrollIntoView({{ behavior: "smooth", block: "start" }});
        }},
        applyStyle: function(opts) {{
            const root = document.documentElement.style;
            if (opts.fontFamily) root.setProperty("--font-family", opts.fontFamily);
            if (opts.textSize) root.setProperty("--text-size", opts.textSize + "px");
            if (opts.lineHeight) root.setProperty("--line-height", opts.lineHeight);
            if (opts.maxWidth) root.setProperty("--max-width", opts.maxWidth);
            if (opts.theme) {{
                root.setProperty("--bg", opts.theme.bg);
                root.setProperty("--fg", opts.theme.fg);
                root.setProperty("--muted", opts.theme.muted);
                root.setProperty("--kicker", opts.theme.kicker);
                root.setProperty("--border", opts.theme.border);
                root.setProperty("--code-bg", opts.theme.code_bg);
                root.setProperty("--link", opts.theme.link);
            }}
        }},
        getCleanBodyHtml: function() {{
            return bodyRoot.innerHTML;
        }}
    }};

    window.addEventListener("DOMContentLoaded", rebuildToc);
    setTimeout(rebuildToc, 250);
}})();
</script>
</body>
</html>
"""


def build_obsidian_preview_html(md_text: str, base_dir: str = "") -> str:
    """Renders Obsidian Markdown (YAML frontmatter card, headings, images including ![[...]] wikilinks,
    ==highlights==, fenced code blocks, horizontal rules, and callouts) onto a clean white page."""
    import re as _re
    from pathlib import Path as _Path

    yaml_html = ""
    body_md = md_text or ""
    if body_md.startswith("---\n"):
        end_idx = body_md.find("\n---", 4)
        if end_idx != -1:
            yaml_block = body_md[4:end_idx].strip()
            body_md = body_md[end_idx + 4:].lstrip()
            rows = []
            for line in yaml_block.splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    rows.append(
                        f"<tr><td class='yk'>{html.escape(k.strip())}</td>"
                        f"<td class='yv'>{html.escape(v.strip().strip(chr(34)))}</td></tr>"
                    )
            if rows:
                yaml_html = f"<div class='yaml-card'><div class='yaml-title'>Properties</div><table>{''.join(rows)}</table></div>"

    lines = body_md.splitlines()
    out_lines: list[str] = []
    in_list = False
    in_quote = False
    in_code = False
    code_buf: list[str] = []

    def _resolve_wiki_img(rel: str) -> str:
        if base_dir:
            p = (_Path(base_dir) / html.unescape(rel)).resolve()
            if p.is_relative_to(_Path(base_dir).resolve()) and p.exists():
                return p.as_uri()
        return rel if _safe_url(html.unescape(rel), picture=True) else ""

    def _link(m) -> str:
        return f"<a href='{m.group(2)}'>{m.group(1)}</a>" if _safe_url(html.unescape(m.group(2))) else m.group(1)

    def _inline(s: str) -> str:
        s = html.escape(s)
        # Obsidian wikilink images: ![[attachments/...]]
        s = _re.sub(
            r"!\[\[([^\]]+)\]\]",
            lambda m: f"<figure><img src='{_resolve_wiki_img(m.group(1))}' alt='{m.group(1)}'></figure>",
            s,
        )
        # Standard Markdown images: ![alt](url)
        s = _re.sub(
            r"!\[([^\]]*)\]\(([^)]+)\)",
            lambda m: f"<figure><img src='{m.group(2)}' alt='{m.group(1)}'></figure>"
            if _safe_url(html.unescape(m.group(2)), picture=True) else m.group(1),
            s,
        )
        # Links: [text](url)
        s = _re.sub(
            r"\[([^\]]+)\]\(([^)]+)\)",
            _link,
            s,
        )
        # Obsidian highlights: ==text==
        s = _re.sub(r"==(.+?)==", r"<mark class='obs-hl'>\1</mark>", s)
        # Bold, italic, inline code
        s = _re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
        s = _re.sub(r"\*(.+?)\*", r"<em>\1</em>", s)
        s = _re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
        return s

    for ln in lines:
        stripped = ln.strip()
        if stripped.startswith("```"):
            if in_code:
                out_lines.append("<pre><code>" + html.escape("\n".join(code_buf)) + "</code></pre>")
                code_buf = []
                in_code = False
            else:
                if in_list:
                    out_lines.append("</ul>")
                    in_list = False
                if in_quote:
                    out_lines.append("</blockquote>")
                    in_quote = False
                in_code = True
            continue
        if in_code:
            code_buf.append(ln)
            continue

        if not stripped:
            if in_list:
                out_lines.append("</ul>")
                in_list = False
            if in_quote:
                out_lines.append("</blockquote>")
                in_quote = False
            continue
        if stripped in ("---", "***", "___"):
            out_lines.append("<hr>")
        elif stripped.startswith("# "):
            out_lines.append(f"<h1>{_inline(stripped[2:])}</h1>")
        elif stripped.startswith("## "):
            out_lines.append(f"<h2>{_inline(stripped[3:])}</h2>")
        elif stripped.startswith("### "):
            out_lines.append(f"<h3>{_inline(stripped[4:])}</h3>")
        elif stripped.startswith("> "):
            if not in_quote:
                out_lines.append("<blockquote>")
                in_quote = True
            qtxt = stripped[2:]
            if qtxt.startswith("[!quote]"):
                out_lines.append(f"<div class='callout-title'>{html.escape(qtxt.replace('[!quote]', '').strip() or 'Key Takeaways')}</div>")
            else:
                out_lines.append(f"<p>{_inline(qtxt)}</p>")
        elif stripped.startswith("- ") or stripped.startswith("* "):
            if not in_list:
                out_lines.append("<ul>")
                in_list = True
            out_lines.append(f"<li>{_inline(stripped[2:])}</li>")
        else:
            if in_list:
                out_lines.append("</ul>")
                in_list = False
            if in_quote:
                out_lines.append("</blockquote>")
                in_quote = False
            out_lines.append(f"<p>{_inline(stripped)}</p>")

    if in_code and code_buf:
        out_lines.append("<pre><code>" + html.escape("\n".join(code_buf)) + "</code></pre>")
    if in_list:
        out_lines.append("</ul>")
    if in_quote:
        out_lines.append("</blockquote>")

    body_html = "\n".join(out_lines)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{_CSP.format(script="'none'")}">
<style>
body {{
    margin: 0; padding: 28px 36px 64px 36px;
    background: #ffffff; color: #1f2328;
    font-family: "Segoe UI", -apple-system, sans-serif;
    font-size: 15.5px; line-height: 1.65;
    max-width: 820px; margin-left: auto; margin-right: auto;
}}
.yaml-card {{
    background: #f6f8fa; border: 1px solid #d0d7de; border-radius: 8px;
    padding: 10px 14px; margin-bottom: 22px; font-size: 13px;
}}
.yaml-title {{ font-weight: 700; color: #57606a; margin-bottom: 6px; text-transform: uppercase; font-size: 11px; letter-spacing: 0.08em; }}
.yaml-card table {{ width: 100%; border-collapse: collapse; }}
.yaml-card td {{ padding: 3px 6px; vertical-align: top; }}
.yaml-card .yk {{ color: #57606a; font-weight: 600; width: 120px; }}
.yaml-card .yv {{ color: #1f2328; word-break: break-all; }}
h1, h2, h3 {{ color: #111827; line-height: 1.28; margin-top: 1.4em; margin-bottom: 0.5em; }}
h1 {{ font-size: 1.9em; border-bottom: 1px solid #e5e7eb; padding-bottom: 8px; }}
hr {{ border: none; border-top: 1px solid #e5e7eb; margin: 1.6em 0; }}
figure {{ margin: 1.2em 0; text-align: center; }}
img {{ max-width: 100%; height: auto; border-radius: 6px; box-shadow: 0 2px 8px rgba(0,0,0,0.08); }}
blockquote {{ margin: 1.2em 0; padding: 10px 16px; border-left: 4px solid #f59e0b; background: #fffbeb; border-radius: 0 6px 6px 0; }}
.callout-title {{ font-weight: 700; color: #b45309; margin-bottom: 4px; }}
mark.obs-hl {{ background: rgba(245, 197, 66, 0.45); padding: 1px 3px; border-radius: 2px; }}
a {{ color: #b45309; }}
code {{ background: #f3f4f6; padding: 2px 5px; border-radius: 4px; font-family: Consolas, monospace; font-size: 0.9em; }}
pre {{ background: #f6f8fa; border: 1px solid #e5e7eb; border-radius: 6px; padding: 12px 14px; overflow-x: auto; }}
pre code {{ background: transparent; padding: 0; font-size: 0.88em; }}
</style>
</head>
<body>
{yaml_html}
{body_html}
</body>
</html>"""
