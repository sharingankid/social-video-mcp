"""Photo posts, carousels and profiles: links, metadata, statistics, gallery-dl, and the MCP tools."""

from __future__ import annotations

import json
import shlex
import shutil
import sys
from pathlib import Path

import anyio
import pytest
from conftest import add_test_account, make_settings
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from social_video_mcp import gallery
from social_video_mcp.posts import get_post, is_post_link, parse_date, post_meta
from social_video_mcp.profiles import (
    Profile,
    ProfileError,
    ProfilePost,
    get_profile,
    normalize_profile,
    summarize,
    top_posts,
)

FAKE = Path(__file__).with_name("fake_gallery_dl.py")
FAKE_CMD = f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE))}"
DAY = 86400


@pytest.fixture
def fake_gdl(tmp_path, monkeypatch):
    log = tmp_path / "gdl-calls.jsonl"
    monkeypatch.setenv("SOCIAL_VIDEO_MCP__GALLERY_DL", FAKE_CMD)
    monkeypatch.setenv("FAKE_GDL_LOG", str(log))
    return log


def _calls(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


# --------------------------------------------------------------------------- links


@pytest.mark.parametrize(("url", "expected"), [
    ("https://www.instagram.com/p/C9xYz12AbC/", True),
    ("https://www.instagram.com/p/C9xYz12AbC/?img_index=2", True),
    ("https://www.instagram.com/someone/p/C9xYz12AbC/", True),
    ("https://www.instagram.com/reel/C9xYz12AbC/", False),
    ("https://www.instagram.com/someone/", False),
    ("https://www.tiktok.com/@creator/photo/7400000000000000001", True),
    ("https://www.tiktok.com/@creator/video/7400000000000000001", False),
    ("https://www.youtube.com/watch?v=abc", False),
])
def test_is_post_link(url, expected):
    assert is_post_link(url) is expected


@pytest.mark.parametrize(("ref", "platform", "expected"), [
    ("https://www.tiktok.com/@creator?lang=fr", None, ("tiktok", "https://www.tiktok.com/@creator", "creator")),
    ("tiktok.com/@creator/video/123", None, ("tiktok", "https://www.tiktok.com/@creator", "creator")),
    ("https://instagram.com/creator.ig/reels/", None, ("instagram", "https://www.instagram.com/creator.ig/", "creator.ig")),
    ("@creator.ig", "instagram", ("instagram", "https://www.instagram.com/creator.ig/", "creator.ig")),
    ("https://www.youtube.com/@chan", None, ("youtube", "https://www.youtube.com/@chan/videos", "chan")),
    ("https://www.youtube.com/@chan/shorts", None, ("youtube", "https://www.youtube.com/@chan/shorts", "chan")),
    ("https://www.youtube.com/channel/UC123/featured", None, ("youtube", "https://www.youtube.com/channel/UC123/videos", "UC123")),
])
def test_normalize_profile(ref, platform, expected):
    assert normalize_profile(ref, platform) == expected


@pytest.mark.parametrize(("ref", "platform", "error"), [
    ("", None, "Give a profile"),
    ("@someone", None, "Say which platform"),
    ("https://www.instagram.com/p/ABC/", None, "Instagram profile link"),
    ("https://www.youtube.com/watch?v=abc", None, "a video link is not a channel"),
    ("https://example.com/@x", None, "TikTok, Instagram and YouTube"),
])
def test_normalize_profile_refuses(ref, platform, error):
    with pytest.raises(ProfileError, match=error):
        normalize_profile(ref, platform)


# --------------------------------------------------------------------------- metadata


def test_parse_date():
    from datetime import UTC, datetime

    expected = datetime(2026, 11, 28, 10, tzinfo=UTC).timestamp()
    assert parse_date("2026-11-28 10:00:00") == expected
    assert parse_date("2026-11-28T10:00:00Z") == expected
    assert parse_date(str(int(expected))) == expected
    assert parse_date(int(expected)) == expected
    assert parse_date("not a date") is None and parse_date(None) is None


def test_tiktok_meta():
    sys.path.insert(0, str(FAKE.parent))
    from fake_gallery_dl import tt_item

    info = post_meta("tiktok", tt_item("7400", "creator", 0, photo=True))
    assert info["url"] == "https://www.tiktok.com/@creator/photo/7400"
    assert info["author"] == "creator" and info["author_name"] == "The Creator"
    assert info["stats"] == {"views": 100000, "likes": 8000, "comments": 120, "shares": 40, "saves": 300}
    assert info["hashtags"] == ["ecom", "carrousel"] and info["total_items"] == 2
    assert info["music"] == "original sound — creator"


def test_instagram_meta():
    from fake_gallery_dl import ig_post

    post, _ = ig_post("ABC")
    info = post_meta("instagram", post)
    assert info["url"] == "https://www.instagram.com/p/ABC/" and info["author"] == "creator.ig"
    assert info["stats"] == {"likes": 5000} and info["hashtags"] == ["growth", "tips"] and info["total_items"] == 3


# --------------------------------------------------------------------------- statistics


def _profile(now: float) -> Profile:
    posts = [
        ProfilePost("u0", "video", now - 1 * DAY, "a", {"views": 1000, "likes": 100, "comments": 10}, 30, hashtags=["x"]),
        ProfilePost("u1", "carousel", now - 3 * DAY, "b", {"views": 9000, "likes": 900, "comments": 90}, items=5,
                    hashtags=["x", "y"]),
        ProfilePost("u2", "video", now - 5 * DAY, "c", {"views": 2000, "likes": 100, "comments": 0}, 50),
        ProfilePost("u3", "video", now - 400 * DAY, "old pinned", {"views": 50_000, "likes": 5000}, 40, pinned=True),
    ]
    return Profile("tiktok", "me", "https://www.tiktok.com/@me", followers=10_000, posts=posts)


def test_summarize():
    now = 1_800_000_000.0
    stats = summarize(_profile(now), now=now)
    assert stats["count"] == 4 and stats["kinds"]["video"] == 3
    assert stats["per_week"] == pytest.approx(2 / 4 * 7)  # the pinned post does not count for the rhythm
    assert stats["days_since_last"] == pytest.approx(1)
    assert stats["views"]["median"] == 5500 and stats["views"]["max"] == 50_000
    assert stats["engagement_median"] == pytest.approx(10.5)  # rates 11, 11, 5, 10
    assert stats["views_per_follower"] == pytest.approx(55)
    assert stats["ranked_by"] == "views" and [p.url for p in stats["top"]][:2] == ["u3", "u1"]
    assert stats["hashtags"][0] == ("x", 2)
    assert stats["reach_by_kind"] == {"video": 2000, "carousel": 9000}
    assert stats["duration_median"] == 40


def test_instagram_user_fields():
    from social_video_mcp.profiles import instagram_user

    rest = {"category": "instagram", "count_followed": 0, "count_media": 0, "follower_count": 290,
            "following_count": 387, "media_count": 3, "full_name": "K"}
    web = {"edge_followed_by": {"count": 12}, "edge_follow": {"count": 4},
           "edge_owner_to_timeline_media": {"count": 7}, "category_name": "Artist"}
    assert instagram_user(rest) | {} == {**instagram_user(rest), "followers": 290, "following": 387, "posts_total": 3,
                                         "category": None, "name": "K"}
    assert (instagram_user(web)["followers"], instagram_user(web)["posts_total"], instagram_user(web)["category"]) == (12, 7, "Artist")
    assert instagram_user({"count_followed": 0})["followers"] == 0  # a real zero stays zero


def test_top_posts_without_numbers_takes_the_latest():
    profile = Profile("instagram", "me", "u", posts=[ProfilePost(f"u{i}", "photo") for i in range(4)])
    assert [p.url for p in top_posts(profile, 2)] == ["u0", "u1"]


# --------------------------------------------------------------------------- the real gallery-dl, on a local server


@pytest.fixture(scope="module")
def local_images(tmp_path_factory):
    import http.server
    import threading

    root = tmp_path_factory.mktemp("www")
    from fake_gallery_dl import make_image

    make_image(root / "photo.jpg", "red")
    handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=str(root), **k)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_real_gallery_dl_cli(local_images, tmp_path, monkeypatch):
    monkeypatch.delenv("SOCIAL_VIDEO_MCP__GALLERY_DL", raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    assert gallery.version()
    entries, warnings = gallery.dump(f"{local_images}/photo.jpg", None)
    assert [e.kind for e in entries] == ["post", "file"] and entries[1].url.endswith("/photo.jpg") and not warnings
    files = gallery.download(f"{local_images}/photo.jpg", tmp_path / "out", None)
    assert len(files) == 1 and files[0][0].suffix == ".jpg" and files[0][1]["extension"] == "jpg"
    cookies = tmp_path / "c.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    assert gallery.dump(f"{local_images}/photo.jpg", str(cookies))[0]
    with pytest.raises(gallery.Failed, match="Unsupported URL"):
        gallery.dump(f"{local_images}/not-a-file", None)


def test_explain():
    assert "logged in" in gallery.explain(gallery.Failed(["HttpError: 'Redirect to login page'"]), "https://www.instagram.com/p/x/")
    assert "rate limiting" in gallery.explain(gallery.Failed(["HTTP 429 Too Many Requests"]), "https://www.tiktok.com/@a")


# --------------------------------------------------------------------------- posts and profiles through the fake


def test_get_post_carousel_cached_and_cookie_copy(tmp_path, fake_gdl):
    settings = make_settings(tmp_path)
    cookies = tmp_path / "ig.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t0\tsessionid\tsecret\n")
    before = cookies.read_text()
    post = get_post("https://www.instagram.com/p/CAR1/?img_index=1", settings, cookies)
    assert post.kind == "carousel" and post.total_items == 3
    assert [(i.number, i.kind) for i in post.items] == [(1, "image"), (2, "image"), (3, "video")]
    assert post.items[2].duration == pytest.approx(2, abs=0.2)
    assert post.author == "creator.ig" and post.stats == {"likes": 5000} and post.url == "https://www.instagram.com/p/CAR1/"
    calls = _calls(fake_gdl)
    assert len(calls) == 1 and "--cookies" in calls[0] and calls[0][calls[0].index("--cookies") + 1] != str(cookies)
    assert cookies.read_text() == before
    again = get_post("https://www.instagram.com/p/CAR1/", settings, cookies)
    assert again.items == post.items and len(_calls(fake_gdl)) == 1  # from the cache


