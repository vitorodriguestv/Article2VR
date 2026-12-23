from __future__ import annotations
import gzip
import hashlib
import http.cookiejar
import json
import math
import re
from dataclasses import dataclass, field, asdict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from Article2VR.core.cookie_blocker import strip_cookie_and_junk_from_soup
from Article2VR.core.paths import PAGES_CACHE_DIR, append_log

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid", "ref", "ref_src",
    "ref_url", "s", "si", "igsh", "igshid", "_hsenc", "_hsmi", "oly_anon_id",
    "oly_enc_id", "vero_id", "wickedid", "yclid",
}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,pt;q=0.8",
}


@dataclass
class ArticleData:
    url: str
    canonical_url: str
    domain: str
    title: str
    author: str = ""
    site_name: str = ""
    published: str = ""
    cover_image: str = ""
    reader_html: str = ""
    full_html: str = ""
    engine_used: str = "trafilatura"
    word_count: int = 0
    reading_time: int = 1
    cookies_blocked: int = 0
    junk_blocked: int = 0
    images_found: int = 0
    fetched_at: str = ""
    snapshot_file: str = ""
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ArticleData":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**valid)


def clean_url(url: str, strip_tracking: bool = True) -> str:
    url = url.strip()
    if not url:
        return ""
    if not re.match(r"^https?://", url, re.IGNORECASE):
        url = "https://" + url
    if not strip_tracking:
        return url
    try:
        parsed = urlparse(url)
        q = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True) if k.lower() not in TRACKING_PARAMS]
        cleaned = parsed._replace(query=urlencode(q, doseq=True), fragment="")
        return urlunparse(cleaned)
    except Exception:
        return url


def extract_domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.rsplit("@", 1)[-1].lower()  # never the "user:password@" part
        if host.startswith("www."):
            host = host[4:]
        return host
    except Exception:
        return ""


def extract_url_slug(url: str) -> str:
    """Extracts the original weblink slug (last meaningful path segment) for filename option."""
    try:
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p.strip()]
        if parts:
            slug = parts[-1]
            slug = re.sub(r"\.(html?|php|aspx?|jsp)$", "", slug, flags=re.IGNORECASE)
            slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", slug).strip("-._")
            if slug:
                return slug[:120]
        dom = extract_domain(url).replace(".", "-")
        return dom or "article"
    except Exception:
        return "article"


def load_cookies_for_request(browser: str = "none", cookies_file: str = "", domain: str = ""):
    jar = None
    if cookies_file and Path(cookies_file).is_file():
        try:
            mj = http.cookiejar.MozillaCookieJar(cookies_file)
            mj.load(ignore_discard=True, ignore_expires=True)
            return mj
        except Exception as exc:
            append_log(f"[Cookies] Failed to load cookies.txt: {exc}")

    browser = (browser or "none").lower().strip()
    if browser == "none":
        return None
    try:
        import browser_cookie3
        loader = getattr(browser_cookie3, browser, None)
        if loader:
            jar = loader(domain_name=domain) if domain else loader()
            return jar
    except Exception as exc:
        append_log(f"[Cookies] Could not read {browser} cookies: {exc}")
    return None


def _normalize_pictures_and_graphics(soup: BeautifulSoup, base_url: str) -> None:
    """Converts <graphic> (trafilatura) and <picture><source srcset> into standard <img src> tags."""
    for g in soup.find_all("graphic"):
        g.name = "img"
    for pic in soup.find_all("picture"):
        img = pic.find("img")
        if img:
            src = (img.get("src") or img.get("data-src") or "").strip()
            if not src or src.startswith("data:image/svg"):
                for src_tag in pic.find_all("source"):
                    ss = src_tag.get("srcset") or src_tag.get("data-srcset") or ""
                    if ss:
                        first = str(ss).split(",")[0].strip().split(" ")[0]
                        if first:
                            img["src"] = urljoin(base_url, first)
                            break
            pic.replace_with(img)


