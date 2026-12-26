# Prospect research

[← Back to the README](../README.md)

Off by default. When enabled, Claude can look for Instagram or TikTok **business accounts** that may need what you offer, tell you why each one fits, and prepare **one message per person**, written from what it saw on their profile. **Nothing is ever sent**: you read each message, change what you want and send it yourself.

## Enable it

Add `SOCIAL_VIDEO_MCP_PROSPECTS` to the server's `env`:

```bash
claude mcp remove social-video --scope user
claude mcp add-json --scope user social-video \
  "{\"type\":\"stdio\",\"command\":\"$HOME/social-video-mcp/.venv/bin/social-video-mcp\",\"env\":{\"SOCIAL_VIDEO_MCP_MESSAGING\":\"1\",\"SOCIAL_VIDEO_MCP_PROSPECTS\":\"1\"}}"

SOCIAL_VIDEO_MCP_PROSPECTS=1 uv run social-video-mcp --check     # "prospects  enabled"
```

Instagram only shows hashtags, followed accounts and profiles to a logged-in account: save one first ([Accounts](accounts.md)). Name the account after its username if you want to use its saved posts as a source.

## How it works

1. **A campaign** says who you are looking for and what you offer:

   > Create a prospect campaign "nail artists Toulouse" on Instagram: city Toulouse, words ongles, nail, prothésiste, hashtags nailstoulouse and onglestoulouse, 300 to 20,000 followers, tone "tu". My offer: a one-page website with online booking, 290 €, delivered in a week.

2. **Finding** reads profiles at a person's pace (20 to 30 seconds per profile on Instagram, 40 at most per run, 10 by default) and scores each one, with the reasons:

   > Find 10 prospects for "nail artists Toulouse" from the accounts @nails__by_lu follows.

   | Source | Instagram | TikTok |
   |---|---|---|
   | `seeds` | accounts followed by the campaign's seed accounts: a supplier, a school, or a prospect who follows her peers. **The best source.** Accounts whose name carries a niche word are read first | — |
   | `hashtags` | the latest posts of the campaign's hashtags. **Instagram refuses this to gallery-dl since late 2026 (error 404)**: the server says so, use `seeds` | — |
   | `saved` | the authors of the reading account's saved posts | the authors of its favorites |
   | `liked` | — | the authors of the videos it liked |
   | `handles` | a list you give | a list you give |

3. **Messages**: for the best scores, Claude opens the prospect, looks at their best post, writes a message for that person and keeps it with `prospect_save_draft`.

   > Prepare a message for the 5 best ones.

4. **You send** each message yourself from the app, then tell Claude ("I sent Lu's message", "Inès said no"). `prospect_export` writes everything to a Markdown file (to copy the messages) and a CSV (for Excel or Google Sheets).

   > Export the drafted prospects to C:\Users\me\Downloads.

The `prospect_session` prompt runs steps 1 to 3 in one go.

## Scoring

| Points | When |
|---|---|
| +2 / −3 | the city appears in the bio, the captions or the places tagged / it does not |
| up to +2 / −5 | niche words found / none (probably not in the niche) |
| +2 / −2 | no website of their own (no link, a booking tool like Planity, Fresha, Iara, Treatwell, Booksy or Dikidi, a link page, WhatsApp) / a website of their own |
| +1 / −2 / −4 | a post in the last 30 days / no post for longer than the campaign allows / none for 6 months (probably no longer active) |
| +1 / −1 | followers in the campaign's range / outside it |
| 0 | a shortened link (bit.ly, urls.fr…): where it leads is unknown, open it before writing |
| +1 | prices shown in the captions |
| +1 | engaged audience: median likes at least 2 % of the followers |

Private accounts are skipped (and not read again for 90 days). The score is a sorting aid, not a verdict: the reasons are listed with it.

## The rules Claude follows

- **One message per person**: a first sentence about something true and specific seen on their profile, the offer tied to their situation, one simple question, a line that makes saying no easy, and who you are. 300 to 600 characters, in the campaign's tone.
- **Never invented**: no compliment on something it did not see, no fake shared acquaintance, never posing as a customer, no false urgency or fake discount.
- **No templates**: a message sharing more than 75 % of its words, in the same order, with another prospect's is refused (names aside).
- **Businesses only**: a trade, a shop, a creator selling a service. Private individuals and anyone who may be under 18 are skipped.
- **No means no**: `prospect_update` with `do_not_contact` deletes everything about them except their handle, so they are never proposed again.
- **You send, by hand, a few a day.** Instagram and TikTok restrict accounts that send many similar messages to strangers. `message_send` refuses prospect messages.

## Data kept

Everything stays on your computer, in `~/.config/social-video-mcp/prospects.json` (readable by your user only): public, professional information read on the profile (name, bio, link, numbers, prices, places), the score and its reasons, the status, your notes and the prepared message.

- A prospect never contacted is forgotten after **90 days**.
- A contacted prospect is forgotten **3 years** after the last change (the CNIL's guideline for B2B prospecting).
- A "do not contact" keeps only `platform:handle`.

In France, the CNIL accepts B2B prospecting without prior consent on legitimate interest when the message is related to the person's professional activity, says who sends it and lets them object easily, and it recommends keeping a prospect's data 3 years after the last contact at most. Mass scraping fits badly with that: keep campaigns small and targeted, and note where each prospect came from (the list does). The platforms' own terms apply too. This is not legal advice.
