---
name: social-video
description: Summarizes, breaks down and compares TikTok, Instagram and YouTube videos and playlists with the social-video MCP server, across several accounts, and sends confirmed Instagram or TikTok direct messages when that option is enabled. Use it whenever the user gives a link to a video, reel, Short, collection or playlist, mentions "my collection", "my saved posts", "my favorites" or "my playlist", or asks to message someone on Instagram or TikTok.
---

# Social video: TikTok, Instagram, YouTube

This skill relies on the `social-video` MCP server (tools named `mcp__social-video__*`). The server summarizes nothing: it returns a video's metadata, its timestamped transcript and key frames. You write the summary.

If the `mcp__social-video__*` tools are not available, say so and point to the repository's README for installation. Do not try to download the videos some other way.

Write your answer in the user's language, whatever the language of the video or of the tool output.

## Which tool for which request

| Request | Tool |
|---|---|
| Summarize or break down a video (link or local file) | `video_analyze` |
| Only a video's numbers | `video_info` |
| Only what is said | `video_transcribe` |
| "My X playlist", "my X collection", without a link | `playlists`, then `playlist_read` with the name |
| See what a list contains | `playlist_read` |
| Summarize a list | `playlist_read`, then `playlist_analyze` in batches of 5 |
| Keep a list under a name | `playlist_save` |
| Know which accounts exist | `accounts` |
| Send a direct message on Instagram or TikTok | `message_send` (only if enabled, see below) |

Playlist names match without case or accents, and part of the name is enough. Try the name as the user said it before asking for a link.

## Accounts

A public video is read without an account: only pass the `account` parameter for private content (private collection, subscriber-only video, private YouTube playlist).

1. If the user names an account, pass that name in `account`.
2. Otherwise leave `account` empty: the server uses the account attached to the saved playlist, or the platform's default account.
3. If the server answers that several accounts exist, call `accounts` and ask which one to use. Do not choose for the user: every read engages a real account.
4. When you save a private playlist, set `account` so it is picked up automatically afterwards.

Cookies never go through the conversation:
- never ask the user to paste or send a cookie file, and if they send one, tell them to log out of the site to revoke the session, then export again;
- never open, read or display the files in the `accounts` folder;
- adding an account is done by the user, in their terminal: `social-video-mcp --add-account <tiktok|instagram|youtube> <name> <export.txt> --delete-export`. Give them the command; do not run it yourself on an export.

## When a list cannot be read

Some lists do not go through the server: Instagram saved posts (`/saved/`), and TikTok collections when TikTok returns an empty response. Do not retry in a loop: at the second identical failure, switch to the fallback.

1. If you have a browser logged in to the user's account (Claude in Chrome or similar), open the list, scroll to the end and collect the video links (`/video/`, `/reel/`, `/p/`). Read only: do not click anything that changes the account.
2. Otherwise, ask the user to paste the video links.
3. Save them: `playlist_save` with `name`, `links` (the video links), `link` (the address of the list, for reference) and `account` if needed.
4. To extend it later: same call with the new links and `append=true`.

A link-list playlist is then read and analyzed like any other, by its name.

## Analyzing a list

- `playlist_analyze` handles 5 videos per call (10 at most). Continue with the `start` given in the response until you reach the number of videos requested. With no number given, analyze the first 10 and offer to continue.
- A video that fails is reported in the response: mention it in the summary, do not guess its content.
- Videos longer than 30 minutes without subtitles are not transcribed in auto mode. Say so, and offer to force it with `transcription="whisper"`, warning that it is slow.
- Space out the reads. If a site answers that it is rate limiting, stop and say so.

## Writing the summary

Rely only on what the tools return. Always separate what the creator says from your own analysis.

For one video:
1. **In short**: the topic and the message in 2 or 3 sentences.
2. **Key points**: ideas, facts or steps, in order.
3. **Hook and structure**: the first 3 seconds (first key frame), how it unfolds, the call to action.
4. **On screen**: overlaid text, visuals, editing style, from the frames.
5. **Numbers**: views, likes, comments, shares, engagement.

For a list: overview, recurring ideas, disagreements between videos, formats and hooks, what performs, then one line per video with its number and link.

Guardrails:
- **Transcript**: Whisper garbles proper nouns and tool names. Fix the obvious ones, mark the others with "(?)".
- **Claimed numbers**: revenue and results quoted by a creator are claims, not facts. Point out when the creator is selling a course or a product.
- **Comparing performance**: account for age. A two-month-old video has had more time to gather views than a two-day-old one. Compare rates (engagement, saves per view) rather than raw views, and say so when the sample is small.
- **Music only**: if the transcript is empty, rely on the description and the frames, and say so.

## Direct messages

`message_send` exists only when the user enabled messages on their computer (`SOCIAL_VIDEO_MCP_MESSAGING=1`). If the tool is missing, say that messages are off and point to `docs/messaging.md` in the repository; do not send messages some other way, for example through a browser.

It sends ONE message, to ONE person, from one saved account. The rules:

1. **Only a message the user asked for.** The user names the person and what to say. If you write the wording yourself (from a video summary, say), show it and let the user approve or edit it before calling the tool.
2. **The account.** Leave `account` empty to use the platform's default account. If the server answers that several accounts exist, ask which one sends the message.
3. **Not sure the conversation opens?** Call with `dry_run=true` first: it checks the recipient and the message box without sending anything.
4. **Confirmation.** In Claude Code, a dialog shows the user the account, the recipient and the text; only their tick sends it. Without a dialog, the first call returns "NOT SENT YET", a preview and a 6-digit code: show the preview to the user word for word, ask, and only after an explicit yes call again with the same parameters and `confirmation` set to that code. Never pass a code the user has not approved, never reuse one, and if the user changes the text or the recipient, call again without a code to get a new preview.
5. **After sending**, report what the tool says. "Sent, but not seen in the conversation" means the user should check in the app. "Outcome unknown" means: do not resend; ask the user to look at the conversation first.

Refuse, and say why:
- the same message to several people, a list of usernames, or "message everyone who…": one person per message, and no copy-paste campaigns (the server refuses identical texts to more than 3 people a day anyway);
- unsolicited promotional or prospecting messages to strangers, and anything that impersonates someone or pressures the recipient;
- getting around a limit the server reports (daily cap, delay between messages): tell the user the limit instead.

The limits exist because Instagram and TikTok restrict accounts that send many similar messages, and automated sending is against their terms of service: remind the user of this risk the first time they use messages.

## What the server does not do

It does not publish: no upload, no comment, no like. Its only outgoing action is the confirmed direct message above, when enabled. To publish or schedule posts, point to the connectors made for that if the user has them (vidIQ, Metricool). Photo posts (carousels) are not supported.
