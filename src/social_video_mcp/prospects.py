"""Prospect research on Instagram and TikTok: find accounts that fit a campaign, score them, and keep them in a
local list with their status and the message prepared for each one.

Nothing is ever sent from here. Claude writes a personal message for each prospect from what it reads on the
profile; the user reads it, edits it and sends it by hand. The list keeps only public, professional
information, forgets prospects that were never contacted after 90 days, and remembers "do not contact" forever
(the handle only).
"""

from __future__ import annotations

import difflib
import json
import logging
import os
import random
import re
import time
import unicodedata
import urllib.parse
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import gallery
from .config import Settings
from .profiles import Profile, ProfileError, get_profile, summarize

log = logging.getLogger("social_video_mcp.prospects")

STATUSES = ("new", "drafted", "contacted", "replied", "won", "lost", "do_not_contact")
SOURCES = {"instagram": ("hashtags", "seeds", "saved", "handles"), "tiktok": ("saved", "liked", "handles")}
MAX_FIND = 40  # profiles read in one search
NEVER_CONTACTED_DAYS = 90  # a prospect never contacted is forgotten after this
KEEP_DAYS = 3 * 365  # a contacted prospect is forgotten 3 years after the last change (CNIL guidance)
DAY = 86400
SIMILARITY_LIMIT = 0.75  # words in common, in order: a draft this close to another one is a template, not a message
_PRICE = re.compile(r"(?<![\d.,])(\d{2,4})(?:[.,]\d{2})?\s?(?:€|eur\b|euros?\b)", re.IGNORECASE)
_HANDLE = re.compile(r"[A-Za-z0-9._-]{1,40}")

BOOKING = {
    "fresha.com": "Fresha", "planity.com": "Planity", "treatwell.": "Treatwell", "kalendes.com": "Kalendes",
    "booksy.com": "Booksy", "setmore.com": "Setmore", "calendly.com": "Calendly", "simplybook": "SimplyBook",
    "vagaro.com": "Vagaro", "zenchef": "Zenchef", "salonkee": "Salonkee", "doctolib.fr": "Doctolib",
    "iarabeauty": "Iara", "iara.app": "Iara", "rdv360": "RDV360", "clicrdv": "ClicRDV", "agendize": "Agendize",
    "uala.": "Uala", "dikidi.": "Dikidi",
}
LINK_PAGES = {
    "linktr.ee": "Linktree", "beacons.ai": "Beacons", "linkin.bio": "Linkin.bio", "lnk.bio": "Lnk.bio",
    "taplink": "Taplink", "bio.link": "Bio.link", "campsite.bio": "Campsite", "msha.ke": "Milkshake",
    "linkbio": "link page", "solo.to": "Solo.to", "hoo.be": "Hoo.be", "bento.me": "Bento",
    "allmylinks": "AllMyLinks", "snipfeed": "Snipfeed", "linkr.bio": "Linkr", "flowcode": "Flowcode",
}
MESSAGING = {"wa.me": "WhatsApp", "whatsapp.com": "WhatsApp", "m.me": "Messenger", "t.me": "Telegram"}
SHORT_LINKS = ("bit.ly", "urls.fr", "tinyurl.com", "t.ly", "cutt.ly", "rb.gy", "shorturl.at", "is.gd", "ow.ly",
               "tiny.cc", "goo.gl", "s.id")  # where they lead is unknown: neither a website nor not one
SOCIAL = ("instagram.com", "tiktok.com", "facebook.com", "fb.com", "youtube.com", "youtu.be", "snapchat.com",
          "pinterest.", "x.com", "twitter.com", "threads.net")


class ProspectError(Exception):
    """Readable error, returned to the user as is."""


def mentions(folded_text: str, word: str) -> bool:
    """A niche word in an already folded text. Short words (nail, gel) must start a word, so that "angel" or
    "snail" do not count; longer ones may sit inside a hashtag or a handle (barbienails, ongleriedulac)."""
    w = fold(word)
    if not w:
        return False
    if len(w) <= 4:
        return re.search(r"(?<![a-z0-9])" + re.escape(w), folded_text) is not None
    return w in folded_text