def _fix_lazy_and_relative_urls(soup: BeautifulSoup, base_url: str) -> int:
    _normalize_pictures_and_graphics(soup, base_url)
    img_count = 0
    for img in soup.find_all("img"):
        src = (
            img.get("src")
            or img.get("data-src")
            or img.get("data-lazy-src")
            or img.get("data-original")
            or img.get("data-url")
        )
        if (not src or str(src).startswith("data:image/svg")) and img.get("srcset"):
            first = str(img.get("srcset")).split(",")[0].strip().split(" ")[0]
            if first:
                src = first
        if src:
            img["src"] = urljoin(base_url, str(src).strip())
            img_count += 1
        for attr in ("srcset", "data-srcset", "loading"):
            if attr in img.attrs:
                del img.attrs[attr]

    for a in soup.find_all("a", href=True):
        href = str(a["href"]).strip()
        if href and not href.startswith(("#", "mailto:", "javascript:")):
            a["href"] = urljoin(base_url, href)
    return img_count


def _extract_meta(soup: BeautifulSoup, url: str) -> dict[str, str]:
    def _meta(*names: str) -> str:
        for n in names:
            tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
            if tag and tag.get("content"):
                return str(tag["content"]).strip()
        return ""

    title = _meta("og:title", "twitter:title")
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    author = _meta("author", "article:author", "parsely-author", "twitter:creator")
    site_name = _meta("og:site_name", "application-name")
    published = _meta("article:published_time", "og:published_time", "pubdate", "date", "DC.date.issued")
    cover = _meta("og:image", "twitter:image")
    if cover:
        cover = urljoin(url, cover)
    canonical_tag = soup.find("link", rel="canonical")
    canonical = urljoin(url, canonical_tag["href"].strip()) if canonical_tag and canonical_tag.get("href") else url

    return {
        "title": title,
        "author": author,
        "site_name": site_name,
        "published": published[:10] if len(published) >= 10 else published,
        "cover_image": cover,
        "canonical_url": canonical,
    }


def _sanitize_full_page_html(raw_html: str, base_url: str, block_cookies: bool, block_junk: bool, site_selectors: list[str]) -> tuple[str, int, int]:
    soup = BeautifulSoup(raw_html, "lxml")
    for tag in soup.find_all(["script", "noscript", "iframe", "object", "embed"]):
        tag.decompose()
    c_blk, j_blk = strip_cookie_and_junk_from_soup(
        soup,
        block_cookies=block_cookies,
        block_junk=block_junk,
        extra_selectors=site_selectors,
    )
    _fix_lazy_and_relative_urls(soup, base_url)
    body = soup.body if soup.body else soup
    # Keep inner HTML of body so our reader shell controls fonts/theme cleanly while preserving full structure
    inner = "".join(str(c) for c in body.contents)
    return inner, c_blk, j_blk


def _extract_reader_html(raw_html: str, url: str) -> tuple[str, str, dict[str, str]]:
    """3-stage extraction: trafilatura -> readability-lxml -> BeautifulSoup fallback."""
    extra_meta: dict[str, str] = {}
    # Stage 1: trafilatura
    # trafilatura 2.x: bare_extraction() returns a Document whose body is an lxml
    # element, not HTML text, and gives metadata only with with_metadata=True.
    # So the metadata comes from bare_extraction() and the HTML from extract().
    try:
        import trafilatura
        opts = dict(
            include_images=True,
            include_links=True,
            include_tables=True,
            include_formatting=True,
            favor_recall=True,
        )
        try:
            doc = trafilatura.bare_extraction(raw_html, url=url, with_metadata=True, **opts)
        except TypeError:  # trafilatura 1.x has no with_metadata and always returns it
            doc = trafilatura.bare_extraction(raw_html, url=url, **opts)
        if doc is not None:
            d = doc if isinstance(doc, dict) else doc.as_dict()
            extra_meta = {
                "title": str(d.get("title") or ""),
                "author": str(d.get("author") or ""),
                "site_name": str(d.get("sitename") or ""),
                "published": str(d.get("date") or ""),
                "cover_image": str(d.get("image") or ""),
            }
        body_html = trafilatura.extract(raw_html, url=url, output_format="html", **opts) or ""
        if body_html and len(BeautifulSoup(body_html, "lxml").get_text(strip=True)) > 180:
            return body_html, "trafilatura", extra_meta
    except Exception as exc:
        append_log(f"[Extractor] trafilatura fallback triggered: {exc}")

    # Stage 2: readability-lxml
    try:
        from readability import Document
        doc = Document(raw_html)
        summary_html = doc.summary(html_partial=True)
        if summary_html and len(BeautifulSoup(summary_html, "lxml").get_text(strip=True)) > 120:
            if not extra_meta.get("title"):
                extra_meta["title"] = doc.short_title() or ""
            return summary_html, "readability-lxml", extra_meta
    except Exception as exc:
        append_log(f"[Extractor] readability-lxml fallback triggered: {exc}")

    # Stage 3: BeautifulSoup semantic fallback
    soup = BeautifulSoup(raw_html, "lxml")
    for t in soup.find_all(["script", "style", "nav", "footer", "header", "aside", "noscript", "iframe"]):
        t.decompose()
    container = soup.find("article") or soup.find("main") or soup.body or soup
    return str(container), "beautifulsoup-fallback", extra_meta


