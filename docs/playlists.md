# Playlists

[← Back to the README](../README.md)

The notebook maps a name to a playlist, so you can say "summarize my Ecom playlist". It lives in `~/.config/social-video-mcp/playlists.json` and can be edited by hand.

| Form | When |
|---|---|
| **List link** | The server reads the list from the site each time: TikTok collections and playlists, YouTube playlists and channels, profiles. |
| **Link list** | The video links are kept in the notebook. Fallback when a site refuses to give the list: Instagram saved posts, TikTok collections that come back empty. |

```json
{
  "playlists": [
    { "name": "Docker tutorials", "link": "https://www.youtube.com/playlist?list=PL…" },
    {
      "name": "Ecom",
      "link": "https://www.tiktok.com/@me/collection/Ecom-…",
      "links": ["https://www.tiktok.com/@creator/video/…"],
      "account": "main",
      "note": "e-commerce methods"
    }
  ]
}
```

Example requests:

> Save this playlist as "Docker tutorials": https://www.youtube.com/playlist?list=…

> Read my Ecom TikTok collection and summarize the first 10 videos.

> Collect the reels from my Instagram "dev" saved posts and save them as "Dev reels".

For a link list, Claude collects the links in your logged-in browser (or you paste them). To extend it later: same name, new links, `append=true`.
