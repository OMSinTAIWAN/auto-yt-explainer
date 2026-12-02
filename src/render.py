from __future__ import annotations

import subprocess
from pathlib import Path


def _run_ffmpeg(args: list[str]) -> None:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args]
    subprocess.run(cmd, check=True)


def render_image_scene_segment(
    image_path: Path,
    overlay_png: Path,
    output_video: Path,
    duration_sec: float,
    ken_burns: bool = True,
    zoom_out: bool = False,
    intro_hook_png: Path | None = None,
    intro_hook_sec: float = 3.5,
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
) -> Path:
    """
    將單張 1920x1080 插畫或數據圖表卡轉成對應秒數的 30fps 影片片段：
    - AI 插畫：加上滑順的緩慢推拉運鏡（Ken Burns）
    - 數據圖表卡：保持畫面穩定清晰不晃動
    - 疊加透明 UI 圖層（左上常駐章節膠囊 + 右上重點數據膠囊）
    - 第一個分鏡可選在前 3.5 秒疊加置中雙色開場大標題 Hook
    """
    output_video.parent.mkdir(parents=True, exist_ok=True)
    total_frames = max(1, int(round(duration_sec * fps)))

    if ken_burns:
        # 先微幅放大到 2560x1440 再 zoompan，避免緩慢縮放時出現像素跳動
        if zoom_out:
            z_expr = f"max(1.0,1.06-0.06*(on/{total_frames}))"
        else:
            z_expr = f"min(1.06,1.0+0.06*(on/{total_frames}))"
        base_filter = (
            f"[0:v]scale=2560:1440:flags=lanczos,"
            f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={total_frames}:s={width}x{height}:fps={fps},format=rgba[bg]"
        )
    else:
        base_filter = (
            f"[0:v]scale={width}:{height}:flags=lanczos,"
            f"fps={fps},format=rgba[bg]"
        )

    inputs = [
        "-loop",
        "1",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(image_path),
        "-loop",
        "1",
        "-t",
        f"{duration_sec:.3f}",
        "-i",
        str(overlay_png),
    ]

    if intro_hook_png and intro_hook_png.exists():
        inputs.extend(["-loop", "1", "-t", f"{duration_sec:.3f}", "-i", str(intro_hook_png)])
        filter_complex = (
            f"{base_filter};"
            f"[bg][1:v]overlay=0:0:shortest=1[with_ui];"
            f"[with_ui][2:v]overlay=0:0:enable='between(t,0,{intro_hook_sec:.2f})':shortest=1,"
            f"format=yuv420p[vout]"
        )
    else:
        filter_complex = (
            f"{base_filter};"
            f"[bg][1:v]overlay=0:0:shortest=1,format=yuv420p[vout]"
        )

    _run_ffmpeg(
        [
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-t",
            f"{duration_sec:.3f}",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "22",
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
    master_subtitle: Path,
    output_mp4: Path,
    work_dir: Path,
    bgm_file: Path | None = None,
) -> Path:
    """
    1. 串接所有標準化影像片段
    2. 串接所有旁白音檔（並可選混入低音量 BGM）
    3. 燒錄 ASS 彩色高亮繁體中文字幕並輸出最終 1080p MP4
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

    sub_escaped = _escape_ffmpeg_filter_path(master_subtitle)
    if master_subtitle.suffix.lower() == ".ass":
        sub_filter = f"ass='{sub_escaped}'"
    else:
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
        sub_filter = f"subtitles='{sub_escaped}':force_style='{sub_style}'"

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
