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
            if any(skip in low for skip in ("image", "tts", "audio", "live", "embedding", "computer", "robotics", "banana")):
                continue
            if actions and "generateContent" not in actions:
                continue
            discovered.append(name)
        discovered.sort(key=lambda n: (0 if "lite" in n.lower() else 1, n))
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


class CalloutBadge(BaseModel):
    text: str = Field(description="簡短精準的重點數據或來源標註（繁體中文，8～18 字，例如 '玻璃佔比 74.2%' 或 'IEA 2025 報告'）")
    tone: str = Field(description="'cream'（米白：客觀規格/來源）或 'gold'（暖黃：核心數字/結論）")


class ChartBar(BaseModel):
    label: str = Field(description="長條圖項目名稱（繁體中文，2～8 字）")
    value: float = Field(description="數值大小（正數，用於決定長條比例）")
    display_value: str = Field(description="顯示在長條旁的數值文字（例如 '74.2%' 或 '120 萬'）")
    highlight: bool = Field(description="是否將此長條以暖橘紅標示為重點")


class ChartSpec(BaseModel):
    title: str = Field(description="數據圖表主標題（繁體中文，6～16 字）")
    subtitle: str = Field(description="副標題或單位說明（繁體中文，可留空）")
    source: str = Field(description="右下角資料來源標註（例如 '資料來源：環境部 2025'）")
    bars: list[ChartBar] = Field(description="2 到 5 筆可供比較的長條數據")


class Scene(BaseModel):
    chapter: str = Field(description="此片段所屬的簡短章節標題（繁體中文，6～14 字，會常駐顯示於畫面左上角膠囊）")
    narration: str = Field(description="溫和科普說書風的台灣繁體中文口語旁白，約 75～110 字（念起來約 18～24 秒）")
    delivery_style: str = Field(
        description="簡短英文語氣風格詞，供 Gemini TTS speech_metadata 使用（例如 'warm, curious storytelling tone, steady pace'）"
    )
    visual_type: str = Field(
        description="'illustration'（紐約客雜誌風 AI 編輯插畫）或 'chart'（程式繪製的數據比較長條圖卡）"
    )
    image_prompt: str = Field(
        description="英文概念插畫場景描述（純場景與視覺隱喻、無文字、無固定角色，例如 'a serene modern study desk with a glowing hourglass beside stacked books and a subtle city skyline outside the window'）"
    )
    chart: ChartSpec | None = Field(
        default=None,
        description="當 visual_type == 'chart' 時必填的數據比較長條圖規格；若為 'illustration' 則填 null",
    )
    badges: list[CalloutBadge] = Field(
        default_factory=list,
        description="0 到 2 個要浮現在畫面上的重點數據或來源膠囊卡（避免過多遮擋畫面）",
    )
    highlight_words: list[str] = Field(
        default_factory=list,
        description="1 到 3 個『完全出現在 narration 中』的關鍵數字或詞彙，字幕渲染時會自動變色為橘紅色高亮",
    )


class VideoStoryboard(BaseModel):
    video_title: str = Field(description="吸引人的 YouTube 影片標題（繁體中文）")
    hook_line_1: str = Field(description="開場 0:00 置中大標題第一行（白色，4～10 字，例如 '我們以為的真相'）")
    hook_line_2: str = Field(description="開場 0:00 置中大標題第二行（橘紅色對比，4～10 字，例如 '其實早就被改寫？'）")
    video_description: str = Field(description="簡明扼要的影片簡介與核心重點摘要（繁體中文，2～4 段）")
    tags: list[str] = Field(description="5 到 10 個相關標籤")
    scenes: list[Scene] = Field(description="依序排列的分鏡列表")


