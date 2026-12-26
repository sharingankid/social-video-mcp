<div align="center">

# social-video-mcp

**Let Claude watch, transcribe and summarize TikTok, Instagram and YouTube videos, carousels, playlists and whole profiles.**

An MCP server and a Claude skill. No API key: the server fetches the material, Claude writes the summary.

![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54) ![MCP](https://img.shields.io/badge/MCP-000000?style=for-the-badge&logo=modelcontextprotocol&logoColor=white) ![Claude](https://img.shields.io/badge/Claude-D97757?style=for-the-badge&logo=claude&logoColor=white) ![Version](https://img.shields.io/badge/version-2.2.4-2ea44f?style=for-the-badge) ![License](https://img.shields.io/badge/license-MIT-blue?style=for-the-badge)

![TikTok](https://img.shields.io/badge/TikTok-%23000000.svg?style=for-the-badge&logo=TikTok&logoColor=white) ![Instagram](https://img.shields.io/badge/Instagram-%23E4405F.svg?style=for-the-badge&logo=Instagram&logoColor=white) ![YouTube](https://img.shields.io/badge/YouTube-%23FF0000.svg?style=for-the-badge&logo=YouTube&logoColor=white)

</div>

## Versions

| Branch | Version | |
|---|---|---|
| [`main`](https://github.com/sharingankid/social-video-mcp/tree/main) | 1.3.4 | Reads and summarizes: videos, photos, carousels, playlists, profiles; prospect research with prepared messages. Sends nothing. |
| [`v2-messaging`](https://github.com/sharingankid/social-video-mcp/tree/v2-messaging) | 2.2.4 | Same, plus optional Instagram and TikTok direct messages, confirmed one by one. |

You are on **`v2-messaging`**.

## Features

- **One video**: author, stats and engagement, timestamped transcript (the site's subtitles, or local Whisper on GPU or CPU), key frames starting with the hook.
- **Photos and carousels**: Instagram posts and TikTok photo posts, every image handed to Claude (it reads the text on them), plus the transcript of the videos inside a carousel.
- **Whole profiles**: bio and audience, the latest posts with their numbers, posting rhythm, typical reach, engagement, best formats, days and hashtags, then the best posts in depth.
- **Playlists**: TikTok collections and playlists, YouTube playlists and channels, Instagram saved posts. Save them under a name, then ask "summarize my Ecom playlist".
- **Several accounts** per platform: you pick which one reads or sends each request ("analyze this profile with my pro account"). Cookies stay on your computer and never go through the conversation.
- **Prospect research (opt-in)**: finds Instagram and TikTok business accounts for a campaign (hashtags, accounts followed by a seed account, your saved posts), scores each one with its reasons, and keeps one message per person, written by Claude from their profile, for you to send by hand. [Details](docs/prospects.md)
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

## Direct messages

Off by default. Once enabled (the `env` part of the Quick start), ask in Claude Code:

> Tell @friend on Instagram that I'll send the summary tonight

> Send "On my way" to @friend on TikTok, from my pro account

- **One message, one person, one account.** You see the account, the recipient and the exact text, and nothing leaves until you confirm.
- **Built-in limits**: 20 messages per account and per day, 30 seconds between two messages, and the same text is refused after 3 different people.
- **Not for prospecting.** Messages prepared by prospect research are drafts that you send by hand.

Check that everything works before the first message. Only the last command sends something, after a y/N question:

```bash
uv run social-video-mcp --message-login instagram            # is the session accepted?
uv run social-video-mcp --message-check tiktok @friend       # does the conversation open?
uv run social-video-mcp --send-message instagram @friend "See you tomorrow!"
```

Full guide: [Direct messages](docs/messaging.md).

## Tools

| Tool | What it does |
|---|---|
| `video_analyze` | Metadata, transcript and key frames of one video |
| `post_analyze` | Every photo of an Instagram post or carousel, or of a TikTok photo post |
| `profile_analyze` | A whole profile: bio, audience, latest posts, statistics, best posts in depth |
| `video_info` | Metadata and stats only |
| `video_transcribe` | Transcript only |
| `playlist_read` | Lists the videos of a playlist |
| `playlist_analyze` | Analyzes a playlist in batches of 5 |
| `playlists` · `playlist_save` · `playlist_remove` | The playlist notebook |
| `accounts` | Saved accounts (names only, never cookies) |
| `prospect_*` | Prospect research (opt-in): campaigns, find and score accounts, prepared messages, export |
| `message_send` | One Instagram or TikTok direct message, to one person, confirmed by you (opt-in) |

## Skill

[`skills/social-video/SKILL.md`](skills/social-video/SKILL.md) tells Claude when to use each tool, which account to pick and how to write the summaries, plus the confirmation rules for direct messages. It works with the MCP server above.

- **Claude Code**: `mkdir -p ~/.claude/skills && cp -r skills/social-video ~/.claude/skills/`
- **Claude app**: download [`social-video-skill-v2.2.4.zip`](https://github.com/sharingankid/social-video-mcp/releases/download/v2.2.4/social-video-skill-v2.2.4.zip) and upload it in **Customize > Skills** (**+** > **Create skill** > **Upload a skill**). Skills enabled there also load in Claude Code when you sign in with the same account.

## Documentation

- [Installation](docs/installation.md): Claude Code, Claude desktop app, WSL
- [Accounts](docs/accounts.md): several accounts per platform, cookie safety
- [Exporting cookies](docs/export-cookies/README.md): step by step, with a browser extension
- [Photos, carousels and profiles](docs/posts-and-profiles.md): what is read, statistics, limits
- [Playlists](docs/playlists.md): collections, playlists, link lists, the notebook
- [Prospect research](docs/prospects.md): find and score prospects, prepare one message per person
- [Direct messages](docs/messaging.md): enabling, confirmation, limits
- [Configuration](docs/configuration.md): environment variables
- [Troubleshooting](docs/troubleshooting.md): common errors and fixes
- [Development](docs/development.md): tests and code layout

## Limits

- Reading goes through [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [gallery-dl](https://github.com/mikf/gallery-dl), not official APIs: it can break when a site changes.
- Instagram posts and profiles need a saved Instagram account, and Instagram gives no view or comment counts for them.
- For personal use, with your own accounts: analyze videos, do not republish them.
- Prospect research reads public business profiles at a person's pace (40 per run at most) and never sends anything. Reading many profiles can still get an account limited: keep runs small.
- Messages are sent through the sites' web pages, like a person would. Automated sending is against Instagram's and TikTok's terms: keep it personal, a few messages a day. `message_send` never sends prospect messages: you send those yourself.

## Built with

<p align="left">
  <img src="https://go-skill-icons.vercel.app/api/icons?i=python,linux,bash,ffmpeg,pytest,git,github,claude,playwright,chrome" alt="Python, Linux, Bash, FFmpeg, pytest, Git, GitHub, Claude, Playwright, Chrome" />
</p>

## License

[MIT](LICENSE) © 2026 Kevin Rigal. gallery-dl (GPL-2.0) is installed as a dependency and run as a separate program, never imported.
