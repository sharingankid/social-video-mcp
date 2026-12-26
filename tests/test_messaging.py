"""Messaging: recipients, guardrails, cookies, and the drivers against local imitations of the sites."""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import anyio
import pytest
from conftest import make_settings
from fake_sites import FakeSites

from social_video_mcp.messaging import check_text, parse_recipient
from social_video_mcp.messaging.browser import playwright_cookies
from social_video_mcp.messaging.errors import MaybeSentError, NotSentError
from social_video_mcp.messaging.guard import MessageGuard, fingerprint
from social_video_mcp.messaging.recipients import Recipient

CHANNEL = "chrome" if shutil.which("google-chrome") else ""


# --------------------------------------------------------------------------- recipients and text


@pytest.mark.parametrize(
    ("platform", "to", "username", "thread"),
    [
        ("instagram", "@le_k314", "le_k314", None),
        ("instagram", "some.one", "some.one", None),
        ("instagram", "https://www.instagram.com/some.one/?hl=fr", "some.one", None),
        ("instagram", "instagram.com/some.one", "some.one", None),
        ("instagram", "https://www.instagram.com/direct/t/1234567890/", None, "https://www.instagram.com/direct/t/1234567890/"),
        ("tiktok", "@splint314", "splint314", None),
        ("tiktok", "https://www.tiktok.com/@splint314/video/123", "splint314", None),
        ("TikTok", "splint314", "splint314", None),
    ],
)
def test_parse_recipient(platform, to, username, thread):
    r = parse_recipient(platform, to)
    assert (r.username, r.thread_url) == (username, thread)


@pytest.mark.parametrize(
    ("platform", "to", "error"),
    [
        ("instagram", "", "Say who"),
        ("instagram", "@a, @b", "One recipient per message"),
        ("instagram", "alice bob", "One recipient per message"),
        ("tiktok", "a\nb", "One recipient per message"),
        ("instagram", "https://www.instagram.com/p/ABC123/", "profile link"),
        ("instagram", "https://www.tiktok.com/@x", "not an Instagram link"),
        ("tiktok", "https://www.tiktok.com/music/abc", "TikTok profile link"),
        ("youtube", "@someone", "Instagram and TikTok only"),
        ("tiktok", "@x", "not a valid"),
    ],
)
def test_parse_recipient_refuses(platform, to, error):
    with pytest.raises(NotSentError, match=error):
        parse_recipient(platform, to)


def test_recipient_keys_ignore_case():
    assert parse_recipient("instagram", "@Some.One").key == parse_recipient("instagram", "some.one").key
    assert parse_recipient("instagram", "https://instagram.com/direct/t/42/").label == "conversation 42"


def test_check_text():
    assert check_text("  hello\r\nthere ") == "hello\nthere"
    with pytest.raises(NotSentError, match="empty"):
        check_text("   ")
    with pytest.raises(NotSentError, match="too long"):
        check_text("x" * 1001)


# --------------------------------------------------------------------------- guardrails


class Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def _guard(tmp_path: Path, **overrides) -> tuple[MessageGuard, Clock]:
    clock = Clock()
    return MessageGuard(make_settings(tmp_path, **overrides), clock=clock), clock


def _to(name: str) -> Recipient:
    return parse_recipient("instagram", name)


def test_fingerprint_ignores_case_accents_and_punctuation():
    assert fingerprint("Salut, ça va ?") == fingerprint("salut ca va")
    assert fingerprint("Salut") != fingerprint("Salut toi")


