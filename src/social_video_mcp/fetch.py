"""Fetching a video: TikTok, Instagram or YouTube link (through yt-dlp) or local file, with a disk cache."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from .config import Settings
from .utils import PLATFORM_LABELS, lang_matches, platform_of

log = logging.getLogger("social_video_mcp.fetch")
T = TypeVar("T")
_INDEX_LOCK = threading.Lock()

_WIN_PATH = re.compile(r"^([A-Za-z]):[\\/](.*)$")
_HASHTAG = re.compile(r"#(\w+)")
_IGNORED_SUB_KEYS = {"live_chat", "danmaku", "comments"}

META_KEYS = (
    "id", "webpage_url", "extractor_key", "title", "description", "uploader", "channel",
    "uploader_url", "duration", "timestamp", "upload_date", "view_count", "like_count",
    "comment_count", "repost_count", "save_count", "track", "artists", "width", "height",
)


class FetchError(Exception):
    """Readable error, returned to the user as is."""


@dataclass
class Media:
    source: str
    video_path: Path
    workdir: Path  # cache folder of this video (frames, transcripts)
    meta: dict[str, Any]
    subtitles: dict[str, str] = field(default_factory=dict)  # language -> SRT/VTT content
    from_cache: bool = False


# --------------------------------------------------------------------------- sources


def is_url(source: str) -> bool:
    return bool(re.match(r"^https?://", source.strip(), re.IGNORECASE))


def to_local_path(source: str, *, windows_host: bool = os.name == "nt") -> str:
    """Linux path, Windows path (converted to /mnt/c/… under WSL) or file:// -> usable path."""
    s = source.strip().strip('"').strip("'")
    if s.lower().startswith("file://"):
        s = urllib.parse.unquote(urllib.parse.urlparse(s).path)
        if re.match(r"^/[A-Za-z]:/", s):  # file:///C:/…
            s = s[1:]
    match = _WIN_PATH.match(s)
    if match and not windows_host:
        rest = match.group(2).replace("\\", "/")
        s = f"/mnt/{match.group(1).lower()}/{rest}"
    return s


def resolve_local_path(source: str) -> Path:
    path = Path(to_local_path(source)).expanduser()
    if not path.is_file():
        raise FetchError(f"File not found: {path}")
    return path.resolve()


def get_media(
    source: str, settings: Settings, language: str | None = None, cookies: Path | None = None
) -> Media:
    """`cookies`: cookie file of the account to use if reading without cookies fails."""
    if is_url(source):
        return fetch_url(source.strip(), settings, language, cookies)
    return fetch_local(source, settings)


def fetch_local(source: str, settings: Settings) -> Media:
    path = resolve_local_path(source)
    st = path.stat()
    key = hashlib.sha1(f"{path}|{st.st_size}|{st.st_mtime_ns}".encode()).hexdigest()[:16]
    workdir = settings.cache_dir / f"local_{key}"
    workdir.mkdir(parents=True, exist_ok=True)
    meta = {"title": path.name, "source_path": str(path)}
    return Media(source=str(path), video_path=path, workdir=workdir, meta=meta)


# --------------------------------------------------------------------------- yt-dlp


class _YtdlpLogger:
    """yt-dlp must never write to stdout: it is the MCP protocol channel."""

    def debug(self, msg: str) -> None:
        log.debug(msg)

    def info(self, msg: str) -> None:
        log.debug(msg)

    def warning(self, msg: str) -> None:
        log.info(msg)

    def error(self, msg: str) -> None:
        log.warning(msg)


def _ydl_opts(settings: Settings, cookiefile: str | None = None, **extra: Any) -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "noprogress": True,
        "logger": _YtdlpLogger(),
        "noplaylist": True,
        "extract_flat": "in_playlist",  # a profile link must never download everything
        "retries": 3,
        "socket_timeout": 30,
        # 720p is enough for 512 px key frames and keeps long YouTube videos light.
        "format_sort": ["res:720", "vcodec:h264", "ext:mp4"],
        # YouTube requires a JavaScript runtime: deno (yt-dlp's default) or node.
        "js_runtimes": {"deno": {}, "node": {}},
        "outtmpl": str(settings.cache_dir / "%(extractor_key)s_%(id)s" / "video.%(ext)s"),
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile
    opts.update(extra)
    return opts


# --------------------------------------------------------------------------- cookies

COOKIE_COPY_PREFIX = "social-video-mcp-cookies-"


