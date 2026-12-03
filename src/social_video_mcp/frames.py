"""Technical info and key frames of a video, with ffmpeg / ffprobe."""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("social_video_mcp.frames")


class MediaToolError(Exception):
    """ffmpeg is missing or the video cannot be read."""


@dataclass
class Probe:
    duration: float | None
    has_audio: bool
    has_video: bool
    width: int | None = None
    height: int | None = None


def require_ffmpeg() -> None:
    missing = [b for b in ("ffmpeg", "ffprobe") if shutil.which(b) is None]
    if missing:
        raise MediaToolError(
            f"{' and '.join(missing)} not found. Install ffmpeg (Ubuntu/WSL: `sudo apt install ffmpeg`)."
        )


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    # stdin=DEVNULL is required: otherwise ffmpeg reads standard input, which is the MCP channel.
    return subprocess.run(
        cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=timeout, check=False
    )


def probe(path: Path) -> Probe:
    require_ffmpeg()
    proc = _run([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_entries", "format=duration:stream=codec_type,width,height", str(path),
    ])
    if proc.returncode != 0:
        raise MediaToolError(f"Unreadable video: {proc.stderr.strip() or path}")
    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    try:
        duration = float(data.get("format", {}).get("duration"))
    except (TypeError, ValueError):
        duration = None
    return Probe(
        duration=duration,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        has_video=video is not None,
        width=(video or {}).get("width"),
        height=(video or {}).get("height"),
    )


def frame_times(duration: float | None, count: int) -> list[float]:
    """One frame on the hook (the very start), then frames spread over the whole video."""
    if count <= 0:
        return []
    if not duration or duration <= 0:
        return [0.0]
    last = max(duration - 0.1, 0.0)
    if count == 1:
        return [round(min(0.5, duration / 2), 2)]
    hook = min(0.5, duration * 0.02)
    step = duration / (count - 1)
    times = [hook] + [step * (i + 0.5) for i in range(count - 1)]
    return [round(min(t, last), 2) for t in times]


def extract_frames(video: Path, outdir: Path, times: list[float], width: int) -> list[tuple[float, Path]]:
    """Extracts one JPEG frame per requested time (cached in outdir)."""
    require_ffmpeg()
    outdir.mkdir(parents=True, exist_ok=True)
    frames: list[tuple[float, Path]] = []
    for t in times:
        out = outdir / f"frame_w{width}_t{t:09.2f}.jpg"
        if not out.is_file():
            for seek in (t, max(t - 1.0, 0.0)):  # second try slightly earlier (end of video)
                proc = _run([
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-ss", f"{seek:.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", f"scale='min({width},iw)':-2", "-q:v", "4", str(out),
                ], timeout=60)
                if proc.returncode == 0 and out.is_file() and out.stat().st_size > 0:
                    break
                log.info("Could not extract frame at %.2fs: %s", seek, proc.stderr.strip())
        if out.is_file() and out.stat().st_size > 0:
            frames.append((t, out))
    return frames
