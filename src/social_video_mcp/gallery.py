"""gallery-dl, run as a separate program: photo posts, carousels and profile post lists.

yt-dlp only knows videos. gallery-dl reads Instagram posts (single photos and carousels) and profiles,
and TikTok photo posts and profiles. It is GPL-2.0 licensed, so it is called as a command (never
imported): this project stays MIT.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar

from .fetch import _cookies_copy
from .utils import PLATFORM_LABELS, platform_of

log = logging.getLogger("social_video_mcp.gallery")
T = TypeVar("T")

TIMEOUT = 300  # seconds; a profile is one request per post on TikTok
MSG_DIRECTORY, MSG_URL, MSG_QUEUE = 2, 3, 6
_ERROR_LINE = re.compile(r"\[(?:[\w.-]+\]\[)?error\]\s*(.*)", re.IGNORECASE)


class GalleryError(Exception):
    """Readable error, returned to the user as is."""


@dataclass
class Entry:
    """One message of gallery-dl: a post (directory) or a file (url) with its metadata."""

    kind: str  # "post", "file", or "link" (a page gallery-dl would open next: an account, a post)
    meta: dict[str, Any]
    url: str | None = None


def command() -> list[str]:
    # Test hook: replaces the program, never the arguments.
    override = os.environ.get("SOCIAL_VIDEO_MCP__GALLERY_DL")
    return shlex.split(override) if override else [sys.executable, "-m", "gallery_dl"]


def version() -> str | None:
    try:
        done = subprocess.run([*command(), "--version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() or None if done.returncode == 0 else None


def _run(args: list[str], cookiefile: str | None, timeout: int) -> subprocess.CompletedProcess[str]:
    cmd = [*command(), "--config-ignore", "--no-colors", "--no-input"]
    if cookiefile:
        cmd += ["--cookies", cookiefile]
    cmd += args
    log.debug("gallery-dl %s", " ".join(shlex.quote(a) for a in args))
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise GalleryError(f"gallery-dl took longer than {timeout} s and was stopped.") from exc
    except OSError as exc:
        raise GalleryError(f"gallery-dl could not start ({exc}): reinstall the server (`uv sync`).") from exc


def _errors(stderr: str) -> list[str]:
    found = []
    for line in stderr.splitlines():
        match = _ERROR_LINE.search(line)
        if match and match.group(1).strip():
            found.append(match.group(1).strip())
    return found


class _Failed(Exception):
    def __init__(self, messages: list[str]) -> None:
        super().__init__("; ".join(messages))
        self.messages = messages


def _check(done: subprocess.CompletedProcess[str]) -> None:
    errors = _errors(done.stderr)
    if errors or done.returncode not in (0,):
        if not errors:
            tail = [line for line in done.stderr.strip().splitlines() if line.strip()][-2:]
            errors = tail or [f"gallery-dl exited with code {done.returncode}"]
        raise _Failed(errors)


def with_cookies(cookies: Path | None, attempt: Callable[[str | None], T], *, prefer_cookies: bool) -> T:
    """Like fetch.run_ydl: tries with and without the account's cookies, in the preferred order.
    gallery-dl, like yt-dlp, may rewrite the cookie file: it only ever gets a throwaway copy."""
    modes = [True, False] if prefer_cookies else [False, True]
    if cookies is None or not cookies.is_file():
        modes = [False]
    failures: list[tuple[bool, _Failed]] = []
    for use in modes:
        try:
            if use:
                with _cookies_copy(cookies) as cookiefile:  # type: ignore[arg-type]
                    return attempt(cookiefile)
            return attempt(None)
        except _Failed as exc:
            log.info("gallery-dl failed %s: %s", "with cookies" if use else "without cookies", exc)
            failures.append((use, exc))
    used, chosen = next(((u, e) for u, e in failures if u), failures[-1])
    raise chosen


def dump(url: str, cookiefile: str | None, options: dict[str, Any] | None = None,
         timeout: int = TIMEOUT, extra: list[str] | None = None) -> tuple[list[Entry], list[str]]:
    """Metadata only (gallery-dl -j): nothing is downloaded. Returns (entries, warnings).
    Fails only when nothing at all came back: a profile with one broken post still lists the others."""
    args = ["-j", *(extra or [])]
    for key, value in (options or {}).items():
        args += ["-o", f"{key}={_value(value)}"]
    done = _run([*args, url], cookiefile, timeout)
    try:
        messages = json.loads(done.stdout or "[]")
    except ValueError:
        messages = []
    entries: list[Entry] = []
    problems = _errors(done.stderr)
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, list) or not message:
            continue
        kind = message[0]
        if kind == MSG_DIRECTORY and len(message) >= 2 and isinstance(message[1], dict):
            entries.append(Entry("post", message[1]))
        elif kind == MSG_URL and len(message) >= 3 and isinstance(message[2], dict):
            entries.append(Entry("file", message[2], str(message[1])))
        elif kind == MSG_QUEUE and len(message) >= 2:  # an account in a following list, a post in a feed
            entries.append(Entry("link", message[2] if len(message) >= 3 and isinstance(message[2], dict) else {},
                                 str(message[1])))
        elif kind == -1 and len(message) >= 2:  # extraction error, reported inside the dump
            detail = message[1] if isinstance(message[1], dict) else {}
            problems.append(str(detail.get("message") or detail.get("error") or message[1]))
    if not entries:
        _check(done)
        raise _Failed(problems or ["nothing was found at this link"])
    return entries, problems


def download(url: str, dest: Path, cookiefile: str | None, options: dict[str, Any] | None = None,
             max_files: int = 20, timeout: int = TIMEOUT) -> list[tuple[Path, dict[str, Any]]]:
    """Downloads the files of one post into `dest`, with a metadata file next to each one.
    Returns (file, metadata) pairs in the post's order."""
    dest.mkdir(parents=True, exist_ok=True)
    args = ["-D", str(dest), "-f", "{num:>02}-{filename:.40}.{extension}", "--write-metadata", "--no-mtime",
            "--range", f"1-{max_files}"]
    for key, value in (options or {}).items():
        args += ["-o", f"{key}={_value(value)}"]
    done = _run([*args, url], cookiefile, timeout)
    files = _downloaded(dest)
    if not files:
        _check(done)
        raise _Failed(["no file in this post"])
    if done.returncode != 0:
        log.info("gallery-dl finished with errors, keeping %d file(s): %s", len(files), _errors(done.stderr))
    return files


