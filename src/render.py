from __future__ import annotations

import subprocess
from pathlib import Path


def _run_ffmpeg(args: list[str]) -> None:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    subprocess.run(cmd, check=True)


def normalize_broll_segment(
    input_video: Path,
    output_video: Path,
    duration_sec: float,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
) -> Path:
    """
    將單段 B-roll 統一轉成 1920x1080 30fps、靜音、自動循環並精準裁切至旁白秒數。
    """
    output_video.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        f"scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},"
        f"fps={fps},"
        f"format=yuv420p"
    )
    _run_ffmpeg(
        [
            "-stream_loop",
            "-1",
            "-i",
            str(input_video),
            "-t",
            f"{duration_sec:.3f}",
            "-an",
            "-vf",
            vf,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            str(output_video),
        ]
    )
    return output_video


def _write_concat_list(files: list[Path], list_path: Path) -> Path:
    lines = []
    for p in files:
        escaped = p.resolve().as_posix().replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return list_path


def _escape_ffmpeg_filter_path(path: Path) -> str:
    """轉義 Windows 與 Linux 通用的 FFmpeg filter 檔案路徑（特別處理磁碟代號冒號）。"""
    posix = path.resolve().as_posix()
    posix = posix.replace("\\", "/")
    posix = posix.replace(":", "\\:")
    posix = posix.replace("'", "\\'")
    return posix


def render_final_video(
    normalized_video_segments: list[Path],
    audio_segments: list[Path],
    master_srt: Path,
    output_mp4: Path,
    work_dir: Path,
    bgm_file: Path | None = None,
) -> Path:
    """
    1. 串接所有標準化影像片段
    2. 串接所有旁白音檔（並可選混入低音量 BGM）
    3. 燒錄繁體中文字幕並輸出最終 1080p MP4
    """
    work_dir.mkdir(parents=True, exist_ok=True)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    video_list = _write_concat_list(normalized_video_segments, work_dir / "video_list.txt")
    audio_list = _write_concat_list(audio_segments, work_dir / "audio_list.txt")

    concat_video = work_dir / "concat_video.mp4"
    concat_audio = work_dir / "concat_audio.m4a"

    _run_ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(video_list),
            "-c",
            "copy",
            str(concat_video),
        ]
    )

    _run_ffmpeg(
        [
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(audio_list),
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(concat_audio),
        ]
    )

    srt_escaped = _escape_ffmpeg_filter_path(master_srt)
    sub_style = (
        "FontName=Noto Sans CJK TC,"
        "FontSize=22,"
        "PrimaryColour=&H00FFFFFF,"
        "OutlineColour=&H00000000,"
        "BackColour=&H80000000,"
        "BorderStyle=3,"
        "Outline=2,"
        "Shadow=0,"
        "Alignment=2,"
        "MarginV=36"
    )
    sub_filter = f"subtitles='{srt_escaped}':force_style='{sub_style}'"

    if bgm_file and bgm_file.exists():
        _run_ffmpeg(
            [
                "-i",
                str(concat_video),
                "-i",
                str(concat_audio),
                "-stream_loop",
                "-1",
                "-i",
                str(bgm_file),
                "-filter_complex",
                (
                    f"[0:v]{sub_filter}[vout];"
                    "[2:a]volume=0.10[bgm];"
                    "[1:a][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]"
                ),
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "21",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(output_mp4),
            ]
        )
    else:
        _run_ffmpeg(
            [
                "-i",
                str(concat_video),
                "-i",
                str(concat_audio),
                "-vf",
                sub_filter,
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "21",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(output_mp4),
            ]
        )

    return output_mp4