def fold(text: str) -> str:
    """Lower case, no accents, single spaces: for matching cities, niches and names."""
    plain = unicodedata.normalize("NFKD", text or "")
    plain = "".join(c for c in plain if not unicodedata.combining(c)).casefold()
    return re.sub(r"\s+", " ", plain).strip()


# --------------------------------------------------------------------------- data


@dataclass
class Campaign:
    name: str
    platform: str  # "instagram" or "tiktok"
    city: str = ""
    keywords: list[str] = field(default_factory=list)  # niche words: "ongles", "nail", "prothésiste"…
    hashtags: list[str] = field(default_factory=list)  # Instagram discovery
    seeds: list[str] = field(default_factory=list)  # Instagram accounts whose followed accounts are explored
    min_followers: int = 200
    max_followers: int = 50_000
    max_inactive_days: int = 90
    offer: str = ""  # what you propose, your proof, your price range: the base of every message
    tone: str = "tu"  # "tu" or "vous"
    account: str | None = None  # saved account that reads (cookies)
    created_at: float = 0.0


@dataclass
class Prospect:
    platform: str
    handle: str
    campaign: str
    url: str
    source: str = ""
    name: str | None = None
    bio: str | None = None
    followers: int | None = None
    posts_total: int | None = None
    link: str | None = None
    link_kind: str = "none"  # none, booking, link_page, messaging, social, website
    link_label: str | None = None
    last_post: float | None = None
    per_week: float | None = None
    median_likes: float | None = None
    median_views: float | None = None
    prices: list[int] = field(default_factory=list)
    places: list[str] = field(default_factory=list)
    hashtags: list[str] = field(default_factory=list)
    best_post: str | None = None
    score: int = 0
    reasons: list[str] = field(default_factory=list)
    status: str = "new"
    draft: str | None = None
    notes: list[str] = field(default_factory=list)
    found_at: float = 0.0
    updated_at: float = 0.0
    contacted_at: float | None = None

    @property
    def key(self) -> str:
        return key_of(self.platform, self.handle)


def key_of(platform: str, handle: str) -> str:
    return f"{platform}:{handle.lstrip('@').casefold()}"


def _load(cls: type, data: dict[str, Any]) -> Any:
    known = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in known})


