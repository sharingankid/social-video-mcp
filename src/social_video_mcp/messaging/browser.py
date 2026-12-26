"""A short-lived browser, logged in with an account's saved cookies (Playwright, Chromium)."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from ..config import Settings
from .errors import NotSentError

INSTALL_HINT = (
    "Install the messaging extra: `uv sync --extra messaging` in the project folder, then "
    "`.venv/bin/playwright install chromium` (and, if Chromium misses system libraries, "
    "`sudo .venv/bin/playwright install-deps chromium`)."
)


def playwright_cookies(path: Path, domains: tuple[str, ...], now: float | None = None) -> list[dict[str, Any]]:
    """Netscape cookie file -> cookies for Playwright, keeping only the platform's domains."""
    now = time.time() if now is None else now
    cookies: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        http_only = False
        if line.startswith("#HttpOnly_"):
            line, http_only = line[len("#HttpOnly_"):], True
        elif not line.strip() or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) < 7:
            continue
        domain, _subdomains, cookie_path, secure, expires, name = parts[:6]
        value = "\t".join(parts[6:]).strip("\r")
        bare = domain.lstrip(".").lower()
        if not name or not any(bare == d or bare.endswith("." + d) for d in domains):
            continue
        cookie: dict[str, Any] = {
            "name": name,
            "value": value,
            "domain": domain,
            "path": cookie_path or "/",
            "secure": secure.strip().upper() == "TRUE",
            "httpOnly": http_only,
            "sameSite": "Lax",
        }
        try:
            expiry = int(float(expires or 0))
        except ValueError:
            expiry = 0
        if expiry > 0:
            if expiry < now:
                continue  # expired: the browser would drop it anyway
            cookie["expires"] = expiry
        cookies.append(cookie)
    return cookies


@asynccontextmanager
async def browser_page(settings: Settings, cookies: list[dict[str, Any]], *, locale: str = "en-US") -> AsyncIterator[Any]:
    """Yields a Playwright page in a fresh context holding these cookies; everything is closed afterwards."""
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:
        raise NotSentError("Messaging needs Playwright, which is not installed. " + INSTALL_HINT) from exc
    async with async_playwright() as pw:
        options: dict[str, Any] = {
            "headless": settings.browser_headless,
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if settings.browser_channel:
            options["channel"] = settings.browser_channel
        try:
            browser = await pw.chromium.launch(**options)
        except Exception as exc:  # noqa: BLE001 — missing browser or system libraries
            first = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
            raise NotSentError(f"The browser could not start ({first}). {INSTALL_HINT}") from exc
        try:
            major = (browser.version or "140").split(".")[0]
            # The cookies come from a desktop browser: present the same kind of browser, not "HeadlessChrome".
            agent = (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                f"Chrome/{major}.0.0.0 Safari/537.36"
            )
            context = await browser.new_context(
                user_agent=agent, locale=locale, viewport={"width": 1280, "height": 900}
            )
            await context.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined});")
            if cookies:
                await context.add_cookies(cookies)
            page = await context.new_page()
            page.set_default_timeout(settings.browser_timeout * 1000)
            page.set_default_navigation_timeout(settings.browser_timeout * 1000)
            yield page
        finally:
            await browser.close()


async def browser_check(settings: Settings) -> str:
    """Starts and stops the browser: 'Chromium 140.0…' or raises NotSentError with the fix."""
    async with browser_page(settings, []) as page:
        version = page.context.browser.version if page.context.browser else "?"
    return f"{settings.browser_channel or 'chromium'} {version}"
