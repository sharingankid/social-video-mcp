"""Playlists and accounts: links, notebook, yt-dlp plugin (simulated TikTok API) and MCP tools end to end."""

import http.server
import json
import shutil
import sys
import threading
import unittest.mock as mock
from pathlib import Path

import anyio
import pytest
import yt_dlp
from conftest import add_test_account, make_settings
from mcp import Client
from yt_dlp_plugins.extractor.social_video_mcp_tiktok_playlist import TikTokCreatorPlaylistIE

from social_video_mcp import server
from social_video_mcp.accounts import (
    AccountError,
    add_account,
    list_accounts,
    remove_account,
    resolve_account,
    set_default,
)
from social_video_mcp.playlists import (
    PlaylistEntry,
    PlaylistError,
    PlaylistPage,
    PlaylistStore,
    describe_kind,
    list_playlist,
    normalize_url,
    page_from_links,
    wants_cookies_first,
)

PLAYLIST_URL = "https://www.tiktok.com/@kevin/playlist/AI%20ideas-7311111111111111111"


# --------------------------------------------------------------------------- links


def test_urls_and_kinds():
    assert normalize_url("https://tiktok.com/@a/collection/X-1") == "https://www.tiktok.com/@a/collection/X-1"
    assert normalize_url("http://m.tiktok.com/@a") == "https://www.tiktok.com/@a"
    assert normalize_url("https://vm.tiktok.com/ZN1/") == "https://vm.tiktok.com/ZN1/"
    assert describe_kind("https://www.tiktok.com/@a/collection/Ideas-1") == "TikTok collection"
    assert describe_kind(PLAYLIST_URL) == "TikTok creator playlist"
    assert describe_kind("https://www.tiktok.com/@a") == "TikTok profile (recent videos)"
    assert describe_kind("https://www.tiktok.com/tag/recipe") == "TikTok hashtag"
    assert describe_kind("https://www.tiktok.com/music/original-sound-123") == "TikTok sound"
    assert describe_kind("https://vm.tiktok.com/ZN1/") == "TikTok short link"
    assert describe_kind("https://www.youtube.com/playlist?list=PLabc") == "YouTube playlist"
    assert describe_kind("https://www.youtube.com/watch?v=x&list=PLabc") == "YouTube playlist"
    assert describe_kind("https://www.youtube.com/@somechannel") == "YouTube channel"
    assert describe_kind("https://www.youtube.com/@somechannel/shorts") == "YouTube channel Shorts"
    assert describe_kind("https://www.instagram.com/me/saved/dev/123/") == "Instagram saved posts"
    assert describe_kind("https://www.instagram.com/someone/") == "Instagram profile"
    assert wants_cookies_first("https://www.tiktok.com/@a/collection/Ideas-1")
    assert wants_cookies_first("https://www.youtube.com/playlist?list=WL")
    assert not wants_cookies_first("https://www.youtube.com/playlist?list=PLabc")
    assert not wants_cookies_first(PLAYLIST_URL)


def test_plugin_is_picked_before_builtin_extractors():
    ydl = yt_dlp.YoutubeDL({"quiet": True})

    def first(url):
        return next(ie.IE_NAME for ie in ydl._ies.values() if ie.suitable(url))

    assert first(PLAYLIST_URL) == "tiktok:playlist"
    assert first("https://www.tiktok.com/@kevin/collection/Ideas-7311111111111111111") == "tiktok:collection"
    assert first("https://www.tiktok.com/@kevin/video/7311111111111111111") == "TikTok"


# --------------------------------------------------------------------------- notebook


