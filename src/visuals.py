from __future__ import annotations

import time
from io import BytesIO
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from src.research_script import CalloutBadge, ChartSpec

WIDTH = 1920
HEIGHT = 1080

EDITORIAL_STYLE_PREFIX = (
    "Editorial magazine illustration in the style of The New Yorker and The Economist. "
    "Clean refined ink linework with soft matte gouache and watercolor shading, "
    "warm muted cream, slate blue, sage green, and subtle terracotta color palette, "
    "gentle fine paper grain texture. Balanced 16:9 widescreen composition with calm visual "
    "breathing room near the top-left corner and bottom edge. "
    "Strictly NO text, NO letters, NO numbers, NO signs with writing, NO watermarks, NO logos. "
    "Conceptual editorial scene depicting: "
)

FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Medium.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msjhbd.ttc",
    "C:/Windows/Fonts/msjh.ttc",
]

FONT_CANDIDATES_REGULAR = [
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "C:/Windows/Fonts/msjh.ttc",
    "C:/Windows/Fonts/msjhbd.ttc",
]


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR
    for path_str in candidates:
        p = Path(path_str)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _fit_to_1080p(img: Image.Image) -> Image.Image:
    img = img.convert("RGB")
    src_w, src_h = img.size
    target_ratio = WIDTH / HEIGHT
    src_ratio = src_w / src_h

    if src_ratio > target_ratio:
        new_w = int(src_h * target_ratio)
        left = (src_w - new_w) // 2
        img = img.crop((left, 0, left + new_w, src_h))
    elif src_ratio < target_ratio:
        new_h = int(src_w / target_ratio)
        top = (src_h - new_h) // 2
        img = img.crop((0, top, src_w, top + new_h))

    return img.resize((WIDTH, HEIGHT), Image.Resampling.LANCZOS)


