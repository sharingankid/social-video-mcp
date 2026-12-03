"""End-to-end tests: the real server started as a subprocess, speaking MCP over stdio.

The "link" case uses a video served locally (yt-dlp's generic extractor) to exercise the
download and the cache without depending on any platform.
"""

import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import anyio
import pytest
from mcp import Client
from mcp.client.stdio import StdioServerParameters

VIDEO_ID = "7300000000000000001"
ALL_TOOLS = {
    "post_analyze",
    "profile_analyze",
    "video_analyze", "video_info", "video_transcribe", "playlists",
    "playlist_save", "playlist_remove", "playlist_read", "playlist_analyze", "accounts",
}


def _params(cache: Path) -> StdioServerParameters:
    env = {
        "SOCIAL_VIDEO_MCP_CACHE_DIR": str(cache),
        "SOCIAL_VIDEO_MCP_LOG_LEVEL": "WARNING",
        "NO_PROXY": "127.0.0.1,localhost",
        "no_proxy": "127.0.0.1,localhost",
    }
    return StdioServerParameters(command=sys.executable, args=["-m", "social_video_mcp"], env=env)


def _texts(result) -> list[str]:
    return [c.text for c in result.content if c.type == "text"]


def _images(result) -> list:
    return [c for c in result.content if c.type == "image"]


def _run(coro_fn):
    return anyio.run(coro_fn)


def test_lists_tools_and_prompt(tmp_path: Path):
    async def go():
        async with Client(_params(tmp_path / "cache")) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert set(tools) == ALL_TOOLS
            schema = tools["video_analyze"].input_schema
            assert schema["required"] == ["source"]
            assert "ctx" not in schema["properties"]
            assert schema["properties"]["frames"]["maximum"] == 12
            assert set(schema["properties"]["transcription"]["enum"]) == {"auto", "whisper", "subtitles", "none"}
            assert tools["video_analyze"].annotations.read_only_hint is True
            assert tools["playlist_remove"].annotations.destructive_hint is True
            assert tools["playlist_analyze"].input_schema["properties"]["limit"]["maximum"] == 10

            prompts = (await client.list_prompts()).prompts
            assert sorted(p.name for p in prompts) == ["playlist_summary", "profile_report", "video_summary"]
            got = await client.get_prompt("video_summary", {"link": "https://vm.tiktok.com/abc/", "focus": "the hook"})
            text = got.messages[0].content.text
            assert "video_analyze" in text and "https://vm.tiktok.com/abc/" in text and "the hook" in text

    _run(go)


def test_analyze_local_file(video_dir: Path, tmp_path: Path):
    async def go():
        async with Client(_params(tmp_path / "cache")) as client:
            res = await client.call_tool(
                "video_analyze",
                {"source": str(video_dir / "with_audio.mp4"), "frames": 4, "transcription": "none"},
            )
            assert not res.is_error, _texts(res)
            texts, images = _texts(res), _images(res)
            assert texts[0].startswith("# Video — with_audio.mp4")
            assert "## Key frames (4)" in texts[0] and "Times: 0:00, 0:01, 0:04, 0:06" in texts[0]
            assert texts[1] == "Frame 1/4 — at 0:00"
            assert len(images) == 4 and all(i.mime_type == "image/jpeg" for i in images)
            # Order: main text, then (caption, image) x 4
            assert [c.type for c in res.content] == ["text"] + ["text", "image"] * 4

            res = await client.call_tool("video_analyze", {"source": str(video_dir / "silent.mp4"), "frames": 1})
            assert not res.is_error
            assert "no audio track" in _texts(res)[0] and "No speech" not in _texts(res)[0]

            # Whisper: works if the model can be downloaded; otherwise the rest of the analysis still succeeds.
            res = await client.call_tool("video_analyze", {"source": str(video_dir / "with_audio.mp4"), "frames": 0})
            assert not res.is_error
            head = _texts(res)[0]
            assert "## Transcript — local Whisper" in head or "Unavailable" in head
            assert "## Key frames" not in head

            res = await client.call_tool("video_analyze", {"source": "/no/where.mp4"})
            assert res.is_error and "File not found" in _texts(res)[0]

            res = await client.call_tool("video_analyze", {"source": "x", "frames": 50})
            assert res.is_error

    _run(go)


class _CountingHandler(http.server.SimpleHTTPRequestHandler):
    hits: list[str] = []

    def log_message(self, *args):  # silence
        pass

    def do_GET(self):  # noqa: N802
        _CountingHandler.hits.append(self.path)
        super().do_GET()


@pytest.fixture
def video_server(video_dir: Path, tmp_path: Path):
    root = tmp_path / "www"
    target = root / "@kevin" / "video"
    target.mkdir(parents=True)
    shutil.copy(video_dir / "with_audio.mp4", target / f"{VIDEO_ID}.mp4")
    _CountingHandler.hits = []
    handler = lambda *a, **k: _CountingHandler(*a, directory=str(root), **k)  # noqa: E731
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/@kevin/video/{VIDEO_ID}.mp4"
    server.shutdown()


def test_url_download_then_cache(video_server: str, tmp_path: Path):
    cache = tmp_path / "cache"

    async def go():
        async with Client(_params(cache)) as client:
            res = await client.call_tool("video_analyze", {"source": video_server, "frames": 2, "transcription": "none"})
            assert not res.is_error, _texts(res)
            assert f"- Link: {video_server}" in _texts(res)[0]
            assert len(_images(res)) == 2
            downloads_after_first = sum(1 for h in _CountingHandler.hits if h.endswith(".mp4"))
            assert downloads_after_first >= 1

            res = await client.call_tool("video_analyze", {"source": video_server, "frames": 2, "transcription": "none"})
            assert not res.is_error
            assert sum(1 for h in _CountingHandler.hits if h.endswith(".mp4")) == downloads_after_first

            res = await client.call_tool("video_info", {"link": video_server})
            assert not res.is_error and _texts(res)[0].startswith("# Video")

    _run(go)
    workdir = next(cache.glob(f"*_{VIDEO_ID}"))
    meta = json.loads((workdir / "info.json").read_text())
    assert meta["id"] == VIDEO_ID and (workdir / meta["video_file"]).is_file()


def test_raw_jsonrpc_with_older_protocol(tmp_path: Path):
    """Like an older client (protocol 2025-06-18): initialize, then tools/list."""
    env = {**os.environ, "SOCIAL_VIDEO_MCP_CACHE_DIR": str(tmp_path / "cache"), "SOCIAL_VIDEO_MCP_LOG_LEVEL": "WARNING"}
    proc = subprocess.Popen(
        [sys.executable, "-m", "social_video_mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, env=env,
    )
    try:
        def send(obj):
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()

        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "claude-code", "version": "test"}}})
        init = json.loads(proc.stdout.readline())
        assert init["result"]["protocolVersion"] == "2025-06-18"
        assert "video_analyze" in init["result"]["instructions"]
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        listed = json.loads(proc.stdout.readline())
        assert {t["name"] for t in listed["result"]["tools"]} == ALL_TOOLS
    finally:
        proc.kill()
        proc.wait()
