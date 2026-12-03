"""Transcription: the site's subtitles when they are trustworthy, otherwise local Whisper (faster-whisper)."""

from __future__ import annotations

import html
import json
import logging
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .config import Settings
from .utils import fmt_ts, lang_matches

if TYPE_CHECKING:
    from .fetch import Media

log = logging.getLogger("social_video_mcp.transcribe")

Mode = Literal["auto", "whisper", "subtitles"]


class TranscriptionError(Exception):
    """Transcription failed (readable message)."""


@dataclass
class Segment:
    start: float
    end: float
    text: str


@dataclass
class Transcript:
    segments: list[Segment] = field(default_factory=list)
    method: str = ""
    language: str | None = None
    language_probability: float | None = None

    @property
    def is_empty(self) -> bool:
        return not any(s.text.strip() for s in self.segments)

    def to_text(self, max_chars: int = 60_000) -> str:
        lines = [f"[{fmt_ts(s.start)}] {s.text.strip()}" for s in self.segments if s.text.strip()]
        text = "\n".join(lines)
        if len(text) > max_chars:
            text = text[:max_chars].rsplit("\n", 1)[0] + "\n[… transcript truncated]"
        return text

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_json(cls, raw: str) -> Transcript:
        data: dict[str, Any] = json.loads(raw)
        data["segments"] = [Segment(**s) for s in data.get("segments", [])]
        return cls(**data)


# --------------------------------------------------------------------------- subtitles

_TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
_CUE = re.compile(_TIME + r"\s*-->\s*" + _TIME)
_TAG = re.compile(r"<[^>]+>|\{\\[^}]*\}")


def _secs(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def _clean_line(line: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub("", line))).strip()


def parse_subtitles(text: str) -> list[Segment]:
    """Parses SRT or WebVTT and returns the lines that are spoken, without repetitions.

    YouTube's automatic captions "roll": each cue repeats the previous cue's line and adds one.
    So only the lines of a cue that were absent from the previous cue are kept.
    """
    cues: list[tuple[float, float, list[str]]] = []
    after_blank, in_note, last_is_counter = True, False, False
    for raw in text.replace("\ufeff", "").splitlines():
        line = raw.strip()
        if not line:
            after_blank, in_note = True, False
            continue
        cue = _CUE.search(line)
        if cue:
            if cues and last_is_counter and cues[-1][2]:
                cues[-1][2].pop()  # SRT cue number, not text
            groups = cue.groups()
            cues.append((_secs(*groups[:4]), _secs(*groups[4:]), []))
            after_blank, in_note, last_is_counter = False, False, False
            continue
        if after_blank and line.startswith(("NOTE", "STYLE", "REGION")):
            in_note = True
        if cues and not in_note:
            cleaned = _clean_line(line)
            if cleaned:
                cues[-1][2].append(cleaned)
                last_is_counter = after_blank and cleaned.isdigit()
        after_blank = False

    segments: list[Segment] = []
    previous: list[str] = []
    for start, end, lines in cues:
        fresh = " ".join(line for line in lines if line not in previous)
        if fresh:
            segments.append(Segment(start, end, fresh))
        if lines:
            previous = lines
    return segments


# --------------------------------------------------------------------------- Whisper

_GPU_ERROR = re.compile(r"cuda|cudnn|cublas|libcu|nvrtc", re.IGNORECASE)


class WhisperTranscriber:
    """Keeps the Whisper model loaded between calls (the MCP server stays running)."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._model: Any = None
        self._model_key: tuple[str, str, str] | None = None
        self._force_cpu = False
        self._lock = threading.Lock()

    def _get_model(self, device: str, compute: str) -> Any:
        key = (self.settings.whisper_model, device, compute)
        if self._model is None or self._model_key != key:
            from faster_whisper import WhisperModel

            log.info("Loading Whisper model %s (%s, %s)…", *key)
            try:
                self._model = WhisperModel(self.settings.whisper_model, device=device, compute_type=compute)
            except Exception as exc:
                if _GPU_ERROR.search(str(exc)):
                    raise
                raise TranscriptionError(
                    f"Could not load the Whisper model \"{self.settings.whisper_model}\". "
                    "On first use it is downloaded from huggingface.co: check the connection, "
                    f"or run `social-video-mcp --download-model`. Details: {exc}"
                ) from exc
            self._model_key = key
        return self._model

    def _run(self, path: Path, language: str | None, device: str, compute: str) -> Transcript:
        model = self._get_model(device, compute)
        segments, info = model.transcribe(str(path), language=language, vad_filter=True, beam_size=5)
        result = [Segment(round(s.start, 2), round(s.end, 2), s.text.strip()) for s in segments]
        used = getattr(getattr(model, "model", None), "device", device)
        return Transcript(
            segments=result,
            method=f"local Whisper {self.settings.whisper_model} ({'GPU' if used == 'cuda' else 'CPU'})",
            language=getattr(info, "language", language),
            language_probability=getattr(info, "language_probability", None),
        )

    def transcribe(self, path: Path, language: str | None = None) -> Transcript:
        with self._lock:
            if self._force_cpu or self.settings.whisper_device == "cpu":
                compute = "int8" if self._force_cpu else self.settings.whisper_compute
                return self._run(path, language, "cpu", compute)
            try:
                return self._run(path, language, self.settings.whisper_device, self.settings.whisper_compute)
            except TranscriptionError:
                raise
            except Exception as exc:
                if not _GPU_ERROR.search(str(exc)):
                    raise TranscriptionError(f"Whisper failed: {exc}") from exc
                # Common on WSL: the GPU is visible but cuDNN/cuBLAS are not installed.
                log.warning("Whisper cannot use the GPU (%s): falling back to CPU.", exc)
                self._force_cpu = True
                self._model = None
                return self._run(path, language, "cpu", "int8")


# --------------------------------------------------------------------------- choosing the method


def get_transcript(
    media: Media, mode: Mode, language: str | None, whisper: WhisperTranscriber
) -> Transcript:
    """The site's subtitles if they are known to be in the spoken language, otherwise Whisper."""
    if mode in ("auto", "subtitles") and media.subtitles:
        candidates = [
            (lang, text) for lang, text in media.subtitles.items()
            if language is None or lang_matches(lang, language)
        ]
        for lang, text in candidates:
            segments = parse_subtitles(text)
            if segments:
                return Transcript(segments, f"site subtitles ({lang})", language=lang)

    if mode == "subtitles":
        wanted = f" in \"{language}\"" if language else ""
        raise TranscriptionError(
            f"This video has no usable site subtitles{wanted}. Try again with Whisper (value \"whisper\")."
        )

    cache_file = media.workdir / f"whisper_{whisper.settings.whisper_model}_{language or 'auto'}.json"
    if cache_file.is_file():
        try:
            return Transcript.from_json(cache_file.read_text(encoding="utf-8"))
        except (ValueError, TypeError, KeyError):
            pass
    transcript = whisper.transcribe(media.video_path, language)
    try:
        cache_file.write_text(transcript.to_json(), encoding="utf-8")
    except OSError:
        pass
    return transcript
