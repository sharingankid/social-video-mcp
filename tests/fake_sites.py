"""Local imitations of the Instagram and TikTok pages the messaging drivers use (no network).

Special usernames: ghost (does not exist), expired (logged out), nomsg (no Message button),
optsonly (Instagram: "Send message" hidden in the Options menu).
Special Instagram conversations: stuck (Enter does nothing), silent (box empties, message never shows).
Every message "sent" is kept in FakeSites.sent as (platform, conversation, text).
"""

from __future__ import annotations

import html
import http.server
import threading
import urllib.parse

_CHAT_JS = """
<script>
const box = document.getElementById('box');
const log = document.getElementById('log');
const mode = document.body.dataset.mode;
function send() {
  const text = box.innerText.replace(/\\n$/, '');
  if (!text.trim() || mode === 'stuck') return;
  box.innerHTML = '';
  if (mode === 'silent') return;
  const item = document.createElement('div');
  item.className = 'msg';
  item.innerText = text;
  log.appendChild(item);
  fetch('/__sent', {method: 'POST', body: JSON.stringify({platform: document.body.dataset.platform,
        thread: document.body.dataset.thread, text: text})});
}
box.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); }
});
const sendButton = document.getElementById('send');
if (sendButton) sendButton.addEventListener('click', send);
</script>
"""


def _page(body: str, attrs: str = "") -> bytes:
    return f"<!doctype html><html><head><meta charset='utf-8'></head><body {attrs}>{body}</body></html>".encode()


class _Handler(http.server.BaseHTTPRequestHandler):
    sites: FakeSites

    def log_message(self, *args) -> None:  # quiet
        pass

    def _send(self, body: bytes, status: int = 200, location: str | None = None) -> None:
        self.send_response(status)
        if location:
            self.send_header("Location", location)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        import json

        length = int(self.headers.get("Content-Length", 0))
        data = json.loads(self.rfile.read(length) or b"{}")
        self.sites.sent.append((data.get("platform"), data.get("thread"), data.get("text")))
        self._send(b"ok")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlsplit(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        query = urllib.parse.parse_qs(parsed.query)
        self.sites.visits.append(self.path)
        if parsed.path.startswith("/ig/"):
            return self._instagram(parts[1:])
        if parsed.path.startswith("/tt/"):
            return self._tiktok(parts[1:], query)
        self._send(_page("not found"), 404)

    # --------------------------------------------------------------- Instagram

    def _instagram(self, parts: list[str]) -> None:
        if parts[:2] == ["accounts", "login"]:
            return self._send(_page('<form><input name="username"><input name="password" type="password"></form>'))
        if parts[:2] == ["direct", "inbox"]:
            return self._send(_page("<main><h1>Messages</h1></main>"))
        if len(parts) >= 3 and parts[:2] == ["direct", "t"]:
            thread = html.escape(parts[2])
            history = "".join(f"<div class='msg'>{html.escape(t)}</div>" for t in self.sites.history)
            body = (
                "<div role='dialog'><h2>Turn on Notifications</h2><button>Not Now</button></div>"
                f"<main><div id='log'>{history}</div>"
                "<div id='box' role='textbox' contenteditable='true' aria-label='Message'></div></main>"
            )
            js_close = "<script>document.querySelector('[role=dialog] button').onclick=e=>e.target.parentNode.remove()</script>"
            return self._send(
                _page(body + js_close + _CHAT_JS, f"data-platform='instagram' data-thread='{thread}' data-mode='{thread}'")
            )
        if len(parts) == 1:
            user = parts[0]
            if user == "expired":
                return self._send(b"", 302, "/ig/accounts/login/")
            if user == "ghost":
                return self._send(_page("<h2>Sorry, this page isn't available.</h2>"))
            follow = "<div role='button' tabindex='0'>Follow</div>"
            if user == "nomsg":
                return self._send(_page(f"<header><h2>{user}</h2>{follow}</header>"))
            go = f"location.href='/ig/direct/t/thr_{user}/'"
            if user == "optsonly":
                body = (
                    f"<header><h2>{user}</h2>{follow}<div role='button' aria-label='Options' "
                    "onclick=\"document.getElementById('menu').hidden=false\">…</div></header>"
                    f"<div id='menu' hidden><button onclick=\"{go}\">Send message</button></div>"
                )
                return self._send(_page(body))
            return self._send(
                _page(f"<header><h2>{user}</h2>{follow}<div role='button' tabindex='0' onclick=\"{go}\">Message</div></header>")
            )
        self._send(_page("?"), 404)

    # --------------------------------------------------------------- TikTok

    def _tiktok(self, parts: list[str], query: dict) -> None:
        if parts == ["messages"] and "u" not in query:
            return self._send(_page("<main><h1>Messages</h1></main>"))
        if parts == ["messages"]:
            user = html.escape(query.get("u", ["?"])[0])
            body = (
                "<main><div id='log'></div><div data-e2e='message-input-area'>"
                "<div id='box' class='public-DraftEditor-content' contenteditable='true' role='textbox'></div></div>"
                "<div id='send' data-e2e='message-send'>➤</div></main>"
            )
            return self._send(_page(body + _CHAT_JS, f"data-platform='tiktok' data-thread='{user}' data-mode='normal'"))
        if len(parts) == 1 and parts[0].startswith("@"):
            user = parts[0][1:]
            login = "<button data-e2e='top-login-button'>Log in</button>"
            if user == "expired":
                return self._send(_page(f"<header>{login}</header><h2>{user}</h2>"))
            if user == "ghost":
                return self._send(_page("<p>Couldn't find this account</p>"))
            follow = "<button data-e2e='follow-button'>Follow</button>"
            if user == "nomsg":
                return self._send(_page(f"<h2>{user}</h2>{follow}"))
            go = f"location.href='/tt/messages?u={user}'"
            return self._send(_page(f"<h2>{user}</h2>{follow}<button data-e2e='message-button' onclick=\"{go}\">Message</button>"))
        self._send(_page("?"), 404)


class FakeSites:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.visits: list[str] = []
        self.history: list[str] = []
        handler = type("Handler", (_Handler,), {"sites": self})
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def root(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def instagram(self) -> str:
        return self.root + "/ig"

    @property
    def tiktok(self) -> str:
        return self.root + "/tt"

    def __enter__(self) -> FakeSites:
        self.thread.start()
        return self

    def __exit__(self, *exc) -> None:
        self.server.shutdown()
        self.server.server_close()
