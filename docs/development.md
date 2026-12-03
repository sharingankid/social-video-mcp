# Development

[← Back to the README](../README.md)

```bash
uv sync --extra dev --extra messaging
.venv/bin/playwright install chromium   # messaging tests run against local copies of the pages
uv run pytest
```

The tests never touch the real sites: they use local videos, a local HTTP server, a stand-in for gallery-dl (`tests/fake_gallery_dl.py`, same outputs as the real Instagram and TikTok extractors) and local imitations of the Instagram and TikTok message pages, and the real MCP server over stdio.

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
  messaging/       direct messages (opt-in)
    recipients.py    one recipient, text checks
    guard.py         limits, anti-bulk rule, confirmation codes, log without text
    browser.py       Playwright browser with the account's cookies
    sites.py         Instagram and TikTok pages
    sender.py        open, send, verify, screenshot on failure
src/yt_dlp_plugins/extractor/
  social_video_mcp_tiktok_playlist.py   TikTok creator playlists
skills/social-video/SKILL.md            the skill
```