def test_store_add_find_replace_remove(tmp_path: Path):
    store = PlaylistStore(tmp_path / "sub" / "playlists.json")
    assert store.load() == []
    entry, replaced = store.add("AI ideas", "https://tiktok.com/@k/collection/Ideas-1", "video ideas")
    assert not replaced and entry["link"] == "https://www.tiktok.com/@k/collection/Ideas-1"
    store.add("Quick recipes", "https://www.tiktok.com/@k/playlist/Recipes-2")
    store.add("Dinner recipes", "https://www.tiktok.com/@k/playlist/Dinner-3")

    assert store.find("ai ideas")["name"] == "AI ideas"
    assert store.find("  AÏ   IDEAS ")["name"] == "AI ideas"  # case, accents, spaces
    assert store.find("ideas")["name"] == "AI ideas"  # unambiguous part of the name
    with pytest.raises(PlaylistError, match="several playlists"):
        store.find("recipes")
    with pytest.raises(PlaylistError, match='Saved playlists: "AI ideas"'):
        store.find("music")

    url, saved = store.resolve("Dinner recipes")
    assert url.endswith("/Dinner-3") and saved["name"] == "Dinner recipes"
    assert store.resolve("https://tiktok.com/@x")[1] is None  # a link is used as is

    first_date = store.find("AI ideas")["added_on"]
    _, replaced = store.add("ai ideas", "https://www.tiktok.com/@k/collection/Ideas-9")
    assert replaced and store.find("AI ideas")["link"].endswith("Ideas-9")
    assert store.find("AI ideas")["added_on"] == first_date
    assert len(store.load()) == 3

    assert store.remove("quick recipes")["name"] == "Quick recipes"
    assert [p["name"] for p in store.load()] == ["ai ideas", "Dinner recipes"]
    # The file stays readable and editable by hand.
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert set(data) == {"playlists"} and data["playlists"][1]["name"] == "Dinner recipes"


def test_store_rejects_bad_input(tmp_path: Path):
    store = PlaylistStore(tmp_path / "playlists.json")
    with pytest.raises(PlaylistError):
        store.add("  ", "https://www.tiktok.com/@k")
    with pytest.raises(PlaylistError, match="https://"):
        store.add("X", "not a link")
    store.path.write_text("{oops", encoding="utf-8")
    with pytest.raises(PlaylistError, match="JSON"):
        store.load()


def test_store_link_lists(tmp_path: Path):
    store = PlaylistStore(tmp_path / "playlists.json")
    links = [f"https://www.instagram.com/reel/C{i}/" for i in range(1, 8)]
    entry, _ = store.add("Dev", "https://www.instagram.com/me/saved/dev/123/", links=links[:5] + links[:1], account="@personal")
    assert entry["links"] == links[:5] and entry["account"] == "personal"  # duplicate and @ removed
    url, saved = store.resolve("dev")
    assert url.endswith("/saved/dev/123/") and saved["links"] == links[:5]

    page = page_from_links(saved, start=4, limit=5)
    assert [e.index for e in page.entries] == [4, 5] and not page.has_more and page.total == 5
    assert page_from_links(saved, 1, 2).has_more

    entry, replaced = store.add("dev", links=links[4:], append=True)  # extend without giving everything again
    assert replaced and entry["links"] == links and entry["account"] == "personal"
    assert entry["name"] == "Dev" and entry["link"].endswith("/saved/dev/123/")

    store.add("No source", links=["https://tiktok.com/@a/video/1"])
    assert store.find("no source")["links"] == ["https://www.tiktok.com/@a/video/1"]
    with pytest.raises(PlaylistError, match="is not a link"):
        store.add("X", links=["not a link"])
    with pytest.raises(PlaylistError, match="link of the playlist"):
        store.add("X")


def test_notebook_and_accounts_from_version_1_0_are_still_read(tmp_path: Path):
    """Version 1.0 wrote French keys and a "comptes" folder: nothing is lost after the update."""
    store = PlaylistStore(tmp_path / "playlists.json")
    store.path.write_text(json.dumps({"playlists": [
        {"nom": "Ecom", "lien": "https://www.tiktok.com/@k/collection/Ecom-1", "compte": "splint314",
         "liens": ["https://www.tiktok.com/@a/video/1"], "note": "e-commerce", "ajoutee_le": "2026-11-28"},
    ]}), encoding="utf-8")
    entry = store.find("ecom")
    assert entry == {
        "name": "Ecom", "link": "https://www.tiktok.com/@k/collection/Ecom-1", "account": "splint314",
        "links": ["https://www.tiktok.com/@a/video/1"], "note": "e-commerce", "added_on": "2026-11-28",
    }
    store.add("Other", "https://www.youtube.com/playlist?list=PLabc")  # saving rewrites with the new keys
    assert "nom" not in store.path.read_text(encoding="utf-8")

    settings = make_settings(tmp_path)
    legacy = settings.config_dir / "comptes" / "tiktok"
    legacy.mkdir(parents=True)
    (legacy / "splint314.txt").write_text("# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\tfake\n")
    (settings.config_dir / "comptes" / "defauts.json").write_text('{"tiktok": "splint314"}')
    assert settings.accounts_dir.name == "comptes"
    assert [(a.name, a.is_default) for a in list_accounts(settings)] == [("splint314", True)]


# --------------------------------------------------------------------------- accounts


