"""
Browser + crawl-politeness utilities.

PUBLIC RELEASE NOTE
-------------------
This is the de-fanged public version of the crawler's browser layer. The
original research tool included additional anti-detection layers (browser
fingerprint randomization, residential-proxy rotation, behavioral timing,
CAPTCHA OCR). Those evasion layers are intentionally NOT included here.

This public version is a *polite* crawler: a standard Chromium browser with
an honest, self-identifying User-Agent; it throttles between requests,
respects robots.txt (see ``robots.py``), and DETECTS CAPTCHAs in order to
back off — it does not attempt to solve or bypass them. The module and
function names are retained for API compatibility with the rest of the engine.
"""
from __future__ import annotations

import asyncio
import random
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from playwright.async_api import (
    async_playwright,
    Browser,
    BrowserContext,
    Page,
    Route,
)

# Honest, self-identifying User-Agent — the opposite of evasion.
USER_AGENT = (
    "Mozilla/5.0 (compatible; MarketIntelCrawler/1.0; "
    "+https://github.com/jaceryan5150/market-intelligence-crawler)"
)
DEFAULT_VIEWPORT = {"width": 1366, "height": 768}


@asynccontextmanager
async def stealth_browser(
    headless: bool = True,
    timezone: str | None = None,
    proxy: str | None = None,
    intercept_apis: bool = False,
) -> AsyncGenerator[tuple[Browser, BrowserContext, Page], None]:
    """
    Yield a standard ``(browser, context, page)`` tuple.

    Polite-crawler defaults: a normal Chromium instance with an honest,
    self-identifying User-Agent. No automation-hiding flags, no fingerprint
    randomization, no geolocation spoofing.

    Args:
        headless: Run without a visible browser window.
        timezone: Optional timezone id, passed straight through to the context.
        proxy: Optional *standard* proxy URL (e.g. a corporate egress proxy).
        intercept_apis: Retained for signature compatibility; no-op in the
            public release (network interception removed).

    Usage:
        async with stealth_browser() as (browser, context, page):
            await page.goto("https://example.com")
    """
    async with async_playwright() as pw:
        launch_kwargs: dict = {"headless": headless}
        if proxy:
            launch_kwargs["proxy"] = {"server": proxy}
        browser = await pw.chromium.launch(**launch_kwargs)
        context = await browser.new_context(
            viewport=DEFAULT_VIEWPORT,
            user_agent=USER_AGENT,
            locale="en-US",
            timezone_id=timezone,
        )
        page = await context.new_page()
        try:
            yield browser, context, page
        finally:
            await context.close()
            await browser.close()


async def _intercept_handler(route: Route, page: Page) -> None:
    """No-op in the public release (API interception removed)."""
    await route.continue_()


def get_discovered_apis(page: Page) -> list[dict]:
    """API interception is removed in the public release; returns ``[]``."""
    return []


async def human_delay(min_ms: int = 500, max_ms: int = 2000) -> None:
    """Polite, jittered pause between requests (rate-limiting, not evasion)."""
    await asyncio.sleep(random.uniform(min_ms, max_ms) / 1000.0)


async def human_type(page: Page, selector: str, text: str) -> None:
    """Fill a field (plain — no keystroke-timing emulation)."""
    await page.fill(selector, text)


async def human_click(page: Page, selector: str) -> None:
    """Click an element (plain)."""
    await page.click(selector)


async def scroll_naturally(page: Page, distance: int = 300) -> None:
    """Scroll the page by a fixed distance."""
    await page.mouse.wheel(0, distance)


async def random_idle(page: Page) -> None:
    """Brief idle pause (politeness)."""
    await asyncio.sleep(random.uniform(0.3, 1.0))


# Field names that are commonly hidden honeypots; we avoid submitting to them
# so we don't pollute forms with junk values.
HONEYPOT_NAMES = {
    "url", "website", "fax", "homepage", "company_url", "site",
    "address2", "middle_name", "nickname",
}


def is_honeypot(element_info: dict) -> bool:
    """Heuristic: is this form field a likely hidden honeypot?"""
    name = (element_info.get("name") or "").lower()
    hidden = element_info.get("hidden") or element_info.get("type") == "hidden"
    return bool(hidden and name in HONEYPOT_NAMES)


async def get_safe_form_fields(page: Page, form_selector: str = "form") -> list[dict]:
    """Return visible (non-honeypot) input fields for a form."""
    fields = await page.eval_on_selector_all(
        f"{form_selector} input",
        "els => els.map(e => ({name: e.name, type: e.type, hidden: e.hidden}))",
    )
    return [f for f in fields if not is_honeypot(f)]


CAPTCHA_MARKERS = ("recaptcha", "g-recaptcha", "hcaptcha", "cf-challenge", "captcha")


async def check_for_captcha(page: Page) -> str | None:
    """
    Detect a CAPTCHA / bot-challenge on the page.

    Detection only: the polite behavior is to back off and skip the target,
    NOT to solve or bypass the challenge.
    """
    try:
        html = (await page.content()).lower()
    except Exception:
        return None
    for marker in CAPTCHA_MARKERS:
        if marker in html:
            return marker
    return None


async def warm_up_session(page: Page, target_domain: str) -> None:
    """No-op in the public release (session warm-up was an evasion tactic)."""
    return None
