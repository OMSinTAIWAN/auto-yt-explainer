# Auto YouTube Explainer Agent

每週全自動為你研究主題、寫稿、配音、從 Pixabay 抓取實拍 B-roll、合成 1080p 繁中字幕解說影片，並上傳到你的個人 YouTube 頻道（不公開/私人）的雲端 Agent。

## 功能特色

- **主題清單 + 自動發想**：優先製作 `topics.yaml` 中的待看主題；清單做完時，自動依興趣關鍵字上網搜尋最新話題。
- **Gemini 聯網深度研究**：使用 Google Search Grounding 抓取最新資料，產出 5～10 分鐘分鏡腳本與英文素材關鍵字。
- **免費繁中配音 + 精準字幕**：預設使用 Microsoft Edge TTS（台灣繁中），並抽離 `TTSProvider` 介面方便日後切換付費語音 API。
- **Pixabay 免費實拍素材**：自動配對 1080p 橫式實拍 B-roll 並去重，FFmpeg 自動對齊旁白秒數、混入背景音樂與燒錄繁中字幕。
- **GitHub Actions 免費雲端排程**：每週六早上 8:00（台灣時間）自動執行並回寫完成狀態。

---

## 一、本機快速試跑（免設定 YouTube，5 分鐘出第一支測試片）

### 1. 安裝環境
確認電腦有安裝 **Python 3.10+** 與 **FFmpeg**（Windows 可用 `winget install Gyan.FFmpeg` 安裝）。

```powershell
cd auto-yt-explainer
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. 填入 API Key
複製 `.env.example` 為 `.env`，先填入兩組免費 API Key：
- `GEMINI_API_KEY`（[Google AI Studio](https://aistudio.google.com/apikey) 免費申請）
- `PIXABAY_API_KEY`（你已申請好的 Pixabay API Key）

### 3. 跑 1 分鐘快速測試版
```powershell
python -m src.main --test-mode --skip-upload
```
完成後會在 `output/<時間戳記>/final_video.mp4` 看到你的第一支 AI 剪輯解說影片！

> **加入背景音樂（選填）**：把任何一首無版權輕音樂存成 `assets/bgm.mp3`，程式就會自動以低音量混音。

---

## 二、設定 YouTube 自動上傳（只需做一次）

1. 前往 [Google Cloud Console](https://console.cloud.google.com/) 建立新專案。
2. 在「API 和服務 → 程式庫」搜尋並啟用 **YouTube Data API v3**。
3. 在「OAuth 同意畫面」：
   - 填寫基本名稱後，將發布狀態切換為 **「正式發布（In Production）」**（這樣 Refresh Token 才不會 7 天過期；給自己帳號用不需要通過審核）。
4. 在「憑證 → 建立憑證 → OAuth 用戶端 ID」：
   - 應用程式類型選擇 **「電腦版應用程式（Desktop app）」**。
   - 下載 JSON 檔案，重新命名為 `client_secret.json` 並放到專案根目錄。
5. 執行授權腳本：
   ```powershell
   python scripts/get_youtube_token.py
   ```
   瀏覽器會跳出 Google 登入授權（若出現「未驗證的應用程式」，點「進階 → 前往」即可），終端機會印出：
   - `YOUTUBE_CLIENT_ID`
   - `YOUTUBE_CLIENT_SECRET`
   - `YOUTUBE_REFRESH_TOKEN`

---

## 三、部署到 GitHub Actions 每週全自動執行

1. 在 GitHub 建立一個 **Private Repository**，將本專案 push 上去（`.env` 與 `client_secret.json` 已被 `.gitignore` 忽略，不會外洩）。
2. 到 Repo 的 **Settings → Secrets and variables → Actions → New repository secret**，新增：
   - `GEMINI_API_KEY`
   - `PIXABAY_API_KEY`
   - `YOUTUBE_CLIENT_ID`
   - `YOUTUBE_CLIENT_SECRET`
   - `YOUTUBE_REFRESH_TOKEN`
   - （選填）`TELEGRAM_BOT_TOKEN`、`TELEGRAM_CHAT_ID`
3. 到 **Actions → Weekly Auto YouTube Explainer → Run workflow**，可以先選 `test_mode: true` 手動觸發驗證一次。
4. 之後只要在 GitHub 網頁上編輯 `topics.yaml` 新增想看的主題，每週六早上 8:00 就會自動產出影片並通知你！
