"""Stand-in for gallery-dl in the tests: same command line, same outputs, no network.

Fields follow gallery-dl's real Instagram and TikTok extractors. Every call is appended to the file
named by FAKE_GDL_LOG (one JSON line: the arguments), so tests can check cookies and options.

Instagram needs cookies (like the real site); TikTok does not.
  instagram.com/p/<code>/           carousel: 2 photos + 1 video ("VID…" codes: a single video)
  instagram.com/<user>/posts/       6 posts (one pinned), respects -o max-posts
  instagram.com/<user>/info/        the profile
  tiktok.com/@<user>/photo/<id>     photo post with 2 images
  tiktok.com/@<user>/posts          6 posts (videos and photo posts), respects -o tiktok-range
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

BASE_TS = 1_796_000_000  # 2026-11-28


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
