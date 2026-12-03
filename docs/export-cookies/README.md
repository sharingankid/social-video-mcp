# Exporting your cookies with an extension

This guide explains how to create the cookie file of a TikTok, Instagram or YouTube account, then add it to the server. An account is only used for private content (private collections, restricted videos, private playlists): public videos are read without one.

> **A cookie file is as good as a password.** Anyone who has it can act on your account without knowing your password. Never paste it into a conversation (not even with Claude), never send it to anyone, never commit it to a Git repository.

## 1. Install the extension

The recommended extension is **Get cookies.txt LOCALLY**, by kairi. It is open source and sends nothing outside: the export happens on your machine.

- Chrome, Edge, Brave: [Chrome Web Store](https://chromewebstore.google.com/detail/get-cookiestxt-locally/cclelndahbckbenkjhflpdbgdldlbecc)
- Firefox: [Firefox Add-ons](https://addons.mozilla.org/firefox/addon/get-cookies-txt-locally/)
- Source code: [kairi003/Get-cookies.txt-LOCALLY](https://github.com/kairi003/Get-cookies.txt-LOCALLY)

Check the name carefully, with "LOCALLY" at the end. An older extension called just "Get cookies.txt" was reported as malicious, and copies exist: install only from the links above.

After installing, pin the extension: puzzle icon to the right of the address bar, then the pin next to its name.

## 2. Export the cookies

### TikTok and Instagram

1. Open the site (`https://www.tiktok.com` or `https://www.instagram.com`) and **log in to the account you want**. Check at the top right that it is the right one.
2. Stay on a tab of that site and click the extension's icon.
3. In the format menu, choose **Netscape**.
4. Click **Export**. This button exports only the cookies of the site on screen. Do not use "Export All Cookies", which would export the cookies of all your sites.
5. The file lands in your Downloads folder: `www.tiktok.com_cookies.txt` or `www.instagram.com_cookies.txt`.

### YouTube

YouTube frequently rotates the cookies of open tabs, which quickly invalidates an export made from your usual session. The method recommended by yt-dlp uses a private browsing window:

1. Allow the extension in private browsing. In Chrome: `chrome://extensions`, the extension's **Details**, then turn on **Allow in Incognito**. In Firefox: `about:addons`, the extension, then **Run in Private Windows: Allow**.
2. Open a **new private/incognito window** and log in to YouTube with the account you want.
3. In that same tab, go to `https://www.youtube.com/robots.txt`. It must be the only tab in the private window.
4. Click the extension, format **Netscape**, then **Export**.
5. **Close the private window** right away, without logging out. The exported session is never opened in the browser again, so YouTube does not rotate it.

The file is named `www.youtube.com_cookies.txt`.

## 3. Add the account to the server

In the terminal, from the server folder. Under WSL, the Windows Downloads folder is at `/mnt/c/Users/<you>/Downloads`:

```bash
cd ~/social-video-mcp
uv run social-video-mcp --add-account tiktok main /mnt/c/Users/<you>/Downloads/www.tiktok.com_cookies.txt --delete-export
uv run social-video-mcp --add-account instagram personal /mnt/c/Users/<you>/Downloads/www.instagram.com_cookies.txt --delete-export
uv run social-video-mcp --add-account youtube shorts-channel /mnt/c/Users/<you>/Downloads/www.youtube.com_cookies.txt --delete-export
```

- The name (`main`, `personal`…) is up to you: it is the one you will give Claude afterwards ("with my personal account").
- The command checks that the file is in Netscape format, comes from the right site and contains a logged-in session.
- `--delete-export` removes the file from Downloads once it is stored. Keep this option: no copy should be left behind.

Then check:

```bash
uv run social-video-mcp --accounts
uv run social-video-mcp --test "<link to private content>" --account personal
```

## 4. Several accounts on the same platform

Make one export per account, with a different name each time.

1. Export and add the first account.
2. Move to the second account: open a **private/incognito window** (extension allowed in private browsing, see the YouTube section), log in to the second account, export, then close the window. You can also use another browser profile.
3. Add it under another name: `--add-account tiktok second …`.

Avoid logging out of the first account to log in to the second in the same window: **logging out revokes the session**, so the first account's file would stop working.

Then choose the account used when you do not name one:

```bash
uv run social-video-mcp --default-account tiktok main
```

## 5. When it stops working

| Message | Cause | What to do |
|---|---|---|
| "Not a cookie export in Netscape format" | Exported as JSON or "Header String" | Export again and choose **Netscape** |
| "Contains no TikTok / Instagram / YouTube cookies" | Exported from a tab of another site | Click the extension from a tab of the right site |
| "No session in this file" | You were not logged in when exporting | Log in, then export again |
| Private reads worked, then "empty response" or "requires being logged in" | The cookies expired, or you logged out of the site | Export again and run `--add-account` with the **same name**: the old file is replaced |
| YouTube refuses shortly after the export | Session rotated by a tab left open | Export again with the private window method |

## 6. Good practice

- **Revoke a leaked file**: log out of the site in the browser. The session in the file becomes unusable. Then export again.
- **Remove an account**: `uv run social-video-mcp --remove-account tiktok second`.
- **Where the files are stored**: `~/.config/social-video-mcp/accounts/<platform>/<name>.txt`, readable by your user only. The server never writes to them: it works on a throwaway copy.
- **Your own accounts only**, and reasonable use: chaining hundreds of reads with one account can get it rate limited by the platform.
