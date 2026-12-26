# Accounts

[← Back to the README](../README.md)

Public videos are read without an account. An account is only needed for private content: private collections, restricted videos, private YouTube playlists. Direct messages are also sent from a saved account.

An account is a cookie export (Netscape format), stored per platform and per name:

```
~/.config/social-video-mcp/accounts/
  tiktok/main.txt
  tiktok/second.txt
  instagram/personal.txt
  youtube/shorts-channel.txt
```

## Add an account

1. Log in to the account in your browser, then export the site's cookies with the "Get cookies.txt LOCALLY" extension: [step-by-step guide](export-cookies/README.md).
2. Import the export:

```bash
cd ~/social-video-mcp
uv run social-video-mcp --add-account tiktok main ~/Downloads/www.tiktok.com_cookies.txt --delete-export
```

The command checks the format, the site and the session, stores the file readable by your user only, and deletes the export with `--delete-export`. Under WSL, Windows downloads are in `/mnt/c/Users/<you>/Downloads`.

## Choose the account

```bash
uv run social-video-mcp --accounts                         # what is saved
uv run social-video-mcp --default-account tiktok main      # default account of a platform
uv run social-video-mcp --remove-account tiktok second     # deletes its cookies
```

Which account is used:

1. the one named in the request ("with my second account");
2. otherwise the account attached to the saved playlist;
3. otherwise the platform's default account, or the only one;
4. several accounts and no default: the server asks instead of guessing.

## Several accounts

Save as many accounts as you want per platform, each under its own name (your personal and your business Instagram, say), then pick one per request:

> Analyze https://www.instagram.com/creator/ with my **pro** account.

> Read my private "Ecom" collection with **second**.

- Every reading tool takes an `account` parameter: `video_analyze`, `post_analyze`, `profile_analyze`, `playlist_read`, `playlist_analyze`, and the others.
- A saved playlist remembers its account, so "summarize my Ecom playlist" uses the right one by itself.
- Set a default per platform with `--default-account`, so that requests that name no account use it.
- With several accounts and no default, the server asks instead of guessing.
- **Direct messages** are sent from one account too, the one you name. The limits count all your accounts of a platform together: see [Direct messages](messaging.md#several-accounts).

## Cookie safety

- **A cookie file is as good as a password.** Never paste it into a conversation, never commit it (`.gitignore` excludes `accounts/` and `*cookies*.txt`).
- **Your files are never modified.** yt-dlp rewrites the cookie file it gets, so the server hands it a throwaway copy.
- **Cookies are only used where needed.** Public videos are read without them first.
- **They expire.** If private reads stop working, export again and re-run `--add-account` with the same name.
- **If a file leaked**, log out of the site in your browser: that session is revoked.
