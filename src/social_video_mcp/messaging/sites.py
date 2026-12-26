"""How to open a conversation and send a message on each site, like a person would.

Pages are opened in English (?hl=en, ?lang=en) so that button names do not depend on the account's
language. Every selector has fallbacks; when a site changes its page, the error says so and a
screenshot of the page is kept locally (see sender.py).
"""

from __future__ import annotations

import re
import time
import urllib.parse
from typing import Any

from ..config import Settings
from .errors import MaybeSentError, NotSentError
from .recipients import Recipient

_INVISIBLE = re.compile(r"[​‌‍﻿]")


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", text)).strip()


class SiteDriver:
    platform = ""
    label = ""
    base_url = ""
    composer_selectors: tuple[str, ...] = ()
    send_selectors: tuple[str, ...] = ()
    message_selectors: tuple[str, ...] = ()
    dismiss_buttons: tuple[str, ...] = ("Not Now", "Not now", "Decline optional cookies", "Only allow essential cookies")

    def __init__(self, settings: Settings, base_url: str | None = None) -> None:
        self.settings = settings
        if base_url:
            self.base_url = base_url.rstrip("/")
        self.attempted = False  # True once Enter was pressed: from then on, the outcome is never "not sent"

    # ------------------------------------------------------------------ helpers

    @property
    def timeout_ms(self) -> int:
        return self.settings.browser_timeout * 1000

    async def goto(self, page: Any, url: str) -> None:
        try:
            await page.goto(url, wait_until="domcontentloaded")
        except Exception as exc:  # noqa: BLE001 — timeouts and network errors
            raise NotSentError(f"{self.label} did not load ({_first_line(exc)}). Check the connection and try again.") from exc

    async def first_visible(self, page: Any, candidates: list[Any], timeout_ms: int) -> Any | None:
        """The first locator (in order of preference) that becomes visible before the timeout."""
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            for locator in candidates:
                try:
                    if await locator.count() and await locator.first.is_visible():
                        return locator.first
                except Exception:  # noqa: BLE001 — page navigating
                    pass
            if time.monotonic() >= deadline:
                return None
            await page.wait_for_timeout(250)

    async def dismiss_popups(self, page: Any) -> None:
        for name in self.dismiss_buttons:
            button = page.get_by_role("button", name=name, exact=True)
            try:
                if await button.count() and await button.first.is_visible():
                    await button.first.click(timeout=2000)
                    await page.wait_for_timeout(300)
            except Exception:  # noqa: BLE001
                pass

    async def wait_composer(self, page: Any, timeout_ms: int | None = None) -> Any:
        await self.dismiss_popups(page)
        box = await self.first_visible(
            page, [page.locator(s) for s in self.composer_selectors], timeout_ms or self.timeout_ms
        )
        if box is None:
            await self.ensure_logged_in(page)
            raise NotSentError(
                f"The conversation did not open a message box: {self.label} may not let this account message "
                f"this person (privacy settings, not following each other), or its page changed."
            )
        return box

    async def ensure_logged_in(self, page: Any) -> None:
        raise NotImplementedError

    async def open_conversation(self, page: Any, recipient: Recipient) -> None:
        raise NotImplementedError

    inbox_path = ""

    async def check_session(self, page: Any) -> str:
        """Opens the messages page only (no conversation): is this account logged in for the browser?"""
        await self.goto(page, f"{self.base_url}{self.inbox_path}")
        await page.wait_for_timeout(1500)
        await self.ensure_logged_in(page)
        if self.inbox_path.split("?")[0] not in page.url:
            raise NotSentError(f"{self.label} did not open its messages page (it went to {page.url.split('?')[0]}).")
        return f"{self.label} accepts this account's session: the messages page opens."

    async def _message_button(self, page: Any) -> Any | None:
        candidates = [page.locator(s) for s in self.message_selectors] + [
            page.get_by_role("button", name="Message", exact=True),
            page.get_by_role("link", name="Message", exact=True),
        ]
        return await self.first_visible(page, candidates, min(self.timeout_ms, 8000))

    async def _box_text(self, box: Any) -> str:
        try:
            value = await box.input_value() if await box.evaluate("e => e.tagName") == "TEXTAREA" else await box.inner_text()
        except Exception:  # noqa: BLE001 — re-rendered after sending
            return ""
        return _norm(value)

    async def _wait_empty(self, page: Any, box: Any, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if not await self._box_text(box):
                return True
            await page.wait_for_timeout(200)
        return not await self._box_text(box)

    # ------------------------------------------------------------------ sending

    async def send(self, page: Any, text: str) -> str:
        """Types the text into the open conversation and sends it. Returns "sent" or "unconfirmed"."""
        box = await self.wait_composer(page)
        snippet = _norm(next(line for line in text.split("\n") if line.strip()))[:60]
        shown = page.get_by_text(snippet, exact=False)
        before = await shown.count()
        await box.click()
        if await self._box_text(box):
            raise NotSentError("The message box already contains a draft: open the conversation and clear it first.")
        lines = text.split("\n")
        for i, line in enumerate(lines):
            if line:
                await page.keyboard.type(line, delay=20)
            if i < len(lines) - 1:
                await page.keyboard.press("Shift+Enter")
        if snippet[:30] not in await self._box_text(box):
            raise NotSentError(f"The text could not be typed into {self.label}'s message box (nothing was sent).")
        self.attempted = True
        await page.keyboard.press("Enter")
        if not await self._wait_empty(page, box, 4):
            button = await self.first_visible(page, [page.locator(s) for s in self.send_selectors], 1500)
            if button is not None:
                await button.click()
            if not await self._wait_empty(page, box, 8):
                raise MaybeSentError(
                    "The message box did not empty after sending: the message was probably not sent. Check the "
                    "conversation before trying again."
                )
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if await shown.count() > before:
                return "sent"
            await page.wait_for_timeout(250)
        return "unconfirmed"


class InstagramDriver(SiteDriver):
    platform = "instagram"
    label = "Instagram"
    base_url = "https://www.instagram.com"
    composer_selectors = (
        'div[role="textbox"][contenteditable="true"]',
        '[contenteditable="true"][aria-label^="Message"]',
        'textarea[placeholder^="Message"]',
    )
    send_selectors = ('div[role="button"]:text-is("Send")', 'button:text-is("Send")')
    inbox_path = "/direct/inbox/?hl=en"

    async def ensure_logged_in(self, page: Any) -> None:
        url = page.url
        if "/challenge" in url or "/checkpoint" in url:
            raise NotSentError(
                "Instagram is asking this account to confirm it is you (security check): open Instagram in your "
                "browser, complete the check, then export the cookies again."
            )
        login_form = page.locator('input[name="password"]')
        if "/accounts/login" in url or (await login_form.count() and await login_form.first.is_visible()):
            raise NotSentError(
                "This Instagram account is logged out (expired cookies): export its cookies again and re-add the "
                "account with `social-video-mcp --add-account instagram NAME FILE`."
            )

    async def open_conversation(self, page: Any, recipient: Recipient) -> None:
        if recipient.thread_url:
            path = urllib.parse.urlsplit(recipient.thread_url).path
            await self.goto(page, f"{self.base_url}{path}?hl=en")
            await self.ensure_logged_in(page)
            return
        await self.goto(page, f"{self.base_url}/{urllib.parse.quote(recipient.username or '')}/?hl=en")
        await self.ensure_logged_in(page)
        await self.dismiss_popups(page)
        missing = page.get_by_text("Sorry, this page isn't available", exact=False)
        if await missing.count():
            raise NotSentError(f"No Instagram account named {recipient.label}.")
        button = await self._message_button(page)
        if button is None:
            options = page.get_by_role("button", name="Options", exact=True)
            if await options.count():
                await options.first.click()
                button = await self.first_visible(
                    page, [page.get_by_role("button", name=re.compile(r"^Send (a )?message$", re.I))], 3000
                )
        if button is None:
            raise NotSentError(
                f"No \"Message\" button on {recipient.label}'s profile: this person does not accept messages from "
                "this account, or Instagram changed its page."
            )
        await button.click()


class TikTokDriver(SiteDriver):
    platform = "tiktok"
    label = "TikTok"
    base_url = "https://www.tiktok.com"
    composer_selectors = (
        '[data-e2e="message-input-area"] [contenteditable="true"]',
        'div.public-DraftEditor-content[contenteditable="true"]',
        '[contenteditable="true"][role="textbox"]',
    )
    send_selectors = ('[data-e2e="message-send"]', 'button[aria-label="Send"]')
    message_selectors = ('[data-e2e="message-button"]', '[data-e2e="user-message"]')
    inbox_path = "/messages?lang=en"

    async def ensure_logged_in(self, page: Any) -> None:
        if "/login" in page.url:
            raise self._logged_out()
        for selector in ('[data-e2e="top-login-button"]', "#header-login-button", '[data-e2e="nav-login-button"]'):
            button = page.locator(selector)
            try:
                if await button.count() and await button.first.is_visible():
                    raise self._logged_out()
            except NotSentError:
                raise
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _logged_out() -> NotSentError:
        return NotSentError(
            "This TikTok account is logged out (expired cookies): export its cookies again and re-add the account "
            "with `social-video-mcp --add-account tiktok NAME FILE`."
        )

    async def open_conversation(self, page: Any, recipient: Recipient) -> None:
        await self.goto(page, f"{self.base_url}/@{urllib.parse.quote(recipient.username or '')}?lang=en")
        await self.ensure_logged_in(page)
        await self.dismiss_popups(page)
        missing = page.get_by_text("Couldn't find this account", exact=False)
        if await missing.count():
            raise NotSentError(f"No TikTok account named {recipient.label}.")
        button = await self._message_button(page)
        if button is None:
            await self.ensure_logged_in(page)
            raise NotSentError(
                f"No \"Message\" button on {recipient.label}'s profile: TikTok only lets you message people whose "
                "settings allow it (often: people who follow you back), or its page changed."
            )
        await button.click()


DRIVERS: dict[str, type[SiteDriver]] = {"instagram": InstagramDriver, "tiktok": TikTokDriver}


def _first_line(exc: BaseException) -> str:
    text = str(exc).strip()
    return text.splitlines()[0][:160] if text else type(exc).__name__
