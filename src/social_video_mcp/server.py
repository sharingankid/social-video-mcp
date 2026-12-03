""""social-video" MCP server: what Claude needs to summarize TikTok, Instagram and YouTube videos, photo posts,
carousels, playlists and whole profiles.

The server summarizes nothing itself (no API key): it returns metadata, timestamped transcripts, key
frames, photos and statistics, and Claude writes the summary.
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import os
import sys
from pathlib import Path
from typing import Annotated, Any, Literal

import anyio.to_thread
from mcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
)
from mcp.server.mcpserver import Context, Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from . import __version__, gallery
from . import prospects as pros
from .accounts import (
    Account,
    AccountError,
    account_hint,
    add_account,
    list_accounts,
    remove_account,
    resolve_account,
    set_default,
)
from .config import ENV, Settings
from .fetch import FetchError, Media, fetch_info, get_media, is_url, to_local_path
from .frames import MediaToolError, extract_frames, frame_times, probe
from .messaging import (
    MESSAGING_PLATFORMS,
    MessagingError,
    Recipient,
    check_text,
    parse_recipient,
)
from .messaging.errors import MaybeSentError, NotSentError
from .messaging.guard import MessageGuard
from .playlists import (
    LINK_LIST,
    PlaylistError,
    PlaylistPage,
    PlaylistStore,
    describe_kind,
    list_playlist,
    page_from_links,
)
from .posts import (
    Post,
    PostError,
    PostItem,
    get_post,
    get_post_info,
    is_post_link,
    view_image,
)
from .profiles import (
    Profile,
    ProfileError,
    ProfilePost,
    engagement,
    get_profile,
    normalize_profile,
    summarize,
    top_posts,
)
from .transcribe import (
    Transcript,
    TranscriptionError,
    WhisperTranscriber,
    get_transcript,
)
from .utils import (
    PLATFORM_LABELS,
    PLATFORMS,
    fmt_date,
    fmt_num,
    fmt_percent,
    fmt_ts,
    name_key,
    normalize_language,
    platform_of,
    plural,
    shorten,
)

logging.basicConfig(
    stream=sys.stderr,  # never stdout: it is the MCP protocol channel
    level=os.environ.get(ENV + "LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("social_video_mcp")

SETTINGS = Settings.from_env()
WHISPER = WhisperTranscriber(SETTINGS)
STORE = PlaylistStore(SETTINGS.playlists_file)
GUARD = MessageGuard(SETTINGS)

MAX_PLAYLIST_FRAMES = 12  # across all videos, to stay under the clients' output limit
PLAYLIST_TRANSCRIPT_CHARS = 3_000  # per video, when analyzing a playlist
MAX_POST_IMAGES = 20  # an Instagram carousel holds 20 items at most
MAX_PROFILE_IMAGES = 12  # across the top posts of a profile
PROFILE_TRANSCRIPT_CHARS = 2_500  # per top post

INSTRUCTIONS = """\
Tools to summarize TikTok, Instagram and YouTube videos and playlists (or local video files).

One video: `video_analyze` with the link (TikTok, Instagram reel, YouTube video or Short). It returns the
metadata (author, description, statistics), the timestamped transcript and key frames, including the very
first one (the hook). `video_info` is enough for statistics; `video_transcribe` for the text only.

Playlists: the notebook keeps playlists under a name ("my AI ideas playlist"). `playlists` lists them,
`playlist_save` adds one, `playlist_remove` removes one. `playlist_read` lists the videos of a playlist
(saved name or link) without downloading them; `playlist_analyze` analyzes them in batches (use `start`
to continue). A playlist is either a list link (TikTok collection or playlist, YouTube playlist or channel,
profile) or a list of video links. The link list is for when the site refuses to give the list itself
(blocked TikTok collection, Instagram saved posts): collect the video links in the user's browser, then
save them.

Photo posts and carousels: `post_analyze` with an Instagram post (instagram.com/p/…) or a TikTok photo post
(tiktok.com/@name/photo/…). It returns the caption, the numbers and every photo as an image (plus a frame and
the transcript of each video in a carousel). Read the text written on the images: on carousels it usually
carries the message. `video_analyze` also accepts these links and hands them over.

Profiles: `profile_analyze` reads a whole TikTok, Instagram or YouTube profile: who it is (bio, audience), its
latest posts with their numbers, statistics (posting rhythm, typical reach, engagement, best formats and days,
hashtags) and an in-depth look at its best posts. Instagram posts and profiles need a saved Instagram account.

Accounts: `accounts` lists the saved accounts per platform. The `account` parameter picks which one to use
for private content; left empty, the platform's default account or the saved playlist's account is used.
Public videos are read without an account. Cookies are added by the user, from the command line: never ask
for them in the conversation and never open the cookie files.

Always write the summary yourself from what the tools return, without inventing what is not there. If a
transcript is empty (music only), rely on the description and the frames. The first call that uses Whisper
can take a minute or two.
"""

MESSAGING_INSTRUCTIONS = """
Messages (enabled on this computer): `message_send` sends ONE direct message on Instagram or TikTok, from a
saved account, to ONE person. Only send a message the user asked for, with the recipient and wording they
approved. Every message is confirmed by the user before it leaves: a dialog when the client has one,
otherwise a 6-digit code returned with a preview, which you may only pass back after showing the preview
and getting an explicit yes. Never send the same text to a list of people, never send unsolicited or
promotional messages to strangers, and never retry a message whose outcome is unknown. `dry_run=true`
checks that a conversation can be opened, without sending anything.
Several accounts: the user may have several saved accounts on a platform. Use the one they name; if they
name none and several exist, ask which one sends (the server refuses to guess). The limits count all the
accounts of a platform together: never switch to another account to get around a limit.
"""

PROSPECT_INSTRUCTIONS = """
Prospect research (enabled on this computer): find Instagram or TikTok business accounts that may need what
the user offers, and prepare one message per person. The user reads, edits and sends each message themselves:
these tools never send anything.
1. `prospect_campaign_save`: who is looked for (platform, city, niche words, hashtags, seed accounts, follower
   range) and the offer. If the offer is missing, ask the user for it: every message is built on it.
2. `prospect_find`: reads profiles at a person's pace (20 to 30 seconds each, 40 at most per run: start with
   10), scores how well each one fits, with the reasons, and keeps them in the list. Sources: on Instagram,
   accounts followed by the seed accounts (a supplier, a school, or a prospect who follows her peers: the best
   source), the reading account's saved posts, handles the user gives, or hashtags (Instagram currently
   refuses them: say so and use seeds); on TikTok, saved or liked posts of the reading account, or handles.
3. For each prospect worth it, best scores first: `prospect_view`, then look at their content (`post_analyze`
   on their best or latest post, `profile_analyze` if needed), write a message for this person only, and
   `prospect_save_draft`.
4. `prospect_list` and `prospect_export` (Markdown + CSV) to work through the list; `prospect_update` when the
   user has sent a message, got an answer, or was told no.
