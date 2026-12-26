---
name: social-video
description: Summarizes, breaks down and compares TikTok, Instagram and YouTube videos, photo posts, carousels, playlists and whole profiles with the social-video MCP server, across several accounts, and sends confirmed Instagram or TikTok direct messages when that option is enabled. Use it whenever the user gives a link to a video, reel, Short, post, carousel, collection, playlist or profile, asks to analyze an account or a creator, mentions "my collection", "my saved posts", "my favorites" or "my playlist", asks to find prospects or clients on Instagram or TikTok and prepare messages for them, or asks to message someone on Instagram or TikTok.
---

# Social video: TikTok, Instagram, YouTube

This skill relies on the `social-video` MCP server (tools named `mcp__social-video__*`). The server summarizes nothing: it returns metadata, timestamped transcripts, key frames, photos and profile statistics. You write the summary.

If the `mcp__social-video__*` tools are not available, say so and point to the repository's README for installation. Do not try to download the videos some other way.

Write your answer in the user's language, whatever the language of the video or of the tool output.

## Which tool for which request

| Request | Tool |
|---|---|
| Summarize or break down a video (link or local file) | `video_analyze` |
| An Instagram post (`/p/`), a carousel, a TikTok photo post (`/photo/`) | `post_analyze` |
| Analyze an account, a creator, a channel, "what works on this profile" | `profile_analyze` |
| Only a video's numbers | `video_info` |
| Only what is said | `video_transcribe` |
| "My X playlist", "my X collection", without a link | `playlists`, then `playlist_read` with the name |
| See what a list contains | `playlist_read` |
| Summarize a list | `playlist_read`, then `playlist_analyze` in batches of 5 |
| Keep a list under a name | `playlist_save` |
| Know which accounts exist | `accounts` |
| Find prospects, prepare messages for them (when enabled) | `prospect_*`: see below |
| Send a direct message on Instagram or TikTok | `message_send` (only if enabled, see below) |

Playlist names match without case or accents, and part of the name is enough. Try the name as the user said it before asking for a link.

## Accounts

A public video is read without an account: only pass the `account` parameter for private content (private collection, subscriber-only video, private YouTube playlist).

1. If the user names an account, pass that name in `account`.
2. Otherwise leave `account` empty: the server uses the account attached to the saved playlist, or the platform's default account.
3. If the server answers that several accounts exist, call `accounts` and ask which one to use. Do not choose for the user: every read engages a real account.
4. When you save a private playlist, set `account` so it is picked up automatically afterwards.
5. The same goes for every tool, analysis included: "analyze this profile with my pro account" means `profile_analyze` with `account="pro"`. A private profile or post can only be read by an account that has access to it.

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

## Photo posts and carousels

`post_analyze` returns every photo as an image. Read them all: on a carousel, the message is usually written on the slides themselves, not in the caption. `video_analyze` hands post links over by itself, so either tool is fine.

For a carousel, write: the topic and promise (first slide = the hook), the message slide by slide in short, the call to action (often the last slide), the visual style (layout, fonts, colors, photos vs text), then the numbers. Quote the text of the slides faithfully; mark "(unreadable)" what you cannot read.

Instagram only shows posts to a logged-in account: if the server says so, the user needs a saved Instagram account.

## Analyzing a profile

`profile_analyze` reads the latest posts (30 by default, `posts` up to 100) and looks at the best ones in depth (`details`, 3 by default, up to 5). On TikTok it reads one page per post: it can take a minute, tell the user. Instagram needs a saved account and gives no views or comments; YouTube channel lists give approximate dates and views only. Say which numbers are missing rather than filling them in.

Structure:
1. **Who it is**: niche, audience size, positioning, what the bio promises.
2. **Content**: recurring themes and formats (videos, carousels, photos), with examples from the list.
3. **Numbers**: typical reach (medians, not the best post), engagement, rhythm, reach compared with the follower count.
4. **What works**: what the best posts have in common (topic, hook, format, length, day), relying on the in-depth posts.
5. **Ideas**: 3 to 5 concrete takeaways.

Medians describe a typical post; one viral post makes the mean meaningless. Pinned posts are often old: the server flags them.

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

## Prospect research

Only when the `prospect_*` tools are present (the user enabled them). They find business accounts that may need what the user offers and keep one prepared message per person. **They never send anything**: the user reads, edits and sends each message by hand.