@contextmanager
def _cookies_copy(cookies: Path) -> Iterator[str]:
    """Throwaway copy of the cookie file.

    yt-dlp rewrites the file it is given every time it closes, with whatever the site sent back.
    The user's file must never be touched: yt-dlp works on a copy (readable by the user only),
    deleted right after.
    """
    fd, tmp = tempfile.mkstemp(prefix=COOKIE_COPY_PREFIX, suffix=".txt")
    os.close(fd)
    try:
        shutil.copyfile(cookies, tmp)
        yield tmp
    finally:
        with suppress(OSError):
            os.unlink(tmp)


def run_ydl(cookies: Path | None, attempt: Callable[[str | None], T], *, prefer_cookies: bool) -> T:
    """Runs `attempt(cookiefile)` with and without cookies, in the preferred order.

    A public video reads best without cookies (rejected cookies make even public content fail);
    a private collection needs them. The other mode is the fallback.
    If both fail, the error raised is the one from the attempt with cookies, if there was one.
    """
    from yt_dlp.utils import DownloadError

    modes = [True, False] if prefer_cookies else [False, True]
    if cookies is None or not cookies.is_file():
        modes = [False]
    failures: list[tuple[bool, DownloadError]] = []
    for with_cookies in modes:
        label = "with cookies" if with_cookies else "without cookies"
        try:
            if with_cookies:
                with _cookies_copy(cookies) as cookiefile:  # type: ignore[arg-type]
                    result = attempt(cookiefile)
            else:
                result = attempt(None)
        except DownloadError as exc:
            log.info("Failed %s: %s", label, str(exc).removeprefix("ERROR: ")[:200])
            failures.append((with_cookies, exc))
            continue
        if failures:
            log.info("Succeeded %s (after failing %s)", label, "with cookies" if failures[0][0] else "without cookies")
        return result
    chosen = next((exc for used, exc in failures if used), failures[-1][1])
    chosen.svm_modes = ["with cookies" if used else "without cookies" for used, _ in failures]  # type: ignore[attr-defined]
    raise chosen


def _explain(exc: Exception, url: str = "") -> str:
    msg = str(exc).removeprefix("ERROR: ").strip()
    low = msg.lower()
    modes = getattr(exc, "svm_modes", None)
    site = PLATFORM_LABELS.get(platform_of(url) or "", "The site")
    update = "`uv lock --upgrade-package yt-dlp && uv sync` in the server folder"
    if "failed to parse json" in low or "expecting value" in low:
        hint = (
            f"{site} returned an empty response: it is refusing this read. Most often the account's cookies are no "
            "longer accepted (the user has to export them again from the browser), or the site is rate limiting "
            "for a while. Updating yt-dlp usually does not help. Fallback: collect the video links in the browser "
            "and save them as a link-list playlist."
        )
    elif "ip address is blocked" in low or "ip is blocked" in low or "blocked from accessing" in low:
        hint = (
            f"{site} answered with status 10204, which yt-dlp reports as an IP block. In practice it usually "
            "means this video is unavailable right now (under review, restricted or removed), not that the "
            "connection is blocked: check whether it opens in the browser, and try another video. If every "
            f"{site} video fails this way, the connection may really be blocked: try another network or wait."
        )
    elif "no working app info" in low:
        hint = (
            "TikTok is refusing this kind of list for now: hashtags and sounds go through the TikTok app API, "
            "which is often blocked. Try again later."
        )
    elif "unsupported url" in low:
        hint = (
            "This link is not recognized. For a list yt-dlp cannot read (Instagram saved posts, for example), "
            "collect the video links in the browser and save them as a link list."
        )
    elif "rate-limit" in low or "rate limit" in low or "too many requests" in low or "http error 429" in low:
        hint = f"{site} is rate limiting for now: wait before trying again, and do not insist."
    elif any(w in low for w in ("log in", "login", "cookies", "sign in", "age-restricted", "age restricted", "not a bot")):
        hint = (
            f"{site} requires being logged in for this content: it needs a saved account whose cookies are still "
            "valid (the `accounts` tool lists the ones that exist)."
        )
    elif "private" in low:
        hint = "This content is private: it needs the account that has access to it."
    elif "javascript runtime" in low or "js runtime" in low or "no supported javascript" in low:
        hint = "YouTube requires a JavaScript runtime for yt-dlp: install deno or node on the server machine."
    elif "impersonat" in low:
        hint = "curl_cffi is missing: reinstall the server (yt-dlp[curl-cffi] dependency)."
    elif "unable to extract" in low or "unable to download" in low or "http error 403" in low:
        hint = f"{site} may have changed its website: update yt-dlp ({update})."
    else:
        hint = "Check the link, then update yt-dlp if the problem persists."
    tried = f"\nAttempts: {', '.join(modes)}." if modes and len(modes) > 1 else ""
    return f"{hint}{tried}\nTechnical details: {msg}"


