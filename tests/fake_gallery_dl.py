"""Stand-in for gallery-dl in the tests: same command line, same outputs, no network.

Fields follow gallery-dl's real Instagram and TikTok extractors. Every call is appended to the file
named by FAKE_GDL_LOG (one JSON line: the arguments), so tests can check cookies and options.

Instagram needs cookies (like the real site); TikTok does not.
  instagram.com/p/<code>/           carousel: 2 photos + 1 video ("VID…" codes: a single video)
  instagram.com/<user>/posts/       6 posts (one pinned), respects -o max-posts
  instagram.com/<user>/info/        the profile
  tiktok.com/@<user>/photo/<id>     photo post with 2 images
  tiktok.com/@<user>/posts          6 posts (videos and photo posts), respects -o tiktok-range

Prospect research (users listed in PROSPECTS have their own bio, link, followers and captions, dated
from the real clock so that "posted recently" stays true):
  instagram.com/explore/tags/<tag>/ posts of nails_lu (twice), nails_ines, beauty_big, nails_private, devoratechfr
                                    ("closedtag": 404, like Instagram since late 2026)
  instagram.com/<seed>/following/   Queue messages: nails_lea, nails_lu, private_person (private), nails_dnc
  instagram.com/<user>/saved/       posts of nails_sara and cooking_guy
  tiktok.com/@<user>/saved|liked    posts of tt_nails_a (twice), tt_nails_b and the user
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE_TS = 1_796_000_000  # 2026-11-28
NOW = int(__import__("time").time())

# handle: (name, bio, link, followers, private, captions)
PROSPECTS = {
    "nails_lu": ("Lu Nails 💅", "Prothésiste ongulaire à Toulouse — Gel X, semi-permanent. RDV via le lien",
                 "https://www.fresha.com/a/lu-nails-toulouse", 3290, False,
                 ["Gel X naturel ✨ 55€", "Remplissage 45€ — Toulouse Jean Jaurès", "Nail art pastel"]),
    "nails_ines": ("Inès Ongles", "Onglerie Toulouse, sur rendez-vous", "https://ines-ongles.fr", 1800, False,
                   ["Pose américaine", "Ongles en gel Toulouse"]),
    "nails_lea": ("Léa", "Nail artist 📍Toulouse | contact: lea@gmail.com", None, 650, False,
                  ["Baby boomer", "Chrome nails 40 €"]),
    "nails_sara": ("Sara Nails", "Ongles & cils — Blagnac / Toulouse", "https://linktr.ee/saranails", 900, False,
                   ["Promo de rentrée", "Gel 50€"]),
    "beauty_big": ("Beauty Big Store", "Le plus grand magasin beauté de Paris", "https://beautybig.com", 250_000,
                   False, ["Nouvelle collection", "Soldes"]),
    "cooking_guy": ("Chef Tom", "Recettes faciles, Lyon", None, 5000, False, ["Gratin", "Quiche"]),
    "nails_private": ("Private", "", None, 300, True, []),
    "nails_dnc": ("DNC Nails", "Ongles Toulouse", None, 700, False, ["Gel 50€"]),
    "tt_nails_a": ("Nails A", "Nail art Toulouse 💅 résa en DM", None, 4200, False, ["Gel X tuto #nails #toulouse"]),
    "tt_nails_b": ("Nails B", "Ongles Montpellier", "https://nails-b.fr", 1500, False, ["Avant/après #ongles"]),
}


def ig_prospect_post(user: str, n: int) -> dict:
    caption = PROSPECTS[user][5][n % len(PROSPECTS[user][5])] if PROSPECTS[user][5] else ""
    ts = NOW - (n * 5 + 2) * 86400
    return {"category": "instagram", "subcategory": "post", "post_id": 5000 + n, "post_shortcode": f"{user[:6]}{n}",
            "likes": 120 - n * 10, "comment_count": 4, "description": caption, "tags": [], "pinned": False,
            "username": user, "fullname": PROSPECTS[user][0], "date": date(ts), "post_date": date(ts), "count": 1,
            "location_name": "Toulouse" if "Toulouse" in PROSPECTS[user][1] and n == 0 else None}


def tt_prospect_item(user: str, n: int, ident: int) -> dict:
    name, bio, link, followers, _, captions = PROSPECTS[user]
    item = tt_item(str(ident), user, n, photo=False)
    item["desc"] = captions[n % len(captions)]
    item["createTime"] = str(NOW - (n * 4 + 1) * 86400)
    item["author"] = {"uniqueId": user, "nickname": name, "signature": bio, "verified": False,
                      **({"bioLink": {"link": link}} if link else {})}
    item["authorStats"] = {"followerCount": followers, "followingCount": 80, "heartCount": 20000, "videoCount": 60}
    item["stats"] = {"playCount": 3000 - n * 100, "diggCount": 150 - n * 5, "commentCount": 5, "shareCount": 1,
                     "collectCount": 9}
    return item


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


def make_image(path: Path, color: str) -> None:
    ffmpeg("-f", "lavfi", "-i", f"color=c={color}:s=360x480", "-frames:v", "1", str(path))


def make_video(path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:d=2", "-f", "lavfi", "-i", "sine=f=440:d=2",
           "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path))


def date(ts: int) -> str:
    import datetime as dt

    return dt.datetime.fromtimestamp(ts, tz=dt.UTC).strftime("%Y-%m-%d %H:%M:%S")


# --------------------------------------------------------------------------- Instagram


def ig_post(code: str, user: str = "creator.ig", n: int = 0) -> tuple[dict, list[dict]]:
    single_video = code.startswith("VID")
    count = 1 if single_video else (3 if n % 3 == 0 else 1)
    post = {
        "category": "instagram", "subcategory": "post", "post_id": 1000 + n, "post_shortcode": code,
        "likes": 5000 - n * 300 + (9000 if n == 2 else 0), "description": f"Post {n} about #growth and #{'ai' if n % 2 else 'tips'}",
        "tags": ["growth", "ai" if n % 2 else "tips"], "pinned": n == 0, "username": user, "fullname": "Creator IG",
        "owner_id": 42, "date": date(BASE_TS - n * 2 * 86400), "post_date": date(BASE_TS - n * 2 * 86400),
        "count": count, "location_name": "Toulouse" if n == 1 else None,
    }
    files = []
    for num in range(1, count + 1):
        video = single_video or num == 3
        files.append({**post, "num": num, "media_id": 9000 + num, "shortcode": f"{code}{num}",
                      "display_url": f"https://cdn.example/{code}_{num}.jpg",
                      "video_url": f"https://cdn.example/{code}_{num}.mp4" if video else None,
                      "width": 360, "height": 480, "extension": "mp4" if video else "jpg",
                      "filename": f"{code}_{num}"})
    return post, files


def ig_user(user: str) -> dict:
    """Shape of the real REST answer: gallery-dl's count_* stay at 0 and "category" is its own."""
    return {"category": "instagram", "subcategory": "info", "username": user, "full_name": "Creator IG",
            "biography": "Growth tips every week", "is_verified": True, "is_private": False,
            "category_name": "Digital creator", "external_url": "https://example.com",
            "count_followed": 0, "count_follow": 0, "count_media": 0,
            "follower_count": 120_000, "following_count": 300, "media_count": 410}