def test_accounts(tmp_path: Path):
    settings = make_settings(tmp_path)
    assert resolve_account(settings, "tiktok", None) is None
    export = tmp_path / "export.txt"
    export.write_text("# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\tfake\n")
    account = add_account(settings, "TikTok", "@splint314", export, delete_source=True)
    assert account.name == "splint314" and not export.exists()
    assert account.path.parent == settings.config_dir / "accounts" / "tiktok"
    assert account.path.stat().st_mode & 0o777 == 0o600
    assert account.path.parent.stat().st_mode & 0o777 == 0o700

    # A single account: it is the default one.
    assert resolve_account(settings, "tiktok", None).name == "splint314"
    assert resolve_account(settings, "tiktok", "SPLINT314").name == "splint314"
    assert resolve_account(settings, "instagram", None) is None
    assert resolve_account(settings, None, "splint314") is None  # another site: no account

    add_test_account(settings, "tiktok", "devora")
    assert resolve_account(settings, "tiktok", None) is None  # two accounts, no default: never guess
    assert resolve_account(settings, "tiktok", "devora").name == "devora"
    with pytest.raises(AccountError, match="devora, splint314"):
        resolve_account(settings, "tiktok", "unknown")
    assert resolve_account(settings, "tiktok", "unknown", strict=False) is None
    set_default(settings, "tiktok", "devora")
    assert resolve_account(settings, "tiktok", None).name == "devora"
    assert [(a.name, a.is_default) for a in list_accounts(settings, "tiktok")] == [("devora", True), ("splint314", False)]

    # Rejected exports: wrong site, no session, not cookies, dangerous name.
    bad = tmp_path / "bad.txt"
    bad.write_text("# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\tfake\n")
    with pytest.raises(AccountError, match="no Instagram cookies"):
        add_account(settings, "instagram", "personal", bad)
    bad.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tPREF\tx\n")
    with pytest.raises(AccountError, match="No session"):
        add_account(settings, "youtube", "channel", bad)
    bad.write_text('[{"name": "sessionid"}]')
    with pytest.raises(AccountError, match="Netscape"):
        add_account(settings, "tiktok", "x", bad)
    with pytest.raises(AccountError, match="Invalid account name"):
        add_account(settings, "tiktok", "../../etc/passwd", bad)
    with pytest.raises(AccountError, match="Unknown platform"):
        add_account(settings, "snapchat", "x", bad)

    remove_account(settings, "tiktok", "splint314")
    assert [a.name for a in list_accounts(settings)] == ["devora"]


# --------------------------------------------------------------------------- yt-dlp plugin, simulated API


def _item(i: int) -> dict:
    return {
        "id": f"73000000000000000{i:02d}",
        "desc": f"Tip #{i} for your AI videos #ai #tip",
        "createTime": 1_763_000_000 + i,
        "author": {"uniqueId": f"creator{i % 2}", "nickname": "Creator", "id": "42"},
        "stats": {"playCount": 10_000 * i, "diggCount": 100 * i, "shareCount": i, "commentCount": 2 * i, "collectCount": i},
        "video": {"duration": 20 + i},
        "music": {"title": "original sound", "authorName": "Creator"},
    }


@pytest.fixture
def fake_mix_api(monkeypatch):
    """The /api/mix/item_list/ API returns 7 videos in pages of 3, with a cursor."""
    calls = []
    items = [_item(i) for i in range(1, 8)]

    def fake_download_json(self, url, video_id, note=None, *args, query=None, **kwargs):
        calls.append(dict(query))
        cursor = int(query["cursor"])
        page = items[cursor:cursor + 3]
        return {"itemList": page, "hasMore": cursor + 3 < len(items), "cursor": str(cursor + 3)}

    # yt-dlp reloads plugins itself: patch the method on the class it actually uses.
    ydl = yt_dlp.YoutubeDL({"quiet": True})
    loaded = next(ie for ie in ydl._ies.values() if ie.IE_NAME == "tiktok:playlist")
    for cls in {loaded, TikTokCreatorPlaylistIE}:
        monkeypatch.setattr(cls, "_download_json", fake_download_json)
    return calls


