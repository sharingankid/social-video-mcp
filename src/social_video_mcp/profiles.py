"""Whole profiles: who the account is, its latest posts with their numbers, and the statistics that
describe it (rhythm, typical reach, engagement, best formats, hashtags, top posts).

TikTok and Instagram profiles are read with gallery-dl, YouTube channels with yt-dlp.
"""

from __future__ import annotations

import logging
import re
import statistics
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import gallery
from .config import Settings
from .fetch import _explain, _ydl_opts, run_ydl
from .posts import parse_date, post_meta
from .utils import platform_of

log = logging.getLogger("social_video_mcp.profiles")

MAX_POSTS = 100
_IG_RESERVED = {
    "p", "reel", "reels", "tv", "stories", "explore", "direct", "accounts", "about", "developer", "legal",
    "web", "api", "graphql", "challenge", "session", "emails", "privacy",
}
_HANDLE = re.compile(r"[A-Za-z0-9._-]{1,40}")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class ProfileError(Exception):
    """Readable error, returned to the user as is."""


@dataclass
class ProfilePost:
    url: str
    kind: str  # "video", "photo" or "carousel"
    timestamp: float | None = None
    caption: str = ""
    stats: dict[str, int] = field(default_factory=dict)
    duration: float | None = None
    items: int = 1
    pinned: bool = False
    hashtags: list[str] = field(default_factory=list)
    title: str | None = None  # YouTube
    location: str | None = None  # place tagged on the post


@dataclass
class Profile:
    platform: str
    handle: str
    url: str
    name: str | None = None
    bio: str | None = None
    verified: bool | None = None
    private: bool | None = None
    category: str | None = None
    link: str | None = None
    followers: int | None = None
    following: int | None = None
    likes_total: int | None = None
    posts_total: int | None = None
    posts: list[ProfilePost] = field(default_factory=list)
    has_more: bool = False
    warnings: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------- links


def normalize_profile(ref: str, platform: str | None = None) -> tuple[str, str, str]:
    """Link or @handle -> (platform, profile URL to read, handle)."""
    ref = (ref or "").strip()
    if not ref:
        raise ProfileError("Give a profile link or a @handle.")
    if not re.match(r"^https?://", ref, re.I) and re.search(r"(tiktok|instagram|youtube)\.com/", ref, re.I):
        ref = "https://" + ref
    if re.match(r"^https?://", ref, re.I):
        found = platform_of(ref)
        if found is None:
            raise ProfileError("Profiles can be analyzed on TikTok, Instagram and YouTube.")
        path = urllib.parse.urlsplit(ref).path
        parts = [urllib.parse.unquote(p) for p in path.split("/") if p]
        if found == "tiktok":
            if not parts or not parts[0].startswith("@") or not _HANDLE.fullmatch(parts[0][1:]):
                raise ProfileError("Give a TikTok profile link: tiktok.com/@name.")
            handle = parts[0][1:]
            return "tiktok", f"https://www.tiktok.com/@{handle}", handle
        if found == "instagram":
            if not parts or parts[0].lower() in _IG_RESERVED or not _HANDLE.fullmatch(parts[0]):
                raise ProfileError("Give an Instagram profile link: instagram.com/name.")
            handle = parts[0]
            return "instagram", f"https://www.instagram.com/{handle}/", handle
        return ("youtube", *_youtube_channel(parts))
    handle = ref.lstrip("@")
    if not _HANDLE.fullmatch(handle):
        raise ProfileError(f'"{ref}" is neither a profile link nor a valid @handle.')
    key = (platform or "").strip().lower()
    if key == "tiktok":
        return "tiktok", f"https://www.tiktok.com/@{handle}", handle
    if key == "instagram":
        return "instagram", f"https://www.instagram.com/{handle}/", handle
    if key == "youtube":
        return "youtube", f"https://www.youtube.com/@{handle}/videos", handle
    raise ProfileError(f'Say which platform "@{handle}" is on (tiktok, instagram or youtube), or give its link.')


def _youtube_channel(parts: list[str]) -> tuple[str, str]:
    if not parts:
        raise ProfileError("Give a YouTube channel link: youtube.com/@name.")
    if parts[0].startswith("@"):
        base, handle, rest = f"/{parts[0]}", parts[0][1:], parts[1:]
    elif parts[0] in ("channel", "c", "user") and len(parts) >= 2:
        base, handle, rest = f"/{parts[0]}/{parts[1]}", parts[1], parts[2:]
    else:
        raise ProfileError("Give a YouTube channel link: youtube.com/@name (a video link is not a channel).")
    tab = rest[0] if rest and rest[0] in ("videos", "shorts", "streams") else "videos"
    return f"https://www.youtube.com{base}/{tab}", handle


