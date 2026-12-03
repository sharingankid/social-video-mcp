# Troubleshooting

[← Back to the README](../README.md)

Start with:

```bash
cd ~/social-video-mcp
uv run social-video-mcp --check
uv run social-video-mcp --test "<link>" --account <name>   # reads the link the way Claude would
```

## Reading

- **"returned an empty response"**: the site refuses the read. If it used to work with this account, export its cookies again. Otherwise it is rate limiting: wait. For a list, use a link list.
- **"status 10204"** (yt-dlp says "IP address is blocked"): usually the video itself is unavailable, for example under review by TikTok. Try another video.
- **"may have changed its website"**: `uv lock --upgrade-package yt-dlp && uv sync`.
- **YouTube: missing JavaScript runtime**: install `deno` or `node`.
- **A public video asks for a login**: add an account for that platform; it is used as a fallback.

## Photos, carousels and profiles

- **Instagram: "requires being logged in"**: Instagram only shows posts and profiles to a logged-in account. Add an Instagram account (or export its cookies again).
- **TikTok profile is slow**: gallery-dl reads one page per post. Lower `posts`, or wait.
- **"may have changed its website"** or empty results: `uv lock --upgrade-package gallery-dl && uv sync`.
- **Check from the terminal**: `uv run social-video-mcp --test <post link>` or `uv run social-video-mcp --test-profile <profile link> --posts 10`.

## Prospect research

- **No `prospect_` tools**: the server was registered without `SOCIAL_VIDEO_MCP_PROSPECTS=1` in its `env` (see [Prospect research](prospects.md#enable-it)), or Claude Code was not restarted.
- **"Stopped after 3 failures in a row"**: the site is limiting the reading account. Wait a few hours and run again with a smaller `count`.
- **Hashtags find nothing ("answers 404")**: Instagram no longer gives hashtag posts to gallery-dl. Use seed accounts instead.
- **Seeds or saved posts find nothing**: Instagram only shows them to a logged-in account; export the account's cookies again.

## Transcription

- **NVIDIA GPU, `libcudnn` / `libcublas` error**: the server falls back to CPU by itself. For the GPU, install cuDNN 9 and cuBLAS 12, or force `SOCIAL_VIDEO_MCP_WHISPER_DEVICE=cpu`.
- **Too slow**: `SOCIAL_VIDEO_MCP_WHISPER_MODEL=base`.

## Direct messages

- **"The browser could not start"**: `.venv/bin/playwright install chromium`, plus `sudo .venv/bin/playwright install-deps chromium` if libraries are missing.
- **"logged out" or "security check"**: log in again (or confirm it's you) in your browser, export the cookies again, re-add the account.
- **No "Message" button**: the person does not accept messages from this account (TikTok often requires following each other), or the site changed its page. Check the screenshot named in the error, or watch with `--message-check … --headed`.

## Cache

`rm -rf ~/.cache/social-video-mcp` clears videos and frames. Accounts and the notebook are not touched.
