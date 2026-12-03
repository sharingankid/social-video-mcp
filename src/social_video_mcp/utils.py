"""Small helpers: formatting, languages, platforms."""

from __future__ import annotations

import re
import unicodedata
import urllib.parse
from datetime import UTC, datetime

# ISO 639-1 -> ISO 639-2 codes, which TikTok uses in its subtitle keys (e.g. "fra-FR").
_ISO3 = {
    "fr": ("fra", "fre"),
    "en": ("eng",),
    "es": ("spa",),
    "de": ("deu", "ger"),
    "it": ("ita",),
    "pt": ("por",),
    "nl": ("nld", "dut"),
    "ar": ("ara",),
    "ru": ("rus",),
    "tr": ("tur",),
    "ja": ("jpn",),
    "ko": ("kor",),
    "zh": ("cmn", "zho", "chi"),
    "pl": ("pol",),
    "ro": ("ron", "rum"),
}
_ISO3_TO_ISO1 = {code3: code1 for code1, codes in _ISO3.items() for code3 in codes}
_LANG_NAMES = {
    "french": "fr", "francais": "fr", "français": "fr",
    "english": "en", "anglais": "en",
    "spanish": "es", "espagnol": "es", "español": "es",
    "german": "de", "allemand": "de", "deutsch": "de",
    "italian": "it", "italien": "it",
    "portuguese": "pt", "portugais": "pt",
    "arabic": "ar", "arabe": "ar",
}


def normalize_language(value: str | None) -> str | None:
    """"fr", "fra-FR", "French" -> "fr". Returns None when the value is not recognized."""
    if not value:
        return None
    v = value.strip().lower()
    if v in ("", "auto"):
        return None
    if v in _LANG_NAMES:
        return _LANG_NAMES[v]
    base = re.split(r"[-_]", v)[0]
    if base in _ISO3_TO_ISO1:
        return _ISO3_TO_ISO1[base]
    if re.fullmatch(r"[a-z]{2}", base):
        return base
    return None


def lang_matches(subtitle_key: str, wanted: str) -> bool:
    """True if a subtitle key ("fra-FR", "en", "fr-orig") is the given ISO 639-1 language."""
    base = re.split(r"[-_]", subtitle_key.lower())[0]
    return base == wanted or base in _ISO3.get(wanted, ())


def fmt_ts(seconds: float | int | None) -> str:
    """72.4 -> "1:12"; 3725 -> "1:02:05"."""
    total = max(0, int(seconds or 0))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _one_decimal(x: float) -> str:
    text = f"{x:.1f}"
    return text[:-2] if text.endswith(".0") else text


def fmt_num(n: float | int) -> str:
    """1,234; 12.3K; 1.2M; 2B."""
    n = float(n)
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e4, "K")):
        if abs(n) >= limit:
            divisor = limit if suffix != "K" else 1e3
            return f"{_one_decimal(n / divisor)}{suffix}"
    return f"{int(n):,}"


def fmt_percent(x: float) -> str:
    return f"{x:.1f}%"


def fmt_date(upload_date: str | None, timestamp: float | int | None = None) -> str | None:
    """"20261112" -> "2026-11-12"; otherwise the date of the Unix timestamp (UTC)."""
    if upload_date and re.fullmatch(r"\d{8}", upload_date):
        return f"{upload_date[0:4]}-{upload_date[4:6]}-{upload_date[6:8]}"
    if isinstance(timestamp, (int, float)) and timestamp > 0:
        return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")
    return None


def shorten(text: str, limit: int) -> str:
    """One line, cut cleanly at `limit` characters."""
    flat = re.sub(r"\s+", " ", text).strip()
    if len(flat) <= limit:
        return flat
    cut = flat[: limit - 1].rsplit(" ", 1)[0]
    return cut + "…"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" + ("" if count == 1 else "s")


def name_key(name: str) -> str:
    """"AI  Ideas", "ai ideas" and "Aï Ideas" are the same name."""
    decomposed = unicodedata.normalize("NFKD", name)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", plain).strip().casefold()


PLATFORMS = ("tiktok", "instagram", "youtube")
PLATFORM_LABELS = {"tiktok": "TikTok", "instagram": "Instagram", "youtube": "YouTube"}
_HOSTS = {
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com", "instagr.am"),
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
}


def platform_of(url: str) -> str | None:
    """"tiktok", "instagram", "youtube", or None for any other site."""
    host = (urllib.parse.urlsplit(url.strip()).hostname or "").lower()
    for platform, domains in _HOSTS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return platform
    return None
