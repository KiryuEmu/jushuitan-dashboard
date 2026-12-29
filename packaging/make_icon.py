# -*- coding: utf-8 -*-
"""生成程序图标 packaging/icon.ico (蓝色渐变圆角底 + 白色「聚」字)。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "icon.ico"
FONTS = [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
         r"C:\Windows\Fonts\simhei.ttf"]


def _font(size: int):
    for path in FONTS:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _gradient(size: int):
    top, bottom = (59, 130, 246), (29, 78, 216)
    image = Image.new("RGB", (size, size))
    pixels = image.load()
    for y in range(size):
        t = y / max(1, size - 1)
        color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        for x in range(size):
            pixels[x, y] = color
    return image


def make(size: int = 256) -> Image.Image:
    pad = int(size * 0.06)
    radius = int(size * 0.22)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((pad, pad, size - pad, size - pad), radius=radius, fill=255)
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    image.paste(_gradient(size), (0, 0), mask)
    draw = ImageDraw.Draw(image)
    font = _font(int(size * 0.58))
    text = "聚"
    box = draw.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    draw.text(((size - tw) / 2 - box[0], (size - th) / 2 - box[1] - size * 0.015), text,
              font=font, fill=(255, 255, 255, 255))
    return image


def main() -> int:
    image = make(256)
    image.save(OUT, format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                                          (64, 64), (128, 128), (256, 256)])
    print("已生成", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