Writing a message: the campaign's tone (tu/vous), 300 to 600 characters, a first sentence about something
true and specific you saw on their profile, then the offer tied to their situation, one simple question,
and a last line that makes saying no easy. Say who the user is. Never invent a detail, a compliment on
something you did not see, a shared acquaintance or a past visit; never pose as a customer; no false urgency
or fake discount. Each message is written for one person: the server refuses near-identical ones. Only
business accounts (a trade, a shop, a creator selling a service): skip private individuals and anyone who
may be under 18. When someone says no or asks to be left alone, `prospect_update` with status
do_not_contact: they are never proposed again. Advise sending a few messages a day by hand, spread out.
Never pass a prospect message to `message_send`: the user sends prospect messages themselves.
"""

mcp = MCPServer(
    "social-video",
    title="Social video — TikTok, Instagram, YouTube",
    instructions=INSTRUCTIONS + (MESSAGING_INSTRUCTIONS if SETTINGS.messaging_enabled else "")
    + (PROSPECT_INSTRUCTIONS if SETTINGS.prospects_enabled else ""),
    version=__version__,
)

READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
LOCAL_READ = ToolAnnotations(readOnlyHint=True, openWorldHint=False)

Source = Annotated[
    str,
    Field(
        description=(
            "Link to a TikTok video or photo post, an Instagram reel or post (photos, carousel), a YouTube video "
            "or Short, or path to a local video file (Windows paths like C:\\… are accepted)."
        )
    ),
]
PlaylistRef = Annotated[
    str,
    Field(
        description=(
            "Name of a saved playlist (see the playlists tool), or link to a list: TikTok collection or "
            "playlist, YouTube playlist or channel, profile."
        )
    ),
]
Language = Annotated[
    str | None,
    Field(description="Spoken language if you know it (en, fr, es…). Empty = automatic detection."),
]
AccountName = Annotated[
    str | None,
    Field(
        description=(
            "Name of the account to use for private content (see the accounts tool). Empty = the platform's "
            "default account, or the one attached to the saved playlist. Not needed for a public video."
        )
    ),
]
TranscriptionMode = Literal["auto", "whisper", "subtitles", "none"]
TRANSCRIPTION_HELP = (
    "auto = the site's subtitles if they are in the spoken language, otherwise local Whisper; "
    "whisper = always Whisper; subtitles = only the site's; none = no text."
)
NO_AUDIO = "no audio track"


# --------------------------------------------------------------------------- rendering


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]


def _who(meta: dict[str, Any]) -> str:
    uploader, channel = meta.get("uploader"), meta.get("channel")
    platform = platform_of(meta.get("webpage_url") or "")
    if platform == "youtube":
        return channel or uploader or meta.get("title") or "video"
    handle, name = (channel, uploader) if platform == "instagram" else (uploader, channel)
    if not handle:
        return name or meta.get("title") or "video"
    who = f"@{handle}"
    if name and name != handle:
        who += f" ({name})"
    return who


def _meta_lines(meta: dict[str, Any]) -> list[str]:
    lines = []
    platform = platform_of(meta.get("webpage_url") or "")
    if platform:
        lines.append(f"- Platform: {PLATFORM_LABELS[platform]}")
    if meta.get("webpage_url"):
        lines.append(f"- Link: {meta['webpage_url']}")
    if meta.get("source_path"):
        lines.append(f"- File: {meta['source_path']}")
    if platform == "youtube" and meta.get("title"):
        lines.append(f"- Title: {meta['title']}")

    facts = []
    if meta.get("duration"):
        facts.append(f"duration {fmt_ts(meta['duration'])}")
    published = fmt_date(meta.get("upload_date"), meta.get("timestamp"))
    if published:
        facts.append(f"published {published}")
    if facts:
        lines.append("- " + _upper_first(" · ".join(facts)))

    stat_keys = (
        ("views", "view_count"), ("likes", "like_count"), ("comments", "comment_count"),
        ("shares", "repost_count"), ("saves", "save_count"),
    )
    stats = [f"{fmt_num(meta[k])} {label}" for label, k in stat_keys if isinstance(meta.get(k), (int, float))]
    if stats:
        lines.append("- Stats: " + " · ".join(stats))
    views = meta.get("view_count")
    if isinstance(views, (int, float)) and views > 0:
        parts = [("likes", "like_count"), ("comments", "comment_count"), ("shares", "repost_count")]
        present = [(label, meta[k]) for label, k in parts if isinstance(meta.get(k), (int, float))]
        if present:
            formula = " + ".join(label for label, _ in present)
            if len(present) > 1:
                formula = f"({formula})"
            lines.append(
                f"- Engagement rate: {fmt_percent(100 * sum(v for _, v in present) / views)} ({formula} / views)"
            )
    if meta.get("track"):
        artists = meta.get("artists") or []
        lines.append(f"- Sound: {meta['track']}" + (f" — {', '.join(artists)}" if artists else ""))
    if meta.get("hashtags"):
        lines.append("- Hashtags: " + " ".join(f"#{t}" for t in meta["hashtags"]))
    if meta.get("source_infos"):
        lines.append(f"- Info source: {meta['source_infos']}")
    return lines


def shorten_block(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + " […]"


def render_header(meta: dict[str, Any]) -> str:
    lines = [f"# Video — {_who(meta)}", *_meta_lines(meta)]
    if meta.get("description"):
        lines += ["", "## Description", shorten_block(meta["description"], 4000)]
    return "\n".join(lines)


def render_transcript(
    transcript: Transcript | None, note: str | None, *, heading: str = "##", max_chars: int = 60_000
) -> str:
    if transcript is None:
        return f"{heading} Transcript\n{note or 'Not requested.'}"
    if transcript.method == NO_AUDIO:
        return f"{heading} Transcript\nThe video has no audio track: nothing to transcribe."
    title = f"{heading} Transcript — {transcript.method}"
    if transcript.language and "Whisper" in transcript.method:
        prob = transcript.language_probability
        title += f", detected language: {transcript.language}" + (f" ({prob:.0%})" if prob else "")
    if transcript.is_empty:
        return f"{title}\nNo speech detected (music only, or text shown on screen only)."
    return f"{title}\n{transcript.to_text(max_chars=max_chars)}"


def _playlist_title(page: PlaylistPage, saved: dict[str, Any] | None) -> list[str]:
    name = saved["name"] if saved else (page.title or "Playlist")
    kind = page.kind + (f" ({plural(page.total, 'video')})" if page.total is not None else "")
    lines = [f"# Playlist — {name}", f"- Type: {kind}"]
    if page.owner:
        lines.append(f"- Owner: @{page.owner}")
    if saved and page.title and name_key(page.title) != name_key(saved["name"]):
        lines.append(f"- Title on the site: {page.title}")
    if page.url:
        lines.append(f"- {'Source' if page.kind == LINK_LIST else 'Link'}: {page.url}")
    if saved and saved.get("account"):
        lines.append(f"- Account used: {saved['account']}")
    if saved and saved.get("note"):
        lines.append(f"- Note: {saved['note']}")
    return lines


def _range_line(page: PlaylistPage, verb: str) -> str:
    first, last = page.entries[0].index, page.entries[-1].index
    line = f"- Videos {verb}: #{first} to #{last}"
    if page.has_more:
        return line + f" — there are more: call again with start={last + 1}"
    return line + " — end of the list"


def _empty_playlist_text(page: PlaylistPage) -> str:
    if page.start > 1:
        return f"No video from #{page.start} on: this is the end of the list."
    return (
        "No video found. The list may be empty or private, or the site requires being logged in: try with the "
        "account that has access (account parameter), or collect the video links in the user's browser and save "
        "them as a link list."
    )


def render_playlist_page(page: PlaylistPage, saved: dict[str, Any] | None) -> str:
    lines = _playlist_title(page, saved)
    if not page.entries:
        return "\n".join([*lines, "", _empty_playlist_text(page)])
    lines += [_range_line(page, "listed"), ""]
    for entry in page.entries:
        m = entry.meta
        if not m:
            lines.append(f"{entry.index}. {entry.url}")
            continue
        who = _who({**m, "webpage_url": entry.url}) if (m.get("uploader") or m.get("channel")) else "?"
        text = m.get("title") if platform_of(entry.url) == "youtube" and m.get("title") else None
        desc = shorten(text or m.get("description") or m.get("title") or "(no description)", 140)
        facts = []
        if m.get("duration"):
            facts.append(fmt_ts(m["duration"]))
        for key, label in (("view_count", "views"), ("like_count", "likes")):
            if isinstance(m.get(key), (int, float)):
                facts.append(f"{fmt_num(m[key])} {label}")
        published = fmt_date(m.get("upload_date"), m.get("timestamp"))
        if published:
            facts.append(published)
        details = " · ".join(facts)
        lines.append(f"{entry.index}. {who} — {desc}")
        lines.append(f"   {details + ' — ' if details else ''}{entry.url}")
    return "\n".join(lines)


def render_video_block(
    number: int, total: int, index: int, meta: dict[str, Any], transcript: Transcript | None, note: str | None
) -> str:
    lines = [f"## Video {number}/{total} (#{index} in the list) — {_who(meta)}", *_meta_lines(meta)]
    if meta.get("description"):
        lines.append(f"- Description: {shorten(meta['description'], 600)}")
    lines += ["", render_transcript(transcript, note, heading="###", max_chars=PLAYLIST_TRANSCRIPT_CHARS)]
    return "\n".join(lines)


_KIND_LABELS = {"carousel": "Carousel", "photo": "Photo post", "video": "Video post"}


def post_as_meta(post: Post) -> dict[str, Any]:
    """The post in the shape of the video metadata, for the shared renderers."""
    handle_key, name_key_ = ("channel", "uploader") if post.platform == "instagram" else ("uploader", "channel")
    meta: dict[str, Any] = {
        "webpage_url": post.url,
        handle_key: post.author,
        name_key_: post.author_name,
        "description": post.caption,
        "timestamp": post.timestamp,
        "hashtags": post.hashtags,
        "track": post.music,
    }
    for key, stat in (("view_count", "views"), ("like_count", "likes"), ("comment_count", "comments"),
                      ("repost_count", "shares"), ("save_count", "saves")):
        if stat in post.stats:
            meta[key] = post.stats[stat]
    return {k: v for k, v in meta.items() if v not in (None, "", [])}


def _content_line(post: Post, shown: int) -> str:
    photos = sum(1 for i in post.items if i.kind == "image")
    videos = len(post.items) - photos
    parts = [plural(photos, "photo")] if photos else []
    if videos:
        parts.append(plural(videos, "video"))
    line = f"- Content: {plural(post.total_items, 'item')}"
    if post.total_items > 1 or videos:
        line += f" ({', '.join(parts)}{' downloaded' if len(post.items) < post.total_items else ''})"
    if 0 < shown < post.total_items:
        line += f"; items 1 to {shown} are shown below"
    return line


def render_post_header(post: Post, shown: int, heading: str = "#") -> str:
    meta = post_as_meta(post)
    lines = [f"{heading} {_KIND_LABELS[post.kind]} — {_who(meta)}", *_meta_lines(meta), _content_line(post, shown)]
    if post.location:
        lines.append(f"- Location: {post.location}")
    if post.platform == "instagram" and "views" not in post.stats:
        lines.append("- Note: Instagram gives no view count for photo posts")
    if post.caption:
        lines += ["", f"{heading}# Caption", shorten_block(post.caption, 4000)]
    return "\n".join(lines)


def _item_label(post: Post, item: PostItem) -> str:
    label = f"Item {item.number}/{post.total_items}"
    if item.kind == "image":
        size = f" ({item.width}×{item.height})" if item.width and item.height else ""
        return f"{label} — photo{size}"
    length = f", {fmt_ts(item.duration)}" if item.duration else ""
    return f"{label} — video{length} (first frame)"


def _who_profile(profile: Profile) -> str:
    who = f"@{profile.handle}" if profile.platform != "youtube" or not profile.name else profile.name
    if profile.name and profile.platform != "youtube" and profile.name != profile.handle:
        who += f" ({profile.name})"
    return who


def _post_facts(post: ProfilePost) -> str:
    facts = [_KIND_LABELS[post.kind].split()[0].lower() if post.kind != "carousel" else f"carousel of {post.items}"]
    if post.duration:
        facts[-1] += f" {fmt_ts(post.duration)}"
    for key in ("views", "likes", "comments", "shares", "saves"):
        if key in post.stats:
            facts.append(f"{fmt_num(post.stats[key])} {key}")
    rate = engagement(post)
    if rate is not None:
        facts.append(f"{fmt_percent(rate)} engagement")
    return " · ".join(facts)


def _post_line(number: int, post: ProfilePost) -> str:
    date = fmt_date(None, post.timestamp) or "date?"
    text = shorten(post.title or post.caption or "(no caption)", 110)
    pinned = " (pinned)" if post.pinned else ""
    return f"{number}. {date}{pinned} — {_post_facts(post)}\n   {text} — {post.url}"


def _rhythm(per_week: float) -> str:
    if per_week >= 1:
        return f"{per_week:.1f} posts a week"
    per_month = per_week * 30 / 7
    if per_month >= 1:
        return f"{per_month:.1f} posts a month"
    return f"about one post every {7 / per_week:.0f} days"


def render_profile(profile: Profile, stats: dict[str, Any]) -> str:
    label = PLATFORM_LABELS[profile.platform]
    lines = [f"# Profile — {_who_profile(profile)} · {label}", f"- Link: {profile.url}"]
    if profile.bio:
        lines.append(f"- Bio: {shorten(profile.bio, 400)}")
    audience = []
    for value, word in ((profile.followers, "followers"), (profile.following, "following"),
                        (profile.likes_total, "likes in total"), (profile.posts_total, "posts")):
        if value is not None:
            audience.append(f"{fmt_num(value)} {word}")
    if audience:
        lines.append("- Audience: " + " · ".join(audience))
    flags = [w for w, on in (("verified", profile.verified), ("private", profile.private)) if on]
    if profile.category:
        flags.append(f"category: {profile.category}")
    if profile.link:
        flags.append(f"link in bio: {profile.link}")
    if flags:
        lines.append("- " + _upper_first(" · ".join(flags)))
    read = f"the latest {plural(len(profile.posts), 'post')}"
    more = profile.has_more or (profile.posts_total or 0) > len(profile.posts)
    lines.append(f"- Read: {read}" + (" (the profile has more)" if more else " (all of them)"))
    for warning in profile.warnings:
        lines.append(f"- Note: {warning}")

    lines += ["", f"## Statistics ({read})"]
    kinds = stats["kinds"]
    lines.append("- Formats: " + " · ".join(f"{n} {k}{'s' if n > 1 else ''}" for k, n in kinds.most_common()))
    if "first" in stats:
        period = f"{fmt_date(None, stats['first'])} → {fmt_date(None, stats['last'])}"
        lines.append(f"- Period: {period}; last post {stats['days_since_last']:.0f} days ago")
    if "per_week" in stats:
        lines.append(f"- Rhythm: {_rhythm(stats['per_week'])} (median gap {stats['median_gap_days']:.1f} days)")
    for key in ("views", "likes", "comments", "shares", "saves"):
        if key in stats:
            v = stats[key]
            lines.append(f"- {key.capitalize()}: median {fmt_num(v['median'])} · mean {fmt_num(v['mean'])} · "
                         f"best {fmt_num(v['max'])}" + (f" ({v['n']} posts with this number)" if v["n"] < stats["count"] else ""))
    if "engagement_median" in stats:
        lines.append(f"- Engagement: median {fmt_percent(stats['engagement_median'])} ((likes + comments + shares) / views)")
    if "views_per_follower" in stats:
        lines.append(f"- Reach: a typical post is seen by {fmt_percent(stats['views_per_follower'])} of the followers (median views / followers)")
    if "likes_per_follower" in stats:
        lines.append(f"- Likes per follower: {fmt_percent(stats['likes_per_follower'])} (median likes / followers)")
    by_kind = stats.get("reach_by_kind") or {}
    if len(by_kind) > 1:
        unit = stats["ranked_by"]
        lines.append("- Typical " + unit + " by format: " + " · ".join(
            f"{k}s {fmt_num(v)}" for k, v in sorted(by_kind.items(), key=lambda kv: -kv[1])))
    if "duration_median" in stats:
        lines.append(f"- Video length: median {fmt_ts(stats['duration_median'])}")
    if stats.get("weekdays"):
        zone = stats.get("timezone", "local time")
        lines.append(f"- Posting days ({zone}): " + ", ".join(f"{d} ({n})" for d, n in stats["weekdays"][:4]))
        lines.append(f"- Posting hours ({zone}): " + ", ".join(f"{h:02d}h ({n})" for h, n in stats.get("hours", [])))
    if stats.get("hashtags"):
        lines.append("- Hashtags: " + " ".join(f"#{t} ({n})" for t, n in stats["hashtags"]))

    if stats.get("top"):
        lines += ["", f"## Best posts (by {stats['ranked_by']})"]
        lines += [_post_line(i, p) for i, p in enumerate(stats["top"], start=1)]
    lines += ["", "## Latest posts"]
    lines += [_post_line(i, p) for i, p in enumerate(profile.posts, start=1)]
    return "\n".join(lines)


# --------------------------------------------------------------------------- steps


async def _progress(ctx: Context | None, step: float, total: float, message: str) -> None:
    log.info(message)
    if ctx is None:
        return
    try:
        await ctx.report_progress(step, total, message)
    except Exception:  # noqa: BLE001 — progress is optional
        pass


def _cookies_for(source: str | None, account: str | None, *, strict: bool = True) -> Path | None:
    """Cookie file of the account to use for this link (None: read without an account)."""
    if not source or not is_url(source):
        return None
    try:
        found = resolve_account(SETTINGS, platform_of(source), account, strict=strict)
    except AccountError as exc:
        raise ToolError(str(exc)) from exc
    return found.path if found else None


def _with_hint(message: str, source: str, cookies: Path | None) -> str:
    if cookies is not None or not is_url(source):
        return message
    return message + account_hint(SETTINGS, platform_of(source))


async def _load_media(source: str, language: str | None, account: str | None) -> Media:
    cookies = _cookies_for(source, account)
    try:
        return await anyio.to_thread.run_sync(get_media, source, SETTINGS, language, cookies)
    except FetchError as exc:
        raise ToolError(_with_hint(str(exc), source, cookies)) from exc


def _item_media(post: Post, item: PostItem) -> Media:
    """A video of a post, as a regular video (its own folder for the transcript and frames)."""
    workdir = Path(post.workdir) / f"item_{item.number:02d}"
    workdir.mkdir(parents=True, exist_ok=True)
    meta = post_as_meta(post)
    if item.duration:
        meta["duration"] = item.duration
    return Media(post.url, post.path(item), workdir, meta)


async def _has_video(media: Media) -> bool:
    try:
        return (await anyio.to_thread.run_sync(probe, media.video_path)).has_video
    except MediaToolError:
        return True


async def _load_any(
    source: str, language: str | None, account: str | None, *, strict: bool = True, max_items: int = MAX_POST_IMAGES
) -> tuple[Media | None, Post | None]:
    """A video (Media) or a photo post / carousel (Post). A post made of one video comes back as a video."""
    cookies = _cookies_for(source, account, strict=strict)
    remote = is_url(source)
    platform = platform_of(source) if remote else None

    async def as_post() -> Post:
        return await anyio.to_thread.run_sync(get_post, source, SETTINGS, cookies, max_items)

    if remote and is_post_link(source):
        try:
            post = await as_post()
        except PostError as exc:
            if platform == "instagram":  # a video post can still be read by yt-dlp
                try:
                    return await anyio.to_thread.run_sync(get_media, source, SETTINGS, language, cookies), None
                except FetchError:
                    pass
            raise ToolError(_with_hint(str(exc), source, cookies)) from exc
        if post.kind == "video":
            return _item_media(post, post.items[0]), None
        return None, post

    try:
        media = await anyio.to_thread.run_sync(get_media, source, SETTINGS, language, cookies)
    except FetchError as exc:
        if platform == "tiktok":  # a photo post behind a /video/ link
            try:
                return None, await as_post()
            except PostError:
                pass
        raise ToolError(_with_hint(str(exc), source, cookies)) from exc
    if platform == "tiktok" and not await _has_video(media):  # yt-dlp only got the music of a photo post
        try:
            return None, await as_post()
        except PostError as exc:
            log.info("Photo post fallback failed: %s", exc)
    return media, None


async def _post_content(
    post: Post, images: int, transcription: TranscriptionMode, language: str | None,
    *, heading: str = "#", transcript_chars: int = 6_000,
) -> list[Any]:
    """Header text, then each photo (and the first frame and transcript of each video)."""
    shown = post.items[:images]
    content: list[Any] = [render_post_header(post, len(shown) if images else 0, heading)]
    for item in shown:
        label = _item_label(post, item)
        try:
            path = await anyio.to_thread.run_sync(view_image, post, item, SETTINGS.frame_width)
        except MediaToolError as exc:
            content.append(f"{label}: could not be shown ({exc})")
            continue
        content.append(label)
        content.append(Image(path=path))
        if item.kind == "video" and transcription != "none":
            transcript, note = await _transcribe(_item_media(post, item), transcription, language)
            content.append(f"Item {item.number}: " + render_transcript(
                transcript, note, heading="", max_chars=transcript_chars).lstrip())
    return content


async def _transcribe(media: Media, mode: TranscriptionMode, language: str | None) -> tuple[Transcript | None, str | None]:
    """Returns (transcript, note). An error here does not block the rest of the analysis."""
    if mode == "none":
        return None, "Not requested."
    try:
        info = await anyio.to_thread.run_sync(probe, media.video_path)
        if not info.has_audio:
            return Transcript([], NO_AUDIO), None
        duration = media.meta.get("duration") or info.duration or 0
        limit = SETTINGS.whisper_max_minutes
        if mode == "auto" and not media.subtitles and limit > 0 and duration > limit * 60:
            return None, (
                f"Not done: the video is {fmt_ts(duration)} long and has no usable subtitles. Above {limit} min, "
                'Whisper is not run automatically. To force it, call again with transcription "whisper" '
                "(slow on CPU)."
            )
        return await anyio.to_thread.run_sync(get_transcript, media, mode, language, WHISPER), None
    except (TranscriptionError, MediaToolError) as exc:
        return None, f"Unavailable: {exc}"
    except Exception as exc:  # noqa: BLE001
        log.exception("Transcription failed")
        return None, f"Unavailable: {type(exc).__name__}: {exc}"


async def _frames(media: Media, count: int) -> tuple[list[tuple[float, Path]], str]:
    """Returns (frames, note). An error here does not block the rest of the analysis."""
    if count <= 0:
        return [], ""
    try:
        info = await anyio.to_thread.run_sync(probe, media.video_path)
        times = frame_times(media.meta.get("duration") or info.duration, count)
        frames = await anyio.to_thread.run_sync(
            extract_frames, media.video_path, media.workdir / "frames", times, SETTINGS.frame_width
        )
        return frames, "" if frames else "No frame could be extracted."
    except MediaToolError as exc:
        return [], f"Frames unavailable: {exc}"


async def _get_page(
    playlist: str, start: int, limit: int, account: str | None
) -> tuple[PlaylistPage, dict[str, Any] | None, str | None]:
    """Returns (page, notebook entry, effective account)."""
    try:
        url, saved = STORE.resolve(playlist)
    except PlaylistError as exc:
        raise ToolError(str(exc)) from exc
    effective = (account or "").strip() or ((saved or {}).get("account") or None)
    if saved and saved.get("links"):
        return page_from_links(saved, start, limit), saved, effective
    assert url is not None
    cookies = _cookies_for(url, effective)
    try:
        page = await anyio.to_thread.run_sync(list_playlist, url, SETTINGS, start, limit, cookies)
    except PlaylistError as exc:
        raise ToolError(_with_hint(str(exc), url, cookies)) from exc
    return page, saved, effective


# --------------------------------------------------------------------------- tools: one video


@mcp.tool(title="Analyze a video", annotations=READ_ONLY, structured_output=False)
async def video_analyze(
    source: Source,
    ctx: Context,
    frames: Annotated[
        int, Field(ge=0, le=12, description="Number of key frames to return (0 to 12). The first one shows the hook.")
    ] = 6,
    transcription: Annotated[TranscriptionMode, Field(description=TRANSCRIPTION_HELP)] = "auto",
    language: Language = None,
    account: AccountName = None,
) -> list[Any]:
    """Fetches everything needed to summarize a TikTok video, an Instagram reel or a YouTube video:
    metadata (author, description, statistics), timestamped transcript of what is said, and key
    frames. Photo posts and carousels are handed over to post_analyze's format (all the photos).
    Then write the summary from this result."""
    lang = normalize_language(language)
    await _progress(ctx, 0, 3, "Fetching the video…")
    media, post = await _load_any(source, lang, account)
    if post is not None:
        await _progress(ctx, 2, 3, "Preparing the photos…")
        content = await _post_content(post, MAX_POST_IMAGES, transcription, lang)
        await _progress(ctx, 3, 3, "Done")
        return content
    assert media is not None

    await _progress(ctx, 1, 3, "Transcribing…")
    transcript, note = await _transcribe(media, transcription, lang)

    await _progress(ctx, 2, 3, "Extracting key frames…")
    images, frames_note = await _frames(media, frames)

    text = render_header(media.meta) + "\n\n" + render_transcript(transcript, note)
    if frames > 0:
        times = ", ".join(fmt_ts(t) for t, _ in images)
        text += f"\n\n## Key frames ({len(images)})"
        text += f"\nTimes: {times}" if images else f"\n{frames_note}"

    content: list[Any] = [text]
    for i, (t, path) in enumerate(images, start=1):
        content.append(f"Frame {i}/{len(images)} — at {fmt_ts(t)}")
        content.append(Image(path=path))
    await _progress(ctx, 3, 3, "Done")
    return content


@mcp.tool(title="Video info", annotations=READ_ONLY, structured_output=False)
async def video_info(
    link: Annotated[str, Field(description="Link to a TikTok video, an Instagram reel or a YouTube video.")],
    account: AccountName = None,
) -> str:
    """Quick info about a video without downloading it: author, description, duration, date, views,
    likes, comments, shares and hashtags. Also works for photo posts and carousels."""
    link = link.strip()
    cookies = _cookies_for(link, account)
    if is_post_link(link):
        try:
            post = await anyio.to_thread.run_sync(get_post_info, link, cookies)
        except PostError as exc:
            raise ToolError(_with_hint(str(exc), link, cookies)) from exc
        return render_post_header(post, 0)
    try:
        meta = await anyio.to_thread.run_sync(fetch_info, link, SETTINGS, cookies)
    except FetchError as exc:
        raise ToolError(_with_hint(str(exc), link, cookies)) from exc
    return render_header(meta)


@mcp.tool(title="Transcribe a video", annotations=READ_ONLY, structured_output=False)
async def video_transcribe(
    source: Source,
    ctx: Context,
    language: Language = None,
    method: Annotated[
        Literal["auto", "whisper", "subtitles"],
        Field(description="auto = the site's subtitles if they are reliable, otherwise Whisper; or force one of the two."),
    ] = "auto",
    account: AccountName = None,
) -> str:
    """Timestamped transcript of what is said in a video (link or local file), without frames."""
    lang = normalize_language(language)
    await _progress(ctx, 0, 2, "Fetching the video…")
    media, post = await _load_any(source, lang, account)
    if post is not None:
        videos = [item for item in post.items if item.kind == "video"]
        if not videos:
            raise ToolError("This is a photo post: there is nothing to transcribe. Use post_analyze to see its photos.")
        await _progress(ctx, 1, 2, "Transcribing…")
        parts = [f"Post: {_who(post_as_meta(post))} — {plural(len(videos), 'video')} in this {post.kind}"]
        for item in videos:
            transcript, note = await _transcribe(_item_media(post, item), method, lang)
            parts.append(f"Item {item.number}/{post.total_items}: " + render_transcript(transcript, note, heading="").lstrip())
        await _progress(ctx, 2, 2, "Done")
        return "\n\n".join(parts)
    assert media is not None
    await _progress(ctx, 1, 2, "Transcribing…")
    transcript, note = await _transcribe(media, method, lang)
    if transcript is None:
        raise ToolError(f"Transcription failed. {note or ''}".strip())
    await _progress(ctx, 2, 2, "Done")
    return f"Video: {_who(media.meta)}\n\n{render_transcript(transcript, None)}"


# --------------------------------------------------------------------------- tools: accounts


# --------------------------------------------------------------------------- tools: posts and profiles


@mcp.tool(title="Analyze a photo post or carousel", annotations=READ_ONLY, structured_output=False)
async def post_analyze(
    link: Annotated[
        str,
        Field(description="Link to an Instagram post (instagram.com/p/…: one photo or a carousel) or a TikTok photo "
                          "post (tiktok.com/@name/photo/…)."),
    ],
    ctx: Context,
    images: Annotated[int, Field(ge=1, le=MAX_POST_IMAGES, description="How many items to show (1 to 20).")] = 10,
    transcription: Annotated[
        TranscriptionMode, Field(description="For the videos inside a carousel. " + TRANSCRIPTION_HELP)
    ] = "auto",
    language: Language = None,
    account: AccountName = None,
) -> list[Any]:
    """Fetches a photo post or a carousel: author, caption, numbers, and every photo as an image (the first
    frame and the transcript of each video in a carousel). Read the text written on the images, then write
    the summary."""
    link = link.strip()
    if platform_of(link) not in ("instagram", "tiktok"):
        raise ToolError(
            "post_analyze reads Instagram posts and TikTok photo posts. For a video use video_analyze; "
            "for a whole profile, profile_analyze."
        )
    lang = normalize_language(language)
    await _progress(ctx, 0, 2, "Fetching the post…")
    media, post = await _load_any(link, lang, account, max_items=images)
    if post is None:  # a single video: show it as a one-item post
        assert media is not None
        await _progress(ctx, 1, 2, "This post is a video: transcribing…")
        transcript, note = await _transcribe(media, transcription, lang)
        frames, frames_note = await _frames(media, min(images, 6))
        content: list[Any] = [render_header(media.meta) + "\n\n" + render_transcript(transcript, note)]
        if not frames and frames_note:
            content.append(frames_note)
        for t, path in frames:
            content += [f"Frame at {fmt_ts(t)}", Image(path=path)]
        return content
    await _progress(ctx, 1, 2, "Preparing the photos…")
    content = await _post_content(post, images, transcription, lang)
    await _progress(ctx, 2, 2, "Done")
    return content


@mcp.tool(title="Analyze a profile", annotations=READ_ONLY, structured_output=False)
async def profile_analyze(
    profile: Annotated[
        str,
        Field(description="Profile link: tiktok.com/@name, instagram.com/name, youtube.com/@name (or its /shorts "
                          "tab). A bare @name works with `platform`."),
    ],
    ctx: Context,
    platform: Annotated[
        Literal["tiktok", "instagram", "youtube"] | None, Field(description="Only needed for a bare @name.")
    ] = None,
    posts: Annotated[
        int, Field(ge=5, le=100, description="How many of the latest posts to read for the statistics (5 to 100).")
    ] = 30,
    details: Annotated[
        int,
        Field(ge=0, le=5, description="How many of the best posts to look at in depth: transcript and frames for "
                                      "videos, photos for carousels (0 to 5)."),
    ] = 3,
    transcription: Annotated[TranscriptionMode, Field(description=TRANSCRIPTION_HELP)] = "auto",
    language: Language = None,
    account: AccountName = None,
) -> list[Any]:
    """Analyzes a whole TikTok, Instagram or YouTube profile: bio and audience, the latest posts with their
    numbers, statistics (posting rhythm, typical reach, engagement, formats, days and hours, hashtags, best
    posts), then an in-depth look at the best posts. Then write the profile analysis."""
    lang = normalize_language(language)
    try:
        found_platform, url, _ = normalize_profile(profile, platform)
    except ProfileError as exc:
        raise ToolError(str(exc)) from exc
    cookies = _cookies_for(url, account)
    slow = " (one request per post on TikTok: this can take a minute)" if found_platform == "tiktok" else ""
    await _progress(ctx, 0, details + 1, f"Reading the profile{slow}…")
    try:
        read = await anyio.to_thread.run_sync(get_profile, profile, SETTINGS, posts, cookies, platform)
    except ProfileError as exc:
        raise ToolError(_with_hint(str(exc), url, cookies)) from exc
    stats = summarize(read)
    content: list[Any] = [render_profile(read, stats)]

    picked = top_posts(read, details)
    budget = MAX_PROFILE_IMAGES
    if picked:
        content.append(f"## In depth: the {plural(len(picked), 'best post')} (by {stats['ranked_by']})")
    for number, item in enumerate(picked, start=1):
        label = f"Top post {number}/{len(picked)}"
        await _progress(ctx, number, details + 1, f"{label}: fetching…")
        share = max(1, budget // (len(picked) - number + 1))
        try:
            media, post = await _load_any(item.url, lang, account, strict=False, max_items=min(3, share))
        except ToolError as exc:
            content.append(f"### {label} — {item.url}\nCould not be analyzed: {exc}")
            continue
        if post is not None:
            blocks = await _post_content(post, min(3, share), transcription, lang, heading="###",
                                         transcript_chars=PROFILE_TRANSCRIPT_CHARS)
            blocks[0] = f"{label} — {_post_facts(item)}\n" + blocks[0]
            budget -= sum(1 for b in blocks if isinstance(b, Image))
            content += blocks
            continue
        assert media is not None
        transcript, note = await _transcribe(media, transcription, lang)
        frames, frames_note = await _frames(media, min(2, share))
        budget -= len(frames)
        block = [f"### {label} — {_who(media.meta)} — {_post_facts(item)}", f"- Link: {item.url}"]
        if media.meta.get("description"):
            block.append(f"- Description: {shorten(media.meta['description'], 600)}")
        block += ["", render_transcript(transcript, note, heading="####", max_chars=PROFILE_TRANSCRIPT_CHARS)]
        if not frames and frames_note:
            block.append(frames_note)
        content.append("\n".join(block))
        for t, path in frames:
            content += [f"{label} — frame at {fmt_ts(t)}", Image(path=path)]
    await _progress(ctx, details + 1, details + 1, "Done")
    return content


def render_accounts() -> str:
    saved = list_accounts(SETTINGS)
    lines = ["# Saved accounts"]
    for platform in PLATFORMS:
        mine = [a for a in saved if a.platform == platform]
        if not mine:
            lines.append(f"- {PLATFORM_LABELS[platform]}: none")
            continue
        sole = len(mine) == 1
        parts = []
        for a in mine:
            tags = []
            if a.is_default or sole:
                tags.append("default")
            if not a.has_session:
                tags.append("no session: export again")
            parts.append(a.name + (f" ({', '.join(tags)})" if tags else ""))
        lines.append(f"- {PLATFORM_LABELS[platform]}: {', '.join(parts)}")
        if not sole and not any(a.is_default for a in mine):
            lines.append("  No default account: set the `account` parameter for private content.")
    if SETTINGS.messaging_enabled:
        limit, total = SETTINGS.messaging_daily_limit, SETTINGS.messaging_total_limit
        lines.append("\nMessages: enabled. Sent in the last 24 hours:")
        for platform in MESSAGING_PLATFORMS:
            mine = [a for a in saved if a.platform == platform]
            if not mine:
                continue
            per = ", ".join(f"{a.name} {GUARD.sent_today(platform, a.name)}/{limit}" for a in mine)
            together = f" — all together {GUARD.sent_today(platform)}/{total}" if len(mine) > 1 else ""
            lines.append(f"- {PLATFORM_LABELS[platform]}: {per}{together}")
        if not any(a.platform in MESSAGING_PLATFORMS for a in saved):
            lines.append("- no Instagram or TikTok account saved")
        lines.append("With several accounts on a platform, the user says which one sends each message; the limits "
                     "count them together.")
    lines += [
        "",
        "Accounts are only for private content; public videos are read without an account.",
        "Adding an account is done by the user, in their terminal (never in the conversation):",
        "`social-video-mcp --add-account <tiktok|instagram|youtube> <name> <cookie-export.txt> --delete-export`",
    ]
    return "\n".join(lines)


@mcp.tool(title="Saved accounts", annotations=LOCAL_READ, structured_output=False)
async def accounts() -> str:
    """Lists the saved TikTok, Instagram and YouTube accounts (names only, never the cookies) and which
    one is used by default. Call it before choosing the `account` parameter."""
    return await anyio.to_thread.run_sync(render_accounts)


# --------------------------------------------------------------------------- tools: playlists


def _playlist_kind(entry: dict[str, Any]) -> str:
    if entry.get("links"):
        return f"{LINK_LIST} ({plural(len(entry['links']), 'video')})"
    return describe_kind(entry["link"])


@mcp.tool(title="Saved playlists", annotations=LOCAL_READ, structured_output=False)
async def playlists() -> str:
    """Lists the playlists saved in the notebook (name, type, account, link, note).
    Call it when the user mentions one of "their playlists" without giving a link."""
    try:
        items = STORE.load()
    except PlaylistError as exc:
        raise ToolError(str(exc)) from exc
    if not items:
        return (
            "No playlist saved yet.\n"
            "To add one: playlist_save with a name and the link of the list, or with the links of its videos.\n"
            f"Notebook file: {STORE.path}"
        )
    lines = [f"# Saved playlists ({len(items)})"]
    for p in items:
        line = f"- **{p['name']}** — {_playlist_kind(p)}"
        if p.get("account"):
            line += f" — account {p['account']}"
        if p.get("link"):
            line += f" — {p['link']}"
        lines.append(line)
        if p.get("note"):
            lines.append(f"  Note: {p['note']}")
    lines.append(f"\nNotebook file: {STORE.path}")
    return "\n".join(lines)


@mcp.tool(
    title="Save a playlist",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    structured_output=False,
)
async def playlist_save(
    name: Annotated[str, Field(description='Short name to find the playlist again (e.g. "AI ideas").')],
    link: Annotated[
        str,
        Field(description="Link of the list: TikTok collection or playlist, YouTube playlist or channel, profile. "
                          "Optional when `links` is given (it is then kept as a reference)."),
    ] = "",
    links: Annotated[
        list[str],
        Field(description="Links of the videos, for a link-list playlist: when the site refuses to read the list "
                          "(blocked TikTok collection, Instagram saved posts)."),
    ] = [],  # noqa: B006 — pydantic copies the default value
    account: Annotated[str, Field(description="Account to use to read this playlist if it is private.")] = "",
    note: Annotated[str, Field(description="Optional: what this playlist is for.")] = "",
    append: Annotated[
        bool, Field(description="true = add `links` to the link list already saved under this name instead of replacing it.")
    ] = False,
    verify: Annotated[bool, Field(description="Check that the list link can be read before saving it.")] = True,
) -> str:
    """Adds a playlist to the notebook under a name, or replaces the one that already has this name.
    Give either the link of a list, or the links of its videos."""
    link = link.strip()
    title, warning = None, ""
    if account.strip() and link:
        _cookies_for(link, account)  # clear error if the account does not exist
    if link and not links and verify:
        cookies = _cookies_for(link, account or None)
        try:
            page = await anyio.to_thread.run_sync(list_playlist, link, SETTINGS, 1, 3, cookies)
        except PlaylistError as exc:
            raise ToolError(
                "Playlist not saved: it could not be read.\n"
                + _with_hint(str(exc), link, cookies)
                + "\nIf the site blocks reading the list, save the links of its videos instead (links parameter). "
                "To save this link anyway, call again with verify=false."
            ) from exc
        link, title = page.url or link, page.title
        if not page.entries:
            warning = "\nWarning: no video could be read for now. " + _empty_playlist_text(page)
    try:
        entry, replaced = await anyio.to_thread.run_sync(STORE.add, name, link, note, title, account, links, append)
    except PlaylistError as exc:
        raise ToolError(str(exc)) from exc
    text = f'Playlist "{entry["name"]}" {"updated" if replaced else "saved"} ({_playlist_kind(entry)}).'
    if entry.get("link"):
        text += f"\nLink: {entry['link']}"
    if entry.get("account"):
        text += f"\nAccount: {entry['account']}"
    if title and name_key(title) != name_key(entry["name"]):
        text += f"\nTitle on the site: {title}"
    return text + warning


@mcp.tool(
    title="Remove a playlist from the notebook",
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
    structured_output=False,
)
async def playlist_remove(
    name: Annotated[str, Field(description="Name of the saved playlist to remove.")],
) -> str:
    """Removes a playlist from the notebook. The playlist itself, on the site, is not touched."""
    try:
        removed = await anyio.to_thread.run_sync(STORE.remove, name)
    except PlaylistError as exc:
        raise ToolError(str(exc)) from exc
    return f'"{removed["name"]}" removed from the notebook. Nothing is changed on the site.'


@mcp.tool(title="Read a playlist", annotations=READ_ONLY, structured_output=False)
async def playlist_read(
    playlist: PlaylistRef,
    start: Annotated[int, Field(ge=1, description="Number of the first video to list (1 = beginning).")] = 1,
    limit: Annotated[int, Field(ge=1, le=100, description="Number of videos to list (1 to 100).")] = 30,
    account: AccountName = None,
) -> str:
    """Lists the videos of a playlist (saved name or link) without downloading them: number, author,
    title or description, duration, views, likes, date and link of each video."""
    page, saved, _ = await _get_page(playlist, start, limit, account)
    return render_playlist_page(page, saved)


@mcp.tool(title="Analyze the videos of a playlist", annotations=READ_ONLY, structured_output=False)
async def playlist_analyze(
    playlist: PlaylistRef,
    ctx: Context,
    start: Annotated[int, Field(ge=1, description="Number of the first video to analyze (1 = beginning).")] = 1,
    limit: Annotated[int, Field(ge=1, le=10, description="Number of videos to analyze in this batch (1 to 10).")] = 5,
    frames_per_video: Annotated[
        int, Field(ge=0, le=3, description="Key frames per video (0 to 3); 12 frames in total at most.")
    ] = 1,
    transcription: Annotated[TranscriptionMode, Field(description=TRANSCRIPTION_HELP)] = "auto",
    language: Language = None,
    account: AccountName = None,
) -> list[Any]:
    """Analyzes a batch of videos from a playlist (saved name or link): for each one, metadata,
    transcript and key frames. To continue, call the tool again with the `start` it gives.
    Then write the overall summary (themes, formats, hooks, what performs)."""
    lang = normalize_language(language)
    await _progress(ctx, 0, 1, "Reading the playlist…")
    page, saved, effective = await _get_page(playlist, start, limit, account)
    header = _playlist_title(page, saved)
    if not page.entries:
        return ["\n".join([*header, "", _empty_playlist_text(page)])]

    total = len(page.entries)
    per_video = min(frames_per_video, MAX_PLAYLIST_FRAMES // total)
    header.append(_range_line(page, "analyzed"))
    if per_video < frames_per_video:
        header.append(f"- Frames: {per_video} per video (cap of {MAX_PLAYLIST_FRAMES} frames per batch)")
    content: list[Any] = ["\n".join(header)]

    for number, entry in enumerate(page.entries, start=1):
        label = f"Video {number}/{total}"
        await _progress(ctx, number - 1, total, f"{label}: fetching…")
        # A link list can mix platforms: the account only applies where it exists.
        try:
            media, post = await _load_any(entry.url, lang, effective, strict=False, max_items=max(per_video, 1))
        except ToolError as exc:
            content.append(f"## {label} (#{entry.index} in the list) — {entry.url}\nCould not be analyzed: {exc}")
            continue
        if post is not None:
            blocks = await _post_content(post, per_video, transcription, lang, heading="##",
                                         transcript_chars=PLAYLIST_TRANSCRIPT_CHARS)
            blocks[0] = blocks[0].replace("## ", f"## {label} (#{entry.index} in the list): ", 1)
            content += blocks
            continue
        assert media is not None
        meta = {**entry.meta, **media.meta}
        meta.setdefault("webpage_url", entry.url)
        await _progress(ctx, number - 0.66, total, f"{label}: transcribing…")
        transcript, note = await _transcribe(media, transcription, lang)
        await _progress(ctx, number - 0.33, total, f"{label}: frames…")
        images, frames_note = await _frames(media, per_video)
        block = render_video_block(number, total, entry.index, meta, transcript, note)
        if per_video and not images:
            block += f"\n{frames_note}"
        content.append(block)
        for t, path in images:
            content.append(f"{label} — frame at {fmt_ts(t)}")
            content.append(Image(path=path))
    await _progress(ctx, total, total, "Done")
    return content


# --------------------------------------------------------------------------- tools: messages (opt-in)


class SendConfirmation(BaseModel):
    send: bool = Field(default=False, title="Send this message", description="Check to send it now, from your account.")


class NoDialog(BaseModel):
    """The confirmation goes through a code instead of a dialog (client without dialogs, dry run, token mode)."""

    reason: str


def _sender_account(platform: str, name: str | None) -> Account:
    label = PLATFORM_LABELS[platform]
    try:
        account = resolve_account(SETTINGS, platform, name)
    except AccountError as exc:
        raise ToolError(str(exc)) from exc
    if account is None:
        saved = list_accounts(SETTINGS, platform)
        if not saved:
            raise ToolError(
                f"No {label} account is saved: a message is always sent from a saved account. The user adds one "
                f"in their terminal: `social-video-mcp --add-account {platform} NAME FILE --delete-export`."
            )
        raise ToolError(
            f"Several {label} accounts are saved ({', '.join(a.name for a in saved)}): ask the user which one sends "
            "the message, then set the `account` parameter."
        )
    if not account.has_session:
        raise ToolError(f'The {label} account "{account.name}" has no session in its cookies: the user has to export them again.')
    return account


def _prepare_message(
    platform: str, to: str, text: str, account: str | None, *, check_limits: bool
) -> tuple[Recipient, str, Account]:
    try:
        recipient = parse_recipient(platform, to)
        body = check_text(text)
    except MessagingError as exc:
        raise ToolError(f"Not sent: {exc}") from exc
    sender = _sender_account(recipient.platform, account or None)
    if check_limits:
        _not_a_prospect(recipient.platform, recipient.username)
        try:
            GUARD.check(recipient.platform, sender.name, recipient, body)
        except NotSentError as exc:
            raise ToolError(f"Not sent: {exc}") from exc
    return recipient, body, sender


def _usage(platform: str, account: str) -> str:
    """'3/20 from this account, 5/50 from all your Instagram accounts' (the last part with several accounts)."""
    mine = f"{GUARD.sent_today(platform, account)}/{SETTINGS.messaging_daily_limit} from this account"
    if len(list_accounts(SETTINGS, platform)) > 1:
        mine += (f", {GUARD.sent_today(platform)}/{SETTINGS.messaging_total_limit} from all your "
                 f"{PLATFORM_LABELS[platform]} accounts")
    return mine + " in the last 24 hours"


def _confirm_text(recipient: Recipient, body: str, sender: Account) -> str:
    label = PLATFORM_LABELS[recipient.platform]
    others = [a.name for a in list_accounts(SETTINGS, recipient.platform) if a.name != sender.name]
    sent_by = f'your account "{sender.name}"'
    if others:
        sent_by += f" (not {', '.join(f'“{n}”' for n in others)})"
    return (
        f"Send this {label} direct message from {sent_by} to {recipient.label}?\n\n"
        f"{body}\n\n"
        f"It will really be sent. ({_usage(recipient.platform, sender.name)}.)"
    )


def _ask_before_sending(
    platform: str,
    to: str,
    text: str,
    ctx: Context,
    account: str = "",
    dry_run: bool = False,
) -> Elicit[SendConfirmation] | NoDialog:
    """Runs before the tool: checks the message, then asks the user in a dialog when the client can show one."""
    if dry_run:
        return NoDialog(reason="dry run")
    recipient, body, sender = _prepare_message(platform, to, text, account, check_limits=True)
    if SETTINGS.messaging_confirm == "token":
        return NoDialog(reason="token mode")
    capabilities = ctx.client_capabilities
    if capabilities is None or capabilities.elicitation is None:
        return NoDialog(reason="no dialog in this client")
    return Elicit(_confirm_text(recipient, body, sender), SendConfirmation)


async def message_send(
    platform: Annotated[Literal["instagram", "tiktok"], Field(description="instagram or tiktok.")],
    to: Annotated[
        str,
        Field(description="ONE recipient: a username (@name), a profile link, or an Instagram conversation link "
                          "(instagram.com/direct/t/…)."),
    ],
    text: Annotated[str, Field(description="The message, exactly as the user approved it (1000 characters at most).")],
    decision: Annotated[
        AcceptedElicitation[SendConfirmation] | DeclinedElicitation | CancelledElicitation,
        Resolve(_ask_before_sending),
    ],
    account: Annotated[
        str,
        Field(description="Saved account that sends the message (see the accounts tool). Empty = the platform's default "
                          "account; with several accounts and no default, ask the user which one."),
    ] = "",
    dry_run: Annotated[
        bool, Field(description="true = only check that the conversation opens and has a message box; nothing is sent.")
    ] = False,
    confirmation: Annotated[
        str,
        Field(description="Only when a previous call returned a 6-digit confirmation code AND the user explicitly "
                          "approved that exact preview. Never invent it, never reuse it."),
    ] = "",
) -> str:
    """Sends one direct message on Instagram or TikTok from one of the user's saved accounts, to one person.
    Only for a message the user asked to send, with the recipient and text they approved. The user confirms
    every message before it is sent; limits apply (daily cap, delay between messages, no identical text to
    many people)."""
    from .messaging.sender import account_cookies, deliver

    recipient, body, sender = _prepare_message(platform, to, text, account, check_limits=not dry_run)
    label = PLATFORM_LABELS[recipient.platform]
    try:
        cookies = await anyio.to_thread.run_sync(account_cookies, recipient.platform, sender.path)
    except MessagingError as exc:
        raise ToolError(f'Not sent: {exc} (account "{sender.name}")') from exc

    if dry_run:
        try:
            outcome = await deliver(SETTINGS, recipient, body, cookies, dry_run=True)
        except MessagingError as exc:
            raise ToolError(f"Dry run failed (nothing was sent): {exc}") from exc
        return f'Dry run, nothing sent. {label}, account "{sender.name}": {outcome.note}'

    if isinstance(decision, (DeclinedElicitation, CancelledElicitation)):
        return "Not sent: the user declined in the confirmation dialog."
    choice = decision.data
    if isinstance(choice, SendConfirmation):
        if not choice.send:
            return 'Not sent: "Send this message" was not checked in the confirmation dialog.'
    elif not confirmation.strip():
        code = GUARD.issue_token(recipient.platform, sender.name, recipient, body)
        return (
            "NOT SENT YET. Show the user this preview, word for word, and ask whether to send it:\n\n"
            f"{_confirm_text(recipient, body, sender)}\n\n"
            f"Only if they explicitly say yes, call message_send again with the same platform, to, text and account, "
            f'plus confirmation="{code}" (valid 10 minutes, single use). If they change anything, call again '
            "without the code to get a new preview."
        )
    elif not GUARD.redeem(confirmation, recipient.platform, sender.name, recipient, body):
        raise ToolError(
            "Not sent: this confirmation code is invalid, expired, already used, or was issued for a different "
            "message (recipient, account or text changed). Call again without `confirmation` for a new preview, "
            "and ask the user again."
        )

    try:  # the dialog may have stayed open a while: check the limits again
        GUARD.check(recipient.platform, sender.name, recipient, body)
    except NotSentError as exc:
        raise ToolError(f"Not sent: {exc}") from exc
    try:
        outcome = await deliver(SETTINGS, recipient, body, cookies)
    except MaybeSentError as exc:
        await anyio.to_thread.run_sync(GUARD.record, recipient.platform, sender.name, recipient, body, "maybe")
        raise ToolError(f"Outcome unknown, do NOT resend automatically: {exc}") from exc
    except MessagingError as exc:
        raise ToolError(f"Not sent: {exc}") from exc
    await anyio.to_thread.run_sync(GUARD.record, recipient.platform, sender.name, recipient, body, outcome.status)
    where = f'{label} message from "{sender.name}" to {recipient.label}'
    if outcome.status == "unconfirmed":
        return (
            f"{where}: sent (the message box emptied), but the message did not show up in the conversation to "
            f"confirm it. Ask the user to check before sending anything else. ({_usage(recipient.platform, sender.name)})"
        )
    return f"{where}: sent. ({_usage(recipient.platform, sender.name)})"


if SETTINGS.messaging_enabled:
    mcp.tool(
        title="Send a direct message",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
        structured_output=False,
    )(message_send)


# --------------------------------------------------------------------------- tools: prospects

PROSPECTS = pros.ProspectStore(SETTINGS)
ProspectHandle = Annotated[str, Field(description="The prospect's @handle (or profile link), as listed by prospect_list.")]
ProspectPlatform = Annotated[
    Literal["instagram", "tiktok"] | None, Field(description="Only needed if the handle is listed on both platforms.")
]


def _prospect(handle: str, platform: str | None) -> pros.Prospect:
    PROSPECTS.load()  # another Claude window may have changed the list
    try:
        return PROSPECTS.find(handle, platform)
    except pros.ProspectError as exc:
        raise ToolError(str(exc)) from exc


def _not_a_prospect(platform: str, username: str | None) -> None:
    """message_send is for personal messages: prospect messages are sent by the user, by hand. Someone who
    answered (replied, won) is a conversation, not prospecting."""
    if not username:
        return
    PROSPECTS.load()
    key = pros.key_of(platform, username)
    if key in PROSPECTS.do_not_contact:
        raise ToolError(f"Not sent: @{username} asked not to be contacted (prospect list).")
    prospect = PROSPECTS.prospects.get(key)
    if prospect is not None and prospect.status not in ("replied", "won"):
        raise ToolError(f"Not sent: @{username} is in the prospect list ({prospect.status}). Prospect messages are sent "
                        "by the user, by hand, from the app; message_send is for personal messages.")


def _reading_account(platform: str, name: str | None) -> tuple[Path | None, str | None]:
    """Cookie file and handle of the account that reads (Instagram lists nothing to a logged-out visitor)."""
    try:
        found = resolve_account(SETTINGS, platform, name, strict=True)
    except AccountError as exc:
        raise ToolError(str(exc)) from exc
    if found is None:
        if platform == "instagram":
            raise ToolError("Instagram only shows hashtags, followed accounts and profiles to a logged-in account: "
                            "the user saves one first (see the accounts tool).")
        return None, None
    return found.path, found.name


if SETTINGS.prospects_enabled:

    @mcp.tool(
        title="Create or change a prospect campaign",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
        structured_output=False,
    )
    def prospect_campaign_save(
        name: Annotated[str, Field(description='Campaign name, e.g. "nail artists Toulouse".')],
        platform: Annotated[
            Literal["instagram", "tiktok"] | None, Field(description="Where to look. Required for a new campaign.")
        ] = None,
        city: Annotated[str | None, Field(description="City the prospects must be linked to (bio, captions, places).")] = None,
        keywords: Annotated[
            list[str] | None, Field(description='Niche words looked for in the bio and captions: "ongles", "nail", "prothésiste"…')
        ] = None,
        hashtags: Annotated[list[str] | None, Field(description="Instagram: hashtags to explore, e.g. nailstoulouse.")] = None,
        seeds: Annotated[
            list[str] | None,
            Field(description="Instagram: accounts whose followed accounts are explored (a supplier, a school, a big "
                              "account of the niche)."),
        ] = None,
        min_followers: Annotated[int | None, Field(ge=0)] = None,
        max_followers: Annotated[int | None, Field(ge=1)] = None,
        max_inactive_days: Annotated[int | None, Field(ge=7, le=365, description="Days without a post before an account counts as inactive.")] = None,
        offer: Annotated[
            str | None,
            Field(description="What the user proposes, their proof (past work, results) and price range: the base of "
                              "every message."),
        ] = None,
        tone: Annotated[Literal["tu", "vous"] | None, Field(description="Address the prospects with tu or vous.")] = None,
        account: Annotated[str | None, Field(description="Saved account that reads (see the accounts tool).")] = None,
    ) -> str:
        """Creates a prospect campaign, or changes the fields given of an existing one (others are kept)."""
        PROSPECTS.load()
        try:
            old = PROSPECTS.campaign(name)
        except pros.ProspectError:
            old = None
        if old is None and platform is None:
            raise ToolError("Say on which platform this new campaign looks for prospects: instagram or tiktok.")
        base = old or pros.Campaign(name=name.strip(), platform=platform or "instagram")
        changes = {
            "platform": platform, "city": city, "keywords": keywords, "hashtags": hashtags, "seeds": seeds,
            "min_followers": min_followers, "max_followers": max_followers, "max_inactive_days": max_inactive_days,
            "offer": offer, "tone": tone, "account": account,
        }
        for key, value in changes.items():
            if value is not None:
                setattr(base, key, [v.strip() for v in value if v.strip()] if isinstance(value, list) else
                        value.strip() if isinstance(value, str) else value)
        if base.min_followers > base.max_followers:
            raise ToolError("min_followers is above max_followers.")
        if base.platform == "tiktok" and (base.hashtags or base.seeds):
            raise ToolError("Hashtags and seed accounts are Instagram sources. On TikTok, prospects come from the "
                            "reading account's saved or liked posts, or from handles.")
        PROSPECTS.save_campaign(base)
        return ("Campaign saved.\n\n" + pros.render_campaign(base, PROSPECTS)
                + ("" if base.offer else "\n\nAsk the user what they offer before writing any message."))

    @mcp.tool(
        title="Find prospects",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
        structured_output=False,
    )
    async def prospect_find(
        campaign: Annotated[str, Field(description="Campaign name (see prospect_list).")],
        source: Annotated[
            Literal["hashtags", "seeds", "saved", "liked", "handles"],
            Field(description="Instagram: hashtags, seeds (accounts followed by the seed accounts), saved (the reading "
                              "account's saved posts), handles. TikTok: saved, liked, handles."),
        ],
        ctx: Context,
        count: Annotated[int, Field(ge=1, le=pros.MAX_FIND, description="Profiles to read in this run (1 to 40). "
                                                                       "About 20 to 30 seconds each on Instagram.")] = 10,
        handles: Annotated[list[str] | None, Field(description="With source=handles: @handles or profile links.")] = None,
        account: Annotated[str | None, Field(description="Saved account that reads; default: the campaign's, then the "
                                                         "platform's default.")] = None,
    ) -> str:
        """Finds accounts for a campaign, reads each profile (bio, link, latest posts), scores how well it fits with
        the reasons, and adds it to the prospect list. Accounts already listed or marked do-not-contact are
        skipped. Nothing is sent to anyone."""
        PROSPECTS.load()
        try:
            camp = PROSPECTS.campaign(campaign)
        except pros.ProspectError as exc:
            raise ToolError(str(exc)) from exc
        if source == "handles" and not handles:
            raise ToolError("Give the handles to read (handles).")
        cookies, me = _reading_account(camp.platform, account or camp.account)
        await _progress(ctx, 0, count + 1, "Looking for accounts…")
        try:
            candidates, notes = await anyio.to_thread.run_sync(
                lambda: pros.discover(camp, source, cookies, PROSPECTS, count, handles, me))
        except pros.ProspectError as exc:
            raise ToolError(str(exc)) from exc
        found: list[pros.Prospect] = []
        failed: list[str] = []
        streak = 0
        for number, cand in enumerate(candidates, start=1):
            await _progress(ctx, number, len(candidates) + 1, f"Reading @{cand.handle} ({number}/{len(candidates)})…")
            try:
                prospect = await anyio.to_thread.run_sync(
                    lambda h=cand.handle, src=cand.source: pros.qualify(h, camp, SETTINGS, cookies, src))
            except pros.ProspectError as exc:
                failed.append(str(exc))
                if "private" in str(exc).lower():  # not worth reading again soon; not a sign of blocking
                    PROSPECTS.load()
                    PROSPECTS.mark_unreadable(camp.platform, cand.handle)
                    continue
                streak += 1
                if streak >= 3:
                    failed.append("Stopped after 3 failures in a row: the site may be limiting this account. "
                                  "Try again later, with fewer profiles.")
                    break
                continue
            streak = 0
            PROSPECTS.load()
            PROSPECTS.upsert(prospect)
            PROSPECTS.save()
            found.append(prospect)
            if number < len(candidates):
                await anyio.sleep(pros.pause_seconds())
        await _progress(ctx, len(candidates) + 1, len(candidates) + 1, "Done")
        found.sort(key=lambda p: -p.score)
        lines = [f"# Prospects found — {camp.name} ({camp.platform.capitalize()}, source: {source})",
                 f"{plural(len(found), 'profile')} read and scored"
                 + (f", {len(failed)} could not be read" if failed else "") + "."]
        good = [p for p in found if p.score >= 3]
        if found:
            lines += ["", "Best first (score = how well the account fits; reasons below each):"]
            for p in found:
                lines.append(pros.render_line(p))
                lines.append("  " + "; ".join(p.reasons))
        elif not failed:
            lines.append("No new account found: try another source, other hashtags or seed accounts.")
        if failed:
            lines += ["", "Not read:"] + [f"- {f}" for f in failed[:8]]
        if notes:
            lines += ["", "Notes:"] + [f"- {n}" for n in notes[:6]]
        lines += ["", (f"{len(good)} with a score of 3 or more. Next: for each one worth it, prospect_view, look at "
                       "their content (post_analyze on their best post), then write a message for them with "
                       "prospect_save_draft.")]
        return "\n".join(lines)

    @mcp.tool(title="Prospect list", annotations=LOCAL_READ, structured_output=False)
    def prospect_list(
        campaign: Annotated[str | None, Field(description="Only this campaign.")] = None,
        status: Annotated[Literal[pros.STATUSES[:-1]] | None, Field(description="Only this status.")] = None,  # type: ignore[valid-type]
        min_score: Annotated[int | None, Field(description="Only scores at or above this.")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> str:
        """Campaigns and prospects with their score, status and whether a message is ready, best first."""
        PROSPECTS.load()
        if campaign:
            try:
                campaign = PROSPECTS.campaign(campaign).name
            except pros.ProspectError as exc:
                raise ToolError(str(exc)) from exc
        camps = [c for c in PROSPECTS.campaigns.values() if campaign is None or c.name == campaign]
        if not camps:
            return ("No campaign yet. Create one with prospect_campaign_save: platform, city, niche words, hashtags "
                    "or seed accounts, and the offer.")
        lines = ["# Prospects"] + [pros.render_campaign(c, PROSPECTS) for c in camps]
        items = PROSPECTS.listing(campaign=campaign, status=status, min_score=min_score)
        lines += ["", f"## {plural(len(items), 'prospect')}" + (f" (first {limit})" if len(items) > limit else "")]
        lines += [pros.render_line(p) for p in items[:limit]] or ["(none)"]
        if PROSPECTS.do_not_contact:
            lines.append(f"\n{plural(len(PROSPECTS.do_not_contact), 'account')} marked do-not-contact (never proposed again).")
        return "\n".join(lines)

    @mcp.tool(title="Prospect details", annotations=LOCAL_READ, structured_output=False)
    def prospect_view(handle: ProspectHandle, platform: ProspectPlatform = None) -> str:
        """Everything kept about one prospect: profile facts, why it scored so, the campaign's offer and tone, notes
        and the prepared message. Look at their content before writing (post_analyze on the best post)."""
        prospect = _prospect(handle, platform)
        camp = PROSPECTS.campaigns.get(prospect.campaign)
        return pros.render_prospect(prospect, camp)

    @mcp.tool(
        title="Save a prepared message",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
        structured_output=False,
    )
    def prospect_save_draft(
        handle: ProspectHandle,
        message: Annotated[str, Field(description="The message for this person, 1000 characters at most. It is NOT sent: "
                                                  "the user sends it themselves.")],
        platform: ProspectPlatform = None,
    ) -> str:
        """Keeps the message written for one prospect (replaces the previous one). Refused if it is almost the same as
        another prospect's message: each one is written for its person."""
        prospect = _prospect(handle, platform)
        try:
            PROSPECTS.save_draft(prospect, message)
        except pros.ProspectError as exc:
            raise ToolError(str(exc)) from exc
        return (f"Message saved for @{prospect.handle} ({len(prospect.draft or '')} characters, status {prospect.status}). "
                f"Show it to the user: they send it themselves from {prospect.platform.capitalize()} "
                f"({prospect.url}), then mark it contacted with prospect_update.")

    @mcp.tool(
        title="Update a prospect",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False),
        structured_output=False,
    )
    def prospect_update(
        handle: ProspectHandle,
        status: Annotated[
            Literal[pros.STATUSES] | None,  # type: ignore[valid-type]
            Field(description="contacted (message sent by the user), replied, won, lost, or do_not_contact (they said "
                              "no or asked to be left alone: everything about them is deleted except the handle, so "
                              "they are never proposed again)."),
        ] = None,
        note: Annotated[str, Field(description="Optional short note: what they answered, when to follow up…")] = "",
        platform: ProspectPlatform = None,
    ) -> str:
        """Records what happened with a prospect."""
        prospect = _prospect(handle, platform)
        if status is None and not note.strip():
            raise ToolError("Give a status or a note.")
        try:
            PROSPECTS.set_status(prospect, status or prospect.status, note)
        except pros.ProspectError as exc:
            raise ToolError(str(exc)) from exc
        if status == "do_not_contact":
            return f"@{prospect.handle} will never be proposed again; everything else about them was deleted."
        return f"@{prospect.handle}: {prospect.status}" + (" (note added)" if note.strip() else "") + "."

    @mcp.tool(
        title="Export prospects",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False),
        structured_output=False,
    )
    def prospect_export(
        folder: Annotated[
            str | None,
            Field(description="Folder to write to (Windows paths like C:\\Users\\… are accepted). Default: the "
                              "server's exports folder."),
        ] = None,
        campaign: Annotated[str | None, Field(description="Only this campaign.")] = None,
        status: Annotated[Literal[pros.STATUSES[:-1]] | None, Field(description="Only this status.")] = None,  # type: ignore[valid-type]
    ) -> str:
        """Writes the prospects with their prepared messages to a Markdown file (to read and copy the messages)
        and a CSV file (for Excel or Google Sheets)."""
        PROSPECTS.load()
        if campaign:
            try:
                campaign = PROSPECTS.campaign(campaign).name
            except pros.ProspectError as exc:
                raise ToolError(str(exc)) from exc
        target = Path(to_local_path(folder)).expanduser() if folder else SETTINGS.config_dir / "exports"
        try:
            md, csv_path, n = pros.export(PROSPECTS, target, campaign, status)
        except pros.ProspectError as exc:
            raise ToolError(str(exc)) from exc
        except OSError as exc:
            raise ToolError(f"Could not write to {target}: {exc}") from exc
        return f"{plural(n, 'prospect')} exported:\n- {md}\n- {csv_path}"


