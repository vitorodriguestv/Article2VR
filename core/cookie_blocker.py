from __future__ import annotations
import re
from bs4 import BeautifulSoup, Tag
from Article2VR.core import errlog

# Comprehensive CSS selectors for Cookie Consent / GDPR / CMP banners & overlays
COOKIE_CONSENT_SELECTORS: list[str] = [
    "#onetrust-consent-sdk", "#onetrust-banner-sdk", ".onetrust-pc-dark-filter",
    "#CybotCookiebotDialog", "#CybotCookiebotDialogBodyUnderlay",
    "#didomi-host", "#didomi-popup", ".didomi-popup-backdrop",
    "#qc-cmp2-container", ".qc-cmp2-container",
    "#truste-consent-track", ".truste_overlay", ".truste_box_overlay",
    "#sp_message_container", "[id^='sp_message_container_']",
    "#usercentrics-root", "#cmpbox", "#cmpbox2", "#cmpwrapper",
    ".osano-cm-window", ".cc-window", ".cc-banner", ".cc-overlay",
    "#cookie-law-info-bar", "#cookie-notice", "#cookie-banner", "#cookie-consent",
    "#cookieBanner", "#cookieConsent", "#cookies-banner", "#gdpr-banner",
    ".cookie-banner", ".cookie-consent", ".cookie-notice", ".cookie-popup",
    ".cookie-modal", ".cookie-overlay", ".cookie-bar", ".cookies-popup",
    ".gdpr-banner", ".gdpr-modal", ".gdpr-popup", ".consent-banner",
    ".consent-modal", ".consent-overlay", ".privacy-banner", ".cmp-container",
    "[aria-label*='cookie' i]", "[aria-label*='consent' i]",
    "[data-testid*='cookie' i]", "[data-testid*='consent' i]",
    "div[class*='CookieBanner' i]", "div[class*='cookie-consent' i]",
    "div[id*='cookie-consent' i]", "section[class*='cookie' i]",
    ".fc-consent-root", ".fc-dialog-overlay", ".evidon-banner",
    ".klaro", "#borlabs-cookie-box", "#cmplz-cookiebanner-container",
    ".cky-consent-container", ".cky-overlay", "#moove_gdpr_cookie_info_bar",
    "#iubenda-cs-banner", ".iubenda-cs-container",
]

# Common newsletter popups, social share bars, and related-article junk blocks
JUNK_ELEMENT_SELECTORS: list[str] = [
    ".newsletter-popup", ".newsletter-modal", ".subscribe-modal", ".signup-modal",
    ".paywall-overlay", ".regwall-overlay",
    ".piano-offer", "#piano-inline", ".metered-paywall",
    ".social-share", ".share-buttons", ".share-bar", ".sharing-links",
    ".related-posts", ".related-articles", ".recommended-stories", ".read-more-box",
    ".floating-bar", ".sticky-footer-ad", ".ad-container", ".advertisement",
    "[data-ad-slot]", "ins.adsbygoogle", ".taboola", "#taboola-below-article-thumbnails",
    ".outbrain", ".OUTBRAIN", ".mgid", ".comments-section", "#disqus_thread",
]

COOKIE_TEXT_PATTERN = re.compile(
    r"(we use cookies|this website uses cookies|accept all cookies|manage cookie preferences|"
    r"cookie settings|your privacy choices|consent to cookies|utilizamos cookies|aceitar todos os cookies|"
    r"política de cookies|usamos cookies|aceptar todas las cookies)",
    re.IGNORECASE,
)