def test_creator_playlist_through_real_ytdlp_pipeline(fake_mix_api, tmp_path: Path):
    page = list_playlist(PLAYLIST_URL, make_settings(tmp_path), start=2, limit=3)
    assert page.kind == "TikTok creator playlist" and page.title == "AI ideas" and page.owner == "kevin"
    assert [e.index for e in page.entries] == [2, 3, 4] and page.has_more
    first = page.entries[0]
    assert first.url == "https://www.tiktok.com/@creator0/video/7300000000000000002"
    assert first.meta["uploader"] == "creator0" and first.meta["view_count"] == 20_000
    assert first.meta["duration"] == 22 and first.meta["description"].startswith("Tip #2")
    assert fake_mix_api[0]["mixId"] == "7311111111111111111"
    assert [c["cursor"] for c in fake_mix_api] == [0, 3]  # 2 pages are enough for #2 to #5

    last = list_playlist(PLAYLIST_URL, make_settings(tmp_path), start=6, limit=10)
    assert [e.index for e in last.entries] == [6, 7] and not last.has_more


# --------------------------------------------------------------------------- MCP tools (in memory)


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def local_videos(video_dir: Path, tmp_path: Path):
    """5 "videos" served locally; the 4th one returns a 404."""
    root = tmp_path / "www"
    root.mkdir()
    for i in (1, 2, 3, 5):
        shutil.copy(video_dir / "with_audio.mp4", root / f"7300000000000000{i:03d}.mp4")
    handler = lambda *a, **k: _Quiet(*a, directory=str(root), **k)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield [f"{base}/7300000000000000{i:03d}.mp4" for i in range(1, 6)]
    httpd.shutdown()


@pytest.fixture
def mcp_env(tmp_path: Path, monkeypatch, local_videos):
    settings = make_settings(tmp_path)
    monkeypatch.setattr(server, "SETTINGS", settings)
    monkeypatch.setattr(server, "STORE", PlaylistStore(settings.playlists_file))
    monkeypatch.setattr(server.WHISPER, "settings", settings)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    reads = []

    def fake_list_playlist(url, _settings, start=1, limit=30, cookies=None):
        reads.append((url, start, limit, cookies.stem if cookies else None))
        entries = [
            PlaylistEntry(i, u, {"uploader": f"creator{i}", "view_count": 1000 * i, "like_count": 10 * i})
            for i, u in enumerate(local_videos, start=1)
        ]
        chunk = entries[start - 1:start - 1 + limit]
        return PlaylistPage(
            url=PLAYLIST_URL, title="AI ideas", owner="kevin", kind="TikTok creator playlist", start=start,
            entries=chunk, has_more=start - 1 + limit < len(entries),
        )

    monkeypatch.setattr(server, "list_playlist", fake_list_playlist)
    return reads


def _texts(res):
    return [c.text for c in res.content if c.type == "text"]


def _image_count(res) -> int:
    return sum(1 for c in res.content if c.type == "image")


def test_playlist_tools_end_to_end(mcp_env, tmp_path: Path):
    async def go():
        async with Client(server.mcp) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            assert {"playlists", "playlist_save", "playlist_remove", "playlist_read", "playlist_analyze"} <= names

            res = await client.call_tool("playlists", {})
            assert "No playlist saved yet" in _texts(res)[0]

            res = await client.call_tool("playlist_save", {
                "name": "AI ideas", "link": "https://vm.tiktok.com/ZNshort/", "note": "ideas for Devora"})
            assert not res.is_error, _texts(res)
            assert 'Playlist "AI ideas" saved (TikTok creator playlist).' in _texts(res)[0]
            saved = json.loads((tmp_path / "config" / "playlists.json").read_text())["playlists"][0]
            assert saved["link"] == PLAYLIST_URL  # the short link is replaced by the full one

            res = await client.call_tool("playlists", {})
            assert "**AI ideas** — TikTok creator playlist" in _texts(res)[0] and "ideas for Devora" in _texts(res)[0]

            res = await client.call_tool("playlist_read", {"playlist": "ai ideas", "limit": 2})
            text = _texts(res)[0]
            assert text.startswith("# Playlist — AI ideas\n- Type: TikTok creator playlist\n- Owner: @kevin")
            assert "Videos listed: #1 to #2 — there are more: call again with start=3" in text
            assert "1. @creator1" in text and "1,000 views" in text

            res = await client.call_tool("playlist_analyze", {
                "playlist": "AI ideas", "start": 2, "limit": 4, "frames_per_video": 3, "transcription": "none"})
            assert not res.is_error, _texts(res)
            texts = _texts(res)
            assert "Videos analyzed: #2 to #5 — end of the list" in texts[0] and "Frames:" not in texts[0]
            blocks = [t for t in texts if t.startswith("## Video")]
            assert len(blocks) == 4
            assert blocks[0].startswith("## Video 1/4 (#2 in the list) — @creator2")
            assert "2,000 views" in blocks[0]
            assert "Could not be analyzed" in blocks[2]  # #4 is a 404: the others carry on
            assert _image_count(res) == 9  # 3 readable videos x 3 frames

            res = await client.call_tool("playlist_analyze", {
                "playlist": PLAYLIST_URL, "limit": 5, "frames_per_video": 3, "transcription": "none"})
            assert "Frames: 2 per video (cap of 12 frames per batch)" in _texts(res)[0]
            assert _image_count(res) == 8

            res = await client.call_tool("playlist_remove", {"name": "ideas"})
            assert '"AI ideas" removed from the notebook' in _texts(res)[0]
            res = await client.call_tool("playlist_read", {"playlist": "AI ideas"})
            assert res.is_error and "No saved playlist is named" in _texts(res)[0]

            got = await client.get_prompt("playlist_summary", {"playlist": "AI ideas", "videos": "15"})
            prompt = got.messages[0].content.text
            assert "playlist_read" in prompt and "first 15 videos" in prompt

    anyio.run(go)
    assert mcp_env[0] == ("https://vm.tiktok.com/ZNshort/", 1, 3, None)  # check before saving


