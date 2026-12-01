from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from src.broll import PixabayBrollFetcher
from src.config import load_settings
from src.notify import send_telegram_notification
from src.render import normalize_broll_segment, render_final_video
from src.research_script import research_and_generate_storyboard
from src.topics import mark_topic_done, pick_next_topic
from src.tts import (
    SynthesizedSceneAudio,
    build_proportional_subtitles,
    create_tts_provider,
    write_master_srt_and_chapters,
)
from src.upload import build_youtube_description, upload_video_to_youtube


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Auto YouTube Deep-Dive Explainer Agent")
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="只在本機產出 MP4，不上傳到 YouTube 也不標記 topics.yaml 完成",
    )
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="快速測試模式：只生成約 45~60 秒（4~5 個分鏡）的短片以驗證整套流程",
    )
    parser.add_argument(
        "--topic",
        type=str,
        default="",
        help="手動指定本次主題標題（不從 topics.yaml 讀取）",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    settings = load_settings()

    if not settings.gemini_api_key:
        raise RuntimeError("請先設定環境變數 GEMINI_API_KEY")
    if not settings.pixabay_api_key:
        raise RuntimeError("請先設定環境變數 PIXABAY_API_KEY")

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = settings.output_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    # 1. 選題
    topic_index: int | None = None
    if args.topic:
        topic_title = args.topic
        topic_notes = ""
        print(f"[1/6] 使用手動指定主題：{topic_title}")
    else:
        topic_index, topic_item = pick_next_topic(
            path=settings.topics_file,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
        )
        topic_title = topic_item["title"]
        topic_notes = topic_item.get("notes", "")
        print(f"[1/6] 挑選主題：{topic_title}")

    # 2. 聯網研究 + 生成結構化分鏡
    search_label = "（已開啟 Google Search 聯網）" if settings.enable_google_search else "（未開啟聯網）"
    print(f"[2/6] 正在呼叫 Gemini 進行研究並撰寫分鏡腳本{search_label}...")
    research_notes, storyboard = research_and_generate_storyboard(
        topic_title=topic_title,
        topic_notes=topic_notes,
        gemini_api_key=settings.gemini_api_key,
        gemini_model=settings.gemini_model,
        target_duration_minutes=settings.target_duration_minutes,
        test_mode=args.test_mode,
        enable_google_search=settings.enable_google_search,
    )
    (run_dir / "research_notes.md").write_text(research_notes, encoding="utf-8")
    (run_dir / "storyboard.json").write_text(
        json.dumps(storyboard.model_dump(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"      影片標題：{storyboard.video_title}（共 {len(storyboard.scenes)} 個分鏡）")

    # 3. 逐段語音合成 + 字幕時間軸
    active_voice = (
        f"{settings.gemini_tts_model} / {settings.gemini_tts_voice}"
        if settings.tts_provider == "gemini"
        else settings.tts_voice
    )
    print(f"[3/6] 正在使用 {settings.tts_provider} ({active_voice}) 合成旁白...")
    tts = create_tts_provider(
        provider_name=settings.tts_provider,
        voice=settings.tts_voice,
        rate=settings.tts_rate,
        gemini_api_key=settings.gemini_api_key,
        gemini_tts_model=settings.gemini_tts_model,
        gemini_tts_voice=settings.gemini_tts_voice,
    )
    scene_audios: list[SynthesizedSceneAudio] = []
    for idx, scene in enumerate(storyboard.scenes):
        audio_path = run_dir / "audio" / f"scene_{idx:03d}.mp3"
        duration = tts.synthesize_scene(
            scene.narration,
            audio_path,
            delivery_style=scene.delivery_style,
        )
        subs = build_proportional_subtitles(scene.narration, duration)
        scene_audios.append(
            SynthesizedSceneAudio(
                scene_index=idx,
                chapter=scene.chapter,
                audio_path=audio_path,
                duration_sec=duration,
                subtitle_chunks=subs,
            )
        )

    master_srt = run_dir / "subtitles.srt"
    chapters = write_master_srt_and_chapters(scene_audios, master_srt)
    total_sec = sum(s.duration_sec for s in scene_audios)
    print(f"      配音完成，預估總時長：{total_sec / 60:.1f} 分鐘（{len(chapters)} 個章節）")

    # 4. 下載並標準化 Pixabay B-roll 片段
    print("[4/6] 正在從 Pixabay 抓取並裁切對應 B-roll 實拍素材...")
    fetcher = PixabayBrollFetcher(settings.pixabay_api_key)
    normalized_videos: list[Path] = []
    for idx, (scene, audio_info) in enumerate(zip(storyboard.scenes, scene_audios)):
        raw_clip = run_dir / "broll_raw" / f"scene_{idx:03d}.mp4"
        norm_clip = run_dir / "broll_norm" / f"scene_{idx:03d}.mp4"
        fetcher.fetch_clip_for_scene(scene.broll_keywords, raw_clip)
        normalize_broll_segment(raw_clip, norm_clip, audio_info.duration_sec)
        normalized_videos.append(norm_clip)

    # 5. FFmpeg 合成最終影片
    print("[5/6] 正在合成 1080p 最終影片並燒錄繁中字幕...")
    final_mp4 = run_dir / "final_video.mp4"
    render_final_video(
        normalized_video_segments=normalized_videos,
        audio_segments=[s.audio_path for s in scene_audios],
        master_srt=master_srt,
        output_mp4=final_mp4,
        work_dir=run_dir / "work",
        bgm_file=settings.bgm_file if settings.bgm_file.exists() else None,
    )
    print(f"      影片已產出：{final_mp4}")

    # 6. 上傳 YouTube + 更新清單 + 通知
    video_url: str | None = None
    if args.skip_upload:
        print("[6/6] 已指定 --skip-upload，略過 YouTube 上傳與清單更新。")
    else:
        print(f"[6/6] 正在上傳至 YouTube（隱私權限：{settings.youtube_privacy_status}）...")
        full_desc = build_youtube_description(storyboard.video_description, chapters)
        video_url = upload_video_to_youtube(
            video_path=final_mp4,
            title=storyboard.video_title,
            description=full_desc,
            tags=storyboard.tags,
            client_id=settings.youtube_client_id,
            client_secret=settings.youtube_client_secret,
            refresh_token=settings.youtube_refresh_token,
            privacy_status=settings.youtube_privacy_status,
        )
        print(f"      上傳成功：{video_url}")
        if topic_index is not None:
            mark_topic_done(settings.topics_file, topic_index, video_url=video_url)

    send_telegram_notification(
        bot_token=settings.telegram_bot_token,
        chat_id=settings.telegram_chat_id,
        title=storyboard.video_title,
        video_url=video_url,
        chapters=chapters,
    )
    print("🎉 全流程執行完畢！")


if __name__ == "__main__":
    main()
