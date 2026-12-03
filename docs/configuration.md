# Configuration

[← Back to the README](../README.md)

All optional, read from environment variables.

| Variable | Default | Effect |
|---|---|---|
| `SOCIAL_VIDEO_MCP_WHISPER_MODEL` | `small` | `tiny`, `base` (faster) … `medium`, `large-v3`, `turbo` (more accurate) |
| `SOCIAL_VIDEO_MCP_WHISPER_DEVICE` | `auto` | `cpu` or `cuda` to force one |
| `SOCIAL_VIDEO_MCP_WHISPER_COMPUTE` | `auto` | CTranslate2 compute type (`int8`, `float16`…) |
| `SOCIAL_VIDEO_MCP_WHISPER_MAX_MINUTES` | `30` | Longer videos without subtitles are not transcribed in auto mode (`0` = no limit) |
| `SOCIAL_VIDEO_MCP_FRAME_WIDTH` | `512` | Width of the frames sent to Claude (128 to 1280) |
| `SOCIAL_VIDEO_MCP_CACHE_DIR` | `~/.cache/social-video-mcp` | Videos, frames, transcripts |
| `SOCIAL_VIDEO_MCP_CACHE_MAX_MB` | `3000` | Oldest videos are deleted above this |
| `SOCIAL_VIDEO_MCP_CONFIG_DIR` | `~/.config/social-video-mcp` | Accounts and playlist notebook |
| `SOCIAL_VIDEO_MCP_LOG_LEVEL` | `INFO` | `DEBUG` for everything (on stderr) |
| `SOCIAL_VIDEO_MCP_PROSPECTS` | `0` | `1` adds the prospect research tools |

With Claude Code, set them in the server's `env`:

```bash
claude mcp add-json --scope user social-video \
  "{\"type\":\"stdio\",\"command\":\"$HOME/social-video-mcp/.venv/bin/social-video-mcp\",\"env\":{\"SOCIAL_VIDEO_MCP_WHISPER_MODEL\":\"base\"}}"
```

(With `claude mcp add`, an `--env` placed before the server name swallows the name: prefer `add-json`.)
