from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

PIXABAY_VIDEO_SEARCH_URL = "https://pixabay.com/api/videos/"
FALLBACK_KEYWORDS = [
    "city night",
    "technology abstract",
    "office laptop",
    "nature aerial",
    "futuristic light",
]


class PixabayBrollFetcher:
    def __init__(self, api_key: str) -> None:
        self.api_key = api_key
        self.used_video_ids: set[int] = set()
        self.session = requests.Session()

    def _search(self, query: str, per_page: int = 15) -> list[dict[str, Any]]:
        resp = self.session.get(
            PIXABAY_VIDEO_SEARCH_URL,
            params={
                "key": self.api_key,
                "q": query[:100],
                "video_type": "all",
                "safesearch": "true",
                "per_page": per_page,
            },
            timeout=25,
        )
        resp.raise_for_status()
        return resp.json().get("hits", [])

    @staticmethod
    def _pick_best_file(videos_obj: dict[str, Any]) -> str | None:
        """
        Pixabay 回傳 large / medium / small / tiny 四種規格。
        優先挑選橫式且解析度最接近 1080p 的影片。
        """
        candidates: list[dict[str, Any]] = []
        for quality in ("large", "medium", "small", "tiny"):
            info = videos_obj.get(quality)
            if isinstance(info, dict) and info.get("url"):
                candidates.append(info)

        if not candidates:
            return None

        def score(item: dict[str, Any]) -> tuple[int, int]:
            w = int(item.get("width") or 0)
            h = int(item.get("height") or 0)
            is_landscape = 0 if w >= h else 1
            dist_from_1080p = abs(w - 1920)
            return (is_landscape, dist_from_1080p)

        candidates.sort(key=score)
        return str(candidates[0]["url"])

    def fetch_clip_for_scene(
        self,
        keywords: list[str],
        output_path: Path,
        min_duration: int = 4,
    ) -> Path:
        candidates = list(keywords) + FALLBACK_KEYWORDS
        chosen_link: str | None = None
        chosen_id: int | None = None

        for kw in candidates:
            q = kw.strip()
            if not q:
                continue
            try:
                hits = self._search(q)
            except requests.RequestException:
                continue

            # 第一輪：避開已用過的影片且秒數足夠
            for v in hits:
                vid = int(v["id"])
                if vid in self.used_video_ids:
                    continue
                if int(v.get("duration") or 0) < min_duration:
                    continue
                link = self._pick_best_file(v.get("videos", {}))
                if link:
                    chosen_link = link
                    chosen_id = vid
                    break

            # 第二輪：放寬秒數限制
            if not chosen_link:
                for v in hits:
                    vid = int(v["id"])
                    if vid in self.used_video_ids:
                        continue
                    link = self._pick_best_file(v.get("videos", {}))
                    if link:
                        chosen_link = link
                        chosen_id = vid
                        break

            if chosen_link:
                break

        if not chosen_link:
            raise RuntimeError(f"無法從 Pixabay 取得任何影片素材，嘗試關鍵字：{candidates}")

        if chosen_id is not None:
            self.used_video_ids.add(chosen_id)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with self.session.get(chosen_link, stream=True, timeout=60) as r:
            r.raise_for_status()
            with output_path.open("wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if chunk:
                        f.write(chunk)
        return output_path
