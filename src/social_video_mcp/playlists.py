"""Playlists: reading lists of videos, and the notebook of saved playlists.

Lists yt-dlp can read: TikTok collections and creator playlists, YouTube playlists and channels,
profiles, hashtags and sounds. Instagram saved posts (all, or one collection) are read with gallery-dl and the account's cookies.
What yt-dlp cannot read (TikTok collections when TikTok blocks them) can be saved as a list of links.
The notebook maps a name ("AI ideas") to a link or a list of links, and to the account to use.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import urllib.parse
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from .config import Settings
from .fetch import _explain, _ydl_opts, is_url, run_ydl
from .utils import name_key, platform_of

log = logging.getLogger("social_video_mcp.playlists")

ENTRY_KEYS = (
    "id", "title", "description", "uploader", "channel", "duration", "timestamp", "upload_date",
    "view_count", "like_count", "comment_count", "repost_count", "save_count", "track", "artists",
)
LINK_LIST = "link list"
MAX_LINKS = 500
# Keys used by version 1.0 (French) in playlists.json, still read.
_LEGACY_KEYS = {
    "nom": "name", "lien": "link", "liens": "links", "compte": "account",
    "titre": "title", "titre_tiktok": "title", "ajoutee_le": "added_on",
}


class PlaylistError(Exception):
    """Readable error, returned to the user as is."""


# --------------------------------------------------------------------------- links


def normalize_url(url: str) -> str:
    """tiktok.com / m.tiktok.com -> www.tiktok.com (yt-dlp's extractors require it)."""
    parts = urllib.parse.urlsplit(url.strip())
    if parts.netloc.lower() in ("tiktok.com", "m.tiktok.com"):
        parts = parts._replace(netloc="www.tiktok.com", scheme="https")
    return urllib.parse.urlunsplit(parts)


def describe_kind(url: str) -> str:
    parts = urllib.parse.urlsplit(url)
    path, host = parts.path, parts.netloc.lower()
    platform = platform_of(url)
    if platform == "tiktok":
        if host in ("vm.tiktok.com", "vt.tiktok.com") or path.startswith("/t/"):
            return "TikTok short link"
        if re.search(r"^/@[^/]+/collection/", path):
            return "TikTok collection"
        if re.search(r"^/@[^/]+/playlist/", path):
            return "TikTok creator playlist"
        if path.startswith("/tag/"):
            return "TikTok hashtag"
        if path.startswith("/music/"):
            return "TikTok sound"
        if re.fullmatch(r"/@[^/]+/?", path):
            return "TikTok profile (recent videos)"
    elif platform == "youtube":
        query = urllib.parse.parse_qs(parts.query)
        if "list" in query:
            return "YouTube playlist"
        if re.search(r"/shorts/?$", path):
            return "YouTube channel Shorts"
        if path.startswith(("/@", "/channel/", "/c/", "/user/")):
            return "YouTube channel"
        if path.startswith("/hashtag/"):
            return "YouTube hashtag"
    elif platform == "instagram":
        if "/saved/" in path:
            return "Instagram saved posts"
        if path.startswith("/explore/tags/"):
            return "Instagram hashtag"
        if re.fullmatch(r"/[^/]+/?(reels/?)?", path):
            return "Instagram profile"
    return "list"


# Lists that are usually private: start with the account's cookies.
_PRIVATE_KINDS = ("TikTok collection", "TikTok short link", "Instagram saved posts")
_PRIVATE_YT_LISTS = ("WL", "LL", "LM")  # Watch later, liked videos


def wants_cookies_first(url: str) -> bool:
    if describe_kind(url) in _PRIVATE_KINDS:
        return True
    lists = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("list", [])
    return platform_of(url) == "youtube" and any(v in _PRIVATE_YT_LISTS for v in lists)


# --------------------------------------------------------------------------- reading


@dataclass
class PlaylistEntry:
    index: int
    url: str
    meta: dict[str, Any]


@dataclass
class PlaylistPage:
    url: str | None
    title: str | None
    kind: str
    start: int
    entries: list[PlaylistEntry]
    has_more: bool
    owner: str | None = None  # owner of the list on the platform (@handle)
    total: int | None = None


def _entry_url(entry: dict[str, Any]) -> str | None:
    if entry.get("_type") in ("url", "url_transparent"):
        url = entry.get("url")
    else:
        url = entry.get("webpage_url") or entry.get("original_url") or entry.get("url")
    return normalize_url(url) if url else None


def _owner(url: str) -> str | None:
    match = re.match(r"^/@([^/]+)", urllib.parse.urlsplit(url).path)
    return urllib.parse.unquote(match.group(1)) if match else None


def _clean_title(title: str | None, owner: str | None, url: str) -> str | None:
    """yt-dlp names TikTok collections "user-Title-as-slug": keep "Title as slug"."""
    if not title:
        return None
    if platform_of(url) != "tiktok":
        return title.strip() or None
    title = urllib.parse.unquote(title)
    if owner and title.startswith(f"{owner}-"):
        title = title[len(owner) + 1:]
    return title.replace("-", " ").strip() or None


def _list_instagram_saved(url: str, start: int, limit: int, cookies: Path | None) -> PlaylistPage:
    """Instagram saved posts (all, or one collection) read with gallery-dl and the account's cookies.
    Read only. Likes are left out on purpose: hidden like counts cannot be told apart."""
    import datetime as dt

    from . import gallery

    if cookies is None or not cookies.is_file():
        raise PlaylistError("Instagram saved posts are private: name the Instagram account that saved them "
                            "(account parameter, see the accounts tool).")
    wanted = start - 1 + limit + 1  # one more post, to know whether more follow
    try:
        entries, _ = gallery.with_cookies(
            cookies, lambda cf: gallery.dump(url, cf, {"max-posts": wanted}), prefer_cookies=True)
    except gallery.Failed as exc:
        raise PlaylistError(gallery.explain(exc, url)) from exc
    posts, seen = [], set()
    for e in entries:
        m = e.meta
        code = m.get("post_shortcode") or m.get("shortcode")
        if e.kind != "post" or not code or code in seen:
            continue
        seen.add(code)
        meta: dict[str, Any] = {"channel": m.get("username"), "uploader": m.get("fullname"),
                                "description": (m.get("description") or "")[:500]}
        try:
            meta["timestamp"] = int(dt.datetime.strptime(str(m.get("post_date") or m.get("date")),
                                    "%Y-%m-%d %H:%M:%S").replace(tzinfo=dt.UTC).timestamp())
        except ValueError:
            pass
        posts.append((m.get("post_url") or f"https://www.instagram.com/p/{code}/",
                      {k: v for k, v in meta.items() if v not in (None, "")}))
    parts = [p for p in urllib.parse.urlsplit(url).path.split("/") if p]
    chunk = posts[start - 1:start - 1 + limit]
    return PlaylistPage(
        url=url, title=parts[2] if len(parts) > 2 else "All saved posts", kind="Instagram saved posts",
        owner=parts[0] if parts else None, start=start,
        entries=[PlaylistEntry(start + i, link, meta) for i, (link, meta) in enumerate(chunk)],
        has_more=len(posts) > start - 1 + limit,
    )


def list_playlist(
    url: str, settings: Settings, start: int = 1, limit: int = 30, cookies: Path | None = None
) -> PlaylistPage:
    """Lists videos start..start+limit-1 without downloading them."""
    import yt_dlp
    from yt_dlp.utils import DownloadError

    url = normalize_url(url)
    if describe_kind(url) == "Instagram saved posts":
        return _list_instagram_saved(url, start, limit, cookies)

    def attempt(cookiefile: str | None) -> dict[str, Any]:
        # One more video than requested, to know whether more follow.
        opts = _ydl_opts(settings, cookiefile, noplaylist=False, playlist_items=f"{start}:{start + limit}")
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        info = run_ydl(cookies, attempt, prefer_cookies=wants_cookies_first(url))
    except DownloadError as exc:
        raise PlaylistError(_explain(exc, url)) from exc

    if info.get("_type") not in ("playlist", "multi_video"):
        raise PlaylistError("This link leads to a single video, not a list: use video_analyze instead.")

    entries: list[PlaylistEntry] = []
    for offset, entry in enumerate(info.get("entries") or []):
        if not entry:
            continue
        entry_url = _entry_url(entry)
        if not entry_url:
            continue
        meta = {k: entry[k] for k in ENTRY_KEYS if entry.get(k) not in (None, "", [])}
        index = int(entry.get("playlist_index") or start + offset)
        entries.append(PlaylistEntry(index, entry_url, meta))

    final_url = info.get("webpage_url") or url
    owner = _owner(final_url)
    return PlaylistPage(
        url=final_url,
        title=_clean_title(info.get("title"), owner, final_url) or info.get("id"),
        kind=describe_kind(final_url),
        owner=owner,
        start=start,
        entries=entries[:limit],
        has_more=len(entries) > limit,
    )


def page_from_links(entry: dict[str, Any], start: int = 1, limit: int = 30) -> PlaylistPage:
    """Page of a playlist saved as a list of links: no network request."""
    links = entry.get("links") or []
    chunk = links[start - 1:start - 1 + limit]
    return PlaylistPage(
        url=entry.get("link"),
        title=entry.get("title"),
        kind=LINK_LIST,
        start=start,
        entries=[PlaylistEntry(start + i, link, {}) for i, link in enumerate(chunk)],
        has_more=start - 1 + limit < len(links),
        total=len(links),
    )


def clean_links(links: list[str]) -> list[str]:
    cleaned: list[str] = []
    for link in links:
        link = normalize_url(str(link))
        if not is_url(link):
            raise PlaylistError(f'"{link}" is not a link (it must start with https://).')
        if link not in cleaned:
            cleaned.append(link)
    if len(cleaned) > MAX_LINKS:
        raise PlaylistError(f"Too many links ({len(cleaned)}): {MAX_LINKS} at most per playlist.")
    return cleaned


# --------------------------------------------------------------------------- notebook


def _modernize(item: dict[str, Any]) -> dict[str, Any]:
    return {_LEGACY_KEYS.get(key, key): value for key, value in item.items()}


class PlaylistStore:
    """A JSON file that stays readable and editable by hand.

    {"playlists": [{"name", "link" and/or "links": [...], "account", "note", "title", "added_on"}]}
    """

    _lock = threading.Lock()

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise PlaylistError(f"The file {self.path} is not valid JSON: {exc}") from exc
        items = data.get("playlists", []) if isinstance(data, dict) else data
        items = [_modernize(p) for p in items if isinstance(p, dict)]
        return [p for p in items if p.get("name") and (p.get("link") or p.get("links"))]

    def _save(self, items: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"playlists": items}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def find(self, ref: str, items: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        items = self.load() if items is None else items
        key = name_key(ref)
        exact = [p for p in items if name_key(p["name"]) == key]
        if exact:
            return exact[0]
        partial = [p for p in items if key and key in name_key(p["name"])]
        if len(partial) == 1:
            return partial[0]
        if partial:
            names = ", ".join(f'"{p["name"]}"' for p in partial)
            raise PlaylistError(f'"{ref}" matches several playlists: {names}. Give the full name.')
        known = ", ".join(f'"{p["name"]}"' for p in items) or "none yet"
        raise PlaylistError(f'No saved playlist is named "{ref}". Saved playlists: {known}.')

    def resolve(self, ref: str) -> tuple[str | None, dict[str, Any] | None]:
        """A link is used as is; otherwise the name is looked up in the notebook."""
        ref = ref.strip()
        if is_url(ref):
            return normalize_url(ref), None
        entry = self.find(ref)
        return (normalize_url(entry["link"]) if entry.get("link") else None), entry

    def add(
        self,
        name: str,
        link: str = "",
        note: str = "",
        title: str | None = None,
        account: str = "",
        links: list[str] | None = None,
        append: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """Adds or replaces a playlist. `append=True` extends the existing list of links."""
        name, link = name.strip(), link.strip()
        if not name:
            raise PlaylistError("Give the playlist a name.")
        if is_url(name):
            raise PlaylistError("The name must not be a link.")
        cleaned = clean_links(links or [])
        if link and not is_url(link):
            raise PlaylistError("The link must start with https://.")
        if not link and not cleaned:
            raise PlaylistError("Give the link of the playlist, or the list of links of its videos.")
        with self._lock:
            items = self.load()
            position = next((i for i, p in enumerate(items) if name_key(p["name"]) == name_key(name)), None)
            previous = items[position] if position is not None else {}
            if append and previous.get("links"):
                cleaned = clean_links([*previous["links"], *cleaned])
                name = previous["name"]
                link = link or previous.get("link", "")
                note = note or previous.get("note", "")
                account = account or previous.get("account", "")
                title = title or previous.get("title")
            entry: dict[str, Any] = {"name": name}
            if link:
                entry["link"] = normalize_url(link)
            if cleaned:
                entry["links"] = cleaned
            if account.strip():
                entry["account"] = account.strip().lstrip("@")
            if note.strip():
                entry["note"] = note.strip()
            if title:
                entry["title"] = title
            entry["added_on"] = previous.get("added_on") or date.today().isoformat()
            if position is not None:
                items[position] = entry
            else:
                items.append(entry)
            self._save(items)
            return entry, position is not None

    def remove(self, name: str) -> dict[str, Any]:
        with self._lock:
            items = self.load()
            target = self.find(name, items)
            self._save([p for p in items if p is not target])
            return target