class ProspectStore:
    """prospects.json in the config folder: campaigns, prospects, and the do-not-contact list."""

    def __init__(self, settings: Settings, clock: Any = time.time) -> None:
        self.path = settings.config_dir / "prospects.json"
        self.clock = clock
        self.campaigns: dict[str, Campaign] = {}
        self.prospects: dict[str, Prospect] = {}
        self.do_not_contact: dict[str, float] = {}
        self.unreadable: dict[str, float] = {}  # private accounts: not read again for 90 days
        self.load()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.campaigns = {c["name"]: _load(Campaign, c) for c in data.get("campaigns", []) if c.get("name")}
        self.prospects = {}
        for item in data.get("prospects", []):
            prospect = _load(Prospect, item)
            self.prospects[prospect.key] = prospect
        self.do_not_contact = {k: float(v) for k, v in (data.get("do_not_contact") or {}).items()}
        self.unreadable = {k: float(v) for k, v in (data.get("unreadable") or {}).items()}
        self._prune()

    def save(self) -> None:
        data = {
            "campaigns": [asdict(c) for c in self.campaigns.values()],
            "prospects": [asdict(p) for p in self.prospects.values()],
            "do_not_contact": self.do_not_contact,
            "unreadable": self.unreadable,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    def _prune(self) -> None:
        now = self.clock()
        for key, p in list(self.prospects.items()):
            age = (now - (p.updated_at or p.found_at)) / DAY
            if (p.status in ("new", "drafted") and age > NEVER_CONTACTED_DAYS) or age > KEEP_DAYS:
                del self.prospects[key]
        self.unreadable = {k: t for k, t in self.unreadable.items() if (now - t) / DAY <= NEVER_CONTACTED_DAYS}

    # ------------------------------------------------------------------ campaigns

    def campaign(self, name: str) -> Campaign:
        wanted = fold(name)
        found = [c for c in self.campaigns.values() if fold(c.name) == wanted]
        found = found or [c for c in self.campaigns.values() if wanted and wanted in fold(c.name)]
        if len(found) == 1:
            return found[0]
        names = ", ".join(self.campaigns) or "none yet"
        if not found:
            raise ProspectError(f'No campaign named "{name}" (campaigns: {names}). Create it with prospect_campaign_save.')
        raise ProspectError(f'Several campaigns match "{name}": {", ".join(c.name for c in found)}.')

    def save_campaign(self, campaign: Campaign) -> Campaign:
        existing = next((c for c in self.campaigns.values() if fold(c.name) == fold(campaign.name)), None)
        if existing:
            campaign.created_at = existing.created_at
            del self.campaigns[existing.name]
        campaign.created_at = campaign.created_at or self.clock()
        self.campaigns[campaign.name] = campaign
        self.save()
        return campaign

    # ------------------------------------------------------------------ prospects

    def find(self, handle: str, platform: str | None = None) -> Prospect:
        handle = handle.strip().lstrip("@")
        if handle.startswith("http"):
            parts = [p for p in urllib.parse.urlsplit(handle).path.split("/") if p]
            handle = parts[0].lstrip("@") if parts else handle
        matches = [p for p in self.prospects.values()
                   if p.handle.casefold() == handle.casefold() and (platform is None or p.platform == platform)]
        if not matches:
            raise ProspectError(f"@{handle} is not in the prospect list.")
        if len(matches) > 1:
            raise ProspectError(f"@{handle} is in the list on several platforms: say which one.")
        return matches[0]

    def known(self, platform: str, handle: str) -> bool:
        key = key_of(platform, handle)
        return key in self.prospects or key in self.do_not_contact or key in self.unreadable

    def mark_unreadable(self, platform: str, handle: str) -> None:
        self.unreadable[key_of(platform, handle)] = self.clock()
        self.save()

    def upsert(self, prospect: Prospect) -> Prospect:
        now = self.clock()
        old = self.prospects.get(prospect.key)
        if old:  # keep what the user did with it
            prospect.status, prospect.draft, prospect.notes = old.status, old.draft, old.notes
            prospect.contacted_at, prospect.found_at = old.contacted_at, old.found_at
        prospect.found_at = prospect.found_at or now
        prospect.updated_at = now
        self.prospects[prospect.key] = prospect
        return prospect

    def save_draft(self, prospect: Prospect, text: str) -> None:
        body = (text or "").replace("\r\n", "\n").strip()
        if not body:
            raise ProspectError("The message is empty.")
        if len(body) > 1000:
            raise ProspectError(f"The message is too long ({len(body)} characters, 1000 at most).")
        if prospect.key in self.do_not_contact or prospect.status == "do_not_contact":
            raise ProspectError(f"@{prospect.handle} asked not to be contacted.")
        mine = _comparable(body, prospect)
        for other in self.prospects.values():
            if other.key == prospect.key or not other.draft:
                continue
            # Word by word, without difflib's "junk" heuristic: on long texts it ignores every frequent letter
            # and two near-identical messages would look different.
            ratio = difflib.SequenceMatcher(None, mine.split(), _comparable(other.draft, other).split(),
                                            autojunk=False).ratio()
            if ratio >= SIMILARITY_LIMIT:
                raise ProspectError(
                    f"This message is {ratio:.0%} the same as the one prepared for @{other.handle}: it reads like a "
                    "template. Write it for this person, from what you saw on their profile."
                )
        prospect.draft = body
        prospect.updated_at = self.clock()
        if prospect.status == "new":
            prospect.status = "drafted"
        self.save()

    def set_status(self, prospect: Prospect, status: str, note: str = "") -> None:
        if status not in STATUSES:
            raise ProspectError(f"Unknown status {status!r}: one of {', '.join(STATUSES)}.")
        now = self.clock()
        if status == "do_not_contact":
            self.do_not_contact[prospect.key] = now
            del self.prospects[prospect.key]  # nothing is kept but the handle, to never contact them again
            self.save()
            return
        prospect.status = status
        prospect.updated_at = now
        if status == "contacted" and not prospect.contacted_at:
            prospect.contacted_at = now
        if note.strip():
            prospect.notes.append(f"{time.strftime('%Y-%m-%d', time.localtime(now))}: {note.strip()[:300]}")
        self.save()

    def listing(self, campaign: str | None = None, status: str | None = None, min_score: int | None = None) -> list[Prospect]:
        items = [p for p in self.prospects.values()
                 if (campaign is None or fold(p.campaign) == fold(campaign))
                 and (status is None or p.status == status)
                 and (min_score is None or p.score >= min_score)]
        return sorted(items, key=lambda p: (-p.score, -(p.followers or 0)))


def _comparable(text: str, prospect: Prospect) -> str:
    """The text without the person's own names, so two messages that differ only by them still compare."""
    out = fold(text)
    for word in (prospect.handle, prospect.name or ""):
        for part in re.split(r"[\s|._-]+", fold(word)):
            if len(part) >= 3:
                out = out.replace(part, "")
    return re.sub(r"[\W_]+", " ", out).strip()


# --------------------------------------------------------------------------- discovery


@dataclass
class Candidate:
    handle: str
    source: str
    seen: int = 1
    hint: str = ""  # what the list already says about them (username, name): used to read the likeliest first


def pause_seconds() -> float:
    """A person scrolling, not a crawler. Test hook: SOCIAL_VIDEO_MCP__NO_PAUSE."""
    return 0.0 if os.environ.get("SOCIAL_VIDEO_MCP__NO_PAUSE") else random.uniform(2.0, 5.0)


def _pause() -> None:
    time.sleep(pause_seconds())


def discover(campaign: Campaign, source: str, cookies: Path | None, store: ProspectStore, limit: int,
             handles: list[str] | None = None, me: str | None = None) -> tuple[list[Candidate], list[str]]:
    """Accounts to look at, best first, without those already in the list or marked do-not-contact."""
    platform = campaign.platform
    if source not in SOURCES[platform]:
        raise ProspectError(f"On {platform.capitalize()}, prospects can be found from: {', '.join(SOURCES[platform])}.")
    found: dict[str, Candidate] = {}
    notes: list[str] = []
    skipped: list[str] = []

    def add(handle: Any, label: str, hint: str = "") -> None:
        name = str(handle or "").strip().lstrip("@")
        if not name or not _HANDLE.fullmatch(name) or (me and name.casefold() == me.casefold()):
            return
        if name.casefold() in found:
            found[name.casefold()].seen += 1
            return
        key = key_of(platform, name)
        if key in store.do_not_contact:
            skipped.append(name)
        elif source == "handles" or not store.known(platform, name):  # a list given by the user is read again
            found[name.casefold()] = Candidate(name, label, hint=f"{name} {hint}")

    def dump(url: str, options: dict[str, Any], extra: list[str] | None = None) -> list[gallery.Entry]:
        def attempt(cookiefile: str | None) -> tuple[list[gallery.Entry], list[str]]:
            return gallery.dump(url, cookiefile, options, timeout=240, extra=extra)
        try:
            entries, warnings = gallery.with_cookies(cookies, attempt, prefer_cookies=True)
        except gallery.Failed as exc:
            if "/explore/tags/" in url and ("404" in str(exc) or "not found" in str(exc).lower() or not str(exc).strip()):
                notes.append(f"{url}: Instagram no longer lists this hashtag's posts to gallery-dl (it answers 404). "
                             "Use the seeds source (accounts followed by a supplier, a school, or a prospect who "
                             "follows her peers), saved, or handles.")
            else:
                notes.append(f"{url}: {gallery.explain(exc, url).splitlines()[0]}")
            return []
        notes.extend(warnings[:2])
        return entries

    def post_authors(entries: list[gallery.Entry], label: str) -> None:
        for e in entries:
            if e.kind != "post":
                continue
            author = e.meta.get("author") if isinstance(e.meta.get("author"), dict) else {}
            add(e.meta.get("username") or author.get("uniqueId") or e.meta.get("user"), label,
                " ".join(str(x or "") for x in (e.meta.get("fullname"), author.get("nickname"), author.get("signature"),
                                                e.meta.get("description") or e.meta.get("desc"))))

    posts = max(limit * 2, 20)
    if source == "handles":
        for h in handles or []:
            h = h.strip().rstrip("/")
            if "/" in h:
                parts = [x for x in urllib.parse.urlsplit(h if "://" in h else "https://" + h).path.split("/") if x]
                h = parts[0] if parts else ""
            add(h, "your list")
    elif platform == "instagram" and source == "hashtags":
        if not campaign.hashtags:
            raise ProspectError("This campaign has no hashtags: add some with prospect_campaign_save.")
        for tag in campaign.hashtags:
            tag = tag.lstrip("#").strip()
            post_authors(dump(f"https://www.instagram.com/explore/tags/{urllib.parse.quote(tag)}/",
                              {"max-posts": posts}), f"#{tag}")
            _pause()
    elif platform == "instagram" and source == "seeds":
        if not campaign.seeds:
            raise ProspectError("This campaign has no seed accounts: add some with prospect_campaign_save.")
        for seed in campaign.seeds:
            seed = seed.lstrip("@").strip()
            for e in dump(f"https://www.instagram.com/{seed}/following/", {}, ["--child-range", "1-300"]):
                if e.kind == "link" and not e.meta.get("is_private"):
                    add(e.meta.get("username") or e.url.rstrip("/").split("/")[-1], f"followed by @{seed}",
                        str(e.meta.get("full_name") or ""))
            _pause()
    elif source in ("saved", "liked"):
        if not me:
            raise ProspectError("Say which of your accounts holds the saved posts (account).")
        if platform == "instagram":
            post_authors(dump(f"https://www.instagram.com/{me}/saved/", {"max-posts": posts}), "your saved posts")
        else:
            post_authors(dump(f"https://www.tiktok.com/@{me}/{source}",
                              {"tiktok-range": f"1-{posts}", "audio": False}), f"your {source} posts")
    if skipped:
        notes.append(f"{len(skipped)} account(s) skipped: they asked not to be contacted")
    words = [k for k in campaign.keywords + [campaign.city] if fold(k)]

    def likely(c: Candidate) -> tuple[int, int]:
        # Niche words or the city in their name first (a following list mixes friends, brands and peers).
        text = fold(c.hint.replace("_", " ").replace(".", " "))
        return (-sum(1 for w in words if mentions(text, w)), -c.seen)

    ranked = sorted(found.values(), key=likely)
    if not ranked and not notes:
        notes.append("nothing new: every account found is already in the list or marked do-not-contact")
    return ranked[:limit], notes


# --------------------------------------------------------------------------- qualifying


_BIO_DOMAIN = re.compile(r"(?<![@\w.])(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[^\s]*)?", re.IGNORECASE)


def classify_link(link: str | None, bio: str | None = None) -> tuple[str, str | None]:
    """What the link in bio is: a booking tool, a link page, a messaging link, or a website of their own.
    Social network links do not count; an e-mail address is never a website."""
    candidates = ([link] if link else []) + _BIO_DOMAIN.findall(bio or "")
    website = None
    for raw in candidates:
        url = raw.strip().lower()
        for table, kind in ((BOOKING, "booking"), (LINK_PAGES, "link_page"), (MESSAGING, "messaging")):
            for needle, label in table.items():
                if needle in url:
                    return kind, label
        host = urllib.parse.urlsplit(url if "://" in url else "https://" + url).hostname or ""
        if host.removeprefix("www.") in SHORT_LINKS:
            return "short_link", host.removeprefix("www.")
        if any(s in url for s in SOCIAL) or website:
            continue
        if "." in host and not host.endswith((".jpg", ".png")):
            website = host.removeprefix("www.")
    return ("website", website) if website else ("none", None)


def _prices(captions: list[str]) -> list[int]:
    values = sorted({int(m) for text in captions for m in _PRICE.findall(text or "") if 5 <= int(m) <= 5000})
    return values


def qualify(handle: str, campaign: Campaign, settings: Settings, cookies: Path | None, source: str = "",
            now: float | None = None) -> Prospect:
    """Reads the profile (a few recent posts) and scores how well it fits the campaign, with the reasons."""
    now = time.time() if now is None else now
    posts = 12 if campaign.platform == "instagram" else 6
    try:
        profile: Profile = get_profile(f"@{handle}", settings, posts, cookies, campaign.platform)
    except ProfileError as exc:
        raise ProspectError(f"@{handle}: {str(exc).splitlines()[0]}") from exc
    stats = summarize(profile, now=now)
    prospect = Prospect(platform=campaign.platform, handle=profile.handle or handle, campaign=campaign.name,
                        url=profile.url, source=source)
    prospect.name, prospect.bio = profile.name, profile.bio
    prospect.followers, prospect.posts_total = profile.followers, profile.posts_total
    prospect.link = profile.link
    prospect.link_kind, prospect.link_label = classify_link(profile.link, profile.bio)
    prospect.last_post = stats.get("last")
    prospect.per_week = stats.get("per_week")
    prospect.median_likes = (stats.get("likes") or {}).get("median")
    prospect.median_views = (stats.get("views") or {}).get("median")
    prospect.prices = _prices([p.caption for p in profile.posts])
    prospect.places = list(dict.fromkeys(p.location for p in profile.posts if getattr(p, "location", None)))[:5]
    prospect.hashtags = [t for t, _ in stats.get("hashtags", [])[:6]]
    top = stats.get("top") or []
    prospect.best_post = top[0].url if top else (profile.posts[0].url if profile.posts else None)
    prospect.score, prospect.reasons = score(prospect, profile, campaign, now)
    return prospect


def score(p: Prospect, profile: Profile, campaign: Campaign, now: float) -> tuple[int, list[str]]:
    points, why = 0, []
    if profile.private:
        return -10, ["private account: cannot be analyzed"]
    text = fold(" ".join([p.name or "", p.bio or "", p.handle, " ".join(p.places), " ".join(p.hashtags),
                          " ".join(post.caption for post in profile.posts[:12])]))
    if campaign.city:
        if fold(campaign.city) in text:
            points += 2
            why.append(f"+2 in {campaign.city}")
        else:
            points -= 3
            why.append(f"-3 nothing links it to {campaign.city}")
    hits = [k for k in campaign.keywords if mentions(text, k)]
    if campaign.keywords:
        if hits:
            points += min(2, len(hits))
            why.append(f"+{min(2, len(hits))} niche: {', '.join(hits[:3])}")
        else:
            points -= 5
            why.append("-5 none of the niche words: probably not in the niche")
    if p.link_kind == "website":
        points -= 2
        why.append(f"-2 already has a website ({p.link_label})")
    elif p.link_kind == "short_link":
        why.append(f"+0 shortened link ({p.link_label}): open it to see whether it is a website")
    else:
        points += 2
        why.append("+2 no website of their own" + (f" (link: {p.link_label})" if p.link_label else " (no link)"))
    if p.last_post:
        days = (now - p.last_post) / DAY
        if days <= 30:
            points += 1
            why.append("+1 posted in the last 30 days")
        elif days > max(180, 2 * campaign.max_inactive_days):
            points -= 4
            why.append(f"-4 no post for {days:.0f} days: probably no longer active")
        elif days > campaign.max_inactive_days:
            points -= 2
            why.append(f"-2 no post for {days:.0f} days")
    if p.followers is not None:
        if campaign.min_followers <= p.followers <= campaign.max_followers:
            points += 1
            why.append(f"+1 {p.followers} followers")
        elif p.followers < campaign.min_followers:
            points -= 1
            why.append(f"-1 small account ({p.followers} followers)")
        else:
            points -= 1
            why.append(f"-1 large account ({p.followers} followers), often already equipped")
    if p.prices:
        points += 1
        why.append(f"+1 shows prices ({p.prices[0]}–{p.prices[-1]} €)" if len(p.prices) > 1 else f"+1 shows a price ({p.prices[0]} €)")
    if p.followers and p.median_likes and 100 * p.median_likes / p.followers >= 2:
        points += 1
        why.append(f"+1 engaged audience ({100 * p.median_likes / p.followers:.1f}% likes per follower)")
    return points, why


# --------------------------------------------------------------------------- rendering


def day(ts: float | None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts)) if ts else "?"