# --------------------------------------------------------------------------- prompts


@mcp.prompt(title="Summarize a video")
def video_summary(
    link: Annotated[str, Field(description="Link to the TikTok, Instagram or YouTube video to summarize")],
    focus: Annotated[str, Field(description="Optional: what you care about in particular")] = "",
) -> str:
    """Analyzes a video, then writes a structured summary."""
    focus_line = f"\n\nPay particular attention to: {focus.strip()}" if focus.strip() else ""
    return (
        f"Analyze this video with the `video_analyze` tool: {link}\n\n"
        "Then write a summary structured like this:\n"
        "1. **In short**: 2 or 3 sentences on the topic and the message of the video.\n"
        "2. **Key points**: the important ideas, facts or steps, in order.\n"
        "3. **Hook and structure**: what happens in the first 3 seconds, how it unfolds, "
        "and the call to action if there is one.\n"
        "4. **On screen**: overlaid text, visuals and editing style seen in the frames.\n"
        "5. **Numbers**: views, likes, comments, shares, and what they say about performance.\n\n"
        "Rely only on what the tool returns (transcript, description, frames). "
        "If something is missing, say so instead of guessing."
        f"{focus_line}"
    )


@mcp.prompt(title="Summarize a playlist")
def playlist_summary(
    playlist: Annotated[str, Field(description="Name of a saved playlist, or link of the playlist")],
    videos: Annotated[str, Field(description="Optional: how many videos to analyze (10 by default)")] = "10",
    focus: Annotated[str, Field(description="Optional: what you care about in particular")] = "",
) -> str:
    """Goes through a playlist, then writes an overall summary."""
    focus_line = f"\n\nPay particular attention to: {focus.strip()}" if focus.strip() else ""
    return (
        f'Summarize the playlist "{playlist}".\n\n'
        "1. Call `playlist_read` to see what it contains.\n"
        f"2. Analyze its first {videos.strip() or '10'} videos with `playlist_analyze`, "
        "in batches of 5 (use `start` to move to the next batch).\n"
        "3. Write:\n"
        "   - **Overview**: the theme of the playlist and how many videos were analyzed.\n"
        "   - **Recurring ideas and topics**.\n"
        "   - **Recurring formats, hooks and editing** (rely on the frames).\n"
        "   - **What performs**: the videos with the best numbers, taking their age into account.\n"
        "   - **Video by video**: one line each, with its number and link.\n\n"
        "Rely only on what the tools return. If a video could not be analyzed, say so instead of "
        "guessing its content."
        f"{focus_line}"
    )