# --------------------------------------------------------------------------- TikTok


def tt_item(ident: str, user: str = "creator", n: int = 0, photo: bool = True) -> dict:
    item = {
        "category": "tiktok", "subcategory": "post", "id": ident, "desc": f"Tip {n} #ecom #{'carrousel' if photo else 'video'}",
        "createTime": str(BASE_TS - n * 86400 - 3600 * (n % 3)), "date": date(BASE_TS - n * 86400),
        "author": {"uniqueId": user, "nickname": "The Creator", "signature": "E-commerce tips 🛒", "verified": False},
        "authorStats": {"followerCount": 250_000, "followingCount": 12, "heartCount": 4_000_000, "videoCount": 180},
        "stats": {"playCount": 100_000 + (n == 1) * 900_000 - n * 1000, "diggCount": 8000 - n * 100,
                  "commentCount": 120, "shareCount": 40 + n, "collectCount": 300},
        "music": {"title": "original sound", "authorName": user},
        "textExtra": [{"hashtagName": "ecom"}, {"hashtagName": "carrousel" if photo else "video"}],
        "user": user, "post_type": "image" if photo else "video",
    }
    if photo:
        item["imagePost"] = {"images": [{"imageWidth": 360, "imageHeight": 480}] * 2}
    else:
        item["video"] = {"duration": 20 + n, "width": 576, "height": 1024}
    return item


# --------------------------------------------------------------------------- command line