def strip_cookie_and_junk_from_soup(
    soup: BeautifulSoup,
    block_cookies: bool = True,
    block_junk: bool = True,
    extra_selectors: list[str] | None = None,
) -> tuple[int, int]:
    """Removes cookie consent banners, popups, and optional junk/site rules from a BeautifulSoup tree.
    Returns (cookies_removed, junk_or_rules_removed).
    """
    cookies_removed = 0
    junk_removed = 0

    if block_cookies:
        for sel in COOKIE_CONSENT_SELECTORS:
            try:
                for el in soup.select(sel):
                    el.decompose()
                    cookies_removed += 1
            except Exception as _e:
                errlog.log("core/cookie_blocker.py:strip_cookie_and_junk_from_soup", _e)

        # Heuristic text scan on fixed/overlay/dialog/aside containers
        for el in list(soup.find_all(["div", "section", "aside", "dialog", "form"])):
            if not isinstance(el, Tag) or el.attrs is None:
                continue
            role = (el.get("role") or "").lower()
            ident = " ".join(
                [str(el.get("id") or "")] + [str(c) for c in (el.get("class") or [])]
            ).lower()
            if role in ("dialog", "alertdialog") or any(
                k in ident for k in ("cookie", "consent", "gdpr", "privacy-popup", "cmp-", "onetrust", "didomi")
            ):
                txt = el.get_text(" ", strip=True)
                if len(txt) < 1600 and COOKIE_TEXT_PATTERN.search(txt):
                    el.decompose()
                    cookies_removed += 1

    if block_junk:
        for sel in JUNK_ELEMENT_SELECTORS:
            try:
                for el in soup.select(sel):
                    el.decompose()
                    junk_removed += 1
            except Exception as _e:
                errlog.log("core/cookie_blocker.py:strip_cookie_and_junk_from_soup", _e)

    if extra_selectors:
        for sel in extra_selectors:
            try:
                for el in soup.select(sel):
                    el.decompose()
                    junk_removed += 1
            except Exception as _e:
                errlog.log("core/cookie_blocker.py:strip_cookie_and_junk_from_soup", _e)

    return cookies_removed, junk_removed


def build_blocker_css(
    block_cookies: bool = True,
    block_junk: bool = True,
    site_selectors: list[str] | None = None,
) -> str:
    rules: list[str] = []
    base_sels: list[str] = []
    if block_cookies:
        base_sels.extend(COOKIE_CONSENT_SELECTORS)
    if block_junk:
        base_sels.extend(JUNK_ELEMENT_SELECTORS)
    if base_sels:
        joined = ",\n".join(base_sels)
        rules.append(
            f"{joined} {{\n"
            f"  display: none !important;\n"
            f"  visibility: hidden !important;\n"
            f"  opacity: 0 !important;\n"
            f"  pointer-events: none !important;\n"
            f"}}\n"
        )
    # Emit each saved site rule individually so one invalid selector never breaks the rest
    for sel in (site_selectors or []):
        s = (sel or "").strip()
        if s:
            rules.append(
                f"{s} {{ display: none !important; visibility: hidden !important; pointer-events: none !important; }}\n"
            )
    if not rules:
        return ""
    rules.append("html, body { overflow: auto !important; position: static !important; }\n")
    return "".join(rules)


# Network-level blocklist for Cookie Consent (CMP) scripts & Ad Networks (blocks popups & ads BEFORE they load)
BLOCKED_CMP_DOMAINS: tuple[str, ...] = (
    "cookielaw.org",
    "onetrust.com",
    "cookiebot.com",
    "consent.cookiebot.com",
    "privacy-center.org",
    "didomi.io",
    "sdk.privacy-center.org",
    "quantcast.mgr.consensu.org",
    "cmp.quantcast.com",
    "choice.quantcast.com",
    "trustarc.com",
    "truste.com",
    "sourcepoint.mgr.consensu.org",
    "cdn.privacy-mgmt.com",
    "usercentrics.eu",
    "consentmanager.net",
    "iubenda.com",
    "osano.com",
    "fundingchoicesmessages.google.com",
    "consent.google.com",
    "cmp.inmobi.com",
    "sibbo.net",
)

BLOCKED_AD_DOMAINS: tuple[str, ...] = (
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "adservice.google.com",
    "pagead2.googlesyndication.com",
    "securepubads.g.doubleclick.net",
    "tpc.googlesyndication.com",
    "taboola.com",
    "outbrain.com",
    "criteo.com",
    "criteo.net",
    "pubmatic.com",
    "rubiconproject.com",
    "openx.net",
    "adnxs.com",
    "amazon-adsystem.com",
    "teads.tv",
    "smartadserver.com",
    "adsafeprotected.com",
    "moatads.com",
    "mgid.com",
    "zedo.com",
    "adform.net",
    "casalemedia.com",
    "sharethrough.com",
    "33across.com",
    "indexww.com",
    "yieldmo.com",
    "richaudience.com",
    "seedtag.com",
)


def should_block_network_host(host: str, block_cookies: bool = True, block_ads: bool = True) -> bool:
    h = (host or "").lower().strip()
    if not h:
        return False
    if block_cookies:
        for dom in BLOCKED_CMP_DOMAINS:
            if h == dom or h.endswith("." + dom):
                return True
    if block_ads:
        for dom in BLOCKED_AD_DOMAINS:
            if h == dom or h.endswith("." + dom):
                return True
    return False
