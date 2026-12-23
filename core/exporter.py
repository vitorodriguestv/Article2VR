from __future__ import annotations
import hashlib
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify as md_convert
from PIL import Image

from Article2VR.core.fetcher import ArticleData, DEFAULT_HEADERS, extract_url_slug
from Article2VR.core.paths import append_log

INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
# Windows keeps these names for devices, also with an extension ("NUL.md" is thrown away).
RESERVED_WIN_NAMES = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])\s*(\.|$)", re.I)


def sanitize_filename(name: str, max_len: int = 120) -> str:
    cleaned = INVALID_WIN_CHARS.sub("", name or "").strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "Untitled Article"
    cleaned = cleaned[:max_len].strip(" .") or "Untitled Article"
    return f"_{cleaned}" if RESERVED_WIN_NAMES.match(cleaned) else cleaned


def make_slug(text: str, max_len: int = 64) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "article").lower()).strip("-")
    s = s[:max_len].strip("-") or "article"
    return f"{s}-article" if RESERVED_WIN_NAMES.match(s) else s


def attachments_slug(note_stem: str) -> str:
    """The pictures folder of one note. The short code comes from the note's own name, so two notes never share a folder,
    also when the titles are the same or have no Latin letters."""
    code = hashlib.sha256(note_stem.lower().encode("utf-8")).hexdigest()[:6]
    return f"{make_slug(note_stem, 56)}-{code}"


def build_base_filename(article: ArticleData, settings: dict[str, Any]) -> str:
    mode = settings.get("filename_mode", "template")
    if mode == "url_slug":
        return sanitize_filename(extract_url_slug(article.url))

    template = str(settings.get("filename_template", "{title} - {domain} - {date}"))
    date_str = datetime.now().strftime("%d-%m-%y")
    tokens = {
        "title": sanitize_filename(article.title, 85),
        "domain": sanitize_filename(article.domain, 40),
        "author": sanitize_filename(article.author or "Unknown", 40),
        "date": date_str,
        "slug": extract_url_slug(article.url),
    }
    try:
        rendered = template.format(**tokens)
    except Exception:
        rendered = f"{tokens['title']} - {tokens['domain']} - {date_str}"
    return sanitize_filename(rendered, 130)


def resolve_output_path(output_dir: Path, base_name: str, ext: str, overwrite_policy: str = "suffix") -> Path | None:
    output_dir.mkdir(parents=True, exist_ok=True)
    ext = ext if ext.startswith(".") else f".{ext}"
    candidate = output_dir / f"{base_name}{ext}"
    if not candidate.exists():
        return candidate
    if overwrite_policy == "overwrite":
        return candidate
    if overwrite_policy == "skip":
        return None
    idx = 1
    while True:
        alt = output_dir / f"{base_name} ({idx}){ext}"
        if not alt.exists():
            return alt
        idx += 1


def _download_and_save_image(
    img_url: str,
    dest_dir: Path,
    stem: str,
    optimize: bool = True,
    img_format: str = "webp",
    quality: int = 85,
    max_width: int = 1600,
) -> Path | None:
    try:
        r = requests.get(img_url, headers=DEFAULT_HEADERS, timeout=18)
        r.raise_for_status()
        raw = r.content
        if len(raw) < 256:
            return None
        dest_dir.mkdir(parents=True, exist_ok=True)

        if not optimize or img_format == "original":
            path_ext = Path(urlparse(img_url).path).suffix.lower()
            if path_ext not in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg"):
                path_ext = ".jpg"
            out = dest_dir / f"{stem}{path_ext}"
            out.write_bytes(raw)
            return out

        im = Image.open(io.BytesIO(raw))
        if im.width > max_width and max_width > 0:
            ratio = max_width / float(im.width)
            im = im.resize((max_width, max(1, int(im.height * ratio))), Image.Resampling.LANCZOS)

        if img_format == "jpg":
            if im.mode in ("RGBA", "P"):
                im = im.convert("RGB")
            out = dest_dir / f"{stem}.jpg"
            im.save(out, format="JPEG", quality=int(quality), optimize=True)
            return out
        else:
            if im.mode == "P":
                im = im.convert("RGBA")
            out = dest_dir / f"{stem}.webp"
            im.save(out, format="WEBP", quality=int(quality))
            return out
    except Exception as exc:
        append_log(f"[Image] Failed {img_url}: {exc}")
        return None