def test_saving_unreadable_playlist(tmp_path: Path, monkeypatch):
    settings = make_settings(tmp_path)
    monkeypatch.setattr(server, "SETTINGS", settings)
    monkeypatch.setattr(server, "STORE", PlaylistStore(settings.playlists_file))

    def broken(*args, **kwargs):
        raise PlaylistError("This content is private: it needs the account that has access to it.")

    monkeypatch.setattr(server, "list_playlist", broken)

    async def go():
        async with Client(server.mcp) as client:
            res = await client.call_tool("playlist_save", {"name": "Private", "link": PLAYLIST_URL})
            text = _texts(res)[0]
            assert res.is_error and "verify=false" in text and "No TikTok account is saved" in text
            res = await client.call_tool("playlist_save", {"name": "Private", "link": PLAYLIST_URL, "verify": False})
            assert not res.is_error and "saved" in _texts(res)[0]

    anyio.run(go)
    assert server.STORE.find("private")["link"] == PLAYLIST_URL


def test_accounts_and_link_lists_through_mcp(mcp_env, tmp_path: Path, local_videos):
    settings = server.SETTINGS
    add_test_account(settings, "tiktok", "splint314")
    add_test_account(settings, "tiktok", "devora")
    add_test_account(settings, "instagram", "personal", session=False)
    used = []
    real_get_media = server.get_media

    def spy_get_media(source, settings_, language=None, cookies=None):
        used.append(cookies.stem if cookies else None)
        return real_get_media(source, settings_, language, None)

    async def go():
        async with Client(server.mcp) as client:
            res = await client.call_tool("accounts", {})
            text = _texts(res)[0]
            assert "- TikTok: devora, splint314" in text and "set the `account` parameter" in text
            assert "- Instagram: personal (default, no session: export again)" in text
            assert "- YouTube: none" in text and "fake-for-tests" not in text

            # A private playlist tied to an account: it is used without having to say it again.
            res = await client.call_tool("playlist_save", {
                "name": "Ecom", "link": "https://www.tiktok.com/@splint314/collection/Ecom-771", "account": "splint314"})
            assert not res.is_error and "Account: splint314" in _texts(res)[0]
            await client.call_tool("playlist_read", {"playlist": "ecom"})
            assert mcp_env[-1][3] == "splint314"
            await client.call_tool("playlist_read", {"playlist": "ecom", "account": "devora"})
            assert mcp_env[-1][3] == "devora"
            res = await client.call_tool("playlist_read", {"playlist": "ecom", "account": "unknown"})
            assert res.is_error and "Saved TikTok accounts: devora, splint314" in _texts(res)[0]
            res = await client.call_tool("playlist_save", {
                "name": "Other", "link": "https://www.tiktok.com/@x/collection/A-1", "account": "unknown"})
            assert res.is_error

            # Link list: the list is never read on the site, videos are analyzed one by one.
            reads_before = len(mcp_env)
            res = await client.call_tool("playlist_save", {
                "name": "Dev reels", "link": "https://www.instagram.com/me/saved/dev/123/",
                "links": local_videos[:2], "note": "dev reels"})
            assert not res.is_error and "link list (2 videos)" in _texts(res)[0]
            res = await client.call_tool("playlist_save", {"name": "dev reels", "links": local_videos[2:3], "append": True})
            assert "link list (3 videos)" in _texts(res)[0]
            res = await client.call_tool("playlist_read", {"playlist": "dev reels"})
            text = _texts(res)[0]
            assert "- Type: link list (3 videos)" in text and "- Source: https://www.instagram.com/me/saved/dev/123/" in text
            assert f"1. {local_videos[0]}" in text and "end of the list" in text
            res = await client.call_tool("playlist_analyze", {
                "playlist": "Dev reels", "limit": 2, "frames_per_video": 1, "transcription": "none"})
            assert not res.is_error, _texts(res)
            assert "call again with start=3" in _texts(res)[0]
            assert _image_count(res) == 2
            assert len(mcp_env) == reads_before
            res = await client.call_tool("playlists", {})
            assert "**Dev reels** — link list (3 videos)" in _texts(res)[0]
            assert "**Ecom** — TikTok creator playlist — account splint314" in _texts(res)[0]

    with mock.patch.object(server, "get_media", spy_get_media):
        anyio.run(go)
    assert used == [None, None]  # links outside TikTok/Instagram/YouTube: no account engaged