def save_snapshot(article: ArticleData) -> str:
    PAGES_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(article.url.encode("utf-8")).hexdigest()[:16]
    fname = f"{digest}.json.gz"
    article.snapshot_file = fname
    fpath = PAGES_CACHE_DIR / fname
    try:
        with gzip.open(fpath, "wt", encoding="utf-8") as gz:
            json.dump(article.to_dict(), gz, ensure_ascii=False)
    except Exception as exc:
        append_log(f"[Snapshot] Save error: {exc}")
    return fname


def load_snapshot(snapshot_file: str) -> ArticleData | None:
    if not snapshot_file:
        return None
    fpath = PAGES_CACHE_DIR / snapshot_file
    if not fpath.exists():
        return None
    try:
        with gzip.open(fpath, "rt", encoding="utf-8") as gz:
            data = json.load(gz)
        return ArticleData.from_dict(data)
    except Exception as exc:
        append_log(f"[Snapshot] Load error: {exc}")
        return None


def fetch_and_extract_article(
    raw_url: str,
    settings: dict[str, Any],
    site_selectors: list[str] | None = None,
    cancel_check=None,
) -> ArticleData:
    url = clean_url(raw_url, strip_tracking=bool(settings.get("strip_tracking_params", True)))
    domain = extract_domain(url)
    warnings: list[str] = []

    cookies = load_cookies_for_request(
        browser=str(settings.get("browser_cookies", "none")),
        cookies_file=str(settings.get("cookies_file", "")),
        domain=domain,
    )

    if cancel_check and cancel_check():
        raise InterruptedError("Fetch cancelled")

    resp = requests.get(url, headers=DEFAULT_HEADERS, cookies=cookies, timeout=25, allow_redirects=True)
    resp.raise_for_status()
    if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
        resp.encoding = resp.apparent_encoding or "utf-8"
    raw_html = resp.text
    final_url = clean_url(resp.url, strip_tracking=bool(settings.get("strip_tracking_params", True)))
    domain = extract_domain(final_url)

    if cancel_check and cancel_check():
        raise InterruptedError("Fetch cancelled")

    block_cookies = bool(settings.get("cookie_blocker_enabled", True))
    block_junk = bool(settings.get("junk_blocker_enabled", True))
    extra_sels = list(site_selectors or [])

    # Extract page metadata
    meta_soup = BeautifulSoup(raw_html, "lxml")
    meta = _extract_meta(meta_soup, final_url)

    # Full page sanitized HTML
    full_html, c_blk_full, j_blk_full = _sanitize_full_page_html(
        raw_html, final_url, block_cookies, block_junk, extra_sels
    )

    # Reader Mode 3-stage extraction
    pre_soup = BeautifulSoup(raw_html, "lxml")
    _fix_lazy_and_relative_urls(pre_soup, final_url)
    pre_html = str(pre_soup)
    reader_raw, engine_used, engine_meta = _extract_reader_html(pre_html, final_url)
    reader_soup = BeautifulSoup(reader_raw, "lxml")
    c_blk_r, j_blk_r = strip_cookie_and_junk_from_soup(
        reader_soup,
        block_cookies=block_cookies,
        block_junk=block_junk,
        extra_selectors=extra_sels,
    )
    images_found = _fix_lazy_and_relative_urls(reader_soup, final_url)

    # Remove duplicate H1 if it repeats title at the very top of reader body
    title = (engine_meta.get("title") or meta.get("title") or domain or "Untitled Article").strip()
    first_h1 = reader_soup.find("h1")
    if first_h1 and first_h1.get_text(strip=True).lower() == title.lower():
        first_h1.decompose()

    reader_clean_html = "".join(str(c) for c in (reader_soup.body.contents if reader_soup.body else reader_soup.contents))

    # Word count & reading time
    plain_text = reader_soup.get_text(" ", strip=True)
    words = len(re.findall(r"\b\w+\b", plain_text))
    reading_time = max(1, math.ceil(words / 225)) if words else 1

    if words < 60:
        warnings.append("Extracted text is very short (< 60 words). The site may require Browser Cookies or Full Page Mode.")

    article = ArticleData(
        url=final_url,
        canonical_url=meta.get("canonical_url") or final_url,
        domain=domain,
        title=title,
        author=(engine_meta.get("author") or meta.get("author") or "").strip(),
        site_name=(engine_meta.get("site_name") or meta.get("site_name") or domain.upper()).strip(),
        published=(engine_meta.get("published") or meta.get("published") or "").strip(),
        cover_image=(meta.get("cover_image") or engine_meta.get("cover_image") or "").strip(),
        reader_html=reader_clean_html,
        full_html=full_html,
        engine_used=engine_used,
        word_count=words,
        reading_time=reading_time,
        cookies_blocked=max(c_blk_full, c_blk_r),
        junk_blocked=max(j_blk_full, j_blk_r),
        images_found=images_found,
        fetched_at=datetime.now().strftime("%d-%m-%y %H:%M"),
        warnings=warnings,
    )
    save_snapshot(article)
    return article