@mcp.prompt(title="Analyze a profile")
def profile_report(
    profile: Annotated[str, Field(description="Profile link (TikTok, Instagram or YouTube)")],
    focus: Annotated[str, Field(description="Optional: what you care about in particular")] = "",
) -> str:
    """Reads a whole profile, then writes a structured analysis."""
    focus_line = f"\n\nPay particular attention to: {focus.strip()}" if focus.strip() else ""
    return (
        f"Analyze this profile with the `profile_analyze` tool: {profile}\n\n"
        "Then write:\n"
        "1. **Who it is**: niche, audience size, positioning, what the bio promises.\n"
        "2. **Content**: the recurring themes and formats (videos, carousels, photos), with examples.\n"
        "3. **Numbers**: typical reach, engagement, rhythm, and how they compare with the follower count.\n"
        "4. **What works**: what the best posts have in common (topic, hook, format, length, day), "
        "relying on the in-depth posts.\n"
        "5. **Ideas**: 3 to 5 concrete takeaways or content ideas drawn from the above.\n\n"
        "Rely only on what the tool returns, and say when a number is missing instead of guessing."
        f"{focus_line}"
    )



if SETTINGS.prospects_enabled:

    @mcp.prompt(title="Prospect research session")
    def prospect_session(
        campaign: Annotated[str, Field(description="Campaign name, or a description of who to look for")],
        count: Annotated[str, Field(description="Profiles to read (default 15)")] = "15",
    ) -> str:
        """Finds prospects for a campaign and prepares a personal message for the best ones."""
        return (
            f"Prospect research for: {campaign}\n\n"
            "1. If no campaign matches (prospect_list), create it with prospect_campaign_save; ask me for the offer "
            "if you don't know it.\n"
            f"2. prospect_find with the best source for this campaign, count {count}.\n"
            "3. For the 5 best scores: prospect_view, post_analyze on their best post, then write a message for "
            "that person and save it with prospect_save_draft.\n"
            "4. Show me each message with the profile link, so I can send them myself, and tell me who you "
            "skipped and why."
        )