class EditorialImageGenerator:
    """
    使用 Gemini / Imagen 模型生成統一「紐約客雜誌編輯插畫風」16:9 圖片。
    遇到暫時性忙碌或限流會耐心重試與自動切換可用生圖模型，絕不退回 Pixabay 實拍破壞畫風一致。
    """

    def __init__(self, api_key: str, primary_model: str = "gemini-3.1-flash-image") -> None:
        self.client = genai.Client(api_key=api_key)
        self.primary_model = primary_model
        self._cached_models: list[tuple[str, str]] | None = None  # (model_name, mode: 'gemini'|'imagen')

    def _discover_image_models(self) -> list[tuple[str, str]]:
        if self._cached_models is not None:
            return self._cached_models

        models: list[tuple[str, str]] = []
        seen: set[str] = set()

        def add(name: str, mode: str) -> None:
            if name and name not in seen:
                seen.add(name)
                models.append((name, mode))

        # 預設優先順序
        primary_mode = "imagen" if "imagen" in self.primary_model.lower() else "gemini"
        add(self.primary_model, primary_mode)

        try:
            gemini_imgs: list[str] = []
            imagen_imgs: list[str] = []
            for m in self.client.models.list():
                name = (getattr(m, "name", "") or "").replace("models/", "")
                low = name.lower()
                if not name:
                    continue
                if "imagen" in low:
                    imagen_imgs.append(name)
                elif any(k in low for k in ("image", "banana")) and "embedding" not in low:
                    gemini_imgs.append(name)

            # 強制優先選擇便宜的 flash / nano 生圖模型，把較貴的 pro 排最後
            gemini_imgs.sort(
                key=lambda n: (
                    0 if ("flash" in n.lower() or "nano" in n.lower()) else (2 if "pro" in n.lower() else 1),
                    n,
                )
            )
            imagen_imgs.sort(reverse=True)
            for g in gemini_imgs:
                if "pro" not in g.lower():
                    add(g, "gemini")
            for im in imagen_imgs:
                add(im, "imagen")
        except Exception as exc:
            print(f"[Warn] 無法自動列舉生圖模型，將使用預設清單：{exc}")

        # 補上常見備援型號
        for fallback_name in ("gemini-2.5-flash-image", "gemini-nano-banana-2.1"):
            add(fallback_name, "gemini")

        self._cached_models = models
        return models

    def _call_gemini_image(self, model_name: str, full_prompt: str) -> Image.Image:
        cfg = types.GenerateContentConfig(
            response_modalities=["IMAGE"],
            image_config=types.ImageConfig(aspect_ratio="16:9"),
        )
        resp = self.client.models.generate_content(
            model=model_name,
            contents=full_prompt,
            config=cfg,
        )
        for cand in getattr(resp, "candidates", None) or []:
            content = getattr(cand, "content", None)
            for part in getattr(content, "parts", None) or []:
                inline = getattr(part, "inline_data", None)
                if inline and getattr(inline, "data", None):
                    return Image.open(BytesIO(inline.data))
        raise RuntimeError(f"模型 {model_name} 未回傳圖片資料")

    def _call_imagen(self, model_name: str, full_prompt: str) -> Image.Image:
        resp = self.client.models.generate_images(
            model=model_name,
            prompt=full_prompt,
            config=types.GenerateImagesConfig(
                number_of_images=1,
                aspect_ratio="16:9",
                output_mime_type="image/png",
            ),
        )
        generated = getattr(resp, "generated_images", None) or []
        if generated and getattr(generated[0], "image", None):
            img_obj = generated[0].image
            raw_bytes = getattr(img_obj, "image_bytes", None)
            if raw_bytes:
                return Image.open(BytesIO(raw_bytes))
        raise RuntimeError(f"Imagen 模型 {model_name} 未回傳圖片資料")

    def generate_illustration(
        self,
        scene_prompt: str,
        output_path: Path,
        chapter_title: str = "",
    ) -> Path:
        full_prompt = f"{EDITORIAL_STYLE_PREFIX}{scene_prompt.strip()}"
        candidates = self._discover_image_models()
        delays = [8, 15, 25]
        last_exc: Exception | None = None

        for model_name, mode in candidates:
            for attempt in range(1, 4):
                try:
                    img = (
                        self._call_imagen(model_name, full_prompt)
                        if mode == "imagen"
                        else self._call_gemini_image(model_name, full_prompt)
                    )
                    final_img = _fit_to_1080p(img)
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    final_img.save(output_path, format="PNG")
                    if model_name != self.primary_model:
                        print(f"[Info] 圖片生成已自動使用模型：{model_name}")
                    return output_path
                except Exception as exc:
                    last_exc = exc
                    msg = str(exc)
                    is_not_found = any(k in msg for k in ("404", "NOT_FOUND", "not supported", "INVALID_ARGUMENT"))
                    if is_not_found:
                        print(f"[Switch] 生圖模型 {model_name} 不適用，嘗試下一個可用生圖模型...")
                        break
                    if attempt < 3:
                        wait_sec = delays[attempt - 1]
                        print(f"[Retry] 生圖模型 {model_name} 暫時失敗（第 {attempt}/3 次），{wait_sec} 秒後重試：{exc}")
                        time.sleep(wait_sec)

        print(f"[Warn] 所有 AI 生圖模型重試皆失敗（{last_exc}），使用同色系雜誌紙質字卡保底（絕不切換 Pixabay）...")
        return render_editorial_fallback_card(chapter_title or "深度解析", output_path)


def render_editorial_fallback_card(title: str, output_path: Path) -> Path:
    """極端情況保底：同色系紐約客暖紙質極簡排版底圖，確保畫風不跳痛。"""
    img = Image.new("RGB", (WIDTH, HEIGHT), (244, 238, 227))
    draw = ImageDraw.Draw(img)

    # 溫暖幾何裝飾塊
    draw.rectangle([0, 0, WIDTH, 16], fill=(217, 78, 42))
    draw.rectangle([120, 260, 134, 720], fill=(217, 78, 42))

    font_title = _load_font(76, bold=True)
    draw.text((175, 420), title[:18], font=font_title, fill=(32, 38, 46))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path