def test_daily_limit_and_interval(tmp_path):
    guard, clock = _guard(tmp_path, messaging_daily_limit=2, messaging_min_interval=30)
    guard.check("instagram", "me", _to("a"), "hi a")
    guard.record("instagram", "me", _to("a"), "hi a", "sent")
    with pytest.raises(NotSentError, match="wait 30 s"):
        guard.check("instagram", "me", _to("b"), "hi b")
    clock.now += 31
    guard.check("instagram", "me", _to("b"), "hi b")
    guard.record("instagram", "me", _to("b"), "hi b", "unconfirmed")  # counts too
    clock.now += 60
    with pytest.raises(NotSentError, match="Daily limit reached: 2 messages"):
        guard.check("instagram", "me", _to("c"), "hi c")
    # Other account, other platform: separate counters. Failed sends do not count.
    guard.check("instagram", "other", _to("c"), "hi c")
    guard.check("tiktok", "me", Recipient("tiktok", username="cc"), "hi c")
    guard.record("instagram", "other", _to("c"), "hi c", "failed")
    assert guard.sent_today("instagram", "other") == 0
    clock.now += 24 * 3600
    guard.check("instagram", "me", _to("c"), "hi c")


def test_refuses_duplicate_and_bulk_text(tmp_path):
    guard, clock = _guard(tmp_path, messaging_min_interval=10)
    text = "Hey! Check out my new shop, link in bio"
    for name in ("a", "b", "c"):
        guard.check("instagram", "me", _to(name), text)
        guard.record("instagram", "me", _to(name), text, "sent")
        clock.now += 11
    with pytest.raises(NotSentError, match="bulk messaging"):
        guard.check("instagram", "me", _to("d"), text.upper())
    with pytest.raises(NotSentError, match="already sent to this person"):
        guard.check("instagram", "me", _to("c"), text)
    guard.check("instagram", "me", _to("d"), "Hey Dan, how was the trip?")  # a personal message is fine


def test_limits_count_all_accounts_together(tmp_path):
    guard, clock = _guard(tmp_path, messaging_daily_limit=5, messaging_total_limit=6, messaging_min_interval=30)
    for i in range(4):
        guard.check("instagram", "perso", _to(f"p{i}"), f"hello {i}")
        guard.record("instagram", "perso", _to(f"p{i}"), f"hello {i}", "sent")
        clock.now += 31
    # Right after a message from "perso", "pro" has to wait too.
    guard.check("instagram", "pro", _to("q0"), "salut 0")
    guard.record("instagram", "pro", _to("q0"), "salut 0", "sent")
    with pytest.raises(NotSentError, match="from any of your accounts"):
        guard.check("instagram", "perso", _to("p9"), "hello 9")
    clock.now += 31
    guard.record("instagram", "pro", _to("q1"), "salut 1", "sent")
    clock.now += 31
    assert guard.sent_today("instagram") == 6 and guard.sent_today("instagram", "pro") == 2
    with pytest.raises(NotSentError, match=r"all your accounts together: 6 messages .*\(limit 6"):
        guard.check("instagram", "third", _to("z"), "yo")
    guard.check("tiktok", "perso", Recipient("tiktok", username="zz"), "yo")  # another platform: its own total


def test_same_text_counts_across_accounts_and_platforms(tmp_path):
    guard, clock = _guard(tmp_path, messaging_min_interval=10)
    text = "Check out my new shop!"
    plan = [("instagram", "perso", _to("a")), ("instagram", "pro", _to("b")),
            ("tiktok", "perso", Recipient("tiktok", username="cc"))]
    for platform, account, to in plan:
        guard.check(platform, account, to, text)
        guard.record(platform, account, to, text, "sent")
        clock.now += 11
    with pytest.raises(NotSentError, match="3 other people today .*all your accounts and platforms"):
        guard.check("instagram", "third", _to("d"), text)
    with pytest.raises(NotSentError, match="already sent to this person"):
        guard.check("instagram", "pro", _to("a"), text)  # same person, another account


def test_log_never_contains_the_text(tmp_path):
    guard, _ = _guard(tmp_path)
    guard.record("instagram", "Me", _to("a"), "a very private sentence", "sent")
    content = guard.path.read_text()
    assert "private" not in content and '"account": "me"' in content
    assert oct(guard.path.stat().st_mode & 0o777) == "0o600"


