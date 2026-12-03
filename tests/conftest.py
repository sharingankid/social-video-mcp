import shutil
import subprocess
from pathlib import Path

import pytest

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg absent")


def _make_video(path: Path, seconds: int, with_audio: bool) -> Path:
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-f", "lavfi", "-i", f"testsrc2=size=540x960:rate=30:duration={seconds}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}", "-c:a", "aac", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", str(path)]
    subprocess.run(cmd, check=True, stdin=subprocess.DEVNULL)
    return path


@pytest.fixture(scope="session")
def video_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg absent")
    d = tmp_path_factory.mktemp("videos")
    _make_video(d / "with_audio.mp4", 8, with_audio=True)
    _make_video(d / "silent.mp4", 5, with_audio=False)
    return d


def make_settings(tmp_path: Path, **overrides):
    from social_video_mcp.config import Settings

    base = dict(
        cache_dir=tmp_path / "cache", cache_max_mb=500, whisper_model="small", whisper_device="cpu",
        whisper_compute="int8", whisper_max_minutes=30, frame_width=256, config_dir=tmp_path / "config",
    )
    base.update(overrides)
    return Settings(**base)


def add_test_account(settings, platform: str, name: str, session: bool = True) -> Path:
    """Creates a fake cookie file for an account (no real session)."""
    domain = {"tiktok": ".tiktok.com", "instagram": ".instagram.com", "youtube": ".youtube.com"}[platform]
    cookie = {"tiktok": "sessionid", "instagram": "sessionid", "youtube": "SID"}[platform] if session else "other"
    folder = settings.accounts_dir / platform
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.txt"
    path.write_text(f"# Netscape HTTP Cookie File\n{domain}\tTRUE\t/\tTRUE\t0\t{cookie}\tfake-for-tests\n")
    path.chmod(0o600)
    return path