def main(argv: list[str]) -> int:
    log = os.environ.get("FAKE_GDL_LOG")
    if log:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(argv) + "\n")
    if "--version" in argv:
        print("1.32.99-fake")
        return 0
    url = argv[-1]
    options = dict(a.split("=", 1) for a in (argv[i + 1] for i, x in enumerate(argv) if x == "-o"))
    cookies = "--cookies" in argv
    dest = Path(argv[argv.index("-D") + 1]) if "-D" in argv else None
    max_files = int(argv[argv.index("--range") + 1].split("-")[1]) if "--range" in argv else 99

    if "instagram.com" in url and not cookies:
        print("[instagram][error] HttpError: 'Redirect to login page'", file=sys.stderr)
        return 4

    messages: list = []
    files: list[tuple[str, dict]] = []
    if m := re.search(r"instagram\.com/(?:[\w.]+/)?p/([\w-]+)", url):
        post, items = ig_post(m.group(1))  # n=0: a 3-item carousel, or one video for "VID…" codes
        messages.append([2, post])
        for f in items:
            messages.append([3, f["video_url"] or f["display_url"], f])
            files.append((f["extension"], f))
    elif (m := re.search(r"instagram\.com/explore/tags/([^/]+)", url)) and m.group(1) == "closedtag":
        print("[instagram][error] HttpError: '404 Not Found' for "
              "'https://www.instagram.com/api/v1/tags/closedtag/sections/'", file=sys.stderr)
        return 4
    elif m := re.search(r"instagram\.com/explore/tags/([^/]+)", url):
        authors = ["nails_lu", "nails_ines", "nails_lu", "beauty_big", "nails_private", "devoratechfr"]
        for n, user in enumerate(authors[: int(options.get("max-posts", 50))]):
            post = ig_prospect_post(user, n) if user in PROSPECTS else ig_post(f"OWN{n}", user, n)[0]
            messages.append([2, {**post, "tag": m.group(1)}])
            messages.append([3, f"https://cdn.example/{user}{n}.jpg", {**post, "num": 1}])
    elif m := re.search(r"instagram\.com/([\w.]+)/following", url):
        for user in ("nails_lea", "nails_lu", "private_person", "nails_dnc"):
            messages.append([6, f"https://www.instagram.com/{user}",
                             {"username": user, "full_name": user.title(), "is_private": user == "private_person"}])
    elif m := re.search(r"instagram\.com/([\w.]+)/saved", url):
        for n, user in enumerate(("nails_sara", "cooking_guy")):
            messages.append([2, ig_prospect_post(user, n)])
    elif m := re.search(r"tiktok\.com/@([\w.-]+)/(?:saved|liked)", url):
        for n, user in enumerate(("tt_nails_a", "tt_nails_b", "tt_nails_a", m.group(1))):
            if user in PROSPECTS:
                messages.append([2, tt_prospect_item(user, n, 7500000000000000000 + n)])
            else:
                messages.append([2, tt_item(str(7500000000000000000 + n), user, n, photo=False)])
    elif (m := re.search(r"instagram\.com/([\w.]+)/info", url)) and m.group(1) in PROSPECTS:
        name, bio, link, followers, private, _ = PROSPECTS[m.group(1)]
        messages.append([2, {**ig_user(m.group(1)), "full_name": name, "biography": bio, "external_url": link,
                             "follower_count": followers, "media_count": 72, "following_count": 400,
                             "is_private": private, "is_verified": False, "category_name": None}])
    elif (m := re.search(r"instagram\.com/([\w.]+)/posts", url)) and m.group(1) in PROSPECTS:
        if PROSPECTS[m.group(1)][4]:
            print("[instagram][error] This account is private", file=sys.stderr)
            return 4
        for n in range(min(4, int(options.get("max-posts", 50)))):
            post = ig_prospect_post(m.group(1), n)
            messages += [[2, post], [3, f"https://cdn.example/{post['post_shortcode']}.jpg", {**post, "num": 1}]]
    elif (m := re.search(r"tiktok\.com/@([\w.-]+)/posts", url)) and m.group(1) in PROSPECTS:
        for n in range(3):
            messages.append([2, tt_prospect_item(m.group(1), n, 7600000000000000000 + n)])
    elif m := re.search(r"instagram\.com/([\w.]+)/info", url):
        messages.append([2, ig_user(m.group(1))])
    elif m := re.search(r"instagram\.com/([\w.]+)/posts", url):
        limit = int(options.get("max-posts", 50))
        for n in range(min(6, limit)):
            post, items = ig_post(f"CODE{n}", m.group(1), n)
            messages.append([2, post])
            messages += [[3, f["video_url"] or f["display_url"], f] for f in items]
    elif m := re.search(r"tiktok\.com/@([\w.-]+)/photo/(\d+)", url):
        item = tt_item(m.group(2), m.group(1), max(0, int(m.group(2)) - 7400000000000000000) % 50, photo=True)
        messages.append([2, item])
        for num in (1, 2):
            f = {**item, "num": num, "type": "image", "width": 360, "height": 480, "extension": "jpeg",
                 "filename": f"{m.group(2)}_{num}"}
            messages.append([3, f"https://p16.example/{m.group(2)}_{num}.jpeg", f])
            files.append(("jpeg", f))
    elif m := re.search(r"tiktok\.com/@([\w.-]+)/posts", url):
        low, high = (int(x) for x in options.get("tiktok-range", "1-50").split("-"))
        for n in range(low - 1, min(6, high)):
            item = tt_item(str(7400000000000000000 + n), m.group(1), n, photo=n % 2 == 1)
            messages.append([2, item])
    else:
        print(f"[error] Unsupported URL '{url}'", file=sys.stderr)
        return 64

    if dest is None:  # -j
        print(json.dumps(messages, indent=2))
        return 0
    dest.mkdir(parents=True, exist_ok=True)
    colors = ["red", "green", "blue", "yellow"]
    for i, (ext, meta) in enumerate(files[:max_files]):
        name = f"{int(meta['num']):02d}-{meta['filename'][:40]}.{ext}"
        path = dest / name
        if ext == "mp4":
            make_video(path)
        else:
            make_image(path, colors[i % len(colors)])
        (dest / (name + ".json")).write_text(json.dumps(meta, indent=4), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