def test_get_post_instagram_without_account(tmp_path, fake_gdl):
    from social_video_mcp.posts import PostError

    with pytest.raises(PostError, match="requires being logged in"):
        get_post("https://www.instagram.com/p/CAR2/", make_settings(tmp_path), None)


def test_get_post_tiktok_photo_without_cookies(tmp_path, fake_gdl):
    post = get_post("https://www.tiktok.com/@creator/photo/7400000000000000001", make_settings(tmp_path), None)
    assert post.kind == "carousel" and [i.kind for i in post.items] == ["image", "image"]
    assert post.stats["views"] == 999000 and post.music == "original sound — creator"
    call = _calls(fake_gdl)[0]
    assert "audio=false" in call and "--cookies" not in call


def test_tiktok_profile(tmp_path, fake_gdl):
    profile = get_profile("https://www.tiktok.com/@creator", make_settings(tmp_path), limit=4)
    assert profile.followers == 250_000 and profile.bio == "E-commerce tips 🛒" and profile.likes_total == 4_000_000
    assert len(profile.posts) == 4 and profile.has_more
    assert [p.kind for p in profile.posts] == ["video", "carousel", "video", "carousel"]
    assert profile.posts[1].url == "https://www.tiktok.com/@creator/photo/7400000000000000001"
    assert profile.posts[0].duration == 20
    assert "tiktok-range=1-5" in _calls(fake_gdl)[0]