def html_to_markdown(
    article: ArticleData,
    post_zapped_html: str,
    settings: dict[str, Any],
    flavor: str = "obsidian",
    output_dir: Path | None = None,
    download_assets: bool = False,
    note_stem: str = "",
    cancel_check=None,
) -> tuple[str, dict[str, Any]]:
    """Converts live post-zapped DOM HTML into Obsidian or Standard Markdown.
    Returns (markdown_text, stats_dict).
    """
    soup = BeautifulSoup(post_zapped_html or article.reader_html, "lxml")

    # Collect inline highlights (<mark class="a2vr-hl">)
    highlights: list[str] = []
    for mark in soup.find_all("mark"):
        txt = mark.get_text(" ", strip=True)
        if txt:
            highlights.append(txt)
            # Replace with sentinel so markdownify doesn't escape ==
            mark.replace_with(f"A2VRHLSTART{txt}A2VRHLEND")

    slug = attachments_slug(note_stem or article.title)
    placeholders: dict[str, str] = {}
    img_downloaded = 0
    img_failed = 0
    cover_local_rel = ""

    if download_assets and output_dir and settings.get("download_images", True):
        att_dir = output_dir / "attachments" / slug
        opt = bool(settings.get("optimize_images", True))
        fmt = str(settings.get("image_format", "webp"))
        qual = int(settings.get("image_quality", 85))
        max_w = int(settings.get("image_max_width", 1600))

        # Download cover image if present
        if article.cover_image:
            cpath = _download_and_save_image(article.cover_image, att_dir, "cover", opt, fmt, qual, max_w)
            if cpath:
                cover_local_rel = f"attachments/{slug}/{cpath.name}"
                img_downloaded += 1

        # Download body images
        for idx, img in enumerate(soup.find_all("img"), start=1):
            if cancel_check and cancel_check():
                raise InterruptedError("Export cancelled")
            src = (img.get("src") or "").strip()
            if not src or src.startswith("data:"):
                continue
            saved = _download_and_save_image(src, att_dir, f"img_{idx:02d}", opt, fmt, qual, max_w)
            if saved:
                rel = f"attachments/{slug}/{saved.name}"
                if flavor == "obsidian":
                    # Letters and digits only: the converter would write "img_01" as "img\\_01".
                    token = f"A2VRIMG{idx}END"
                    placeholders[token] = rel
                    img.replace_with(f"\n\n{token}\n\n")
                else:
                    img["src"] = rel
                img_downloaded += 1
            else:
                img_failed += 1

    # Convert HTML to Markdown
    body_md = md_convert(
        str(soup),
        heading_style="ATX",
        bullets="-",
        strip=["script", "style"],
    )

    # Restore Obsidian highlights and image wikilinks
    body_md = body_md.replace("A2VRHLSTART", "==").replace("A2VRHLEND", "==")
    body_md = re.sub(
        r"A2VRIMG\d+END", lambda m: f"![[{placeholders[m.group(0)]}]]" if m.group(0) in placeholders else m.group(0), body_md
    )
    body_md = re.sub(r"\n{3,}", "\n\n", body_md).strip()

    parts: list[str] = []

    # YAML Frontmatter
    if settings.get("include_frontmatter", True):
        tags_raw = str(settings.get("default_tags", "article, article2vr"))
        tags_list = [t.strip() for t in tags_raw.split(",") if t.strip()]
        yaml_lines = [
            "---",
            f'title: "{article.title.replace(chr(34), chr(39))}"',
        ]
        if article.author:
            yaml_lines.append(f'author: "{article.author.replace(chr(34), chr(39))}"')
        if article.site_name:
            yaml_lines.append(f'site_name: "{article.site_name.replace(chr(34), chr(39))}"')
        if article.published:
            yaml_lines.append(f'published: "{article.published}"')
        yaml_lines.extend([
            f'url: "{article.url}"',
            f'clipped_at: "{datetime.now().strftime("%d-%m-%y %H:%M")}"',
            f"reading_time: {article.reading_time}",
        ])
        if cover_local_rel:
            yaml_lines.append(f'cover: "{cover_local_rel}"')
        elif article.cover_image:
            yaml_lines.append(f'cover: "{article.cover_image}"')
        if tags_list:
            yaml_lines.append("tags: [" + ", ".join(tags_list) + "]")
        extra = str(settings.get("extra_yaml", "")).strip()
        if extra:
            yaml_lines.extend(extra.splitlines())
        yaml_lines.append("---")
        parts.append("\n".join(yaml_lines))

    # Title & Cover
    parts.append(f"# {article.title}")
    if flavor == "obsidian" and cover_local_rel:
        parts.append(f"![[{cover_local_rel}]]")
    elif article.cover_image and article.cover_image not in body_md:
        parts.append(f"![Cover]({article.cover_image})")

    # Key Takeaways callout from inline highlights
    if highlights and settings.get("include_key_takeaways", True):
        callout = ["> [!quote] Key Takeaways"]
        for h in highlights:
            callout.append(f"> - {h}")
        parts.append("\n".join(callout))

    parts.append(body_md)
    full_md = "\n\n".join(p for p in parts if p.strip()) + "\n"

    stats = {
        "images_downloaded": img_downloaded,
        "images_failed": img_failed,
        "highlights_count": len(highlights),
        "flavor": flavor,
    }
    return full_md, stats


