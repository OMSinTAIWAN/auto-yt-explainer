from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml
from google import genai
from google.genai import types
from pydantic import BaseModel, Field


class GeneratedTopic(BaseModel):
    title: str = Field(description="吸引人且具深度的繁體中文影片主題")
    notes: str = Field(description="切入角度與研究重點")


def load_topics_data(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"fallback_interests": [], "queue": []}
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    data.setdefault("fallback_interests", [])
    data.setdefault("queue", [])
    return data


def save_topics_data(path: Path, data: dict[str, Any]) -> None:
    with path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)


def pick_next_topic(
    path: Path,
    gemini_api_key: str,
    gemini_model: str,
) -> tuple[int, dict[str, Any]]:
    """
    挑選 topics.yaml 中第一個 status == 'pending' 的主題。
    若清單已空，則用 Gemini + Google Search 依 fallback_interests 自動發想一題並加入清單。
    """
    data = load_topics_data(path)
    queue: list[dict[str, Any]] = data["queue"]

    for idx, item in enumerate(queue):
        if item.get("status", "pending") == "pending":
            return idx, item

    interests = data.get("fallback_interests") or ["科技趨勢與深度知識"]
    done_titles = [item.get("title", "") for item in queue if item.get("title")]

    client = genai.Client(api_key=gemini_api_key)

    search_prompt = (
        f"請根據以下興趣領域，搜尋近期最值得製作 7 分鐘深度解說影片的 1 個最新話題：\n"
        f"興趣領域：{', '.join(interests)}\n"
        f"請避開已經做過的主題：{', '.join(done_titles) if done_titles else '無'}\n"
        f"請用繁體中文回覆推薦主題與切入角度。"
    )
    search_resp = client.models.generate_content(
        model=gemini_model,
        contents=search_prompt,
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
        ),
    )

    struct_resp = client.models.generate_content(
        model=gemini_model,
        contents=f"請將以下選題建議整理成精準的繁體中文主題標題與重點備註：\n\n{search_resp.text}",
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=GeneratedTopic,
        ),
    )
    generated = GeneratedTopic.model_validate_json(struct_resp.text)

    new_item = {
        "title": generated.title,
        "notes": generated.notes,
        "status": "pending",
        "auto_generated": True,
    }
    queue.append(new_item)
    save_topics_data(path, data)
    return len(queue) - 1, new_item


def mark_topic_done(
    path: Path,
    topic_index: int,
    video_url: str | None = None,
) -> None:
    data = load_topics_data(path)
    queue: list[dict[str, Any]] = data["queue"]
    if 0 <= topic_index < len(queue):
        queue[topic_index]["status"] = "done"
        queue[topic_index]["published_at"] = datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
        if video_url:
            queue[topic_index]["published_url"] = video_url
        save_topics_data(path, data)
