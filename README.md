<div align="center">

# social-video-mcp

**Let Claude watch, transcribe and summarize TikTok, Instagram and YouTube videos and playlists.**

An MCP server and a Claude skill. No API key: the server fetches the material, Claude writes the summary.

![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54) ![MCP](https://img.shields.io/badge/MCP-000000?style=for-the-badge&logo=modelcontextprotocol&logoColor=white) ![Claude](https://img.shields.io/badge/Claude-D97757?style=for-the-badge&logo=claude&logoColor=white) ![Version](https://img.shields.io/badge/version-2.0.0-2ea44f?style=for-the-badge) ![License](https://img.shields.io/badge/license-MIT-blue?style=for-the-badge)

![TikTok](https://img.shields.io/badge/TikTok-%23000000.svg?style=for-the-badge&logo=TikTok&logoColor=white) ![Instagram](https://img.shields.io/badge/Instagram-%23E4405F.svg?style=for-the-badge&logo=Instagram&logoColor=white) ![YouTube](https://img.shields.io/badge/YouTube-%23FF0000.svg?style=for-the-badge&logo=YouTube&logoColor=white)

</div>

## Versions

| Branch | Version | |
|---|---|---|
| [`main`](https://github.com/sharingankid/social-video-mcp/tree/main) | 1.1.2 | Reads and summarizes. Sends nothing. |
| [`v2-messaging`](https://github.com/sharingankid/social-video-mcp/tree/v2-messaging) | 2.0.0 | Same, plus optional Instagram and TikTok direct messages, confirmed one by one. |

You are on **`v2-messaging`**.

## Features

- **One video**: author, stats and engagement, timestamped transcript (the site's subtitles, or local Whisper on GPU or CPU), key frames starting with the hook.
- **Playlists**: TikTok collections and playlists, YouTube playlists and channels, Instagram saved posts. Save them under a name, then ask "summarize my Ecom playlist".
- **Several accounts** per platform for private content. Cookies stay on your computer and never go through the conversation.
- **Direct messages (opt-in)**: one Instagram or TikTok message, to one person, from one of your accounts. You confirm every message; daily cap and anti-bulk rules built in. [Details](docs/messaging.md)

## Quick start

```bash
sudo apt install -y ffmpeg && curl -LsSf https://astral.sh/uv/install.sh | sh
git clone -b v2-messaging https://github.com/sharingankid/social-video-mcp.git ~/social-video-mcp
cd ~/social-video-mcp && uv sync --extra messaging
uv run social-video-mcp --check        # must end with OK
.venv/bin/playwright install chromium   # browser for direct messages
claude mcp add-json --scope user social-video \
  "{\"type\":\"stdio\",\"command\":\"$HOME/social-video-mcp/.venv/bin/social-video-mcp\",\"env\":{\"SOCIAL_VIDEO_MCP_MESSAGING\":\"1\"}}"
mkdir -p ~/.claude/skills && cp -r skills/social-video ~/.claude/skills/
```

Without the `env` part, messages stay off and the server behaves like `main`.

Then, in Claude Code:

> Summarize this video: https://www.tiktok.com/@creator/video/…

## Tools

| Tool | What it does |
|---|---|
| `video_analyze` | Metadata, transcript and key frames of one video |
| `video_info` | Metadata and stats only |
| `video_transcribe` | Transcript only |
| `playlist_read` | Lists the videos of a playlist |
| `playlist_analyze` | Analyzes a playlist in batches of 5 |
| `playlists` · `playlist_save` · `playlist_remove` | The playlist notebook |
| `accounts` | Saved accounts (names only, never cookies) |
| `message_send` | One Instagram or TikTok direct message, to one person, confirmed by you (opt-in) |

## Skill

[`skills/social-video/SKILL.md`](skills/social-video/SKILL.md) tells Claude when to use each tool, which account to pick and how to write the summaries, plus the confirmation rules for direct messages. It works with the MCP server above.

- **Claude Code**: `mkdir -p ~/.claude/skills && cp -r skills/social-video ~/.claude/skills/`
- **Claude app**: download [`social-video-skill-v2.0.0.zip`](https://github.com/sharingankid/social-video-mcp/releases/download/v2.0.0/social-video-skill-v2.0.0.zip) and upload it in **Customize > Skills** (**+** > **Create skill** > **Upload a skill**). Skills enabled there also load in Claude Code when you sign in with the same account.

## Documentation

- [Installation](docs/installation.md): Claude Code, Claude desktop app, WSL
- [Accounts](docs/accounts.md): several accounts per platform, cookie safety
- [Exporting cookies](docs/export-cookies/README.md): step by step, with a browser extension
- [Playlists](docs/playlists.md): collections, playlists, link lists, the notebook
- [Direct messages](docs/messaging.md): enabling, confirmation, limits
- [Configuration](docs/configuration.md): environment variables
- [Troubleshooting](docs/troubleshooting.md): common errors and fixes
- [Development](docs/development.md): tests and code layout

## Limits

- Reading goes through [yt-dlp](https://github.com/yt-dlp/yt-dlp), not official APIs: it can break when a site changes. Photo carousels are not supported.
- For personal use, with your own accounts: analyze videos, do not republish them.
- Messages are sent through the sites' web pages, like a person would. Automated sending is against Instagram's and TikTok's terms: keep it personal, a few messages a day. This is not a prospecting tool.

## Built with

<p align="left">
  <img src="https://go-skill-icons.vercel.app/api/icons?i=python,linux,bash,ffmpeg,pytest,git,github,claude,playwright,chrome" alt="Python, Linux, Bash, FFmpeg, pytest, Git, GitHub, Claude, Playwright, Chrome" />
</p>

## License

[MIT](LICENSE) © 2026 Kevin Rigal