def research_and_generate_storyboard(
    topic_title: str,
    topic_notes: str,
    gemini_api_key: str,
    gemini_model: str,
    target_duration_minutes: int = 10,
    test_mode: bool = False,
    enable_google_search: bool | None = None,
) -> tuple[str, VideoStoryboard]:
    """
    兩階段生成：
    1. 聯網研究（預設開啟 Google Search Grounding），整理具備具體數據、歷史脈絡與案例的研究筆記。
    2. 生成「溫和科普說書風」v2 結構化分鏡 JSON（編輯插畫提示詞 + 數據圖表 + 膠囊卡 + 字幕高亮詞）。
    """
    client = genai.Client(api_key=gemini_api_key)

    research_prompt = f"""你是一位專業的深度知識型 YouTube 內容研究員（風格類似《經濟學人》或高品質科普說書頻道）。
請針對以下主題進行最新網路資料搜尋與整理，產出一份結構清晰、有具體數據、歷史故事、生活比喻與獨到洞察的深度研究筆記（繁體中文）：

主題：{topic_title}
補充重點：{topic_notes or '無特別限制，請涵蓋背景故事、關鍵數據比較、常見迷思與實用啟發'}

要求：
1. 盡量蒐集至少 3～4 組可量化比較的具體數據與資料來源年份（之後會畫成影片裡的數據長條圖）。
2. 規劃成 6～8 個節奏緊湊、標題吸睛的短章節大綱（每章約 45～65 秒）。
3. 找出 2～3 個生動的生活化比喻或歷史小故事，讓複雜概念一聽就懂。
"""
    if enable_google_search is None:
        use_search = os.getenv("ENABLE_GOOGLE_SEARCH", "true").strip().lower() == "true"
    else:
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

    if test_mode:
        target_scenes_desc = "3 到 4 個分鏡（其中 1 個分鏡請設為 visual_type='chart' 展示數據長條圖，其餘為 'illustration'，總長約 60～80 秒）"
        total_chars_desc = "約 280～360 字"
        chapter_desc = "2 個章節"
    else:
        approx_scenes = max(20, int(target_duration_minutes * 3.0))
        # 搭配 1.18x 語速，每分鐘約需 310 字繁體中文旁白
        approx_chars = target_duration_minutes * 310
        chart_min = max(3, target_duration_minutes // 3)
        chart_max = max(5, target_duration_minutes // 2)
        target_scenes_desc = (
            f"約 {approx_scenes - 2} 到 {approx_scenes + 2} 個分鏡（目標總時長約 {target_duration_minutes} 分鐘；"
            f"其中 {chart_min} 到 {chart_max} 個數據比較分鏡設為 visual_type='chart'，其餘設為 'illustration'）"
        )
        total_chars_desc = f"約 {approx_chars - 250}～{approx_chars + 250} 字"
        chapter_desc = "7 到 9 個短章節（每章約 3～4 個分鏡，章節名簡短犀利或帶問號）"

    storyboard_prompt = f"""請將以下研究筆記改寫成一支「溫和科普說書風」的雜誌級 YouTube 解說影片分鏡稿（台灣繁體中文口語）。

【主題】{topic_title}
【目標規格】
- 分鏡數量：{target_scenes_desc}
- 總旁白字數：{total_chars_desc}
- 章節規劃：{chapter_desc}；同一章節的連續分鏡 `chapter` 名稱請完全一致。
- **說書文筆要求**：
  1. 語氣溫和、有好奇心、像在咖啡廳跟聰明朋友娓娓道來，善用生活比喻與歷史小故事。
  2. 開頭前兩句直接丟出引人入勝的現象或反直覺問題，絕對不要寫「大家好歡迎收看」。
  3. **嚴禁 AI 味連接詞**（禁用「首先、其次、再者、總而言之、綜上所述、值得注意的是」），改用自然口語轉折（例如「不過有趣的是」、「換個角度想」、「把時間倒回十年前」）。
  4. 每個分鏡旁白約 75～110 字（念起來約 18～24 秒），純口語文字，不要包含舞台指示、括號備註或 Markdown 符號。
- **視覺設計要求（紐約客／經濟學人雜誌編輯插畫風）**：
  1. `visual_type='illustration'` 時，`image_prompt` 請用英文描繪**具象、有隱喻感、構圖乾淨的純場景**（不要指定任何文字出現在圖中，也不要出現固定卡通吉祥物）。
  2. `visual_type='chart'` 時，務必填寫完整的 `chart` 物件（2～5 筆有意義的數值比較，並將最關鍵的 1 筆設 `highlight=true`）。
  3. `badges`：約一半的分鏡可放 1～2 個精準的數據或來源膠囊（`cream` 放來源/客觀規格，`gold` 放重點結論）；不需要每段都塞滿。
  4. `highlight_words`：每段挑 1～3 個「**完全一字不差出現在 narration 裡**」的重點數字或關鍵詞，讓字幕自動標成橘紅色。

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
            temperature=0.65,
        ),
    )

    storyboard = VideoStoryboard.model_validate_json(storyboard_resp.text)
    return research_notes, storyboard
