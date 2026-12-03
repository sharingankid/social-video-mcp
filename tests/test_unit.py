"""Tests without network: formatting, subtitles, frames, transcription choice, GPU -> CPU fallback."""

from pathlib import Path

import pytest
from conftest import make_settings

from social_video_mcp.fetch import Media, normalize_meta, pick_subtitle_track, to_local_path, url_key
from social_video_mcp.frames import extract_frames, frame_times, probe
from social_video_mcp.transcribe import (
    Transcript,
    TranscriptionError,
    WhisperTranscriber,
    get_transcript,
    parse_subtitles,
)
from social_video_mcp.utils import fmt_date, fmt_num, fmt_ts, lang_matches, normalize_language


def test_formats():
    assert fmt_ts(0) == "0:00"
    assert fmt_ts(72.9) == "1:12"
    assert fmt_ts(3725) == "1:02:05"
    assert fmt_num(987) == "987"
    assert fmt_num(1234) == "1,234"
    assert fmt_num(12_345) == "12.3K"
    assert fmt_num(20_000) == "20K"
    assert fmt_num(1_234_567) == "1.2M"
    assert fmt_date("20261112") == "2026-11-12"
    assert fmt_date(None) is None


def test_languages():
    assert normalize_language("fr") == "fr"
    assert normalize_language("fra-FR") == "fr"
    assert normalize_language("Français") == "fr"
    assert normalize_language("spa") == "es"
    assert normalize_language("auto") is None
    assert normalize_language("anything at all") is None
    assert lang_matches("fra-FR", "fr")
    assert lang_matches("en", "en")
    assert lang_matches("spa-ES", "es")
    assert not lang_matches("eng-US", "fr")


def test_windows_paths_are_converted_for_wsl():
    assert to_local_path(r"C:\Users\kevin\Videos\clip.mp4", windows_host=False) == "/mnt/c/Users/kevin/Videos/clip.mp4"
    assert to_local_path('"D:\\ia\\clip.mp4"', windows_host=False) == "/mnt/d/ia/clip.mp4"
    assert to_local_path("file:///C:/Users/k/a%20b.mp4", windows_host=False) == "/mnt/c/Users/k/a b.mp4"
    assert to_local_path("/home/kevin/clip.mp4", windows_host=False) == "/home/kevin/clip.mp4"
    assert to_local_path(r"C:\x.mp4", windows_host=True) == r"C:\x.mp4"


def test_subtitle_choice_avoids_translations():
    def pick(manual, auto, lang=None):
        track = pick_subtitle_track({k: k for k in manual}, {k: k for k in auto}, lang)
        return track[0] if track else None

    # TikTok: a single track is taken; several without knowing which one is spoken -> Whisper.
    assert pick(["fra-FR"], []) == "fra-FR"
    assert pick(["eng-US", "fra-FR", "spa-ES"], []) is None
    assert pick(["eng-US", "fra-FR"], [], "fr") == "fra-FR"
    assert pick(["eng-US"], [], "fr") is None
    # YouTube: the original automatic track is marked "-orig", the rest is translated.
    assert pick([], ["en", "fr", "fr-orig", "es", "live_chat"]) == "fr-orig"
    assert pick(["fr"], ["en", "fr", "fr-orig"]) == "fr"  # the creator's subtitles first
    assert pick(["en"], ["en", "fr", "fr-orig"]) == "fr-orig"  # not the English translation
    assert pick([], ["en", "fr", "fr-orig"], "en") == "en"  # language explicitly requested
    assert pick([], ["en", "fr", "es"]) is None


def test_platforms_and_cache_keys():
    from social_video_mcp.utils import platform_of

    assert platform_of("https://www.tiktok.com/@a/video/1") == "tiktok"
    assert platform_of("https://vm.tiktok.com/ZN1/") == "tiktok"
    assert platform_of("https://www.instagram.com/reel/Cabc/") == "instagram"
    assert platform_of("https://youtu.be/abc") == "youtube"
    assert platform_of("https://m.youtube.com/shorts/abc") == "youtube"
    assert platform_of("https://nottiktok.com/x") is None
    assert url_key("https://www.tiktok.com/@a/video/1?is_from_webapp=1") == url_key("https://tiktok.com/@a/video/1/")
    assert url_key("https://www.youtube.com/watch?v=aaa") != url_key("https://www.youtube.com/watch?v=bbb")
    assert url_key("https://www.instagram.com/reel/Cabc/?igsh=xyz") == "instagram.com/reel/Cabc"


YT_ROLLING = """WEBVTT
Kind: captions

00:00:00.160 --> 00:00:02.389 align:start position:0%
 
bonjour<00:00:00.480><c> à</c><00:00:00.640><c> tous</c>

00:00:02.389 --> 00:00:02.399 align:start position:0%
bonjour à tous
 

00:00:02.399 --> 00:00:04.789 align:start position:0%
bonjour à tous
aujourd'hui<00:00:02.800><c> on</c><c> parle</c>

00:00:04.789 --> 00:00:04.799 align:start position:0%
aujourd'hui on parle
 

00:00:04.799 --> 00:00:06.000 align:start position:0%
aujourd'hui on parle
de docker
"""


def test_youtube_rolling_captions_are_deduplicated():
    segments = parse_subtitles(YT_ROLLING)
    assert [(s.start, s.text) for s in segments] == [
        (0.16, "bonjour à tous"), (2.399, "aujourd'hui on parle"), (4.799, "de docker"),
    ]


