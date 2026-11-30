from __future__ import annotations

import asyncio
import re
import subprocess
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

import edge_tts


@dataclass
class SynthesizedSceneAudio:
    scene_index: int
    chapter: str
    audio_path: Path
    duration_sec: float
    subtitle_chunks: list[tuple[float, float, str]]  # (rel_start, rel_end, text)


class TTSProvider(ABC):
    """抽象配音介面：預設使用免費 Edge TTS，日後可無痛替換為 ElevenLabs / OpenAI / Gemini TTS。"""

    @abstractmethod
    def synthesize_scene(
        self,
        text: str,
        output_audio_path: Path,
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

    def synthesize_scene(self, text: str, output_audio_path: Path) -> float:
        output_audio_path.parent.mkdir(parents=True, exist_ok=True)
        asyncio.run(self._save_async(text, output_audio_path))
        return probe_duration(output_audio_path)


def create_tts_provider(provider_name: str, voice: str, rate: str) -> TTSProvider:
    if provider_name == "edge":
        return EdgeTTSProvider(voice=voice, rate=rate)
    raise ValueError(
        f"尚未實作的 TTS_PROVIDER: {provider_name}。目前支援 'edge'，"
        "你可以在 src/tts.py 新增自訂 TTSProvider 子類。"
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
