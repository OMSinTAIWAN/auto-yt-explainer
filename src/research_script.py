from __future__ import annotations

import os
import time

from google import genai
from google.genai import types
from pydantic import BaseModel, Field


def _discover_fallback_models(client: genai.Client, primary_model: str) -> list[str]:
    candidates = [primary_model]
    try:
        discovered: list[str] = []
        for m in client.models.list():
            name = (getattr(m, "name", "") or "").replace("models/", "")
            actions = getattr(m, "supported_actions", None) or []
            if not name or name == primary_model:
                continue
            low = name.lower()
            if "flash" not in low:
                continue
            if any(skip in low for skip in ("image", "tts", "audio", "live", "embedding", "computer", "robotics")):
                continue
            if actions and "generateContent" not in actions:
                continue
            discovered.append(name)
        # 優先把較不擁擠的 lite 版本與新版 flash 放前面
        discovered.sort(key=lambda n: (0 if "lite" in n.lower() else 1, n), reverse=False)
        for name in discovered:
            if name not in candidates:
                candidates.append(name)
    except Exception as exc:
        print(f"[Warn] 無法自動列舉備援模型：{exc}")
    return candidates


def _generate_with_retry(
    client: genai.Client,
    model: str,
    contents: str,
    config: types.GenerateContentConfig,
    max_attempts_per_model: int = 2,
):
    candidate_models = _discover_fallback_models(client, model)
    last_exc: Exception | None = None

    for candidate in candidate_models:
        for attempt in range(1, max_attempts_per_model + 1):
            try:
                resp = client.models.generate_content(
                    model=candidate,
                    contents=contents,
                    config=config,
                )
                if candidate != model:
                    print(f"[Info] 已自動切換至備援模型：{candidate}")
                return resp
            except Exception as exc:
                last_exc = exc
                msg = str(exc)
                is_transient = any(
                    k in msg
                    for k in ("503", "UNAVAILABLE", "500", "overloaded", "disconnected", "RemoteProtocolError")
                )
                is_switchable = is_transient or any(k in msg for k in ("404", "429", "NOT_FOUND", "RESOURCE_EXHAUSTED"))
                if is_transient and attempt < max_attempts_per_model:
                    print(f"[Retry] {candidate} 暫時忙碌（第 {attempt}/{max_attempts_per_model} 次），8 秒後重試...")
                    time.sleep(8)
                    continue
                if is_switchable:
                    print(f"[Switch] {candidate} 無法使用（{type(exc).__name__}），嘗試下一個可用模型...")
                    break
                raise

    raise last_exc  # type: ignore[misc]


class Scene(BaseModel):
    chapter: str = Field(description="此片段所屬的章節名稱（繁體中文，用於 YouTube 章節時間軸）")
    narration: str = Field(description="自然流暢的台灣繁體中文口語旁白，約 45～75 字（約 10～15 秒）")
    delivery_style: str = Field(
        default="自然流暢、語調有抑揚頓挫的說書口吻",
        description="給語音模型的語氣與情緒導演指令（繁體中文短句，例如「開頭壓低聲音製造懸念，在轉折處停頓」或「語氣轉為興奮清晰，強調重點數據」）",
    )
    broll_keywords: list[str] = Field(
        description="2 到 3 組簡短具體的英文 Pixabay 影片搜尋關鍵字（每組 1～3 個字，例如 'laptop coding'、'city night'、'server room'），避免抽象長句"
    )


class VideoStoryboard(BaseModel):
    video_title: str = Field(description="吸引人的 YouTube 影片標題（繁體中文）")
    video_description: str = Field(description="簡明扼要的影片簡介與核心重點摘要（繁體中文，2～4 段）")
    tags: list[str] = Field(description="5 到 10 個相關標籤")
    scenes: list[Scene] = Field(description="依序排列的分鏡列表")


