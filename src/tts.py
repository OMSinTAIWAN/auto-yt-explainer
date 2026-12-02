from __future__ import annotations

import asyncio
import re
import subprocess
import time
import wave
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

import edge_tts
from google import genai
from google.genai import types


@dataclass
class SynthesizedSceneAudio:
    scene_index: int
    chapter: str
    audio_path: Path
    duration_sec: float
    subtitle_chunks: list[tuple[float, float, str]]  # (rel_start, rel_end, text)
    highlight_words: list[str] = field(default_factory=list)


class TTSProvider(ABC):
    """抽象配音介面：支援 Gemini 3.8 Flash TTS（含情緒導演指令）與免費 Edge TTS。"""

    @abstractmethod
    def synthesize_scene(
        self,
        text: str,
        output_audio_path: Path,
        delivery_style: str = "",
    ) -> float:
        """合成單段旁白音檔並回傳精確秒數。"""
        raise NotImplementedError


def probe_duration(media_path: Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(media_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return float(res.stdout.strip())


def split_chinese_subtitles(text: str, max_chars: int = 18) -> list[str]:
    """將中文旁白依標點與長度切分成適合單行顯示的字幕片段。"""
    clean = re.sub(r"\s+", " ", text).strip()
    if not clean:
        return []

    raw_parts = re.split(r"([，。！？；、：,.!?;:])", clean)
    sentences: list[str] = []
    buf = ""
    for part in raw_parts:
        if not part:
            continue
        if part in "，。！？；、：,.!?;:":
            if part in "！？!?":
                buf += part
            if buf.strip():
                sentences.append(buf.strip())
            buf = ""
        else:
            buf += part
    if buf.strip():
        sentences.append(buf.strip())

    chunks: list[str] = []
    for s in sentences:
        if len(s) <= max_chars:
            chunks.append(s)
        else:
            num_splits = (len(s) + max_chars - 1) // max_chars
            step = (len(s) + num_splits - 1) // num_splits
            for i in range(0, len(s), step):
                chunks.append(s[i : i + step].strip())

    return [c for c in chunks if c]


def build_proportional_subtitles(
    text: str,
    duration_sec: float,
    max_chars: int = 18,
) -> list[tuple[float, float, str]]:
    chunks = split_chinese_subtitles(text, max_chars=max_chars)
    if not chunks:
        return []
    total_weight = sum(max(len(c), 1) for c in chunks)
    cursor = 0.0
    result: list[tuple[float, float, str]] = []
    for idx, chunk in enumerate(chunks):
        weight = max(len(chunk), 1)
        seg_dur = (
            duration_sec - cursor
            if idx == len(chunks) - 1
            else duration_sec * (weight / total_weight)
        )
        start = cursor
        end = min(duration_sec, cursor + seg_dur)
        result.append((start, end, chunk))
        cursor = end
    return result


class EdgeTTSProvider(TTSProvider):
    def __init__(self, voice: str = "zh-TW-HsiaoChenNeural", rate: str = "+5%") -> None:
        self.voice = voice
        self.rate = rate

    async def _save_async(self, text: str, output_audio_path: Path) -> None:
        communicate = edge_tts.Communicate(text=text, voice=self.voice, rate=self.rate)
        await communicate.save(str(output_audio_path))

    def synthesize_scene(
        self,
        text: str,
        output_audio_path: Path,
        delivery_style: str = "",
    ) -> float:
        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        asyncio.run(self._save_async(text, output_audio_path))
        return probe_duration(output_audio_path)


class GeminiTTSProvider(TTSProvider):
    """
    使用 Gemini 3.8 Flash TTS（支援自然語言情緒導演指令與抑揚頓挫）。
    若單段重試仍失敗，會自動降級由 EdgeTTSProvider 補位，確保整支影片不會中斷。
    """

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.8-flash-tts",
        voice_name: str = "Kore",
        speed: float = 1.18,
        fallback_edge_voice: str = "zh-TW-HsiaoChenNeural",
        fallback_edge_rate: str = "+15%",
    ) -> None:
        # Gemini TTS 的 speech_config 需要使用 v1beta API 版本
        self.client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})
        self.model = model
        self.voice_name = voice_name
        self.speed = max(0.5, min(2.0, float(speed)))
        self.fallback = EdgeTTSProvider(voice=fallback_edge_voice, rate=fallback_edge_rate)

    @staticmethod
    def _extract_audio_bytes(response) -> tuple[bytes, str]:
        for candidate in getattr(response, "candidates", None) or []:
            content = getattr(candidate, "content", None)
            for part in getattr(content, "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                if inline and getattr(inline, "data", None):
                    return inline.data, (getattr(inline, "mime_type", "") or "")
        raise RuntimeError("Gemini TTS 回應中沒有包含音訊資料")

    @staticmethod
    def _convert_to_mp3(
        raw_audio_bytes: bytes,
        mime_type: str,
        output_mp3: Path,
        speed: float = 1.0,
    ) -> None:
        output_mp3.parent.mkdir(parents=True, exist_ok=True)
        is_mp3 = "audio/mpeg" in mime_type or "audio/mp3" in mime_type
        temp_in = output_mp3.with_suffix(".tmp.mp3" if is_mp3 else ".tmp.wav")

        if is_mp3:
            if abs(speed - 1.0) < 0.01:
                output_mp3.write_bytes(raw_audio_bytes)
                return
            temp_in.write_bytes(raw_audio_bytes)
        elif "audio/pcm" in mime_type or "audio/l16" in mime_type.lower() or not raw_audio_bytes.startswith(b"RIFF"):
            # 解析取樣率（預設 24000 Hz, 16-bit mono PCM）
            rate_match = re.search(r"rate=(\d+)", mime_type)
            sample_rate = int(rate_match.group(1)) if rate_match else 24000
            with wave.open(str(temp_in), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sample_rate)
                wf.writeframes(raw_audio_bytes)
        else:
            temp_in.write_bytes(raw_audio_bytes)

        ffmpeg_cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(temp_in),
        ]
        if abs(speed - 1.0) >= 0.01:
            # 使用不變調的 atempo 濾鏡加速語音，保持原聲線音高不失真
            ffmpeg_cmd.extend(["-af", f"atempo={speed:.3f}"])
        ffmpeg_cmd.extend(
            [
                "-ar",
                "44100",
                "-ac",
                "2",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "192k",
                str(output_mp3),
            ]
        )
        subprocess.run(ffmpeg_cmd, check=True)
        temp_in.unlink(missing_ok=True)

    def synthesize_scene(
        self,
        text: str,
        output_audio_path: Path,
        delivery_style: str = "",
    ) -> float:
        # Gemini 3.8 Flash TTS 會嚴格把 text 當成逐字朗讀稿，絕不可把指令混進 text！
        # 語氣風格必須透過 speech_metadata.style 傳遞；若 SDK/端點不支援則只傳純旁白 text。
        style = delivery_style.strip() or "natural, engaging storytelling tone"
        clean_text = text.strip()

        delays = [5, 10, 20]
        last_exc: Exception | None = None
        use_speech_config = True
        use_speech_metadata = True
        for attempt in range(1, 5):
            try:
                if use_speech_config:
                    cfg = types.GenerateContentConfig(
                        response_modalities=["AUDIO"],
                        speech_config=types.SpeechConfig(
                            voice_config=types.VoiceConfig(
                                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                                    voice_name=self.voice_name
                                )
                            )
                        ),
                    )
                else:
                    cfg = types.GenerateContentConfig(response_modalities=["AUDIO"])

                if use_speech_metadata:
                    request_contents = [
                        {
                            "role": "user",
                            "parts": [
                                {
                                    "text": clean_text,
                                    "speech_metadata": {"style": style},
                                }
                            ],
                        }
                    ]
                else:
                    request_contents = clean_text

                response = self.client.models.generate_content(
                    model=self.model,
                    contents=request_contents,
                    config=cfg,
                )
                audio_bytes, mime_type = self._extract_audio_bytes(response)
                self._convert_to_mp3(audio_bytes, mime_type, output_audio_path, speed=self.speed)
                return probe_duration(output_audio_path)
            except Exception as exc:
                last_exc = exc
                err_str = str(exc)
                if use_speech_metadata and any(
                    k in err_str
                    for k in ("speech_metadata", "Extra inputs", "validation error", "INVALID_ARGUMENT", "Unknown name")
                ):
                    print("[Warn] 目前 SDK/端點不支援 speech_metadata，改用純旁白文字重試...")
                    use_speech_metadata = False
                    continue
                if "speechConfig" in err_str and use_speech_config:
                    print("[Warn] 目前端點不接受 speechConfig，改用純 AUDIO 模式重試...")
                    use_speech_config = False
                    continue
                if attempt < 4:
                    wait_sec = delays[min(attempt - 1, len(delays) - 1)]
                    print(f"[Retry] Gemini TTS 合成暫時失敗（第 {attempt}/4 次），{wait_sec} 秒後重試：{exc}")
                    time.sleep(wait_sec)

        print(f"[Warn] Gemini TTS 多次失敗（{last_exc}），此段改由 Edge TTS 補位合成...")
        return self.fallback.synthesize_scene(clean_text, output_audio_path)