def _n(value: float | None) -> str:
    if value is None:
        return "?"
    if value >= 10_000:
        return f"{value / 1000:.0f}k"
    if value >= 1000:
        return f"{value / 1000:.1f}k"
    return f"{value:.0f}"


def render_campaign(c: Campaign, store: ProspectStore | None = None) -> str:
    lines = [f"## Campaign: {c.name} ({c.platform.capitalize()})"]
    if c.city:
        lines.append(f"- City: {c.city}")
    if c.keywords:
        lines.append(f"- Niche words: {', '.join(c.keywords)}")
    if c.hashtags:
        lines.append(f"- Hashtags: {', '.join('#' + h.lstrip('#') for h in c.hashtags)}")
    if c.seeds:
        lines.append(f"- Seed accounts (their followed accounts are explored): {', '.join('@' + s.lstrip('@') for s in c.seeds)}")
    lines.append(f"- Followers: {c.min_followers}–{c.max_followers}; inactive after {c.max_inactive_days} days")
    lines.append(f"- Tone: {c.tone}" + (f"; reading account: {c.account}" if c.account else ""))
    lines.append(f"- Offer: {c.offer or '(not written yet: what you propose, your proof, your price range)'}")
    if store is not None:
        mine = store.listing(campaign=c.name)
        counts = {s: sum(1 for p in mine if p.status == s) for s in STATUSES}
        done = ", ".join(f"{n} {s}" for s, n in counts.items() if n)
        lines.append(f"- Prospects: {len(mine)}" + (f" ({done})" if done else ""))
    return "\n".join(lines)


