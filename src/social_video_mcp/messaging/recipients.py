"""Who a message goes to: exactly one person (or one existing conversation) per message."""

from __future__ import annotations

import re
import urllib.parse
from dataclasses import dataclass

from .errors import NotSentError

MESSAGING_PLATFORMS = ("instagram", "tiktok")
MAX_TEXT_CHARS = 1000  # Instagram's limit for a direct message

_USERNAME = {
    "instagram": re.compile(r"[A-Za-z0-9._]{1,30}"),
    "tiktok": re.compile(r"[A-Za-z0-9._]{2,24}"),
}
_IG_RESERVED = {"direct", "accounts", "explore", "reels", "reel", "p", "stories", "tv", "about", "developer"}
_SEVERAL = re.compile(r"[,;\n]|\s")


@dataclass(frozen=True)
class Recipient:
    platform: str
    username: str | None = None
    thread_url: str | None = None

    @property
    def key(self) -> str:
        """Stable identity, used by the guardrails (same person = same key)."""
        if self.username:
            return f"user:{self.username.casefold()}"
        return f"thread:{self.thread_url}"

    @property
    def label(self) -> str:
        if self.username:
            return f"@{self.username}"
        thread_id = (self.thread_url or "").rstrip("/").rsplit("/", 1)[-1]
        return f"conversation {thread_id}"


def _platform(platform: str) -> str:
    key = (platform or "").strip().lower()
    if key not in MESSAGING_PLATFORMS:
        raise NotSentError(f'Messages can be sent on Instagram and TikTok only, not "{platform}".')
    return key


def parse_recipient(platform: str, to: str) -> Recipient:
    """'@name', 'name', a profile link or (Instagram) a conversation link -> Recipient."""
    platform = _platform(platform)
    raw = (to or "").strip()
    if not raw:
        raise NotSentError("Say who the message is for: a username or a profile link.")
    if raw.startswith(("http://", "https://")) or "instagram.com/" in raw or "tiktok.com/" in raw:
        return _from_link(platform, raw if "://" in raw else "https://" + raw)
    name = raw.lstrip("@")
    if _SEVERAL.search(name):
        raise NotSentError(
            "One recipient per message: give a single username. Sending the same message to several people "
            "is not supported."
        )
    if not _USERNAME[platform].fullmatch(name):
        raise NotSentError(f'"{raw}" is not a valid {platform.capitalize()} username.')
    return Recipient(platform, username=name)


def _from_link(platform: str, link: str) -> Recipient:
    parsed = urllib.parse.urlsplit(link)
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]
    if platform == "instagram":
        if not (host == "instagram.com" or host.endswith(".instagram.com")):
            raise NotSentError("This is not an Instagram link.")
        if len(parts) >= 3 and parts[0] == "direct" and parts[1] == "t":
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", parts[2]):
                raise NotSentError("This Instagram conversation link is not valid.")
            return Recipient(platform, thread_url=f"https://www.instagram.com/direct/t/{parts[2]}/")
        if len(parts) == 1 and parts[0].lower() not in _IG_RESERVED and _USERNAME[platform].fullmatch(parts[0]):
            return Recipient(platform, username=parts[0])
        raise NotSentError("Give a profile link (instagram.com/name) or a conversation link (instagram.com/direct/t/…).")
    if not (host == "tiktok.com" or host.endswith(".tiktok.com")):
        raise NotSentError("This is not a TikTok link.")
    if parts and parts[0].startswith("@") and _USERNAME[platform].fullmatch(parts[0][1:]):
        return Recipient(platform, username=parts[0][1:])
    raise NotSentError("Give a TikTok profile link (tiktok.com/@name) or a username.")


def check_text(text: str) -> str:
    cleaned = (text or "").replace("\r\n", "\n").strip()
    if not cleaned:
        raise NotSentError("The message is empty.")
    if len(cleaned) > MAX_TEXT_CHARS:
        raise NotSentError(f"The message is too long ({len(cleaned)} characters, {MAX_TEXT_CHARS} at most).")
    return cleaned