def test_instagram_profile(tmp_path, fake_gdl):
    cookies = tmp_path / "ig.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n")
    profile = get_profile("@creator.ig", make_settings(tmp_path), limit=10, cookies=cookies, platform="instagram")
    assert profile.followers == 120_000 and profile.verified and profile.category == "Digital creator"
    assert len(profile.posts) == 6 and not profile.has_more
    assert profile.posts[0].pinned and profile.posts[0].kind == "carousel" and profile.posts[0].items == 3
    assert {p.kind for p in profile.posts} == {"carousel", "photo"}


# --------------------------------------------------------------------------- MCP tools, over stdio


def _params(tmp_path: Path, log: Path) -> StdioServerParameters:
    env = {
        "SOCIAL_VIDEO_MCP_CACHE_DIR": str(tmp_path / "cache"),
        "SOCIAL_VIDEO_MCP_CONFIG_DIR": str(tmp_path / "config"),
        "SOCIAL_VIDEO_MCP_LOG_LEVEL": "WARNING",
        "SOCIAL_VIDEO_MCP__GALLERY_DL": FAKE_CMD,
        "FAKE_GDL_LOG": str(log),
        "PATH": "/usr/local/bin:/usr/bin:/bin",
    }
    return StdioServerParameters(command=sys.executable, args=["-m", "social_video_mcp"], env=env)