def render_chart_card(chart: ChartSpec, output_path: Path) -> Path:
    """
    繪製雜誌質感「暖紙質數據比較長條圖卡」（1920x1080）。
    留出左上章節膠囊區與底部字幕安全區，零亂碼、數據 100% 精準。
    """
    bg_color = (245, 240, 230)
    card_color = (252, 249, 243)
    ink_dark = (30, 36, 43)
    ink_muted = (110, 118, 128)
    grid_color = (224, 217, 204)
    bar_normal = (79, 109, 122)
    bar_highlight = (217, 78, 42)

    img = Image.new("RGB", (WIDTH, HEIGHT), bg_color)
    draw = ImageDraw.Draw(img)

    # 主卡片外框（避開左上角章節膠囊 y<130 與底部字幕 y>900）
    card_box = [110, 145, WIDTH - 110, HEIGHT - 185]
    draw.rounded_rectangle(card_box, radius=28, fill=card_color, outline=(215, 206, 190), width=3)

    # 卡片上方暖橘細飾條
    draw.rounded_rectangle([150, 185, 230, 195], radius=5, fill=bar_highlight)

    font_title = _load_font(54, bold=True)
    font_sub = _load_font(30, bold=False)
    font_label = _load_font(34, bold=True)
    font_val = _load_font(36, bold=True)
    font_source = _load_font(26, bold=False)

    draw.text((150, 210), chart.title, font=font_title, fill=ink_dark)
    if chart.subtitle:
        draw.text((150, 282), chart.subtitle, font=font_sub, fill=ink_muted)

    bars = chart.bars[:5]
    if bars:
        max_val = max((abs(b.value) for b in bars), default=1.0) or 1.0
        area_top = 355
        area_bottom = HEIGHT - 260
        label_x = 155
        bar_start_x = 460
        bar_max_w = WIDTH - 110 - 240 - bar_start_x

        # 背景垂直虛線感格線
        for frac in (0.25, 0.5, 0.75, 1.0):
            gx = int(bar_start_x + bar_max_w * frac)
            draw.line([(gx, area_top - 10), (gx, area_bottom + 5)], fill=grid_color, width=2)

        slot_h = (area_bottom - area_top) / max(len(bars), 1)
        bar_h = min(64, int(slot_h * 0.56))

        for i, bar in enumerate(bars):
            cy = int(area_top + slot_h * i + slot_h / 2)
            by0 = cy - bar_h // 2
            by1 = cy + bar_h // 2

            # 項目名稱
            bbox = draw.textbbox((0, 0), bar.label, font=font_label)
            lh = bbox[3] - bbox[1]
            draw.text((label_x, cy - lh // 2 - 4), bar.label, font=font_label, fill=ink_dark)

            # 軌道底色
            draw.rounded_rectangle(
                [bar_start_x, by0, bar_start_x + bar_max_w, by1],
                radius=14,
                fill=(238, 233, 223),
            )

            # 實際數值長條
            ratio = max(0.04, min(1.0, abs(bar.value) / max_val))
            bw = max(24, int(bar_max_w * ratio))
            fill_col = bar_highlight if bar.highlight else bar_normal
            draw.rounded_rectangle(
                [bar_start_x, by0, bar_start_x + bw, by1],
                radius=14,
                fill=fill_col,
            )

            # 右側數值文字
            val_col = bar_highlight if bar.highlight else ink_dark
            vbbox = draw.textbbox((0, 0), bar.display_value, font=font_val)
            vh = vbbox[3] - vbbox[1]
            draw.text(
                (bar_start_x + bw + 22, cy - vh // 2 - 4),
                bar.display_value,
                font=font_val,
                fill=val_col,
            )

    # 右下角資料來源
    if chart.source:
        sbbox = draw.textbbox((0, 0), chart.source, font=font_source)
        sw = sbbox[2] - sbbox[0]
        draw.text((WIDTH - 150 - sw, HEIGHT - 235), chart.source, font=font_source, fill=ink_muted)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return output_path


def _draw_pill_with_shadow(
    canvas: Image.Image,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    bg_rgba: tuple[int, int, int, int],
    text_rgba: tuple[int, int, int, int],
    border_rgba: tuple[int, int, int, int] | None = None,
    border_width: int = 2,
    pad_x: int = 28,
    pad_y: int = 14,
    align_right: bool = False,
) -> int:
    """在透明 RGBA 圖層上繪製帶柔和陰影的圓角膠囊標籤，並回傳膠囊高度。"""
    tmp_draw = ImageDraw.Draw(canvas)
    tb = tmp_draw.textbbox((0, 0), text, font=font)
    tw = tb[2] - tb[0]
    th = tb[3] - tb[1]

    pill_w = tw + pad_x * 2
    pill_h = th + pad_y * 2
    x0 = (x - pill_w) if align_right else x
    y0 = y
    x1 = x0 + pill_w
    y1 = y0 + pill_h
    radius = pill_h // 2

    # 柔和投影
    shadow_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow_layer)
    sdraw.rounded_rectangle(
        [x0 + 4, y0 + 6, x1 + 4, y1 + 6],
        radius=radius,
        fill=(0, 0, 0, 95),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=8))
    canvas.alpha_composite(shadow_layer)

    # 膠囊主體
    pill_layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    pdraw = ImageDraw.Draw(pill_layer)
    pdraw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=radius,
        fill=bg_rgba,
        outline=border_rgba,
        width=border_width if border_rgba else 0,
    )
    text_x = x0 + pad_x - tb[0]
    text_y = y0 + pad_y - tb[1]
    pdraw.text((text_x, text_y), text, font=font, fill=text_rgba)
    canvas.alpha_composite(pill_layer)
    return pill_h