def test_confirmation_codes(tmp_path):
    guard, clock = _guard(tmp_path)
    code = guard.issue_token("instagram", "me", _to("a"), "hello")
    assert len(code) == 6 and code.isdigit()
    assert not guard.redeem(code, "instagram", "me", _to("a"), "hello!")  # text changed
    assert not guard.redeem(code, "instagram", "me", _to("b"), "hello")  # recipient changed
    assert not guard.redeem(code, "instagram", "other", _to("a"), "hello")  # account changed
    assert not guard.redeem("000000" if code != "000000" else "111111", "instagram", "me", _to("a"), "hello")
    assert guard.redeem(code, "instagram", "me", _to("a"), "hello")
    assert not guard.redeem(code, "instagram", "me", _to("a"), "hello")  # single use
    code = guard.issue_token("instagram", "me", _to("a"), "hello")
    clock.now += 601
    assert not guard.redeem(code, "instagram", "me", _to("a"), "hello")  # expired


# --------------------------------------------------------------------------- cookies


def test_playwright_cookies(tmp_path):
    path = tmp_path / "cookies.txt"
    path.write_text(
        "# Netscape HTTP Cookie File\n"
        "#HttpOnly_.instagram.com\tTRUE\t/\tTRUE\t1900000000\tsessionid\tabc\n"
        ".instagram.com\tTRUE\t/\tTRUE\t0\tcsrftoken\tdef\n"
        ".instagram.com\tTRUE\t/\tTRUE\t1000\told\texpired\n"
        "www.instagram.com\tFALSE\t/\tFALSE\t1900000000\tig_nrcb\t1\n"
        ".facebook.com\tTRUE\t/\tTRUE\t1900000000\tc_user\tother-site\n"
        ".notinstagram.com\tTRUE\t/\tTRUE\t1900000000\tx\tlookalike\n"
        "garbage line\n"
    )
    cookies = {c["name"]: c for c in playwright_cookies(path, ("instagram.com",), now=1_800_000_000)}
    assert set(cookies) == {"sessionid", "csrftoken", "ig_nrcb"}
    assert cookies["sessionid"]["httpOnly"] and cookies["sessionid"]["secure"] and cookies["sessionid"]["expires"] == 1900000000
    assert "expires" not in cookies["csrftoken"] and not cookies["csrftoken"]["httpOnly"]
    assert cookies["ig_nrcb"]["domain"] == "www.instagram.com" and not cookies["ig_nrcb"]["secure"]


# --------------------------------------------------------------------------- drivers on local pages


@pytest.fixture(scope="module")
def sites():
    with FakeSites() as s:
        yield s


@pytest.fixture(scope="module")
def browser_ok(tmp_path_factory):
    from social_video_mcp.messaging.browser import browser_check

    settings = make_settings(tmp_path_factory.mktemp("b"), browser_channel=CHANNEL)
    try:
        anyio.run(browser_check, settings)
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no usable browser: {exc}")
    return True


def _deliver(tmp_path, sites, platform, to, text="hello", dry_run=False, timeout=5):
    from social_video_mcp.messaging.sender import deliver
    from social_video_mcp.messaging.sites import DRIVERS

    settings = make_settings(tmp_path, browser_channel=CHANNEL, browser_timeout=timeout)
    base = sites.instagram if platform == "instagram" else sites.tiktok
    driver = DRIVERS[platform](settings, base_url=base)
    recipient = parse_recipient(platform, to)
    return anyio.run(lambda: deliver(settings, recipient, text, [], dry_run=dry_run, driver=driver))


def test_instagram_sends_from_profile(tmp_path, sites, browser_ok):
    sites.sent.clear()
    outcome = _deliver(tmp_path, sites, "instagram", "@marie.d", "Salut Marie !\nTu as vu la vidéo ? 🙂")
    assert outcome.status == "sent"
    assert sites.sent == [("instagram", "thr_marie.d", "Salut Marie !\nTu as vu la vidéo ? 🙂")]
    assert any("/ig/marie.d/?hl=en" in v for v in sites.visits)


