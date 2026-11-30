from __future__ import annotations

from pathlib import Path

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

YOUTUBE_UPLOAD_SCOPE = ["https://www.googleapis.com/auth/youtube.upload"]


def build_youtube_description(
    base_description: str,
    chapters: list[tuple[str, str]],
) -> str:
    lines = [base_description.strip(), ""]
    if chapters:
        lines.append("章節時間軸：")
        for ts, name in chapters:
            lines.append(f"{ts} {name}")
        lines.append("")
    lines.append("（本影片由個人 AI 研究與剪輯 Agent 自動生成，實拍素材來源：Pixabay）")
    return "\n".join(lines).strip()


def upload_video_to_youtube(
    video_path: Path,
    title: str,
    description: str,
    tags: list[str],
    client_id: str,
    client_secret: str,
    refresh_token: str,
    privacy_status: str = "unlisted",
    category_id: str = "27",  # 27 = Education
) -> str:
    if not (client_id and client_secret and refresh_token):
        raise ValueError(
            "缺少 YouTube OAuth 憑證（YOUTUBE_CLIENT_ID / YOUTUBE_CLIENT_SECRET / YOUTUBE_REFRESH_TOKEN）。"
            "請先執行 scripts/get_youtube_token.py 取得 Refresh Token。"
        )

    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=client_id,
        client_secret=client_secret,
        scopes=YOUTUBE_UPLOAD_SCOPE,
    )
    creds.refresh(Request())

    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": title[:100],
            "description": description[:5000],
            "tags": tags[:15],
            "categoryId": category_id,
            "defaultLanguage": "zh-Hant",
        },
        "status": {
            "privacyStatus": privacy_status,
            "selfDeclaredMadeForKids": False,
        },
    }

    media = MediaFileUpload(
        str(video_path),
        mimetype="video/mp4",
        chunksize=8 * 1024 * 1024,
        resumable=True,
    )
    request = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    )

    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"[YouTube] 上傳進度：{int(status.progress() * 100)}%")

    video_id = response["id"]
    return f"https://www.youtube.com/watch?v={video_id}"
