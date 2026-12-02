from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from src.config import load_settings
from src.notify import send_telegram_notification
from src.render import render_final_video, render_image_scene_segment
from src.research_script import research_and_generate_storyboard
from src.topics import mark_topic_done, pick_next_topic
from src.tts import (
    SynthesizedSceneAudio,
    build_proportional_subtitles,
    create_tts_provider,
    write_master_ass_and_chapters,
)
from src.upload import build_youtube_description, upload_video_to_youtube
from src.visuals import (
    EditorialImageGenerator,
    render_chart_card,
    render_intro_hook_png,
    render_scene_overlay_png,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Auto YouTube Editorial Explainer Agent v2")
    parser.add_argument(
        "--skip-upload",
        action="store_true",
        help="只在本機產出 MP4，不上傳到 YouTube 也不標記 topics.yaml 完成",
    )
    parser.add_argument(
        "--test-mode",
        action="store_true",
        help="快速測試模式：只生成約 60~80 秒（3~4 個分鏡，含 1 張數據圖表卡）的短片以驗證流程",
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

    # 2. 聯網研究 + 生成 v2 雜誌級分鏡腳本
    search_label = "（已開啟 Google Search 聯網）" if settings.enable_google_search else "（未開啟聯網）"
    print(f"[2/6] 正在呼叫 Gemini 進行研究並撰寫科普說書分鏡稿{search_label}...")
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

    # 3. 逐段語音合成 + ASS 彩色高亮字幕時間軸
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
        gemini_tts_speed=settings.gemini_tts_speed,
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
                highlight_words=scene.highlight_words,
            )
        )

    master_ass = run_dir / "subtitles.ass"
    chapters = write_master_ass_and_chapters(scene_audios, master_ass)
    total_sec = sum(s.duration_sec for s in scene_audios)
    print(f"      配音完成，預估總時長：{total_sec / 60:.1f} 分鐘（{len(chapters)} 個章節）")

    # 4. 生成統一紐約客雜誌編輯插畫 / 數據圖表卡 + UI 圖層 + 運鏡片段
    print(f"[4/6] 正在生成統一編輯插畫（{settings.gemini_image_model}）、數據圖表與資訊圖層...")
    img_gen = EditorialImageGenerator(
        api_key=settings.gemini_api_key,
        primary_model=settings.gemini_image_model,
    )
    intro_hook_png = render_intro_hook_png(
        line_1=storyboard.hook_line_1,
        line_2=storyboard.hook_line_2,
        output_path=run_dir / "overlays" / "intro_hook.png",
    )

    normalized_videos: list[Path] = []
    for idx, (scene, audio_info) in enumerate(zip(storyboard.scenes, scene_audios)):
        base_img_path = run_dir / "visuals" / f"scene_{idx:03d}.png"
        overlay_path = run_dir / "overlays" / f"overlay_{idx:03d}.png"
        seg_video_path = run_dir / "segments" / f"scene_{idx:03d}.mp4"

        is_chart = scene.visual_type == "chart" and scene.chart is not None and len(scene.chart.bars) > 0
        if is_chart and scene.chart is not None:
            print(f"      分鏡 {idx + 1}/{len(storyboard.scenes)}：繪製數據圖表卡「{scene.chart.title}」")
            render_chart_card(scene.chart, base_img_path)
        else:
            print(f"      分鏡 {idx + 1}/{len(storyboard.scenes)}：生成雜誌編輯插畫...")
            img_gen.generate_illustration(
                scene_prompt=scene.image_prompt,
                output_path=base_img_path,
                chapter_title=scene.chapter,
            )

        render_scene_overlay_png(
            chapter_title=scene.chapter,
            badges=scene.badges,
            output_path=overlay_path,
        )

        render_image_scene_segment(
            image_path=base_img_path,
            overlay_png=overlay_path,
            output_video=seg_video_path,
            duration_sec=audio_info.duration_sec,
            ken_burns=not is_chart,
            zoom_out=(idx % 2 == 1),
            intro_hook_png=intro_hook_png if idx == 0 else None,
            intro_hook_sec=min(3.5, audio_info.duration_sec),
        )
        normalized_videos.append(seg_video_path)

    # 5. FFmpeg 合成最終影片
    print("[5/6] 正在合成 1080p 最終影片並燒錄重點高亮繁中字幕...")
    final_mp4 = run_dir / "final_video.mp4"
    render_final_video(
        normalized_video_segments=normalized_videos,
        audio_segments=[s.audio_path for s in scene_audios],
        master_subtitle=master_ass,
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
