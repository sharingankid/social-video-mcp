"""Cookies: the user's file is never modified, and the with / without cookies fallback."""

import glob
import http.server
import shutil
import tempfile
import threading
from pathlib import Path

import pytest
from conftest import add_test_account, make_settings
import yt_dlp
from yt_dlp.utils import DownloadError

from social_video_mcp.fetch import COOKIE_COPY_PREFIX, _explain, _ydl_opts, fetch_url, run_ydl

COOKIES = (
    "# Netscape HTTP Cookie File\n"
    "127.0.0.1\tFALSE\t/\tFALSE\t0\tsessionid\tfake-for-tests\n"
    ".tiktok.com\tTRUE\t/\tTRUE\t1999999999\tmsToken\tfaux\n"
)


def _leftover_copies() -> list[str]:
    return glob.glob(str(Path(tempfile.gettempdir()) / f"{COOKIE_COPY_PREFIX}*"))


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def mp4_url(video_dir: Path, tmp_path: Path, monkeypatch):
    root = tmp_path / "www"
    root.mkdir()
    shutil.copy(video_dir / "silent.mp4", root / "7300000000000000777.mp4")
    handler = lambda *a, **k: _Quiet(*a, directory=str(root), **k)  # noqa: E731
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    yield f"http://127.0.0.1:{httpd.server_address[1]}/7300000000000000777.mp4"
    httpd.shutdown()


def test_user_cookie_file_is_never_rewritten(tmp_path: Path, mp4_url: str):
    settings = make_settings(tmp_path)
    cookies = add_test_account(settings, "tiktok", "me")
    original = cookies.read_bytes()
    mtime = cookies.stat().st_mtime_ns
    seen = {}

    def attempt(cookiefile):
        seen["path"] = cookiefile
        with yt_dlp.YoutubeDL(_ydl_opts(settings, cookiefile)) as ydl:
            ydl.extract_info(mp4_url, download=False)
        # yt-dlp rewrote ITS copy on exit: exactly what the original is protected from.
        seen["copy_after"] = Path(cookiefile).read_bytes()
        seen["mode"] = Path(cookiefile).stat().st_mode & 0o777
        return "ok"

    assert run_ydl(cookies, attempt, prefer_cookies=True) == "ok"
    assert seen["path"] != str(cookies)
    assert seen["copy_after"] != original  # yt-dlp does write into the file it is given
    assert seen["mode"] == 0o600  # copy readable by the user only
    assert cookies.read_bytes() == original
    assert cookies.stat().st_mtime_ns == mtime
    assert not Path(seen["path"]).exists() and _leftover_copies() == []


def test_public_video_is_fetched_without_cookies_first(tmp_path: Path, mp4_url: str):
    settings = make_settings(tmp_path)
    cookies = add_test_account(settings, "tiktok", "me")
    original = cookies.read_bytes()
    media = fetch_url(mp4_url, settings, None, cookies)
    assert media.video_path.is_file()
    assert cookies.read_bytes() == original
    assert _leftover_copies() == []


EMPTY = "ERROR: 7711360003814263585: Failed to parse JSON (caused by JSONDecodeError(\"Expecting value\"))"


def test_fallback_order_and_reported_error(tmp_path: Path):
    cookies = add_test_account(make_settings(tmp_path), "tiktok", "me")

    calls = []

    def public_only(cookiefile):  # like a public video with rejected cookies
        calls.append(cookiefile is not None)
        if cookiefile:
            raise DownloadError(EMPTY)
        return "read"

    assert run_ydl(cookies, public_only, prefer_cookies=True) == "read"
    assert calls == [True, False]

    calls.clear()

    def private_only(cookiefile):  # like a private collection
        calls.append(cookiefile is not None)
        if not cookiefile:
            raise DownloadError("ERROR: This collection is private")
        return "read"

    assert run_ydl(cookies, private_only, prefer_cookies=False) == "read"
    assert calls == [False, True]

    def always_fails(cookiefile):
        raise DownloadError(EMPTY + (" [with]" if cookiefile else " [without]"))

    with pytest.raises(DownloadError) as info:
        run_ydl(cookies, always_fails, prefer_cookies=False)
    assert info.value.msg.endswith("[with]")  # the reported error is the one from the attempt with cookies
    text = _explain(info.value)
    assert text.startswith("The site returned an empty response")
    assert _explain(info.value, "https://www.tiktok.com/@a/collection/X-1").startswith("TikTok returned")
    assert "Attempts: without cookies, with cookies." in text
    assert "update yt-dlp (" not in text
    assert _leftover_copies() == []


def test_without_cookie_file_only_one_attempt(tmp_path: Path):
    calls = []

    def attempt(cookiefile):
        calls.append(cookiefile)
        raise DownloadError("ERROR: No working app info is available")

    with pytest.raises(DownloadError) as info:
        run_ydl(None, attempt, prefer_cookies=True)
    assert calls == [None]
    assert "Attempts" not in _explain(info.value) and "hashtags and sounds" in _explain(info.value)


def test_ip_block_is_explained():
    exc = DownloadError("ERROR: [TikTok] 771: Your IP address is blocked from accessing this post")
    text = _explain(exc, "https://www.tiktok.com/@a/video/771")
    assert text.startswith("TikTok answered with status 10204") and "under review" in text and "Check the link" not in text
