from __future__ import annotations

import requests


def send_telegram_notification(
    bot_token: str,
    chat_id: str,
    title: str,
    video_url: str | None,
    chapters: list[tuple[str, str]],
) -> None:
    if not (bot_token and chat_id):
        print("[Notify] 未設定 Telegram Bot 參數，略過通知。")
        return

    chapter_text = "\n".join(f"• {ts} {name}" for ts, name in chapters)
    lines = [
        "🎬 你的本週專屬解說影片已剪輯完成！",
        "",
        f"📌 標題：{title}",
    ]
    if video_url:
        lines.append(f"🔗 觀看連結：{video_url}")
    if chapter_text:
        lines.extend(["", "📑 章節重點：", chapter_text])

    resp = requests.post(
        f"https://api.telegram.org/bot{bot_token}/sendMessage",
        json={
            "chat_id": chat_id,
            "text": "\n".join(lines),
            "disable_web_page_preview": False,
        },
        timeout=20,
    )
    resp.raise_for_status()
    print("[Notify] 已發送 Telegram 通知。")