def render_line(p: Prospect) -> str:
    facts = [f"{_n(p.followers)} followers"]
    if p.last_post:
        facts.append(f"last post {day(p.last_post)}")
    if p.link_kind != "none":
        facts.append(f"{p.link_kind.replace('_', ' ')}: {p.link_label}")
    else:
        facts.append("no link")
    if p.prices:
        facts.append(f"prices {p.prices[0]}–{p.prices[-1]} €" if len(p.prices) > 1 else f"price {p.prices[0]} €")
    draft = " — message ready" if p.draft and p.status == "drafted" else ""
    return f"- **@{p.handle}** ({p.platform}, score {p.score:+d}, {p.status}{draft}) — {', '.join(facts)} — {p.url}"


def render_prospect(p: Prospect, campaign: Campaign | None) -> str:
    lines = [f"# @{p.handle} — {p.platform.capitalize()} — score {p.score:+d} — {p.status}", f"- Profile: {p.url}"]
    if p.name:
        lines.append(f"- Name: {p.name}")
    if p.bio:
        lines.append(f"- Bio: {p.bio}")
    lines.append(f"- Followers: {_n(p.followers)}; posts: {_n(p.posts_total)}")
    if p.link:
        lines.append(f"- Link in bio: {p.link} ({p.link_kind.replace('_', ' ')}" + (f", {p.link_label})" if p.link_label else ")"))
    else:
        lines.append("- Link in bio: none" + (f" ({p.link_kind.replace('_', ' ')} in the bio: {p.link_label})" if p.link_label else ""))
    activity = [f"last post {day(p.last_post)}"]
    if p.per_week:
        activity.append(f"{p.per_week:.1f} posts a week")
    if p.median_likes is not None:
        activity.append(f"median {_n(p.median_likes)} likes")
    if p.median_views is not None:
        activity.append(f"median {_n(p.median_views)} views")
    lines.append(f"- Activity: {', '.join(activity)}")
    if p.prices:
        lines.append(f"- Prices seen in captions: {', '.join(f'{x} €' for x in p.prices[:8])}")
    if p.places:
        lines.append(f"- Places tagged: {', '.join(p.places)}")
    if p.hashtags:
        lines.append(f"- Hashtags: {', '.join('#' + t for t in p.hashtags)}")
    if p.best_post:
        lines.append(f"- Best recent post: {p.best_post}")
    lines.append(f"- Found: {day(p.found_at)} via {p.source or '?'} (campaign {p.campaign})")
    lines.append("- Why this score: " + "; ".join(p.reasons))
    if p.contacted_at:
        lines.append(f"- Contacted: {day(p.contacted_at)}")
    for note in p.notes:
        lines.append(f"- Note: {note}")
    if campaign is not None:
        lines += ["", f"Campaign offer: {campaign.offer or '(none written: ask the user what they propose)'}",
                  f"Tone: {'« tu »' if campaign.tone == 'tu' else '« vous »'}"]
    lines += ["", "## Prepared message", p.draft if p.draft else "(none yet)"]
    return "\n".join(lines)


