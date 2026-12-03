# Development

[← Back to the README](../README.md)

```bash
uv sync --extra dev
uv run pytest
```

The tests never touch the real sites: they use local videos, a local HTTP server, a stand-in for gallery-dl (`tests/fake_gallery_dl.py`, same outputs as the real Instagram and TikTok extractors), and the real MCP server over stdio.

```
src/social_video_mcp/
  server.py        tools, prompts, command line
  accounts.py      one cookie file per account and per platform
  fetch.py         yt-dlp, local files, cache, throwaway cookie copy
  playlists.py     lists, link lists, notebook
  transcribe.py    subtitles, local Whisper (GPU -> CPU fallback)
  frames.py        ffprobe and key frames
  gallery.py       gallery-dl, run as a separate program
  posts.py         photo posts and carousels
  profiles.py      whole profiles and their statistics
  prospects.py     prospect campaigns, discovery, scoring, the list, export
  config.py        environment variables
  utils.py         formatting, languages, platforms
src/yt_dlp_plugins/extractor/
  social_video_mcp_tiktok_playlist.py   TikTok creator playlists
skills/social-video/SKILL.md            the skill
```