def export_markdown_file(
    article: ArticleData,
    post_zapped_html: str,
    settings: dict[str, Any],
    flavor: str = "obsidian",
    cancel_check=None,
) -> tuple[Path | None, str, dict[str, Any]]:
    out_dir = Path(settings.get("output_dir", "."))
    base_name = build_base_filename(article, settings)
    policy = str(settings.get("overwrite_policy", "suffix"))
    target = resolve_output_path(out_dir, base_name, ".md", policy)
    if target is None:
        return None, "", {"skipped": True}

    md_text, stats = html_to_markdown(
        article=article,
        post_zapped_html=post_zapped_html,
        settings=settings,
        flavor=flavor,
        output_dir=out_dir,
        download_assets=True,
        note_stem=target.stem,
        cancel_check=cancel_check,
    )
    if cancel_check and cancel_check():
        raise InterruptedError("Export cancelled")
    target.write_text(md_text, encoding="utf-8")
    return target, md_text, stats


def build_extraction_report(
    article: ArticleData,
    zapped_count: int = 0,
    highlights_count: int = 0,
    export_stats: dict[str, Any] | None = None,
) -> str:
    lines = [
        "Article2VR Extraction Report",
        f"{'=' * 48}",
        f"Title           : {article.title}",
        f"Domain          : {article.domain}",
        f"Source URL      : {article.url}",
        f"Canonical URL   : {article.canonical_url}",
        f"Author          : {article.author or '—'}",
        f"Published       : {article.published or '—'}",
        f"Fetched At      : {article.fetched_at}",
        "",
        "Pipeline Diagnostics",
        f"{'-' * 48}",
        f"Extraction Engine : {article.engine_used}",
        f"Word Count        : {article.word_count:,} words (~{article.reading_time} min read)",
        f"Images Detected   : {article.images_found}",
        f"Cookie Banners Blk: {article.cookies_blocked}",
        f"Junk / Site Rules : {article.junk_blocked}",
        f"Elements Zapped   : {zapped_count}",
        f"Inline Highlights : {highlights_count}",
    ]
    if export_stats:
        lines.extend([
            "",
            "Last Export Summary",
            f"{'-' * 48}",
            f"Flavor            : {export_stats.get('flavor', '—')}",
            f"Images Downloaded : {export_stats.get('images_downloaded', 0)}",
            f"Images Failed     : {export_stats.get('images_failed', 0)}",
        ])
    if article.warnings:
        lines.extend(["", "Warnings", "-" * 48])
        for w in article.warnings:
            lines.append(f"  [!] {w}")
    return "\n".join(lines)