def test_instagram_thread_link_and_existing_history(tmp_path, sites, browser_ok):
    sites.sent.clear()
    sites.history[:] = ["ok"]  # the same text is already in the conversation
    try:
        outcome = _deliver(tmp_path, sites, "instagram", "https://www.instagram.com/direct/t/987654/", "ok")
    finally:
        sites.history.clear()
    assert outcome.status == "sent"
    assert sites.sent == [("instagram", "987654", "ok")]


def test_instagram_options_menu(tmp_path, sites, browser_ok):
    sites.sent.clear()
    assert _deliver(tmp_path, sites, "instagram", "optsonly").status == "sent"
    assert sites.sent == [("instagram", "thr_optsonly", "hello")]


def test_dry_run_sends_nothing(tmp_path, sites, browser_ok):
    sites.sent.clear()
    outcome = _deliver(tmp_path, sites, "instagram", "marie.d", dry_run=True)
    assert outcome.status == "ready" and "message box was found" in outcome.note
    outcome = _deliver(tmp_path, sites, "tiktok", "@lea_fit", dry_run=True)
    assert outcome.status == "ready"
    assert sites.sent == []


@pytest.mark.parametrize(
    ("platform", "to", "error"),
    [
        ("instagram", "expired", "logged out"),
        ("instagram", "ghost", "No Instagram account named @ghost"),
        ("instagram", "nomsg", 'No "Message" button'),
        ("tiktok", "expired", "logged out"),
        ("tiktok", "ghost", "No TikTok account named @ghost"),
        ("tiktok", "nomsg", 'No "Message" button'),
    ],
)
def test_not_sent_errors(tmp_path, sites, browser_ok, platform, to, error):
    sites.sent.clear()
    with pytest.raises(NotSentError, match=error) as info:
        _deliver(tmp_path, sites, platform, to, timeout=3)
    assert "Screenshot of the page" in str(info.value)
    assert sites.sent == []


def test_stuck_box_is_maybe_sent(tmp_path, sites, browser_ok):
    with pytest.raises(MaybeSentError, match="probably not sent"):
        _deliver(tmp_path, sites, "instagram", "https://www.instagram.com/direct/t/stuck/", timeout=3)


def test_silent_conversation_is_unconfirmed(tmp_path, sites, browser_ok):
    outcome = _deliver(tmp_path, sites, "instagram", "https://www.instagram.com/direct/t/silent/")
    assert outcome.status == "unconfirmed"


def test_tiktok_sends(tmp_path, sites, browser_ok):
    sites.sent.clear()
    outcome = _deliver(tmp_path, sites, "tiktok", "https://www.tiktok.com/@lea_fit", "Merci pour le tuto")
    assert outcome.status == "sent"
    assert sites.sent == [("tiktok", "lea_fit", "Merci pour le tuto")]


def test_missing_browser_gives_install_hint(tmp_path):
    from social_video_mcp.messaging.browser import browser_check

    settings = dataclasses.replace(make_settings(tmp_path), browser_channel="no-such-browser-channel")
    with pytest.raises(NotSentError, match="playwright install chromium"):
        anyio.run(browser_check, settings)


@pytest.mark.parametrize("platform", ["instagram", "tiktok"])
def test_check_session_opens_only_the_inbox(tmp_path, sites, browser_ok, platform):
    from social_video_mcp.messaging.sender import check_session
    from social_video_mcp.messaging.sites import DRIVERS

    settings = make_settings(tmp_path, browser_channel=CHANNEL, browser_timeout=5)
    base = sites.instagram if platform == "instagram" else sites.tiktok
    sites.visits.clear()
    outcome = anyio.run(lambda: check_session(settings, platform, [], driver=DRIVERS[platform](settings, base_url=base)))
    assert "messages page opens" in outcome.note
    pages = [v for v in sites.visits if v != "/favicon.ico"]
    assert len(pages) == 1 and ("/direct/inbox/" in pages[0] or "/messages?lang=en" in pages[0])