def _split(result) -> tuple[str, int]:
    text = "\n".join(c.text for c in result.content if c.type == "text")
    return text, sum(1 for c in result.content if c.type == "image")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_mcp_posts_and_profiles(tmp_path):
    settings = make_settings(tmp_path)
    add_test_account(settings, "instagram", "ig_main")
    log = tmp_path / "calls.jsonl"

    async def go():
        async with Client(_params(tmp_path, log)) as client:
            res = await client.call_tool("post_analyze", {"link": "https://www.instagram.com/p/CAR9/", "transcription": "none"})
            text, images = _split(res)
            assert not res.is_error, text
            assert text.startswith("# Carousel — @creator.ig (Creator IG)") and "- Content: 3 items (2 photos, 1 video)" in text
            assert "Item 3/3 — video, 0:02 (first frame)" in text and "## Caption" in text and images == 3

            res = await client.call_tool("video_analyze", {"source": "https://www.tiktok.com/@creator/photo/7400000000000000001",
                                                           "transcription": "none"})
            text, images = _split(res)
            assert "# Carousel — @creator (The Creator)" in text and "999K views" in text and images == 2

            res = await client.call_tool("video_analyze", {"source": "https://www.instagram.com/p/VID1/", "frames": 2,
                                                           "transcription": "none"})
            text, images = _split(res)
            assert not res.is_error, text
            assert text.startswith("# Video — @creator.ig") and "## Key frames (2)" in text and images == 2

            res = await client.call_tool("profile_analyze", {"profile": "https://www.tiktok.com/@creator", "posts": 6,
                                                             "details": 1, "transcription": "none"})
            text, images = _split(res)
            assert not res.is_error, text
            assert "# Profile — @creator (The Creator) · TikTok" in text and "- Audience: 250K followers" in text
            assert "- Formats: 3 videos · 3 carousels" in text and "## Best posts (by views)" in text
            assert "- Rhythm:" in text and "## In depth: the 1 best post (by views)" in text
            assert "Top post 1/1 — carousel of 2 · 999K views" in text and images == 2
            assert text.count("999K views") >= 3  # in the list, the top posts and the in-depth post itself
            assert "- Posting hours (" in text

            res = await client.call_tool("profile_analyze", {"profile": "instagram.com/creator.ig", "details": 0})
            text, images = _split(res)
            assert not res.is_error, text
            assert "- Audience: 120K followers · 300 following · 410 posts" in text and "(pinned)" in text
            assert "- Likes per follower:" in text and images == 0

            res = await client.call_tool("video_info", {"link": "https://www.instagram.com/p/CAR9/"})
            text, images = _split(res)
            assert text.startswith("# Carousel — @creator.ig") and "- Content: 3 items (2 photos, 1 video)" in text
            assert "shown below" not in text and images == 0

            res = await client.call_tool("video_transcribe", {"source": "https://www.instagram.com/p/CAR9/",
                                                              "method": "subtitles"})
            text, _ = _split(res)
            assert not res.is_error, text
            assert text.startswith("Post: @creator.ig (Creator IG) — 1 video in this carousel") and "Item 3/3:" in text

            res = await client.call_tool("post_analyze", {"link": "https://www.youtube.com/watch?v=x"})
            assert res.is_error and "Instagram posts and TikTok photo posts" in _split(res)[0]

    anyio.run(go)
    calls = _calls(log)
    ig_calls = [c for c in calls if any("instagram.com" in a for a in c) and "--version" not in c]
    assert ig_calls and all("--cookies" in c for c in ig_calls)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg needed")
