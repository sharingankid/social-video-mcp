# Photos, carousels and profiles

[← Back to the README](../README.md)

Videos are read with yt-dlp. Photo posts, carousels and the post lists of profiles are read with [gallery-dl](https://github.com/mikf/gallery-dl), installed with the server and run as a separate program.

## Photo posts and carousels

`post_analyze` takes an Instagram post (`instagram.com/p/…`, one photo or a carousel of up to 20 items) or a TikTok photo post (`tiktok.com/@name/photo/…`). It returns:

- the author, the caption, the date, the numbers (likes, and on TikTok views, comments, shares, saves), the hashtags, the sound or the location;
- every photo, resized to `SOCIAL_VIDEO_MCP_FRAME_WIDTH`, so Claude can read the text written on it;
- for each video inside a carousel, its first frame and its transcript.

`video_analyze` hands these links over by itself, and an Instagram post made of a single video is analyzed like a reel. `video_info` gives the numbers without downloading anything; `video_transcribe` transcribes the videos of a carousel. Saved playlists and link lists can mix videos and posts.

> Summarize this carousel: https://www.instagram.com/p/…

## Profiles

`profile_analyze` reads a whole profile: `tiktok.com/@name`, `instagram.com/name`, `youtube.com/@name` (its videos, or its `/shorts` tab). It returns:

| Part | Content |
|---|---|
| Identity | name, bio, followers, following, total likes, number of posts, verified, link in bio |
| Statistics | formats, period, posting rhythm, median and best views / likes / comments / shares / saves, engagement rate, reach per follower, typical reach by format, video length, posting days and hours (in the computer's time zone), hashtags |
| Best posts | the 5 best by views (or likes when the site gives no views) |
| Latest posts | one line each: date, format, numbers, caption, link |
| In depth | the best posts (3 by default): transcript and frames for videos, photos for carousels |

Parameters: `posts` (how many of the latest posts to read, 30 by default, up to 100), `details` (how many best posts in depth, 0 to 5), `account`.

> Analyze the profile https://www.tiktok.com/@creator: what works, and why?

The `profile_report` prompt writes a structured report from it: who it is, content, numbers, what works, ideas.

## What each site gives

| | TikTok | Instagram | YouTube |
|---|---|---|---|
| Account needed | no (public profiles) | **yes**, a saved Instagram account | no |
| Views | yes | no | yes |
| Likes, comments | yes | likes only | no (from the channel list) |
| Dates | exact | exact | approximate ("2 weeks ago") |
| Speed | one request per post | a few requests | one request |

Pinned posts are flagged and left out of the posting rhythm.

## From the terminal

```bash
uv run social-video-mcp --test "https://www.instagram.com/p/…"            # downloads the post, lists its items
uv run social-video-mcp --test-profile "https://www.tiktok.com/@creator" --posts 10
uv run social-video-mcp --test-profile @creator.ig --platform instagram --account main
```
