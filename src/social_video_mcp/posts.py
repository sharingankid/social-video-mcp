"""Photo posts and carousels: Instagram posts (/p/) and TikTok photo posts (/photo/), through gallery-dl.

A post is downloaded once into the cache (one folder per post), then each photo is turned into a JPEG
at the frame width so Claude can look at it, and each video of a carousel gets a key frame (and can be
transcribed like any video).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import urllib.parse
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import gallery
from .config import Settings
from .fetch import prune_cache
from .frames import MediaToolError, _run, probe, require_ffmpeg
from .utils import platform_of

log = logging.getLogger("social_video_mcp.posts")

VIDEO_EXTS = {"mp4", "mov", "m4v", "webm", "mkv"}
IMAGE_EXTS = {"jpg", "jpeg", "png", "webp", "gif", "heic", "heif", "avif", "bmp"}
MAX_ITEMS = 20  # Instagram carousels hold 20 items at most; TikTok photo posts up to 35
_IG_POST = re.compile(r"^/(?:[\w.]+/)?(?:p|tv)/([\w-]+)")
_TT_PHOTO = re.compile(r"^/@[\w.-]*/photo/(\d+)")


class PostError(Exception):
    """Readable error, returned to the user as is."""


@dataclass
class PostItem:
    number: int  # position in the post, from 1
    kind: str  # "image" or "video"
    file: str  # file name in the post folder
    width: int | None = None
    height: int | None = None
    duration: float | None = None


@dataclass
class Post:
    platform: str
    id: str
    url: str
    author: str | None = None  # @handle without the @
    author_name: str | None = None
    caption: str = ""
    timestamp: float | None = None
    stats: dict[str, int] = field(default_factory=dict)  # views, likes, comments, shares, saves
    hashtags: list[str] = field(default_factory=list)
    music: str | None = None
    location: str | None = None
    total_items: int = 0  # items in the post (more than downloaded when capped)
    items: list[PostItem] = field(default_factory=list)
    workdir: str = ""

    @property
    def kind(self) -> str:
        if self.total_items > 1 or len(self.items) > 1:
            return "carousel"
        if self.items and self.items[0].kind == "video":
            return "video"
        return "photo"

    def path(self, item: PostItem) -> Path:
        return Path(self.workdir) / "files" / item.file


# --------------------------------------------------------------------------- links


def is_post_link(url: str) -> bool:
    """Instagram post (/p/…, which yt-dlp cannot read when it holds photos) or TikTok photo post."""
    platform = platform_of(url)
    path = urllib.parse.urlsplit(url.strip()).path
    if platform == "instagram":
        return bool(_IG_POST.match(path))
    if platform == "tiktok":
        return bool(_TT_PHOTO.match(path))
    return False


def _cache_key(url: str) -> str:
    platform = platform_of(url) or "site"
    path = urllib.parse.urlsplit(url.strip()).path
    match = _IG_POST.match(path) if platform == "instagram" else _TT_PHOTO.match(path)
    ident = match.group(1) if match else hashlib.sha1(url.strip().encode()).hexdigest()[:16]
    return f"post_{platform}_{ident}"


# --------------------------------------------------------------------------- metadata


def _int(value: Any) -> int | None:
    try:
        return int(str(value).replace(",", "")) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def parse_date(value: Any) -> float | None:
    """gallery-dl writes dates as "YYYY-MM-DD HH:MM:SS" (UTC); TikTok also gives Unix timestamps."""
    if isinstance(value, (int, float)) and value > 0:
        return float(value)
    if isinstance(value, str) and value.strip():
        text = value.strip()
        if text.isdigit():
            return float(text)
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.timestamp()
    return None


def _stats(**values: Any) -> dict[str, int]:
    return {k: v for k, v in ((k, _int(v)) for k, v in values.items()) if v is not None}


def _tiktok_meta(meta: dict[str, Any]) -> dict[str, Any]:
    author = meta.get("author") if isinstance(meta.get("author"), dict) else {}
    stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}
    stats_v2 = meta.get("statsV2") if isinstance(meta.get("statsV2"), dict) else {}
    pick = lambda key: stats.get(key) if stats.get(key) is not None else stats_v2.get(key)  # noqa: E731
    music = meta.get("music") if isinstance(meta.get("music"), dict) else {}
    tags = [t.get("hashtagName") for t in meta.get("textExtra") or [] if isinstance(t, dict) and t.get("hashtagName")]
    if not tags:
        tags = [c.get("title") for c in meta.get("challenges") or [] if isinstance(c, dict) and c.get("title")]
    images = (meta.get("imagePost") or {}).get("images") if isinstance(meta.get("imagePost"), dict) else None
    ident = str(meta.get("id") or "")
    handle = author.get("uniqueId") or meta.get("user") or None
    return {
        "id": ident,
        "url": f"https://www.tiktok.com/@{handle}/photo/{ident}" if handle and ident else None,
        "author": handle,
        "author_name": author.get("nickname"),
        "caption": meta.get("desc") or "",
        "timestamp": parse_date(meta.get("createTime")) or parse_date(meta.get("date")),
        "stats": _stats(views=pick("playCount"), likes=pick("diggCount"), comments=pick("commentCount"),
                        shares=pick("shareCount"), saves=pick("collectCount")),
        "hashtags": list(dict.fromkeys(tags)),
        "music": " — ".join(x for x in (music.get("title"), music.get("authorName")) if x) or None,
        "location": (meta.get("poi") or {}).get("name") if isinstance(meta.get("poi"), dict) else None,
        "total_items": len(images) if isinstance(images, list) else 0,
    }


def _instagram_meta(meta: dict[str, Any]) -> dict[str, Any]:
    code = meta.get("post_shortcode") or meta.get("shortcode") or ""
    return {
        "id": str(code or meta.get("post_id") or ""),
        "url": f"https://www.instagram.com/p/{code}/" if code else None,
        "author": meta.get("username"),
        "author_name": meta.get("fullname"),
        "caption": meta.get("description") or "",
        "timestamp": parse_date(meta.get("post_date")) or parse_date(meta.get("date")),
        "stats": _stats(likes=meta.get("likes"), comments=meta.get("comment_count"),
                        views=meta.get("play_count") or meta.get("view_count")),
        "hashtags": [str(t).lstrip("#") for t in meta.get("tags") or []],
        "music": None,
        "location": meta.get("location_name"),
        "total_items": _int(meta.get("count")) or 0,
    }


def post_meta(platform: str, meta: dict[str, Any]) -> dict[str, Any]:
    return _tiktok_meta(meta) if platform == "tiktok" else _instagram_meta(meta)


def _item_kind(path: Path, meta: dict[str, Any]) -> str | None:
    ext = (meta.get("extension") or path.suffix.lstrip(".")).lower()
    if ext in VIDEO_EXTS or meta.get("type") == "video":
        return "video"
    if ext in IMAGE_EXTS or meta.get("type") == "image":
        return "image"
    return None  # audio track of a TikTok photo post, subtitles…


# --------------------------------------------------------------------------- fetching


def _load_cached(workdir: Path) -> Post | None:
    try:
        data = json.loads((workdir / "post.json").read_text(encoding="utf-8"))
        items = [PostItem(**item) for item in data.pop("items")]
        post = Post(**data, items=items)
    except (OSError, ValueError, TypeError, KeyError):
        return None
    if not post.items or not all(post.path(item).is_file() for item in post.items):
        return None
    post.workdir = str(workdir)
    os.utime(workdir)
    return post


def get_post(url: str, settings: Settings, cookies: Path | None = None, max_items: int = MAX_ITEMS) -> Post:
    """Downloads a photo post or a carousel (cached), with the post's metadata."""
    url = url.strip()
    platform = platform_of(url)
    if platform not in ("instagram", "tiktok"):
        raise PostError("Photo posts and carousels can be read on Instagram and TikTok.")
    workdir = settings.cache_dir / _cache_key(url)
    cached = _load_cached(workdir)
    if cached and (len(cached.items) >= min(max_items, cached.total_items or len(cached.items))):
        return cached

    raw = workdir / "files"
    options: dict[str, Any] = {"audio": False, "videos": True} if platform == "tiktok" else {"videos": True}

    def attempt(cookiefile: str | None) -> list[tuple[Path, dict[str, Any]]]:
        shutil.rmtree(raw, ignore_errors=True)
        return gallery.download(url, raw, cookiefile, options, max_files=max_items)

    try:
        # Instagram reads posts only with a logged-in account; TikTok photo posts are public.
        files = gallery.with_cookies(cookies, attempt, prefer_cookies=platform == "instagram")
    except gallery.Failed as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        raise PostError(gallery.explain(exc, url)) from exc

    items: list[PostItem] = []
    first_meta: dict[str, Any] = files[0][1] if files else {}
    for path, meta in files:
        kind = _item_kind(path, meta)
        if kind is None:
            path.unlink(missing_ok=True)
            path.with_name(path.name + ".json").unlink(missing_ok=True)
            continue
        duration = None
        if kind == "video":
            try:
                duration = probe(path).duration
            except MediaToolError:
                duration = None
        items.append(PostItem(
            number=_int(meta.get("num")) or len(items) + 1, kind=kind, file=path.name,
            width=_int(meta.get("width")), height=_int(meta.get("height")), duration=duration,
        ))
    if not items:
        shutil.rmtree(workdir, ignore_errors=True)
        raise PostError("This post has no photo or video that could be read.")

    info = post_meta(platform, first_meta)
    post = Post(
        platform=platform,
        id=info["id"] or _cache_key(url),
        url=info["url"] or url,
        author=info["author"],
        author_name=info["author_name"],
        caption=info["caption"],
        timestamp=info["timestamp"],
        stats=info["stats"],
        hashtags=info["hashtags"],
        music=info["music"],
        location=info["location"],
        total_items=max(info["total_items"], len(items)),
        items=items,
        workdir=str(workdir),
    )
    data = asdict(post)
    (workdir / "post.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    prune_cache(settings, keep=workdir)
    return post


def get_post_info(url: str, cookies: Path | None = None) -> Post:
    """Metadata of a post without downloading its files (gallery-dl -j)."""
    url = url.strip()
    platform = platform_of(url)
    if platform not in ("instagram", "tiktok"):
        raise PostError("Photo posts and carousels can be read on Instagram and TikTok.")

    def attempt(cookiefile: str | None) -> tuple[list[gallery.Entry], list[str]]:
        return gallery.dump(url, cookiefile, {"audio": False} if platform == "tiktok" else None)

    try:
        entries, _ = gallery.with_cookies(cookies, attempt, prefer_cookies=platform == "instagram")
    except gallery.Failed as exc:
        raise PostError(gallery.explain(exc, url)) from exc
    files = [e for e in entries if e.kind == "file"]
    first = (files or entries)[0].meta
    items = []
    for entry in files:
        kind = _item_kind(Path(urllib.parse.urlsplit(entry.url or "").path), entry.meta)
        if kind:
            items.append(PostItem(number=_int(entry.meta.get("num")) or len(items) + 1, kind=kind, file="",
                                  width=_int(entry.meta.get("width")), height=_int(entry.meta.get("height"))))
    info = post_meta(platform, first)
    return Post(
        platform=platform, id=info["id"] or _cache_key(url), url=info["url"] or url, author=info["author"],
        author_name=info["author_name"], caption=info["caption"], timestamp=info["timestamp"], stats=info["stats"],
        hashtags=info["hashtags"], music=info["music"], location=info["location"],
        total_items=max(info["total_items"], len(items)), items=items,
    )


# --------------------------------------------------------------------------- images for Claude


def view_image(post: Post, item: PostItem, width: int) -> Path:
    """JPEG of a photo (or of the first second of a video item), at most `width` pixels wide."""
    require_ffmpeg()
    source = post.path(item)
    out = Path(post.workdir) / "view" / f"{item.number:02d}_w{width}.jpg"
    if out.is_file() and out.stat().st_size > 0:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    seek = []
    if item.kind == "video":
        seek = ["-ss", f"{min(0.5, (item.duration or 1) / 2):.2f}"]
    proc = _run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", *seek, "-i", str(source),
        "-frames:v", "1", "-vf", f"scale='min({width},iw)':-2", "-q:v", "3", str(out),
    ], timeout=60)
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size == 0:
        raise MediaToolError(proc.stderr.strip()[-300:] or f"could not convert {source.name}")
    return out