# --------------------------------------------------------------------------- command line


def run_check() -> int:
    """Installation diagnostics, readable by a human."""
    import platform
    import shutil
    from importlib.metadata import PackageNotFoundError, version

    def ver(pkg: str) -> str:
        try:
            return version(pkg)
        except PackageNotFoundError:
            return "MISSING"

    ok = True
    print(f"social-video-mcp {__version__} — Python {platform.python_version()} ({sys.executable})")
    for pkg in ("mcp", "yt-dlp", "gallery-dl", "curl_cffi", "faster-whisper", "ctranslate2"):
        v = ver(pkg)
        ok &= v != "MISSING"
        print(f"  {pkg:<15} {v}")
    for binary in ("ffmpeg", "ffprobe"):
        path = shutil.which(binary)
        ok &= path is not None
        print(f"  {binary:<15} {path or 'MISSING — sudo apt install ffmpeg'}")
    js = shutil.which("deno") or shutil.which("node")
    print(f"  JS runtime      {js or 'none — YouTube needs one: install deno or node'}")
    try:
        import yt_dlp

        ydl = yt_dlp.YoutubeDL({"quiet": True})
        plugin = any(getattr(ie, "IE_NAME", "") == "tiktok:playlist" for ie in ydl._ies.values())
    except Exception:  # noqa: BLE001
        plugin = False
    ok &= plugin
    print(f"  plugin          TikTok creator playlists {'loaded' if plugin else 'MISSING — run uv sync again'}")
    runs = gallery.version()
    ok &= runs is not None
    print(f"  gallery-dl run  {'OK (' + runs + ')' if runs else 'FAILED — run uv sync again'} — photos, carousels, profiles")
    print(f"  cache           {SETTINGS.cache_dir}  (max {SETTINGS.cache_max_mb} MB)")
    try:
        print(f"  notebook        {STORE.path} ({plural(len(STORE.load()), 'playlist')})")
    except PlaylistError as exc:
        ok = False
        print(f"  notebook        UNREADABLE — {exc}")
    if SETTINGS.prospects_enabled:
        print(f"  prospects       enabled — {PROSPECTS.path} ({plural(len(PROSPECTS.campaigns), 'campaign')}, "
              f"{plural(len(PROSPECTS.prospects), 'prospect')})")
    else:
        print(f"  prospects       disabled (set {ENV}PROSPECTS=1 to enable)")
    saved = list_accounts(SETTINGS)
    print(f"  accounts        {SETTINGS.accounts_dir}")
    for plat in PLATFORMS:
        names = [a.name + ("" if a.has_session else " [no session]") for a in saved if a.platform == plat]
        print(f"    {PLATFORM_LABELS[plat]:<13} {', '.join(names) or 'none'}")
    print(f"  whisper         model {SETTINGS.whisper_model}, device {SETTINGS.whisper_device}")
    try:
        import ctranslate2

        print(f"  CUDA GPUs seen  {ctranslate2.get_cuda_device_count()}")
    except Exception as exc:  # noqa: BLE001
        print(f"  CUDA GPUs seen  ? ({exc})")
    try:
        from faster_whisper.utils import download_model

        path = download_model(SETTINGS.whisper_model, local_files_only=True)
        print(f"  local model     {path}")
    except Exception:  # noqa: BLE001
        print("  local model     not downloaded yet (it will be on first use, or with --download-model)")
    ok &= _check_messaging()
    print("OK" if ok else "Something is missing (see MISSING above).")
    return 0 if ok else 1