def test_long_video_skips_whisper_in_auto_mode(video_dir: Path, tmp_path: Path, monkeypatch):
    async def go(limit_minutes, mode):
        monkeypatch.setattr(server, "SETTINGS", make_settings(tmp_path, whisper_max_minutes=limit_minutes))
        media = server.get_media(str(video_dir / "with_audio.mp4"), server.SETTINGS)
        media.meta["duration"] = 3 * 3600
        monkeypatch.setattr(server, "get_transcript", lambda *a: server.Transcript([], "fake Whisper"))
        return await server._transcribe(media, mode, None)

    transcript, note = anyio.run(go, 30, "auto")
    assert transcript is None and "3:00:00" in note and "30 min" in note
    transcript, note = anyio.run(go, 30, "whisper")  # forced: go ahead
    assert transcript is not None and note is None
    transcript, _ = anyio.run(go, 0, "auto")  # limit disabled
    assert transcript is not None


def test_real_listing_and_pagination_with_ytdlp(video_dir: Path, tmp_path: Path, monkeypatch):
    """A real yt-dlp read of a page holding 5 videos (generic extractor)."""
    root = tmp_path / "www"
    root.mkdir()
    for i in range(1, 6):
        shutil.copy(video_dir / "silent.mp4", root / f"v{i}.mp4")
    (root / "list.html").write_text(
        "<html><body>" + "".join(f'<video src="v{i}.mp4"></video>' for i in range(1, 6)) + "</body></html>"
    )
    handler = lambda *a, **k: _Quiet(*a, directory=str(root), **k)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    url = f"http://127.0.0.1:{httpd.server_address[1]}/list.html"
    try:
        settings = make_settings(tmp_path)
        page = list_playlist(url, settings, start=1, limit=2)
        assert [e.index for e in page.entries] == [1, 2] and page.has_more
        end = list_playlist(url, settings, start=5, limit=2)
        assert [e.index for e in end.entries] == [5] and not end.has_more
        with pytest.raises(PlaylistError, match="single video"):
            list_playlist(url.replace("list.html", "v1.mp4"), settings)
    finally:
        httpd.shutdown()


def test_instagram_saved_posts_read_with_gallery_dl(tmp_path, monkeypatch):
    log = tmp_path / "gdl.log"
    monkeypatch.setenv("SOCIAL_VIDEO_MCP__GALLERY_DL", f"{sys.executable} {Path(__file__).with_name('fake_gallery_dl.py')}")
    monkeypatch.setenv("FAKE_GDL_LOG", str(log))
    settings = make_settings(tmp_path)
    cookies = add_test_account(settings, "instagram", "le_test")
    url = "https://www.instagram.com/le_test/saved/prospects/1789/"
    page = list_playlist(url, settings, cookies=cookies)
    assert (page.title, page.owner) == ("prospects", "le_test")
    assert [e.meta["channel"] for e in page.entries] == ["nails_sara", "cooking_guy"]
    assert page.entries[0].url == "https://www.instagram.com/p/nails_0/" and not page.has_more
    assert "like_count" not in page.entries[0].meta
    assert all("--cookies" in json.loads(line) for line in log.read_text().splitlines())
    text = server.render_playlist_page(page, None)
    assert "nails_sara" in text and "fake-for-tests" not in text
    assert [e.index for e in list_playlist(url, settings, start=2, limit=1, cookies=cookies).entries] == [2]
    with pytest.raises(PlaylistError, match="account"):
        list_playlist(url, settings)
