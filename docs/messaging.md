# Direct messages

[← Back to the README](../README.md)

Off by default. When enabled, Claude can send **one direct message to one person** on Instagram or TikTok, from one of your saved accounts: "tell @friend I'll send the summary tonight".

## Why a browser, not an API

Personal accounts have no messaging API. Instagram's only serves professional accounts, and only to answer someone who wrote first, within 24 hours. TikTok's is for approved business accounts, also answer-only, and unavailable in the EEA, the UK and Switzerland.

So the server does what you would do: an invisible Chromium (Playwright) opens the profile with your account's cookies, clicks **Message**, types, presses Enter, and checks that the message shows up.

## Enable it

```bash
cd ~/social-video-mcp
uv sync --extra messaging
.venv/bin/playwright install chromium
sudo .venv/bin/playwright install-deps chromium     # only if Chromium misses libraries

claude mcp remove social-video --scope user
claude mcp add-json --scope user social-video \
  "{\"type\":\"stdio\",\"command\":\"$HOME/social-video-mcp/.venv/bin/social-video-mcp\",\"env\":{\"SOCIAL_VIDEO_MCP_MESSAGING\":\"1\"}}"

SOCIAL_VIDEO_MCP_MESSAGING=1 uv run social-video-mcp --check    # "messages enabled", "browser chromium …"
```

## Check before the first message

None of these send anything, except the last one after a y/N question:

```bash
uv run social-video-mcp --message-login instagram                  # is the session accepted?
uv run social-video-mcp --message-check instagram @friend          # does the conversation open?
uv run social-video-mcp --message-check tiktok @friend --headed    # same, with the window visible
uv run social-video-mcp --send-message instagram @friend "See you tomorrow!"
```

Add `--account NAME` to pick an account other than the default one.

## Several accounts

Each message goes out from one account: the one you name ("send it from my **pro** account"), or the platform's default account. With several accounts and no default, Claude asks which one, and the confirmation names the account that sends and the ones that do not.

```bash
uv run social-video-mcp --add-account instagram pro ~/Downloads/www.instagram.com_cookies.txt --delete-export
uv run social-video-mcp --default-account instagram perso
uv run social-video-mcp --message-login instagram            # checks every Instagram account
```

The limits that protect the people you write to count **all your accounts of a platform together**: the total per day, the delay between two messages, and the same text sent to several people. Having more accounts never means sending more of the same message, and Claude does not switch accounts to get around a limit.

## Confirmation

Every message is confirmed by you:

- **Claude Code** shows a dialog with the account, the recipient and the exact text. Nothing leaves until you tick **Send this message**.
- **Clients without dialogs** (Claude desktop app): the first call returns a preview and a 6-digit code instead of sending. Claude must show you the preview and ask. The code is single use, valid 10 minutes, and only for that exact account, recipient and text.
- If your Claude Code version declines dialogs by itself, set `SOCIAL_VIDEO_MCP_MESSAGING_CONFIRM=token`.

Keep Claude Code asking permission before `message_send` (don't add it to the allowed tools): it is a second check.

## Limits, on purpose

| Rule | Default |
|---|---|
| Recipients per message | 1 |
| Messages per account and platform | 20 per 24 h (50 at most) |
| All your accounts of a platform together | 50 per 24 h (never more) |
| Delay between two messages on a platform, whatever the account | 30 s (10 s at least) |
| Same text to different people, all accounts and platforms together | 3 per 24 h, then refused |
| Same text to the same person, from any account | refused for 15 min |
| Length | 1000 characters |

Instagram and TikTok restrict accounts that send many similar messages, and automated sending is against their terms. This is for your own personal messages, not for prospecting or mass messaging, and it refuses to act like one.

A message whose outcome is unknown counts as sent and is never retried automatically. Each send is logged in `~/.config/social-video-mcp/messages.jsonl` (time, account, recipient, a fingerprint of the text, **never the text**). When a step fails, a screenshot is kept in `~/.cache/social-video-mcp/messaging/`, on your computer only.

## When a site changes

The pages change without notice. Run `--message-check` after an update; selectors live in `src/social_video_mcp/messaging/sites.py`.
