#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 Meteor Compose Studio 应用图标（1024x1024 PNG + Windows .ico）。
在 macOS 上配合 build_macos_dmg.sh 中的 iconutil 自动转换为 .icns。
"""

from pathlib import Path
import math
import numpy as np
from PIL import Image, ImageDraw, ImageFilter


def generate_icon(out_dir: Path) -> Path:
    size = 1024
    # 1. 深邃夜空径向渐变背景
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    nx = (xx - size * 0.35) / size
    ny = (yy - size * 0.25) / size
    dist = np.sqrt(nx * nx + ny * ny)

    r = np.clip(18 + 32 * np.exp(-dist * 2.2), 0, 255)
    g = np.clip(24 + 42 * np.exp(-dist * 2.0), 0, 255)
    b = np.clip(46 + 98 * np.exp(-dist * 1.6), 0, 255)

    # 底部微弱靛蓝地平线辉光
    glow = np.exp(-((yy - size * 0.88) / (size * 0.22)) ** 2) * 0.5
    r = np.clip(r + 20 * glow, 0, 255)
    g = np.clip(g + 55 * glow, 0, 255)
    b = np.clip(b + 120 * glow, 0, 255)

    rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
    base = Image.fromarray(rgb, mode="RGB").convert("RGBA")

    # 2. 星点层
    stars_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stars_layer)
    rng = np.random.default_rng(2026)
    for _ in range(95):
        sx = float(rng.uniform(90, size - 90))
        sy = float(rng.uniform(90, size * 0.72))
        sr = float(rng.uniform(1.6, 4.6))
        alpha = int(rng.uniform(110, 240))
        sd.ellipse((sx - sr, sy - sr, sx + sr, sy + sr), fill=(225, 240, 255, alpha))
    base = Image.alpha_composite(base, stars_layer)

    # 3. 主流星（纺锤发光轨迹）+ 辅助流星
    meteor_glow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    meteor_core = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    gd = ImageDraw.Draw(meteor_glow)
    cd = ImageDraw.Draw(meteor_core)

    def draw_meteor(p1, p2, col_outer, col_core, max_w):
        steps = 120
        x1, y1 = p1
        x2, y2 = p2
        for i in range(steps):
            t = i / (steps - 1)
            px = x1 + (x2 - x1) * t
            py = y1 + (y2 - y1) * t
            # 纺锤轮廓：尾细、中段粗亮、头部微收尖
            env = math.sin(math.pi * (t ** 0.78)) ** 1.15
            rad_o = max(1.0, max_w * 2.2 * env)
            rad_c = max(0.8, max_w * 0.72 * env)
            ao = int(min(255, 210 * env))
            ac = int(min(255, 255 * (env ** 0.7)))
            gd.ellipse((px - rad_o, py - rad_o, px + rad_o, py + rad_o), fill=(*col_outer, ao))
            cd.ellipse((px - rad_c, py - rad_c, px + rad_c, py + rad_c), fill=(*col_core, ac))

    draw_meteor((190, 210), (805, 650), (56, 189, 248), (240, 252, 255), max_w=24)
    draw_meteor((430, 150), (770, 385), (129, 140, 248), (236, 242, 255), max_w=12)

    meteor_glow = meteor_glow.filter(ImageFilter.GaussianBlur(radius=20))
    meteor_core = meteor_core.filter(ImageFilter.GaussianBlur(radius=3))
    base = Image.alpha_composite(base, meteor_glow)
    base = Image.alpha_composite(base, meteor_core)

    # 4. 底部暗色雪山剪影
    mtn = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    md = ImageDraw.Draw(mtn)
    poly = [
        (0, size),
        (0, int(size * 0.78)),
        (int(size * 0.24), int(size * 0.64)),
        (int(size * 0.44), int(size * 0.74)),
        (int(size * 0.72), int(size * 0.58)),
        (size, int(size * 0.73)),
        (size, size),
    ]
    md.polygon(poly, fill=(10, 14, 24, 245))
    base = Image.alpha_composite(base, mtn)

    # 5. macOS Sonoma 风格圆角矩形蒙版 + 细微高光边框
    mask = Image.new("L", (size, size), 0)
    mask_draw = ImageDraw.Draw(mask)
    pad = 44
    radius = 216
    mask_draw.rounded_rectangle((pad, pad, size - pad, size - pad), radius=radius, fill=255)

    final = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    final.paste(base, (0, 0), mask)

    border = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bd = ImageDraw.Draw(border)
    bd.rounded_rectangle(
        (pad + 2, pad + 2, size - pad - 2, size - pad - 2),
        radius=radius - 2,
        outline=(148, 185, 255, 65),
        width=4,
    )
    final = Image.alpha_composite(final, border)

    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / "app_icon.png"
    ico_path = out_dir / "app_icon.ico"
    final.save(png_path, format="PNG")
    final.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (32, 32), (16, 16)])
    return png_path


if __name__ == "__main__":
    p = generate_icon(Path(__file__).resolve().parent)
    print("Generated icon:", p)