def _downloaded(dest: Path) -> list[tuple[Path, dict[str, Any]]]:
    found = []
    for sidecar in dest.glob("*.json"):
        media = sidecar.with_suffix("")
        if not media.is_file():
            continue
        try:
            meta = json.loads(sidecar.read_text(encoding="utf-8"))
        except ValueError:
            continue
        found.append((media, meta if isinstance(meta, dict) else {}))
    found.sort(key=lambda pair: (_num(pair[1]), pair[0].name))
    return found


def _num(meta: dict[str, Any]) -> int:
    try:
        return int(meta.get("num") or 0)
    except (TypeError, ValueError):
        return 0


def _value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def explain(exc: _Failed, url: str) -> str:
    """Turns gallery-dl's errors into a sentence for the user."""
    msg = str(exc)
    low = msg.lower()
    site = PLATFORM_LABELS.get(platform_of(url) or "", "The site")
    if any(w in low for w in ("login", "log in", "cookies", "authentication", "redirect to login", "401", "challenge")):
        hint = (
            f"{site} requires being logged in to read this: it needs a saved account whose cookies are still valid "
            "(the `accounts` tool lists the ones that exist; the user exports fresh cookies if they expired)."
        )
    elif "private" in low:
        hint = "This account or post is private: it needs an account that has access to it."
    elif "429" in low or "rate" in low and "limit" in low or "too many requests" in low:
        hint = f"{site} is rate limiting for now: wait before trying again, and do not insist."
    elif "unsupported url" in low:
        hint = "This link is not a post or a profile that can be read."
    elif "not found" in low or "404" in low or "does not exist" in low or "unavailable" in low:
        hint = "This post or profile was not found: it may have been deleted, or the link is wrong."
    elif "no file in this post" in low:
        hint = "This post has no photo or video that could be downloaded."
    else:
        hint = "Check the link. If it keeps failing, update gallery-dl (`uv lock --upgrade-package gallery-dl && uv sync`)."
    return f"{hint}\nTechnical details: {msg}"


Failed = _Failed
