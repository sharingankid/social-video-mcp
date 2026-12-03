"""Opens the conversation with the account's cookies, then (unless it is a dry run) sends the message."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import Settings
from .browser import browser_page, playwright_cookies
from .errors import MaybeSentError, MessagingError, NotSentError
from .recipients import Recipient
from .sites import DRIVERS, SiteDriver, _first_line

log = logging.getLogger("social_video_mcp.messaging")

DOMAINS = {"instagram": ("instagram.com",), "tiktok": ("tiktok.com",)}
SESSION_COOKIE = "sessionid"


@dataclass(frozen=True)
class Outcome:
    status: str  # "ready" (dry run), "sent", or "unconfirmed" (sent, but not seen in the conversation)
    note: str = ""


def account_cookies(platform: str, path: Path) -> list[dict[str, Any]]:
    cookies = playwright_cookies(path, DOMAINS[platform])
    if not any(c["name"] == SESSION_COOKIE for c in cookies):
        raise NotSentError(
            "The saved cookies of this account hold no valid session (logged out or expired): export them again "
            "and re-add the account."
        )
    return cookies


def failure_screenshot_path(settings: Settings, platform: str) -> Path:
    return settings.cache_dir / "messaging" / f"last-failure-{platform}.png"


async def deliver(
    settings: Settings,
    recipient: Recipient,
    text: str,
    cookies: list[dict[str, Any]],
    *,
    dry_run: bool = False,
    driver: SiteDriver | None = None,
) -> Outcome:
    if driver is None:
        # Test hook only: the cookies keep their real domains, so a test site never receives them.
        override = os.environ.get(f"SOCIAL_VIDEO_MCP__TEST_BASE_URL_{recipient.platform.upper()}")
        driver = DRIVERS[recipient.platform](settings, base_url=override or None)
    async with browser_page(settings, cookies) as page:
        try:
            await driver.open_conversation(page, recipient)
            if dry_run:
                await driver.wait_composer(page)
                return Outcome("ready", f"The conversation with {recipient.label} opens and its message box was found.")
            return Outcome(await driver.send(page, text))
        except MessagingError as exc:
            raise type(exc)(str(exc) + await _screenshot(page, settings, recipient.platform)) from exc
        except Exception as exc:  # noqa: BLE001 — Playwright timeouts, closed pages…
            shot = await _screenshot(page, settings, recipient.platform)
            if driver.attempted:
                raise MaybeSentError(
                    f"Something failed right after sending ({_first_line(exc)}): the message may or may not have "
                    f"been sent. Check the conversation before trying again.{shot}"
                ) from exc
            raise NotSentError(f"{driver.label} page step failed ({_first_line(exc)}); nothing was sent.{shot}") from exc


async def check_session(
    settings: Settings, platform: str, cookies: list[dict[str, Any]], *, driver: SiteDriver | None = None
) -> Outcome:
    """Opens the platform's messages page with the account's cookies; touches no conversation."""
    if driver is None:
        override = os.environ.get(f"SOCIAL_VIDEO_MCP__TEST_BASE_URL_{platform.upper()}")
        driver = DRIVERS[platform](settings, base_url=override or None)
    async with browser_page(settings, cookies) as page:
        try:
            return Outcome("ready", await driver.check_session(page))
        except MessagingError as exc:
            raise type(exc)(str(exc) + await _screenshot(page, settings, platform)) from exc
        except Exception as exc:  # noqa: BLE001
            shot = await _screenshot(page, settings, platform)
            raise NotSentError(f"{driver.label} messages page failed ({_first_line(exc)}).{shot}") from exc


async def _screenshot(page: Any, settings: Settings, platform: str) -> str:
    path = failure_screenshot_path(settings, platform)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        await page.screenshot(path=str(path))
        path.chmod(0o600)
    except Exception:  # noqa: BLE001
        return ""
    return f"\nScreenshot of the page (on this computer): {path}"