1. `prospect_list` to see the campaigns. No matching campaign: `prospect_campaign_save` with the platform, city, niche words, and on Instagram hashtags or seed accounts (a supplier, a school, a big account of the niche). Ask for the offer if you don't know it (what, proof, price range, tu or vous): every message rests on it.
2. `prospect_find` with a source. On Instagram: `seeds` (accounts followed by the seed accounts: a supplier, a school, or a prospect who follows her peers; the best source), `saved` (the reading account's saved posts), `handles`, or `hashtags` (Instagram currently refuses them: when the server says so, switch to seeds). On TikTok: `saved`, `liked`, `handles`. Start with 10 profiles: each takes 20 to 30 seconds, 40 at most per run, so tell the user it takes a few minutes. If it stops after failures, the site is limiting the account: do not insist, suggest later.
3. Read the scores with their reasons, and skip what does not fit: private individuals, anyone who may be under 18, large brands, accounts out of the area.
4. For each prospect worth it, best first: `prospect_view`, then look at their content (`post_analyze` on their best or latest post) and write a message for that person, then `prospect_save_draft`. Show the message to the user with the profile link.
5. When the user says they sent it, got an answer or a no: `prospect_update` (`contacted`, `replied`, `won`, `lost`, or `do_not_contact`, which deletes everything about them except the handle). `prospect_export` writes a Markdown file and a CSV.

Writing a prospect message:
- In the campaign's tone (tu or vous), 300 to 600 characters, plain and human: no emoji salad, no marketing jargon.
- First sentence: something true and specific you saw on their profile (a post, their style, their booking link). Then the offer, tied to their situation ("you book through Fresha: a page of your own that links to it…"). One simple question. A last line that makes saying no easy ("if it's not for you, just tell me and I won't come back to it"). Say who the user is.
- Never invent: no compliment on something you did not see, no shared acquaintance, no past visit, never pose as a customer, no false urgency, no fake discount. If something matters to the prospect (they reject AI, say), respect it in the pitch without lying.
- One message per person: the server refuses a message too close to another prospect's. Do not work around it by shuffling words; write from what you saw.
- Advise sending a few a day, by hand, spread out. Never send a prospect message with `message_send`: the user sends those from the app (the server refuses anyway).

## Direct messages

`message_send` exists only when the user enabled messages on their computer (`SOCIAL_VIDEO_MCP_MESSAGING=1`). If the tool is missing, say that messages are off and point to `docs/messaging.md` in the repository; do not send messages some other way, for example through a browser.

It sends ONE message, to ONE person, from one saved account. The rules:

1. **Only a message the user asked for.** The user names the person and what to say. If you write the wording yourself (from a video summary, say), show it and let the user approve or edit it before calling the tool.
2. **The account.** Use the account the user names. Leave `account` empty only when they name none: the server then uses the platform's default account, or answers that several accounts exist, and then you ask which one sends the message. Never pick one yourself.
3. **Not sure the conversation opens?** Call with `dry_run=true` first: it checks the recipient and the message box without sending anything.
4. **Confirmation.** In Claude Code, a dialog shows the user the account, the recipient and the text; only their tick sends it. Without a dialog, the first call returns "NOT SENT YET", a preview and a 6-digit code: show the preview to the user word for word, ask, and only after an explicit yes call again with the same parameters and `confirmation` set to that code. Never pass a code the user has not approved, never reuse one, and if the user changes the text or the recipient, call again without a code to get a new preview.
5. **After sending**, report what the tool says. "Sent, but not seen in the conversation" means the user should check in the app. "Outcome unknown" means: do not resend; ask the user to look at the conversation first.

Refuse, and say why:
- the same message to several people, a list of usernames, or "message everyone who…": one person per message, and no copy-paste campaigns (the server refuses identical texts to more than 3 people a day anyway);
- unsolicited promotional or prospecting messages to strangers, and anything that impersonates someone or pressures the recipient;
- getting around a limit the server reports (daily cap, delay between messages), including by switching to another of the user's accounts: the limits count all their accounts together. Tell the user the limit instead;
- spreading messages over several accounts to reach more people;
- a message to someone in the prospect list who has not answered yet, or who asked not to be contacted: prospect messages are sent by the user, by hand (the server refuses them too).

The limits exist because Instagram and TikTok restrict accounts that send many similar messages, and automated sending is against their terms of service: remind the user of this risk the first time they use messages.

## What the server does not do

It does not publish: no upload, no comment, no like. Its only outgoing action is the confirmed direct message above, when enabled. Prospect messages are prepared for the user to send themselves. To publish or schedule posts, point to the connectors made for that if the user has them (vidIQ, Metricool).