def normalize_meta(info: dict[str, Any]) -> dict[str, Any]:
    meta = {k: info[k] for k in META_KEYS if info.get(k) not in (None, "", [])}
    tags = list(dict.fromkeys(_HASHTAG.findall(info.get("description") or "")))
    if tags:
        meta["hashtags"] = tags
    sub_keys = set(info.get("subtitles") or {}) | set(info.get("automatic_captions") or {})
    sub_keys -= _IGNORED_SUB_KEYS
    if sub_keys:
        meta["subtitle_languages"] = sorted(sub_keys)
    return meta


def pick_subtitle_track(
    subtitles: dict[str, Any], automatic: dict[str, Any], language: str | None
) -> tuple[str, Any] | None:
    """Which subtitle track to fetch, or None to let Whisper transcribe.

    The goal is the language actually spoken, never a machine translation:
    - YouTube marks the original automatic track with "-orig" (fr-orig);
    - TikTok mixes the original and translations without saying which is which: with several
      languages and no idea which one is spoken, nothing is picked.
    Subtitles written by the creator come before automatic speech recognition.
    """
    manual = {k: v for k, v in (subtitles or {}).items() if k not in _IGNORED_SUB_KEYS}
    auto = {k: v for k, v in (automatic or {}).items() if k not in _IGNORED_SUB_KEYS}
    originals = [k for k in auto if k.endswith("-orig")]
    spoken = language or (originals[0][: -len("-orig")] if originals else None)

    if spoken:
        for key in manual:
            if lang_matches(key, spoken):
                return key, manual[key]
        for key in [*originals, *auto]:
            if lang_matches(key, spoken):
                return key, auto[key]
        return None
    everything = {**auto, **manual}
    if len(manual) == 1:
        key = next(iter(manual))
        return key, manual[key]
    if len(everything) == 1:
        key = next(iter(everything))
        return key, everything[key]
    return None


def _read_subtitle(ydl: Any, entries: list[dict[str, Any]]) -> str | None:
    for entry in reversed(entries):  # yt-dlp sorts them from least to most preferred
        if entry.get("ext") not in ("srt", "vtt"):
            continue
        if entry.get("data"):
            return entry["data"]
        if entry.get("url"):
            try:
                with ydl.urlopen(entry["url"]) as resp:
                    return resp.read().decode("utf-8", "replace")
            except Exception as exc:  # noqa: BLE001 — a failed track is not fatal
                log.info("Unreadable subtitles (%s): %s", entry.get("ext"), exc)
    return None


