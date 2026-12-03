# Installation

[← Back to the README](../README.md)

Linux or WSL (Windows). Python 3.11+ is installed by uv.

## 1. Server

```bash
sudo apt update && sudo apt install -y ffmpeg
curl -LsSf https://astral.sh/uv/install.sh | sh

git clone -b v2-messaging https://github.com/sharingankid/social-video-mcp.git ~/social-video-mcp
cd ~/social-video-mcp && uv sync --extra messaging

uv run social-video-mcp --check            # must end with OK
uv run social-video-mcp --download-model   # Whisper model, about 480 MB, once
```

YouTube needs a JavaScript runtime for yt-dlp: the `JS runtime` line of `--check` must show `deno` or `node`.

## 2. Claude Code

```bash
claude mcp add --transport stdio --scope user social-video -- ~/social-video-mcp/.venv/bin/social-video-mcp
claude mcp list        # social-video ✔ Connected
```

To enable direct messages, register it with the `env` instead: see [Direct messages](messaging.md#enable-it).

## 3. Skill

```bash
mkdir -p ~/.claude/skills && cp -r ~/social-video-mcp/skills/social-video ~/.claude/skills/
```

Restart Claude Code. The skill triggers when you give a video link or mention a playlist.

In the Claude app, upload [`social-video-skill-v2.1.1.zip`](https://github.com/sharingankid/social-video-mcp/releases/download/v2.1.1/social-video-skill-v2.1.1.zip) (from the release) in **Customize > Skills** > **+** > **Create skill** > **Upload a skill**. It needs the MCP server to be connected to that app.

## Claude desktop app (Windows, server in WSL)

In `%APPDATA%\Claude\claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "social-video": {
      "command": "wsl.exe",
      "args": ["-e", "/home/YOUR_WSL_USER/social-video-mcp/.venv/bin/social-video-mcp"]
    }
  }
}
```

## Update

```bash
cd ~/social-video-mcp && git pull && uv sync --extra messaging
cp -r skills/social-video ~/.claude/skills/
```