def _check_messaging() -> bool:
    from importlib.metadata import PackageNotFoundError, version

    import anyio as _anyio

    state = "enabled" if SETTINGS.messaging_enabled else f"disabled (set {ENV}MESSAGING=1 to enable)"
    print(f"  messages        {state}")
    try:
        pw = version("playwright")
    except PackageNotFoundError:
        if SETTINGS.messaging_enabled:
            print("  playwright      MISSING — uv sync --extra messaging, then .venv/bin/playwright install chromium")
            return False
        print("  playwright      not installed (only needed for messages)")
        return True
    print(f"  playwright      {pw}")
    from .messaging.browser import browser_check

    try:
        print(f"  browser         {_anyio.run(browser_check, SETTINGS)}"
              f"{'' if SETTINGS.browser_headless else ' (visible window)'}")
    except MessagingError as exc:
        print(f"  browser         MISSING — {exc}")
        return not SETTINGS.messaging_enabled
    print(f"  limits          {SETTINGS.messaging_daily_limit}/day per account, {SETTINGS.messaging_total_limit}/day "
          f"for all accounts of a platform, {SETTINGS.messaging_min_interval} s between messages, "
          f"confirmation: {SETTINGS.messaging_confirm}")
    return True


def run_message_login(platform: str, account: str | None) -> int:
    """--message-login: opens the messages page with each account's cookies; no conversation is opened.
    Without --account (or with --account all), every saved account of the platform is checked."""
    from .messaging.sender import account_cookies, check_session

    platform = platform.strip().lower()
    if platform not in MESSAGING_PLATFORMS:
        print("FAILED: messages exist for instagram and tiktok only.")
        return 1
    if account and account.lower() != "all":
        try:
            names = [_sender_account(platform, account).name]
        except ToolError as exc:
            print(f"FAILED: {exc}")
            return 1
    else:
        names = [a.name for a in list_accounts(SETTINGS, platform)]
        if not names:
            print(f"FAILED: no {PLATFORM_LABELS[platform]} account is saved (--add-account {platform} NAME FILE).")
            return 1
    failures = 0
    for name in names:
        try:
            sender = _sender_account(platform, name)
            cookies = account_cookies(platform, sender.path)
            print(f'Opening the {PLATFORM_LABELS[platform]} messages page as "{name}" (no conversation is opened)…')
            outcome = anyio.run(check_session, SETTINGS, platform, cookies)
        except (ToolError, MessagingError) as exc:
            print(f'FAILED for "{name}": {exc}')
            failures += 1
            continue
        print(f'OK for "{name}" — {outcome.note}')
    if len(names) > 1:
        print(f"{len(names) - failures}/{len(names)} {PLATFORM_LABELS[platform]} accounts ready for messages.")
    return 1 if failures else 0