# --------------------------------------------------------------------------- reading


def get_profile(ref: str, settings: Settings, limit: int = 30, cookies: Path | None = None,
                platform: str | None = None) -> Profile:
    platform, url, handle = normalize_profile(ref, platform)
    limit = max(1, min(limit, MAX_POSTS))
    if platform == "tiktok":
        return _tiktok(url, handle, limit, cookies)
    if platform == "instagram":
        return _instagram(url, handle, limit, cookies)
    return _youtube(url, handle, settings, limit, cookies)


def _first(*values: Any) -> Any:
    return next((v for v in values if v not in (None, "")), None)


def _num(value: Any) -> int | None:
    try:
        return int(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _tiktok(url: str, handle: str, limit: int, cookies: Path | None) -> Profile:
    options = {"tiktok-range": f"1-{limit + 1}", "audio": False, "covers": False, "subtitles": False}

    def attempt(cookiefile: str | None) -> tuple[list[gallery.Entry], list[str]]:
        return gallery.dump(url + "/posts", cookiefile, options)

    try:
        entries, warnings = gallery.with_cookies(cookies, attempt, prefer_cookies=False)
    except gallery.Failed as exc:
        raise ProfileError(gallery.explain(exc, url)) from exc

    profile = Profile("tiktok", handle, url, warnings=_short(warnings))
    seen: set[str] = set()
    for entry in entries:
        meta = entry.meta
        ident = str(meta.get("id") or "")
        if entry.kind != "post" or not ident or ident in seen or not ("imagePost" in meta or "video" in meta):
            continue
        seen.add(ident)
        info = post_meta("tiktok", meta)
        images = info["total_items"]
        author = meta.get("author") if isinstance(meta.get("author"), dict) else {}
        kind = ("carousel" if images > 1 else "photo") if "imagePost" in meta else "video"
        video = meta.get("video") if isinstance(meta.get("video"), dict) else {}
        post_handle = info["author"] or handle
        path = "photo" if "imagePost" in meta else "video"
        profile.posts.append(ProfilePost(
            url=f"https://www.tiktok.com/@{post_handle}/{path}/{ident}",
            kind=kind,
            timestamp=info["timestamp"],
            caption=info["caption"],
            stats=info["stats"],
            duration=float(video["duration"]) if kind == "video" and _num(video.get("duration")) else None,
            items=max(images, 1),
            pinned=bool(meta.get("isPinnedItem")),
            hashtags=info["hashtags"],
            location=info["location"],
        ))
        if profile.name is None and author:
            stats = meta.get("authorStats") if isinstance(meta.get("authorStats"), dict) else {}
            profile.handle = author.get("uniqueId") or handle
            profile.name = author.get("nickname")
            profile.bio = author.get("signature") or None
            profile.verified = author.get("verified")
            profile.private = author.get("privateAccount")
            profile.followers = _num(stats.get("followerCount"))
            profile.following = _num(stats.get("followingCount"))
            profile.likes_total = _num(_first(stats.get("heartCount"), stats.get("heart")))
            profile.posts_total = _num(stats.get("videoCount"))
            bio_link = author.get("bioLink") if isinstance(author.get("bioLink"), dict) else {}
            profile.link = bio_link.get("link") or None
    profile.has_more = len(profile.posts) > limit
    profile.posts = profile.posts[:limit]
    if not profile.posts:
        raise ProfileError("No post could be read on this TikTok profile (empty, private, or blocked for now).")
    return profile


def _instagram(url: str, handle: str, limit: int, cookies: Path | None) -> Profile:
    def attempt(cookiefile: str | None) -> tuple[list[gallery.Entry], list[str], dict[str, Any]]:
        entries, warnings = gallery.dump(url + "posts/", cookiefile, {"max-posts": limit + 1, "videos": True})
        try:
            info_entries, _ = gallery.dump(url + "info/", cookiefile)
            user = next((e.meta for e in info_entries if e.kind == "post"), {})
        except gallery.Failed as exc:
            warnings.append(f"profile details unavailable: {exc}")
            user = {}
        return entries, warnings, user

    try:
        # Instagram only lists a profile's posts to a logged-in account.
        entries, warnings, user = gallery.with_cookies(cookies, attempt, prefer_cookies=True)
    except gallery.Failed as exc:
        raise ProfileError(gallery.explain(exc, url)) from exc

    profile = Profile("instagram", user.get("username") or handle, url, warnings=_short(warnings), **instagram_user(user))
    files: dict[str, list[dict[str, Any]]] = {}
    order: list[tuple[str, dict[str, Any]]] = []
    for entry in entries:
        code = str(entry.meta.get("post_shortcode") or "")
        if not code:
            continue
        if entry.kind == "post" and code not in files:
            files[code] = []
            order.append((code, entry.meta))
        elif entry.kind == "file":
            files.setdefault(code, []).append(entry.meta)
            if not any(c == code for c, _ in order):
                order.append((code, entry.meta))
    for code, meta in order:
        info = post_meta("instagram", meta)
        count = info["total_items"] or len(files.get(code, [])) or 1
        has_video = any(f.get("video_url") for f in files.get(code, []))
        kind = "carousel" if count > 1 else ("video" if has_video else "photo")
        profile.posts.append(ProfilePost(
            url=f"https://www.instagram.com/p/{code}/",
            kind=kind,
            timestamp=info["timestamp"],
            caption=info["caption"],
            stats=info["stats"],
            items=count,
            pinned=bool(meta.get("pinned")),
            hashtags=info["hashtags"],
            location=info["location"],
        ))
        if profile.name is None and meta.get("fullname"):
            profile.name = meta.get("fullname")
    profile.has_more = len(profile.posts) > limit
    profile.posts = profile.posts[:limit]
    if not profile.posts and not user:
        raise ProfileError("Nothing could be read on this Instagram profile (private, or the account's cookies expired).")
    return profile


def instagram_user(user: dict[str, Any]) -> dict[str, Any]:
    """Profile fields from gallery-dl's Instagram "info" data, whichever API answered.

    The REST API gives follower_count / following_count / media_count; the web API gives edge_* counts.
    gallery-dl also adds count_* fields that stay at 0 when it did not fill them, and "category" is
    gallery-dl's own (the extractor name): neither can be trusted."""

    def edge(key: str) -> Any:
        value = user.get(key)
        return value.get("count") if isinstance(value, dict) else None

    def count(*values: Any) -> int | None:
        numbers = [_num(v) for v in values]
        return next((n for n in numbers if n), next((n for n in numbers if n is not None), None))

    return {
        "name": user.get("full_name") or None,
        "bio": user.get("biography") or None,
        "verified": user.get("is_verified"),
        "private": user.get("is_private"),
        "category": user.get("category_name") or None,
        "link": user.get("external_url") or None,
        "followers": count(user.get("follower_count"), edge("edge_followed_by"), user.get("count_followed")),
        "following": count(user.get("following_count"), edge("edge_follow"), user.get("count_follow")),
        "posts_total": count(user.get("media_count"), edge("edge_owner_to_timeline_media"), user.get("count_media")),
    }


def _youtube(url: str, handle: str, settings: Settings, limit: int, cookies: Path | None) -> Profile:
    import yt_dlp
    from yt_dlp.utils import DownloadError

    def attempt(cookiefile: str | None) -> dict[str, Any]:
        opts = _ydl_opts(settings, cookiefile, noplaylist=False, playlist_items=f"1:{limit + 1}",
                         extractor_args={"youtubetab": {"approximate_date": [""]}})
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        info = run_ydl(cookies, attempt, prefer_cookies=False)
    except DownloadError as exc:
        raise ProfileError(_explain(exc, url)) from exc

    profile = Profile(
        "youtube", (info.get("uploader_id") or "").lstrip("@") or handle, url,
        name=_first(info.get("channel"), info.get("uploader")),
        bio=info.get("description") or None,
        followers=_num(info.get("channel_follower_count")),
        verified=info.get("channel_is_verified"),
    )
    shorts = url.rstrip("/").endswith("/shorts")
    for entry in info.get("entries") or []:
        if not entry or not entry.get("id"):
            continue
        video_url = (f"https://www.youtube.com/shorts/{entry['id']}" if shorts
                     else f"https://www.youtube.com/watch?v={entry['id']}")
        timestamp = _first(entry.get("timestamp"), entry.get("release_timestamp"))
        if timestamp is None and entry.get("upload_date"):
            timestamp = datetime.strptime(entry["upload_date"], "%Y%m%d").replace(tzinfo=UTC).timestamp()
        profile.posts.append(ProfilePost(
            url=video_url,
            kind="video",
            timestamp=parse_date(timestamp),
            caption=entry.get("description") or "",
            title=entry.get("title"),
            stats={k: v for k, v in (("views", _num(entry.get("view_count"))),) if v is not None},
            duration=float(entry["duration"]) if entry.get("duration") else None,
        ))
    profile.has_more = len(profile.posts) > limit
    profile.posts = profile.posts[:limit]
    if not profile.posts:
        raise ProfileError("No video could be read on this channel tab.")
    profile.warnings.append("YouTube lists give approximate dates, and only views (no likes or comments per video).")
    return profile


def _short(warnings: list[str]) -> list[str]:
    seen = list(dict.fromkeys(w.strip() for w in warnings if w.strip()))
    return [w[:200] for w in seen[:5]]


# --------------------------------------------------------------------------- statistics


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def engagement(post: ProfilePost) -> float | None:
    """(likes + comments + shares) / views, in %."""
    views = post.stats.get("views")
    if not views:
        return None
    total = sum(post.stats.get(k, 0) for k in ("likes", "comments", "shares"))
    return 100 * total / views


def reach(post: ProfilePost) -> int | None:
    """What ranks posts: views when the site gives them, otherwise likes."""
    return post.stats.get("views", post.stats.get("likes"))


def summarize(profile: Profile, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    posts = profile.posts
    dated = sorted(p.timestamp for p in posts if p.timestamp and not p.pinned)
    out: dict[str, Any] = {"count": len(posts), "kinds": Counter(p.kind for p in posts)}
    if dated:
        out["first"], out["last"] = dated[0], dated[-1]
        out["days_since_last"] = max(0.0, (now - dated[-1]) / 86400)
        span = (dated[-1] - dated[0]) / 86400
        if len(dated) >= 2 and span > 0:
            out["per_week"] = (len(dated) - 1) / span * 7
            gaps = [(b - a) / 86400 for a, b in zip(dated, dated[1:], strict=False)]
            out["median_gap_days"] = statistics.median(gaps)
        # The computer's time zone: the user reads "18h" as their own evening.
        local = [datetime.fromtimestamp(t).astimezone() for t in dated]
        out["timezone"] = "/".join(dict.fromkeys(time.tzname)) or "local time"  # e.g. CET/CEST
        days = Counter(d.weekday() for d in local)
        out["weekdays"] = [(WEEKDAYS[d], n) for d, n in days.most_common()]
        hours = Counter(d.hour for d in local)
        out["hours"] = [(h, n) for h, n in hours.most_common(3)]
    for key in ("views", "likes", "comments", "shares", "saves"):
        values = [p.stats[key] for p in posts if key in p.stats]
        if values:
            out[key] = {"median": _median(values), "mean": statistics.fmean(values), "max": max(values),
                        "total": sum(values), "n": len(values)}
    rates = [r for r in (engagement(p) for p in posts) if r is not None]
    if rates:
        out["engagement_median"] = _median(rates)
    if profile.followers and "likes" in out:
        out["likes_per_follower"] = 100 * out["likes"]["median"] / profile.followers
    if profile.followers and "views" in out:
        out["views_per_follower"] = 100 * out["views"]["median"] / profile.followers
    by_kind: dict[str, float] = {}
    for kind in out["kinds"]:
        values = [reach(p) for p in posts if p.kind == kind and reach(p) is not None]
        if values:
            by_kind[kind] = _median(values)  # type: ignore[assignment]
    out["reach_by_kind"] = by_kind
    durations = [p.duration for p in posts if p.duration]
    if durations:
        out["duration_median"] = _median(durations)
    tags = Counter(t.lower() for p in posts for t in p.hashtags)
    out["hashtags"] = tags.most_common(10)
    ranked = sorted((p for p in posts if reach(p) is not None), key=lambda p: reach(p) or 0, reverse=True)
    out["top"] = ranked[:5]
    out["ranked_by"] = "views" if any("views" in p.stats for p in posts) else "likes"
    return out


def top_posts(profile: Profile, count: int) -> list[ProfilePost]:
    ranked = sorted((p for p in profile.posts if reach(p) is not None), key=lambda p: reach(p) or 0, reverse=True)
    picked = ranked[:count]
    if len(picked) < count:  # no numbers: the latest posts
        picked += [p for p in profile.posts if p not in picked][: count - len(picked)]
    return picked
