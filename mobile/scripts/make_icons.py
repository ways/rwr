#!/usr/bin/env python3
"""Render the RWR scope as Android launcher icons (source PNG + density PNGs).

Writes:
  mobile/assets/icon-1024.png                 source icon (1024x1024)
  mobile/assets/android/<density>/ic_launcher.png
  mobile/assets/android/<density>/ic_launcher_round.png
"""
import math
import os

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.normpath(os.path.join(HERE, "..", "assets"))


def draw_icon(size: int) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 255))
    d = ImageDraw.Draw(img)
    cx = cy = size / 2.0

    def sw(frac: float) -> int:
        return max(1, int(round(size * frac)))

    r_out = size * 0.40
    d.ellipse(
        [cx - r_out, cy - r_out, cx + r_out, cy + r_out],
        outline=(0, 255, 0, 255),
        width=sw(0.02),
    )
    r_in = size * 0.18
    d.ellipse(
        [cx - r_in, cy - r_in, cx + r_in, cy + r_in],
        outline=(0, 138, 43, 255),
        width=sw(0.012),
    )
    dx, dy = 11.0, -10.0
    ln = math.hypot(dx, dy)
    dx, dy = dx / ln, dy / ln
    d.line(
        [cx, cy, cx + dx * r_out * 1.15, cy + dy * r_out * 1.15],
        fill=(0, 255, 0, 255),
        width=sw(0.02),
    )
    r_dot = max(1, size * 0.012)
    d.ellipse(
        [cx - r_dot, cy - r_dot, cx + r_dot, cy + r_dot], fill=(0, 255, 0, 255)
    )
    return img

def legacy_out(size: int) -> str:
    return os.path.join(ASSETS, "android", f"{size}", "ic_launcher.png")


def main() -> None:
    src = draw_icon(1024)
    os.makedirs(os.path.join(ASSETS, "android"), exist_ok=True)
    src.save(os.path.join(ASSETS, "icon-1024.png"))

    # CPU takes the icon frame as the full canvas when unused on bottom bar? no -
    # legacy launcher icons are drawn as-is (no adaptive safe zone).
    for density, size in (
        ("mdpi", 48),
        ("hdpi", 72),
        ("xhdpi", 96),
        ("xxhdpi", 144),
        ("xxxhdpi", 192),
    ):
        out = os.path.join(ASSETS, "android", density)
        os.makedirs(out, exist_ok=True)
        icon = draw_icon(size)
        icon.save(os.path.join(out, "ic_launcher.png"))
        icon.save(os.path.join(out, "ic_launcher_round.png"))


if __name__ == "__main__":
    main()