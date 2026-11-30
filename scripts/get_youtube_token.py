"""
在本機執行一次即可取得 YouTube Data API v3 的 OAuth Refresh Token，
方便填入 .env 與 GitHub Repository Secrets 供雲端排程自動上傳影片。

事前準備：
1. 到 Google Cloud Console 建立專案並啟用「YouTube Data API v3」。
2. OAuth 同意畫面 -> 發布狀態切換為「正式發布 (In Production)」（避免 Token 7 天過期）。
3. 憑證 -> 建立憑證 -> OAuth 用戶端 ID（應用程式類型選「電腦版應用程式 / Desktop app」）。
4. 下載 JSON 憑證檔並重新命名為 client_secret.json，放在專案根目錄。
5. 執行：python scripts/get_youtube_token.py
"""

from __future__ import annotations

import json
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
PROJECT_ROOT = Path(__file__).resolve().parent.parent
CLIENT_SECRET_FILE = PROJECT_ROOT / "client_secret.json"


def main() -> None:
    if not CLIENT_SECRET_FILE.exists():
        raise FileNotFoundError(
            f"找不到 {CLIENT_SECRET_FILE}！\n"
            "請先從 Google Cloud Console 下載 OAuth Desktop App JSON 並改名為 client_secret.json 放在專案根目錄。"
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET_FILE), SCOPES)
    # access_type='offline' + prompt='consent' 確保一定回傳 refresh_token
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")

    raw = json.loads(CLIENT_SECRET_FILE.read_text(encoding="utf-8"))
    info = raw.get("installed") or raw.get("web") or {}

    print("\n" + "=" * 60)
    print("授權成功！請將以下三個值複製到 .env 與 GitHub Secrets：")
    print("=" * 60)
    print(f"YOUTUBE_CLIENT_ID={info.get('client_id', '')}")
    print(f"YOUTUBE_CLIENT_SECRET={info.get('client_secret', '')}")
    print(f"YOUTUBE_REFRESH_TOKEN={creds.refresh_token}")
    print("=" * 60)


if __name__ == "__main__":
    main()