def test_mcp_playlist_with_a_post(tmp_path):
    settings = make_settings(tmp_path)
    add_test_account(settings, "instagram", "ig_main")
    log = tmp_path / "calls.jsonl"

    async def go():
        async with Client(_params(tmp_path, log)) as client:
            res = await client.call_tool("playlist_save", {
                "name": "Mix", "links": ["https://www.instagram.com/p/CAR5/",
                                         "https://www.tiktok.com/@creator/photo/7400000000000000002"],
                "verify": False})
            assert not res.is_error, _split(res)[0]
            res = await client.call_tool("playlist_analyze", {"playlist": "Mix", "frames_per_video": 2,
                                                              "transcription": "none"})
            text, images = _split(res)
            assert not res.is_error, text
            assert "## Video 1/2 (#1 in the list): Carousel — @creator.ig" in text
            assert "## Video 2/2 (#2 in the list): Carousel — @creator" in text and images == 4

    anyio.run(go)


def test_youtube_channel(tmp_path, monkeypatch):
    from social_video_mcp import profiles

    info = {
        "_type": "playlist", "channel": "My Channel", "uploader_id": "@mychan", "channel_follower_count": 54321,
        "description": "Tutorials", "channel_is_verified": True,
        "entries": [
            {"id": f"vid{i}", "title": f"Video {i}", "duration": 300 + i, "view_count": 1000 * (i + 1),
             "timestamp": 1_796_000_000 - i * 7 * DAY}
            for i in range(4)
        ],
    }
    seen = {}

    def fake_run_ydl(cookies, attempt, prefer_cookies):
        import yt_dlp

        class FakeYDL:
            def __init__(self, opts):
                seen.update(opts)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def extract_info(self, url, download):
                seen["url"] = url
                return info

        monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
        return attempt(None)

    monkeypatch.setattr(profiles, "run_ydl", fake_run_ydl)
    profile = get_profile("https://www.youtube.com/@mychan/shorts", make_settings(tmp_path), limit=3)
    assert seen["url"] == "https://www.youtube.com/@mychan/shorts" and seen["playlist_items"] == "1:4"
    assert seen["extractor_args"] == {"youtubetab": {"approximate_date": [""]}}
    assert profile.name == "My Channel" and profile.handle == "mychan" and profile.followers == 54321
    assert [p.url for p in profile.posts] == [f"https://www.youtube.com/shorts/vid{i}" for i in range(3)]
    assert profile.has_more and profile.posts[0].title == "Video 0" and profile.posts[0].stats == {"views": 1000}
    stats = summarize(profile, now=1_796_000_000)
    assert stats["per_week"] == pytest.approx(1) and stats["ranked_by"] == "views"
