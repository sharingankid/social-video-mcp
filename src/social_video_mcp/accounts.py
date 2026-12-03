"""Multiple accounts: one cookie file per account and per platform.

    <config>/accounts/tiktok/splint314.txt
    <config>/accounts/instagram/personal.txt
    <config>/accounts/youtube/shorts-channel.txt

The server never reads these files to return their content: Claude only ever gets account names.
The files are added by the user, from the command line.
"""

from __future__ import annotations

import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path

from .config import Settings
from .utils import PLATFORM_LABELS, PLATFORMS, name_key

# Cookies that prove a logged-in session, and the domain expected in the export.
_SESSION_COOKIES = {
    "tiktok": ("sessionid",),
    "instagram": ("sessionid",),
    "youtube": ("SID", "__Secure-1PSID", "__Secure-3PSID", "LOGIN_INFO"),
}
_DOMAINS = {
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com",),
    "youtube": ("youtube.com", "google.com"),
}
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
DEFAULTS_FILE = "defaults.json"
_LEGACY_DEFAULTS_FILE = "defauts.json"  # version 1.0


class AccountError(Exception):
    """Readable error, returned to the user as is."""


@dataclass(frozen=True)
class Account:
    platform: str
    name: str
    path: Path
    has_session: bool
    is_default: bool = False


def check_platform(platform: str) -> str:
    key = platform.strip().lower()
    if key not in PLATFORMS:
        raise AccountError(f'Unknown platform: "{platform}". Choices: {", ".join(PLATFORMS)}.')
    return key


def clean_name(name: str) -> str:
    cleaned = name.strip().lstrip("@")
    if not _NAME.fullmatch(cleaned):
        raise AccountError(
            f'Invalid account name: "{name}". Use letters, digits, dot, dash and underscore, 40 characters at most.'
        )
    return cleaned


def _has_session(platform: str, text: str) -> bool:
    return any(f"\t{cookie}\t" in text for cookie in _SESSION_COOKIES[platform])


def _read_defaults(settings: Settings) -> dict[str, str]:
    for filename in (DEFAULTS_FILE, _LEGACY_DEFAULTS_FILE):
        try:
            data = json.loads((settings.accounts_dir / filename).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}
    return {}


def list_accounts(settings: Settings, platform: str | None = None) -> list[Account]:
    defaults = _read_defaults(settings)
    accounts: list[Account] = []
    for plat in [platform] if platform else PLATFORMS:
        folder = settings.accounts_dir / plat
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.txt"), key=lambda p: p.stem.casefold()):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            is_default = name_key(defaults.get(plat, "")) == name_key(path.stem)
            accounts.append(Account(plat, path.stem, path, _has_session(plat, text), is_default))
    return accounts


def resolve_account(settings: Settings, platform: str | None, name: str | None, *, strict: bool = True) -> Account | None:
    """Which account to use for this platform.

    - a name is given: that account (error if it does not exist, unless strict=False);
    - otherwise: the platform's default account, or the only account if there is just one;
    - several accounts and no default: none (never guess which account to engage).
    """
    if platform is None:
        return None
    accounts = list_accounts(settings, platform)
    if name and name.strip():
        key = name_key(name.strip().lstrip("@"))
        for account in accounts:
            if name_key(account.name) == key:
                return account
        if strict:
            label = PLATFORM_LABELS[platform]
            known = ", ".join(a.name for a in accounts) or "none"
            raise AccountError(
                f'No {label} account named "{name}". Saved {label} accounts: {known}. '
                "The user adds one with `social-video-mcp --add-account`."
            )
    for account in accounts:
        if account.is_default:
            return account
    return accounts[0] if len(accounts) == 1 else None


def account_hint(settings: Settings, platform: str | None) -> str:
    """Help sentence appended to errors when no account was used."""
    if platform is None:
        return ""
    accounts = list_accounts(settings, platform)
    label = PLATFORM_LABELS[platform]
    if not accounts:
        return (
            f"\nNo {label} account is saved: if this content is private, the user has to add one "
            "(`social-video-mcp --add-account`, see the README)."
        )
    if len(accounts) > 1 and not any(a.is_default for a in accounts):
        return f"\nSeveral {label} accounts exist ({', '.join(a.name for a in accounts)}): set the `account` parameter."
    return ""


def add_account(settings: Settings, platform: str, name: str, source: Path, *, delete_source: bool = False) -> Account:
    """Validates a cookie export (Netscape format) and stores it for this account."""
    platform, name = check_platform(platform), clean_name(name)
    source = source.expanduser()
    if not source.is_file():
        raise AccountError(f"File not found: {source}")
    text = source.read_text(encoding="utf-8", errors="replace")
    label = PLATFORM_LABELS[platform]
    if "Netscape HTTP Cookie File" not in text[:200] and "\tTRUE\t" not in text and "\tFALSE\t" not in text:
        raise AccountError("This file is not a cookie export in Netscape format: export again and choose Netscape.")
    if not any(domain in text for domain in _DOMAINS[platform]):
        raise AccountError(f"This file contains no {label} cookies: export it from a {label} tab.")
    if not _has_session(platform, text):
        raise AccountError(f"No session in this file: log in to {label} in the browser, then export again.")
    folder = settings.accounts_dir / platform
    folder.mkdir(parents=True, exist_ok=True)
    os.chmod(settings.accounts_dir, 0o700)
    os.chmod(folder, 0o700)
    for existing in folder.glob("*.txt"):  # same account written with another case: replace it
        if name_key(existing.stem) == name_key(name) and existing.stem != name:
            existing.unlink()
    target = folder / f"{name}.txt"
    tmp = folder / f".{name}.tmp"
    shutil.copyfile(source, tmp)
    os.chmod(tmp, 0o600)
    os.replace(tmp, target)
    if delete_source:
        try:
            source.unlink()
        except OSError:
            pass
    return Account(platform, name, target, True)


def set_default(settings: Settings, platform: str, name: str) -> Account:
    platform = check_platform(platform)
    account = resolve_account(settings, platform, name)
    assert account is not None
    defaults = _read_defaults(settings)
    defaults[platform] = account.name
    path = settings.accounts_dir / DEFAULTS_FILE
    path.write_text(json.dumps(defaults, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return account


def remove_account(settings: Settings, platform: str, name: str) -> Account:
    platform = check_platform(platform)
    account = resolve_account(settings, platform, name)
    assert account is not None
    account.path.unlink()
    return account
