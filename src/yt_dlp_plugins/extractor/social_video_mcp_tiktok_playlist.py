"""yt-dlp plugin shipped with social-video-mcp: TikTok creator playlists.

yt-dlp already reads collections (/@user/collection/Name-ID) but not the playlists a creator
pins on their profile (/@user/playlist/Name-ID). yt-dlp automatically loads any module placed
in the `yt_dlp_plugins.extractor` package and tries it before its built-in extractors.
"""

import itertools

from yt_dlp.extractor.tiktok import TikTokBaseIE, TikTokIE
from yt_dlp.utils import int_or_none, traverse_obj

__all__ = ["TikTokCreatorPlaylistIE"]


class TikTokCreatorPlaylistIE(TikTokBaseIE):
    IE_NAME = "tiktok:playlist"
    IE_DESC = "TikTok creator playlist (social-video-mcp plugin)"
    _VALID_URL = (
        r"https?://(?:www\.)?tiktok\.com/@(?P<user_id>[\w.-]+)/playlist/"
        r"(?P<title>[^/?#]+)-(?P<id>\d+)/?(?:[?#]|$)"
    )
    _API_URL = "https://www.tiktok.com/api/mix/item_list/"
    _PAGE_COUNT = 30
    _TESTS = []

    def _entries(self, mix_id):
        cursor = 0
        for page in itertools.count(1):
            response = self._download_json(
                self._API_URL, mix_id, f"Downloading playlist page {page}",
                query={"aid": "1988", "mixId": mix_id, "count": self._PAGE_COUNT, "cursor": cursor},
            )
            items = traverse_obj(response, ("itemList", lambda _, v: v["id"])) or []
            for video in items:
                video_id = video["id"]
                author = traverse_obj(video, ("author", ("uniqueId", "secUid", "id"), {str}, any)) or "_"
                webpage_url = self._create_url(author, video_id)
                yield self.url_result(
                    webpage_url, TikTokIE,
                    **self._parse_aweme_video_web(video, webpage_url, video_id, extract_flat=True),
                )
            if not items or not traverse_obj(response, "hasMore"):
                break
            next_cursor = int_or_none(traverse_obj(response, "cursor"))
            cursor = next_cursor if next_cursor and next_cursor > cursor else cursor + len(items)

    def _real_extract(self, url):
        mix_id, title, user_id = self._match_valid_url(url).group("id", "title", "user_id")
        return self.playlist_result(self._entries(mix_id), mix_id, f"{user_id}-{title}")