def export(store: ProspectStore, folder: Path, campaign: str | None = None, status: str | None = None,
           now: float | None = None) -> tuple[Path, Path, int]:
    """A Markdown file to read and copy messages from, and a CSV for a spreadsheet (; separated, opens in Excel)."""
    items = store.listing(campaign=campaign, status=status)
    if not items:
        raise ProspectError("Nothing to export: no prospect matches.")
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d-%H%M", time.localtime(now))
    slug = re.sub(r"[^a-z0-9]+", "-", fold(campaign or "all")).strip("-") or "all"
    md_path, csv_path = folder / f"prospects-{slug}-{stamp}.md", folder / f"prospects-{slug}-{stamp}.csv"
    md = [f"# Prospects — {campaign or 'all campaigns'} — {time.strftime('%Y-%m-%d', time.localtime(now))}", "",
          ("Messages are drafts: read them, adjust them, send them yourself, one by one. "
           "When someone says no, mark them “do not contact”."), ""]
    for p in items:
        md += [f"## @{p.handle} ({p.platform}) — score {p.score:+d} — {p.status}", f"{p.url}", ""]
        md.append("Why: " + "; ".join(p.reasons))
        md.append("")
        if p.draft:
            md += ["Message:", "", *[f"> {line}" if line else ">" for line in p.draft.splitlines()], ""]
        if p.notes:
            md += [f"- {n}" for n in p.notes] + [""]
    md_path.write_text("\n".join(md), encoding="utf-8")
    header = ["platform", "handle", "profile", "name", "score", "status", "followers", "last_post", "link",
              "link_kind", "prices", "reasons", "message", "contacted", "notes"]
    rows = [header]
    for p in items:
        rows.append([p.platform, "@" + p.handle, p.url, p.name or "", str(p.score), p.status,
                     "" if p.followers is None else str(p.followers), day(p.last_post) if p.last_post else "",
                     p.link or "", p.link_kind, " ".join(str(x) for x in p.prices), " | ".join(p.reasons),
                     p.draft or "", day(p.contacted_at) if p.contacted_at else "", " | ".join(p.notes)])
    import csv
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f, delimiter=";").writerows(rows)
    return md_path, csv_path, len(items)