def test_normalize_meta_extracts_hashtags():
    meta = normalize_meta({
        "id": "1", "description": "Recette rapide #food #recette #food", "view_count": 10,
        "subtitles": {"fra-FR": [{}], "live_chat": [{}]}, "track": None,
    })
    assert meta["hashtags"] == ["food", "recette"]
    assert meta["subtitle_languages"] == ["fra-FR"]
    assert "track" not in meta


SRT = """1
00:00:00,000 --> 00:00:02,500
Salut tout le monde !

2
00:00:02,500 --> 00:00:05,000
Aujourd'hui <i>trois</i> astuces &amp; un bonus

3
00:00:05,000 --> 00:00:06,000
Aujourd'hui <i>trois</i> astuces &amp; un bonus
"""

VTT = """WEBVTT

NOTE généré automatiquement

00:01.000 --> 00:03.200 align:start
Première ligne
suite de la ligne

1:02:03.400 --> 1:02:05.000
Plus tard
"""


def test_parse_srt_and_vtt():
    srt = parse_subtitles(SRT)
    assert [s.text for s in srt] == ["Salut tout le monde !", "Aujourd'hui trois astuces & un bonus"]
    assert srt[1].start == 2.5
    vtt = parse_subtitles(VTT)
    assert vtt[0].text == "Première ligne suite de la ligne"
    assert vtt[0].start == 1.0
    assert vtt[1].start == 3723.4
    text = Transcript(srt, "test").to_text()
    assert text.splitlines()[0] == "[0:00] Salut tout le monde !"


def test_frame_times():
    assert frame_times(30, 6) == [0.5, 3.0, 9.0, 15.0, 21.0, 27.0]
    assert frame_times(None, 4) == [0.0]
    assert frame_times(10, 0) == []
    assert all(t <= 9.9 for t in frame_times(10, 12))


def test_probe_and_frames(video_dir: Path, tmp_path: Path):
    info = probe(video_dir / "with_audio.mp4")
    assert info.has_audio and info.has_video and round(info.duration) == 8
    assert probe(video_dir / "silent.mp4").has_audio is False
    times = frame_times(info.duration, 5)
    frames = extract_frames(video_dir / "with_audio.mp4", tmp_path / "frames", times, 320)
    assert len(frames) == 5
    assert all(p.read_bytes()[:2] == b"\xff\xd8" for _, p in frames)  # JPEG
    # second call: served from the cache, same files.
    assert extract_frames(video_dir / "with_audio.mp4", tmp_path / "frames", times, 320) == frames


def test_get_transcript_prefers_matching_subtitles(tmp_path: Path):
    media = Media("x", tmp_path / "v.mp4", tmp_path, {}, subtitles={"fra-FR": SRT})
    whisper = WhisperTranscriber(make_settings(tmp_path))
    t = get_transcript(media, "auto", None, whisper)
    assert t.method == "site subtitles (fra-FR)" and len(t.segments) == 2
    with pytest.raises(TranscriptionError):
        get_transcript(media, "subtitles", "en", whisper)


class _Seg:
    def __init__(self, start, end, text):
        self.start, self.end, self.text = start, end, text


class _Info:
    language, language_probability = "fr", 0.97


class _FakeModel:
    created: list = []

    def __init__(self, name, device, compute_type):
        self.device = device
        _FakeModel.created.append((device, compute_type))

        class _Inner:
            pass

        self.model = _Inner()
        self.model.device = "cuda" if device == "auto" else device

    def transcribe(self, path, **kwargs):
        if self.device != "cpu":
            def boom():
                raise RuntimeError("Library libcudnn_ops.so.9 is not found or cannot be loaded")
                yield  # pragma: no cover
            return boom(), _Info()
        return iter([_Seg(0.0, 1.5, " Bonjour "), _Seg(1.5, 3.0, "à tous")]), _Info()


def test_whisper_falls_back_to_cpu_when_cuda_libs_missing(tmp_path: Path, monkeypatch):
    import faster_whisper

    _FakeModel.created = []
    monkeypatch.setattr(faster_whisper, "WhisperModel", _FakeModel)
    whisper = WhisperTranscriber(make_settings(tmp_path, whisper_device="auto", whisper_compute="auto"))
    t = whisper.transcribe(tmp_path / "v.mp4")
    assert [s.text for s in t.segments] == ["Bonjour", "à tous"]
    assert t.method.endswith("(CPU)") and t.language == "fr"
    assert _FakeModel.created == [("auto", "auto"), ("cpu", "int8")]
    # Later calls stay on CPU without trying the GPU again.
    whisper.transcribe(tmp_path / "v.mp4")
    assert _FakeModel.created == [("auto", "auto"), ("cpu", "int8")]


def test_whisper_transcript_is_cached(tmp_path: Path, monkeypatch):
    import faster_whisper

    monkeypatch.setattr(faster_whisper, "WhisperModel", _FakeModel)
    media = Media("x", tmp_path / "v.mp4", tmp_path, {})
    whisper = WhisperTranscriber(make_settings(tmp_path, whisper_device="cpu"))
    first = get_transcript(media, "auto", None, whisper)
    assert (tmp_path / "whisper_small_auto.json").is_file()
    monkeypatch.setattr(whisper, "transcribe", lambda *a, **k: pytest.fail("should have come from the cache"))
    assert get_transcript(media, "whisper", None, whisper) == first