def run_message(platform: str, to: str, text: str | None, account: str | None) -> int:
    """--message-check (text None: nothing is sent) and --send-message (asks y/N in the terminal)."""
    from .messaging.sender import account_cookies, deliver

    dry_run = text is None
    try:
        recipient, body, sender = _prepare_message(platform, to, text or "dry run", account, check_limits=not dry_run)
        cookies = account_cookies(recipient.platform, sender.path)
    except (ToolError, MessagingError) as exc:
        print(f"FAILED: {exc}")
        return 1
    label = PLATFORM_LABELS[recipient.platform]
    if dry_run:
        print(f'Checking the {label} conversation with {recipient.label} (account "{sender.name}"); nothing will be sent…')
    else:
        print(_confirm_text(recipient, body, sender))
        try:
            answer = input("\nSend it? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer not in ("y", "yes", "o", "oui"):
            print("Not sent.")
            return 1
    try:
        outcome = anyio.run(lambda: deliver(SETTINGS, recipient, body, cookies, dry_run=dry_run))
    except MaybeSentError as exc:
        GUARD.record(recipient.platform, sender.name, recipient, body, "maybe")
        print(f"OUTCOME UNKNOWN: {exc}")
        return 1
    except MessagingError as exc:
        print(f"FAILED: {exc}")
        return 1
    if dry_run:
        print(f"OK — {outcome.note}")
        return 0
    GUARD.record(recipient.platform, sender.name, recipient, body, outcome.status)
    print("Sent." if outcome.status == "sent" else "Sent, but not seen in the conversation: check it in the app.")
    return 0


def run_test(link: str, account: str | None) -> int:
    """Reads a link the way Claude would (same accounts, same fallbacks) and prints the result."""
    print(f"Read test: {link}\n")
    try:
        cookies = _cookies_for(link, account)
    except ToolError as exc:
        print(f"FAILED\n{exc}")
        return 1
    if is_post_link(link):
        try:
            post = get_post(link, SETTINGS, cookies)
        except PostError as exc:
            print(f"FAILED\n{_with_hint(str(exc), link, cookies)}")
            return 1
        print(render_post_header(post, len(post.items)))
        print(f"\nFiles: {Path(post.workdir) / 'files'}")
        for item in post.items:
            print(f"  {_item_label(post, item)} — {item.file}")
        return 0
    try:
        page = list_playlist(link, SETTINGS, 1, 5, cookies)
    except PlaylistError as exc:
        if "single video" not in str(exc):
            print(f"FAILED\n{_with_hint(str(exc), link, cookies)}")
            return 1
        try:
            meta = fetch_info(link, SETTINGS, cookies)
        except FetchError as video_exc:
            print(f"FAILED\n{_with_hint(str(video_exc), link, cookies)}")
            return 1
        print(render_header(meta))
        return 0
    print(render_playlist_page(page, None))
    return 0 if page.entries else 1


def run_test_profile(ref: str, platform: str | None, account: str | None, count: int) -> int:
    """--test-profile: reads a profile the way Claude would and prints the statistics."""
    try:
        _, url, _ = normalize_profile(ref, platform)
        cookies = _cookies_for(url, account)
        profile = get_profile(ref, SETTINGS, count, cookies, platform)
    except (ProfileError, ToolError) as exc:
        print(f"FAILED\n{exc}")
        return 1
    print(render_profile(profile, summarize(profile)))
    return 0


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="social-video-mcp",
        description="MCP server to summarize TikTok, Instagram and YouTube videos (started by Claude over stdio).",
    )
    parser.add_argument("--version", action="version", version=f"social-video-mcp {__version__}")
    parser.add_argument("--check", action="store_true", help="check the installation, then exit")
    parser.add_argument("--test", metavar="LINK", help="read a link (video or list) the way Claude would, then exit")
    parser.add_argument("--test-profile", metavar="PROFILE", help="read a profile (link or @name) the way Claude would, then exit")
    parser.add_argument("--platform", choices=("tiktok", "instagram", "youtube"), help="with --test-profile and a bare @name")
    parser.add_argument("--posts", type=int, default=30, metavar="N", help="with --test-profile: posts to read (default 30)")
    parser.add_argument(
        "--account", metavar="NAME",
        help="with --test, --test-profile, --message-check or --send-message: account to use",
    )
    parser.add_argument("--accounts", action="store_true", help="list the saved accounts, then exit")
    parser.add_argument(
        "--add-account", nargs=3, metavar=("PLATFORM", "NAME", "FILE"),
        help="save a cookie export (Netscape format) for this account: tiktok, instagram or youtube",
    )
    parser.add_argument("--delete-export", action="store_true", help="with --add-account: delete the exported file after importing it")
    parser.add_argument("--default-account", nargs=2, metavar=("PLATFORM", "NAME"), help="choose the default account of a platform")
    parser.add_argument("--remove-account", nargs=2, metavar=("PLATFORM", "NAME"), help="delete the cookies of this account")
    parser.add_argument("--download-model", action="store_true", help="download the Whisper model ahead of time, then exit")
    parser.add_argument(
        "--message-login", metavar="PLATFORM",
        help="open the Instagram or TikTok messages page with each saved account (or --account NAME); sends nothing",
    )
    parser.add_argument(
        "--message-check", nargs=2, metavar=("PLATFORM", "TO"),
        help="open the Instagram or TikTok conversation with this person and look for the message box; sends nothing",
    )
    parser.add_argument(
        "--send-message", nargs=3, metavar=("PLATFORM", "TO", "TEXT"),
        help="send one direct message after a y/N confirmation in the terminal (same limits as for Claude)",
    )
    parser.add_argument("--headed", action="store_true", help="with --message-login, --message-check or --send-message: show the browser window")
    args = parser.parse_args(argv)

    global SETTINGS
    if args.headed:
        SETTINGS = dataclasses.replace(SETTINGS, browser_headless=False)

    try:
        if args.add_account:
            platform, name, source = args.add_account
            added = add_account(SETTINGS, platform, name, Path(source), delete_source=args.delete_export)
            print(f'{PLATFORM_LABELS[added.platform]} account "{added.name}" saved: {added.path}')
            if not args.delete_export:
                print(f"Remember to delete the export: {source}")
            return
        if args.default_account:
            chosen = set_default(SETTINGS, *args.default_account)
            print(f"Default {PLATFORM_LABELS[chosen.platform]} account: {chosen.name}")
            return
        if args.remove_account:
            removed = remove_account(SETTINGS, *args.remove_account)
            print(f'{PLATFORM_LABELS[removed.platform]} account "{removed.name}" removed.')
            return
    except AccountError as exc:
        print(f"FAILED: {exc}")
        sys.exit(1)
    if args.accounts:
        print(render_accounts())
        return
    if args.check:
        sys.exit(run_check())
    if args.test:
        sys.exit(run_test(args.test, args.account))
    if args.test_profile:
        sys.exit(run_test_profile(args.test_profile, args.platform, args.account, args.posts))
    if args.message_login:
        sys.exit(run_message_login(args.message_login, args.account))
    if args.message_check:
        sys.exit(run_message(*args.message_check, None, args.account))
    if args.send_message:
        sys.exit(run_message(*args.send_message, args.account))
    if args.download_model:
        from faster_whisper.utils import download_model

        print(f'Downloading the Whisper model "{SETTINGS.whisper_model}"…')
        print(f"Ready: {download_model(SETTINGS.whisper_model)}")
        return
    mcp.run("stdio")


if __name__ == "__main__":
    main()