def url_key(url: str) -> str:
    """Cache key of a link: no fragment, and no tracking parameters for TikTok and Instagram."""
    parts = urllib.parse.urlsplit(url.strip())
    query = "" if platform_of(url) in ("tiktok", "instagram") else parts.query
    host = (parts.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    return f"{host}{parts.path.rstrip('/')}" + (f"?{query}" if query else "")


def _index_path(settings: Settings) -> Path:
    return settings.cache_dir / "index.json"


def _read_index(settings: Settings) -> dict[str, str]:
    try:
        data = json.loads(_index_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember(settings: Settings, urls: list[str], workdir: Path) -> None:
    with _INDEX_LOCK:
        index = {k: v for k, v in _read_index(settings).items() if (settings.cache_dir / v).is_dir()}
        for url in urls:
            if url:
                index[url_key(url)] = workdir.name
        tmp = _index_path(settings).with_suffix(".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _index_path(settings))


def _from_cache(url: str, settings: Settings) -> Media | None:
    dirname = _read_index(settings).get(url_key(url))
    if not dirname:
        return None
    workdir = settings.cache_dir / dirname
    try:
        meta = json.loads((workdir / "info.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    video = workdir / meta.get("video_file", "")
    if not meta.get("video_file") or not video.is_file():
        return None
    subs = {
        p.name[len("subs."):-len(".txt")]: p.read_text(encoding="utf-8")
        for p in workdir.glob("subs.*.txt")
    }
    os.utime(workdir)  # for the oldest-first cleanup
    log.info("Video found in cache: %s", dirname)
    return Media(url, video, workdir, meta, subs, from_cache=True)


def _reject_non_video(info: dict[str, Any]) -> None:
    if info.get("_type") in ("playlist", "multi_video"):
        raise FetchError(
            "This link points to a list (collection, playlist, profile, channel, hashtag or sound), not to "
            "a single video. For a list, use playlist_read or playlist_analyze."
        )


def fetch_url(url: str, settings: Settings, language: str | None = None, cookies: Path | None = None) -> Media:
    cached = _from_cache(url, settings)
    if cached:
        return cached

    import yt_dlp
    from yt_dlp.utils import DownloadError

    settings.cache_dir.mkdir(parents=True, exist_ok=True)

    def attempt(cookiefile: str | None) -> tuple[Path, dict[str, Any], dict[str, str]]:
        with yt_dlp.YoutubeDL(_ydl_opts(settings, cookiefile)) as ydl:
            info = ydl.extract_info(url, download=False)
            _reject_non_video(info)
            info = ydl.process_ie_result(info, download=True)

            downloads = info.get("requested_downloads") or []
            video = Path(downloads[0]["filepath"]) if downloads and downloads[0].get("filepath") else None
            if video is None or not video.is_file():
                raise FetchError(
                    "yt-dlp produced no video file. Photo posts (carousels) are not supported; "
                    "for a video, update yt-dlp."
                )
            meta = normalize_meta(info)
            meta["video_file"] = video.name

            subtitles: dict[str, str] = {}
            track = pick_subtitle_track(info.get("subtitles") or {}, info.get("automatic_captions") or {}, language)
            if track:
                lang, entries = track
                text = _read_subtitle(ydl, entries)
                if text:
                    subtitles[lang] = text
                    (video.parent / f"subs.{lang}.txt").write_text(text, encoding="utf-8")
            return video, meta, subtitles

    try:
        video, meta, subtitles = run_ydl(cookies, attempt, prefer_cookies=False)
    except DownloadError as exc:
        raise FetchError(_explain(exc, url)) from exc

    workdir = video.parent
    (workdir / "info.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    _remember(settings, [url, meta.get("webpage_url", "")], workdir)
    prune_cache(settings, keep=workdir)
    return Media(url, video, workdir, meta, subtitles)


def fetch_info(url: str, settings: Settings, cookies: Path | None = None) -> dict[str, Any]:
    """Metadata only, without downloading the video. Falls back to TikTok's official oEmbed."""
    cached = _from_cache(url, settings)
    if cached:
        return cached.meta

    import yt_dlp
    from yt_dlp.utils import DownloadError

    def attempt(cookiefile: str | None) -> dict[str, Any]:
        with yt_dlp.YoutubeDL(_ydl_opts(settings, cookiefile)) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        info = run_ydl(cookies, attempt, prefer_cookies=False)
        _reject_non_video(info)
        return normalize_meta(info)
    except DownloadError as exc:
        if platform_of(url) == "tiktok":
            try:
                return _oembed(url)
            except Exception as oembed_exc:  # noqa: BLE001
                log.info("oEmbed unavailable: %s", oembed_exc)
        raise FetchError(_explain(exc, url)) from exc


def _oembed(url: str) -> dict[str, Any]:
    query = urllib.parse.urlencode({"url": url})
    req = urllib.request.Request(
        f"https://www.tiktok.com/oembed?{query}", headers={"User-Agent": "Mozilla/5.0"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.load(resp)
    meta = {
        "webpage_url": url,
        "description": data.get("title"),
        "uploader": data.get("author_unique_id"),
        "channel": data.get("author_name"),
        "uploader_url": data.get("author_url"),
        "source_infos": "TikTok oEmbed (partial info, no statistics)",
    }
    meta = {k: v for k, v in meta.items() if v}
    tags = list(dict.fromkeys(_HASHTAG.findall(meta.get("description") or "")))
    if tags:
        meta["hashtags"] = tags
    return meta


# --------------------------------------------------------------------------- cache


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def prune_cache(settings: Settings, keep: Path | None = None) -> None:
    """Deletes the oldest videos when the cache exceeds SOCIAL_VIDEO_MCP_CACHE_MAX_MB."""
    limit = settings.cache_max_mb * 1024 * 1024
    if limit <= 0 or not settings.cache_dir.is_dir():
        return
    dirs = [d for d in settings.cache_dir.iterdir() if d.is_dir()]
    sizes = {d: _dir_size(d) for d in dirs}
    total = sum(sizes.values())
    for d in sorted(dirs, key=lambda p: p.stat().st_mtime):
        if total <= limit:
            break
        if keep is not None and d == keep:
            continue
        shutil.rmtree(d, ignore_errors=True)
        total -= sizes[d]
        log.info("Cache: deleted %s", d.name)