def extract_article_from_html(
    raw_html: str,
    final_url: str,
    settings: dict[str, Any],
    site_selectors: list[str] | None = None,
) -> ArticleData:
    """Extracts ArticleData from already-rendered HTML (e.g. live Chromium DOM after login or Element Zapping)."""
    url = clean_url(final_url, strip_tracking=bool(settings.get("strip_tracking_params", True)))
    domain = extract_domain(url)
    warnings: list[str] = []

    block_cookies = bool(settings.get("cookie_blocker_enabled", True))
    block_junk = bool(settings.get("junk_blocker_enabled", True))
    extra_sels = list(site_selectors or [])

    meta_soup = BeautifulSoup(raw_html, "lxml")
    meta = _extract_meta(meta_soup, url)

    full_html, c_blk_full, j_blk_full = _sanitize_full_page_html(
        raw_html, url, block_cookies, block_junk, extra_sels
    )

    pre_soup = BeautifulSoup(raw_html, "lxml")
    _fix_lazy_and_relative_urls(pre_soup, url)
    pre_html = str(pre_soup)
    reader_raw, engine_used, engine_meta = _extract_reader_html(pre_html, url)
    reader_soup = BeautifulSoup(reader_raw, "lxml")
    c_blk_r, j_blk_r = strip_cookie_and_junk_from_soup(
        reader_soup,
        block_cookies=block_cookies,
        block_junk=block_junk,
        extra_selectors=extra_sels,
    )
    images_found = _fix_lazy_and_relative_urls(reader_soup, url)

    title = (engine_meta.get("title") or meta.get("title") or domain or "Untitled Article").strip()
    first_h1 = reader_soup.find("h1")
    if first_h1 and first_h1.get_text(strip=True).lower() == title.lower():
        first_h1.decompose()

    reader_clean_html = "".join(str(c) for c in (reader_soup.body.contents if reader_soup.body else reader_soup.contents))
    plain_text = reader_soup.get_text(" ", strip=True)
    words = len(re.findall(r"\b\w+\b", plain_text))
    reading_time = max(1, math.ceil(words / 225)) if words else 1

    if words < 60:
        warnings.append("Extracted text is short (< 60 words). If this is a paid article, sign in directly inside Article Preview.")

    article = ArticleData(
        url=url,
        canonical_url=meta.get("canonical_url") or url,
        domain=domain,
        title=title,
        author=(engine_meta.get("author") or meta.get("author") or "").strip(),
        site_name=(engine_meta.get("site_name") or meta.get("site_name") or domain.upper()).strip(),
        published=(engine_meta.get("published") or meta.get("published") or "").strip(),
        cover_image=(meta.get("cover_image") or engine_meta.get("cover_image") or "").strip(),
        reader_html=reader_clean_html,
        full_html=full_html,
        engine_used=f"chromium + {engine_used}",
        word_count=words,
        reading_time=reading_time,
        cookies_blocked=max(c_blk_full, c_blk_r),
        junk_blocked=max(j_blk_full, j_blk_r),
        images_found=images_found,
        fetched_at=datetime.now().strftime("%d-%m-%y %H:%M"),
        warnings=warnings,
    )
    save_snapshot(article)
    return article