def research_and_generate_storyboard(
    topic_title: str,
    topic_notes: str,
    gemini_api_key: str,
    gemini_model: str,
    target_duration_minutes: int = 7,
    test_mode: bool = False,
    enable_google_search: bool = True,
) -> tuple[str, VideoStoryboard]:
    """
    兩階段生成：
    1. 使用 Google Search Grounding 進行即時聯網研究，整理扎實的資料筆記。
    2. 依據研究筆記生成結構化分鏡 JSON（旁白 + 英文 Pixabay 關鍵字 + 章節）。
    """
    client = genai.Client(api_key=gemini_api_key)

    # 階段 1：聯網深度研究
    research_prompt = f"""你是一位專業的深度知識型 YouTube 內容研究員。
請針對以下主題進行最新網路資料搜尋與整理，產出一份結構清晰、有具體數據、案例與觀點的深度研究筆記（繁體中文）：

主題：{topic_title}
補充重點：{topic_notes or '無特別限制，請涵蓋背景、現況、關鍵案例、深入洞察與實用結論'}

要求：
1. 優先引用近期最新趨勢、具體數字或知名案例，避免空泛說教。
2. 拆分成 4～6 個有邏輯脈絡的章節大綱。
3. 風格像高品質的科普/科技/財經深度解說頻道。
"""
    use_search = enable_google_search
    if use_search:
        try:
            research_resp = _generate_with_retry(
                client=client,
                model=gemini_model,
                contents=research_prompt,
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                    temperature=0.4,
                ),
            )
        except Exception as exc:
            print(f"[Warn] Google Search Grounding 呼叫失敗（{exc}），自動降級為一般模式研究...")
            research_resp = _generate_with_retry(
                client=client,
                model=gemini_model,
                contents=research_prompt,
                config=types.GenerateContentConfig(temperature=0.4),
            )
    else:
        research_resp = _generate_with_retry(
            client=client,
            model=gemini_model,
            contents=research_prompt,
            config=types.GenerateContentConfig(temperature=0.4),
        )
    research_notes = research_resp.text or ""

    # 階段 2：轉化為分鏡腳本 JSON
    if test_mode:
        target_scenes_desc = "4 到 5 個分鏡（總長約 45～60 秒的快速測試版）"
        total_chars_desc = "約 200～280 字"
    else:
        approx_scenes = max(20, target_duration_minutes * 5)
        approx_chars = target_duration_minutes * 260
        target_scenes_desc = f"約 {approx_scenes - 5} 到 {approx_scenes + 5} 個分鏡（目標總時長約 {target_duration_minutes} 分鐘）"
        total_chars_desc = f"約 {approx_chars - 200}～{approx_chars + 200} 字"

    storyboard_prompt = f"""請將以下研究筆記改寫成一支 YouTube 實拍 B-roll 解說影片的完整分鏡稿（台灣繁體中文口語）。

【主題】{topic_title}
【目標規格】
- 分鏡數量：{target_scenes_desc}
- 總旁白字數：{total_chars_desc}
- 每個分鏡（Scene）旁白約 45～75 字（念起來約 10～15 秒），語氣自然有節奏，適合台灣觀眾聽感，不要出現「大家好歡迎收看」這類冗長寒暄，開頭 15 秒直接用懸念或核心問題抓住注意力。
- 相同章節的連續分鏡請使用完全一致的 `chapter` 名稱（共 4～6 個章節，開頭章節可叫「開場」或具象主題名）。
- 每個分鏡的 `broll_keywords` 必須是 **簡短具體的英文視覺詞（1～3 個單字）**，適合在 Pixabay 免費影片庫搜尋（例如 `laptop coding`、`city night`、`laboratory scientist`、`solar panels`），不要寫超過 3 個字的長句，也不要寫 `efficiency`、`concept` 這類搜不到畫面的抽象詞。
- 旁白中不要包含任何舞台指示、括號備註或 Markdown 符號（例如 **粗體**），只留要被唸出來的純文字。

【研究筆記】
{research_notes}
"""

    storyboard_resp = _generate_with_retry(
        client=client,
        model=gemini_model,
        contents=storyboard_prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=VideoStoryboard,
            temperature=0.6,
        ),
    )

    storyboard = VideoStoryboard.model_validate_json(storyboard_resp.text)
    return research_notes, storyboard
