"""Guardrails: a daily cap, a delay between messages, no copy-paste blasts, single-use confirmation codes.

The log (config/messages.jsonl) keeps who, when and a fingerprint of the text, never the text itself.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..config import Settings
from .errors import NotSentError
from .recipients import Recipient

DAY = 24 * 3600
KEEP_DAYS = 30
SAME_TEXT_MAX_RECIPIENTS = 3  # the same text may go to 3 different people a day, not more
DUPLICATE_WINDOW = 15 * 60  # the same text to the same person: refused for 15 minutes (double send)
TOKEN_TTL = 10 * 60
COUNTED = ("sent", "unconfirmed", "maybe")  # outcomes that count against the limits


def exact_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def fingerprint(text: str) -> str:
    """Same text up to case, accents, spacing and punctuation -> same fingerprint."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    folded = re.sub(r"[\W_]+", " ", folded).strip()
    return hashlib.sha256(folded.encode()).hexdigest()[:20]


@dataclass(frozen=True)
class _Pending:
    platform: str
    account: str
    recipient: str
    text_fp: str
    expires: float


class MessageGuard:
    def __init__(self, settings: Settings, clock: Callable[[], float] = time.time) -> None:
        self.settings = settings
        self.path = settings.messages_log
        self.clock = clock
        self._tokens: dict[str, _Pending] = {}

    # ------------------------------------------------------------------ log

    def _entries(self) -> list[dict[str, Any]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        entries = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and isinstance(item.get("ts"), (int, float)):
                entries.append(item)
        return entries

    def record(self, platform: str, account: str, recipient: Recipient, text: str, status: str) -> None:
        now = self.clock()
        kept = [e for e in self._entries() if now - e["ts"] < KEEP_DAYS * DAY]
        kept.append(
            {
                "ts": round(now, 3),
                "platform": platform,
                "account": account.casefold(),
                "recipient": recipient.key,
                "text_fp": fingerprint(text),
                "chars": len(text),
                "status": status,
            }
        )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in kept), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _recent(self, platform: str | None = None, account: str | None = None) -> list[dict[str, Any]]:
        """Messages counted against the limits in the last 24 hours, for one platform and/or one account."""
        now = self.clock()
        return [
            e for e in self._entries()
            if e.get("status") in COUNTED and now - e["ts"] < DAY
            and (platform is None or e.get("platform") == platform)
            and (account is None or e.get("account") == account.casefold())
        ]

    def sent_today(self, platform: str, account: str | None = None) -> int:
        """Messages in the last 24 hours from one account, or from all accounts of the platform (account None)."""
        return len(self._recent(platform, account))

    # ------------------------------------------------------------------ limits

    def check(self, platform: str, account: str, recipient: Recipient, text: str) -> None:
        """Raises NotSentError when this message must not be sent now.

        With several accounts, the limits that protect people count every account together: the total per
        platform, the delay between two messages, and the same text sent to several people. Having more
        accounts never means sending more of the same message."""
        now, acct, text_fp = self.clock(), account.casefold(), fingerprint(text)
        platform_recent = self._recent(platform)
        mine = [e for e in platform_recent if e.get("account") == acct]

        limit = self.settings.messaging_daily_limit
        if len(mine) >= limit:
            wait = DAY - (now - min(e["ts"] for e in mine))
            raise NotSentError(
                f"Daily limit reached: {len(mine)} messages sent from this account in the last 24 hours "
                f"(limit {limit}). Next possible in about {_duration(wait)}."
            )
        total = self.settings.messaging_total_limit
        if len(platform_recent) >= total:
            wait = DAY - (now - min(e["ts"] for e in platform_recent))
            raise NotSentError(
                f"Daily limit reached for all your accounts together: {len(platform_recent)} messages on this "
                f"platform in the last 24 hours (limit {total}, whatever the account). Next possible in about "
                f"{_duration(wait)}."
            )
        if platform_recent:
            last = max(e["ts"] for e in platform_recent)
            gap = self.settings.messaging_min_interval - (now - last)
            if gap > 0:
                raise NotSentError(
                    f"Too soon after the previous message: wait {_duration(gap)} before sending another one on "
                    "this platform (from any of your accounts)."
                )
        everywhere = [e for e in self._recent() if e.get("text_fp") == text_fp]
        if any(e.get("recipient") == recipient.key and now - e["ts"] < DUPLICATE_WINDOW
               and e.get("platform") == platform for e in everywhere):
            raise NotSentError(
                "This exact message was already sent to this person a few minutes ago (from one of your accounts): "
                "not sent again."
            )
        others = {(e.get("platform"), e.get("recipient")) for e in everywhere} - {(platform, recipient.key)}
        if len(others) >= SAME_TEXT_MAX_RECIPIENTS:
            raise NotSentError(
                f"This text was already sent to {len(others)} other people today (all your accounts and platforms "
                "together): sending the same message to many people looks like bulk messaging (and gets accounts "
                "restricted), so it is refused. Write a message for this person."
            )

    # ------------------------------------------------------------------ confirmation codes

    def issue_token(self, platform: str, account: str, recipient: Recipient, text: str) -> str:
        now = self.clock()
        self._tokens = {k: v for k, v in self._tokens.items() if v.expires > now}
        token = f"{secrets.randbelow(10**6):06d}"
        self._tokens[token] = _Pending(platform, account.casefold(), recipient.key, exact_hash(text), now + TOKEN_TTL)
        return token

    def redeem(self, token: str, platform: str, account: str, recipient: Recipient, text: str) -> bool:
        """True once for a code issued for exactly this message (platform, account, person, same text)."""
        pending = self._tokens.get((token or "").strip())
        if pending is None or pending.expires <= self.clock():
            return False
        if (pending.platform, pending.account, pending.recipient, pending.text_fp) != (
            platform,
            account.casefold(),
            recipient.key,
            exact_hash(text),
        ):
            return False
        del self._tokens[token.strip()]
        return True


def _duration(seconds: float) -> str:
    seconds = max(1, int(seconds + 0.999))
    if seconds < 90:
        return f"{seconds} s"
    minutes = (seconds + 59) // 60
    if minutes < 90:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest:02d}"