def create_tts_provider(
    provider_name: str,
    voice: str,
    rate: str,
    gemini_api_key: str = "",
    gemini_tts_model: str = "gemini-3.8-flash-tts",
    gemini_tts_voice: str = "Kore",
    gemini_tts_speed: float = 1.18,
) -> TTSProvider:
    if provider_name == "gemini":
        if not gemini_api_key:
            raise ValueError("使用 TTS_PROVIDER=gemini 需要設定 GEMINI_API_KEY")
        return GeminiTTSProvider(
            api_key=gemini_api_key,
            model=gemini_tts_model,
            voice_name=gemini_tts_voice,
            speed=gemini_tts_speed,
            fallback_edge_voice=voice,
            fallback_edge_rate=rate,
        )
    if provider_name == "edge":
        return EdgeTTSProvider(voice=voice, rate=rate)
    raise ValueError(
        f"尚未實作的 TTS_PROVIDER: {provider_name}。目前支援 'gemini' 與 'edge'。"
    )


def format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours = ms_total // 3_600_000
    minutes = (ms_total % 3_600_000) // 60_000
    secs = (ms_total % 60_000) // 1000
    ms = ms_total % 1000
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def format_chapter_time(seconds: float) -> str:
    total_sec = max(0, int(seconds))
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def format_ass_time(seconds: float) -> str:
    cs_total = max(0, int(round(seconds * 100)))
    hours = cs_total // 360_000
    minutes = (cs_total % 360_000) // 6_000
    secs = (cs_total % 6_000) // 100
    cs = cs_total % 100
    return f"{hours}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _apply_ass_highlights(text: str, highlight_words: list[str]) -> str:
    # 跳脫 ASS 特殊大括號
    escaped = text.replace("{", r"\{").replace("}", r"\}")
    # 依字數由長到短取代，避免短詞先截斷長詞
    words = sorted({w.strip() for w in highlight_words if w and w.strip()}, key=len, reverse=True)
    for w in words:
        if w in escaped:
            # ASS 顏色格式為 &HBBGGRR&：&H335BFF& 為亮暖橘紅 (#FF5B33)
            escaped = escaped.replace(w, f"{{\\c&H335BFF&\\b1}}{w}{{\\r}}")
    return escaped