def render_scene_overlay_png(
    chapter_title: str,
    badges: list[CalloutBadge],
    output_path: Path,
) -> Path:
    """
    產生單一分鏡的透明 UI 圖層（1920x1080 RGBA PNG）：
    - 左上角：常駐黑底白框章節膠囊
    - 右上角：0～2 個米白／暖黃重點數據浮動膠囊
    """
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))

    # 1. 左上角常駐章節膠囊（黑底、細白框、白色粗字）
    if chapter_title.strip():
        font_chapter = _load_font(34, bold=True)
        _draw_pill_with_shadow(
            canvas=canvas,
            x=52,
            y=40,
            text=chapter_title.strip(),
            font=font_chapter,
            bg_rgba=(20, 22, 26, 228),
            text_rgba=(255, 255, 255, 255),
            border_rgba=(255, 255, 255, 210),
            border_width=2,
            pad_x=30,
            pad_y=14,
            align_right=False,
        )

    # 2. 右上角浮動數據膠囊（最多 2 個，米白 / 暖黃兩層色系）
    font_badge = _load_font(32, bold=True)
    cursor_y = 44
    for badge in badges[:2]:
        txt = badge.text.strip()
        if not txt:
            continue
        is_gold = badge.tone.strip().lower() == "gold"
        if is_gold:
            bg = (247, 206, 92, 245)
            fg = (28, 25, 23, 255)
            border = (212, 162, 42, 220)
        else:
            bg = (250, 246, 238, 242)
            fg = (30, 36, 43, 255)
            border = (195, 186, 172, 220)

        h = _draw_pill_with_shadow(
            canvas=canvas,
            x=WIDTH - 52,
            y=cursor_y,
            text=txt,
            font=font_badge,
            bg_rgba=bg,
            text_rgba=fg,
            border_rgba=border,
            border_width=2,
            pad_x=28,
            pad_y=14,
            align_right=True,
        )
        cursor_y += h + 18

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, format="PNG")
    return output_path


def render_intro_hook_png(
    line_1: str,
    line_2: str,
    output_path: Path,
) -> Path:
    """
    產生開場 0:00 置中雙色大標題 Hook 圖層（第一行白字、第二行橘紅字、粗黑描邊）。
    """
    canvas = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    # 中央微暗柔和底霧提升文字可讀性
    dim = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(dim)
    ddraw.rounded_rectangle([240, 340, WIDTH - 240, 720], radius=40, fill=(15, 18, 22, 135))
    dim = dim.filter(ImageFilter.GaussianBlur(radius=24))
    canvas.alpha_composite(dim)

    font_big = _load_font(108, bold=True)
    lines = [
        (line_1.strip(), (255, 255, 255, 255)),
        (line_2.strip(), (255, 92, 53, 255)),
    ]
    y_positions = [405, 550]

    for (txt, color), y in zip(lines, y_positions):
        if not txt:
            continue
        tb = draw.textbbox((0, 0), txt, font=font_big, stroke_width=8)
        tw = tb[2] - tb[0]
        x = (WIDTH - tw) // 2 - tb[0]
        draw.text(
            (x, y),
            txt,
            font=font_big,
            fill=color,
            stroke_width=8,
            stroke_fill=(18, 20, 24, 255),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(output_path, format="PNG")
    return output_path