def write_master_ass_and_chapters(
    scene_audios: list[SynthesizedSceneAudio],
    ass_path: Path,
) -> list[tuple[str, str]]:
    """
    合併所有分鏡字幕成 1920x1080 高畫質 ASS 檔（支援重點關鍵字橘紅高亮），
    並回傳 YouTube 章節列表 [(timestamp, chapter_name), ...]。
    """
    header = """[Script Info]
Title: Auto YouTube Explainer Subtitles
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Noto Sans CJK TC,64,&H00FFFFFF,&H000000FF,&H0014161A,&H96000000,-1,0,0,0,100,100,1,0,1,4.5,2.5,2,90,90,66,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    chapters: list[tuple[str, str]] = []
    last_chapter: str | None = None
    offset = 0.0

    for scene in scene_audios:
        if scene.chapter and scene.chapter != last_chapter:
            chapters.append((format_chapter_time(offset), scene.chapter))
            last_chapter = scene.chapter

        for rel_start, rel_end, text in scene.subtitle_chunks:
            abs_start = offset + rel_start
            abs_end = offset + rel_end
            if abs_end - abs_start < 0.05:
                continue
            styled_text = _apply_ass_highlights(text, scene.highlight_words)
            events.append(
                f"Dialogue: 0,{format_ass_time(abs_start)},{format_ass_time(abs_end)},Default,,0,0,0,,{styled_text}"
            )

        offset += scene.duration_sec

    ass_path.parent.mkdir(parents=True, exist_ok=True)
    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return chapters


def write_master_srt_and_chapters(
    scene_audios: list[SynthesizedSceneAudio],
    srt_path: Path,
) -> list[tuple[str, str]]:
    """
    合併所有分鏡字幕成單一 SRT 檔，並回傳 YouTube 章節列表 [(timestamp, chapter_name), ...]。
    """
    srt_lines: list[str] = []
    chapters: list[tuple[str, str]] = []
    last_chapter: str | None = None
    offset = 0.0
    sub_idx = 1

    for scene in scene_audios:
        if scene.chapter and scene.chapter != last_chapter:
            chapters.append((format_chapter_time(offset), scene.chapter))
            last_chapter = scene.chapter

        for rel_start, rel_end, text in scene.subtitle_chunks:
            abs_start = offset + rel_start
            abs_end = offset + rel_end
            if abs_end - abs_start < 0.05:
                continue
            srt_lines.append(str(sub_idx))
            srt_lines.append(f"{format_srt_time(abs_start)} --> {format_srt_time(abs_end)}")
            srt_lines.append(text)
            srt_lines.append("")
            sub_idx += 1

        offset += scene.duration_sec

    srt_path.parent.mkdir(parents=True, exist_ok=True)
    srt_path.write_text("\n".join(srt_lines), encoding="utf-8")
    return chapters
