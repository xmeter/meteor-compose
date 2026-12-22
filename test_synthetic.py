#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
端到端自测脚本：验证星点对齐、自动/手动地景遮罩、单条流星独立图层输出、
以及含多独立图层的 PTGui .pts 工程导出。
"""

import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from meteor_extractor import DEFAULT_CONFIG, run_pipeline


def draw_star_field(w: int, h: int, stars_xy: np.ndarray, stars_mag: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.float32)
    yy = np.linspace(0.06, 0.13, h, dtype=np.float32)[:, None]
    img[:, :, 0] = yy * 0.55
    img[:, :, 1] = yy * 0.72
    img[:, :, 2] = yy * 1.25

    for (x, y), mag in zip(stars_xy, stars_mag):
        if x < -10 or y < -10 or x > w + 10 or y > h + 10:
            continue
        ix, iy = int(round(x)), int(round(y))
        r = 5
        x0, x1 = max(0, ix - r), min(w, ix + r + 1)
        y0, y1 = max(0, iy - r), min(h, iy + r + 1)
        if x0 >= x1 or y0 >= y1:
            continue
        gx, gy = np.meshgrid(np.arange(x0, x1), np.arange(y0, y1))
        sig = 1.15 + 0.55 * mag
        g = np.exp(-((gx - x) ** 2 + (gy - y) ** 2) / (2 * sig * sig)) * (0.45 + 0.55 * mag)
        tint = rng.uniform([0.85, 0.90, 0.95], [1.0, 1.0, 1.0])
        img[y0:y1, x0:x1] += g[:, :, None] * tint[None, None, :]

    img += rng.normal(0.0, 0.006, img.shape).astype(np.float32)
    return np.clip(img, 0.0, 1.0)


def build_mountain_silhouette(w: int, h: int) -> np.ndarray:
    """生成模拟雪山剪影地景遮罩 (1.0=山体地景, 0.0=天空)。"""
    xs = np.linspace(0, 1, w)
    ridge = (
        0.72 * h
        - 0.14 * h * np.exp(-((xs - 0.28) / 0.14) ** 2)
        - 0.18 * h * np.exp(-((xs - 0.72) / 0.16) ** 2)
        - 0.04 * h * np.sin(xs * 14.0)
    )
    yy = np.arange(h)[:, None]
    return (yy >= ridge[None, :]).astype(np.float32)


def draw_spindle_meteor(
    img: np.ndarray,
    p1: tuple,
    p2: tuple,
    color_rgb: tuple,
    max_width: float = 3.8,
    spindle: bool = True,
) -> None:
    h, w = img.shape[:2]
    ax, ay = p1
    bx, by = p2
    vx, vy = bx - ax, by - ay
    denom = vx * vx + vy * vy

    x0 = max(0, int(min(ax, bx) - 16))
    x1 = min(w, int(max(ax, bx) + 16))
    y0 = max(0, int(min(ay, by) - 16))
    y1 = min(h, int(max(ay, by) + 16))
    yy, xx = np.mgrid[y0:y1, x0:x1]

    t = ((xx - ax) * vx + (yy - ay) * vy) / denom
    inside = (t >= 0.0) & (t <= 1.0)
    tc = np.clip(t, 0.0, 1.0)
    px, py = ax + tc * vx, ay + tc * vy
    dist = np.hypot(xx - px, yy - py)

    if spindle:
        env = np.sin(np.pi * tc) ** 1.6
        sig = 0.7 + max_width * env
        intensity = env * np.exp(-(dist ** 2) / (2.0 * (sig ** 2)))
    else:
        sig = 1.6
        intensity = 0.75 * np.exp(-(dist ** 2) / (2.0 * (sig ** 2)))

    intensity *= inside.astype(np.float32)
    col = np.array(color_rgb, dtype=np.float32)[None, None, :]
    img[y0:y1, x0:x1] += intensity[:, :, None] * col


def warp_stars_and_image(base_img: np.ndarray, angle_deg: float, scale: float, tx: float, ty: float) -> np.ndarray:
    h, w = base_img.shape[:2]
    M = cv2.getRotationMatrix2D((w * 0.5, h * 0.5), angle_deg, scale)
    M[0, 2] += tx
    M[1, 2] += ty
    return cv2.warpAffine(base_img, M, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


def main() -> None:
    rng = np.random.default_rng(42)
    base_dir = Path(__file__).resolve().parent / "synthetic_demo"
    seq_dir = base_dir / "seq"
    out_dir = base_dir / "out"
    seq_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    w, h = 1200, 800
    n_stars = 180
    stars_xy = np.column_stack([rng.uniform(40, w - 40, n_stars), rng.uniform(40, h - 40, n_stars)])
    stars_mag = rng.uniform(0.25, 1.0, n_stars) ** 0.7

    base_sky = draw_star_field(w, h, stars_xy, stars_mag, rng)

    # 背景图：施加旋转/缩放/平移，再叠加暗色山体地景剪影
    bg_sky = warp_stars_and_image(base_sky, angle_deg=-4.5, scale=1.06, tx=38.0, ty=-24.0)
    gt_fg = build_mountain_silhouette(w, h)
    mountain_color = np.array([0.015, 0.018, 0.022], dtype=np.float32)[None, None, :]
    bg_img = bg_sky * (1.0 - gt_fg[:, :, None]) + mountain_color * gt_fg[:, :, None]
    bg_path = base_dir / "background.jpg"
    cv2.imencode(".jpg", cv2.cvtColor(np.clip(bg_img * 255, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR),
                 [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tofile(str(bg_path))

    # 生成 8 帧连续序列
    n_frames = 8
    for i in range(n_frames):
        frame = base_sky.copy()
        # 帧 1：绿色流星（1 帧，位于天空，应输出独立图层 #1）
        if i == 1:
            draw_spindle_meteor(frame, (220, 140), (470, 300), (0.35, 1.0, 0.55), max_width=3.6, spindle=True)
        # 帧 3-4：洋红火流星（跨 2 帧且尾部划过山体上方，应合并为独立图层 #2 并被山体遮罩裁剪）
        if i == 3:
            draw_spindle_meteor(frame, (720, 260), (880, 460), (1.0, 0.42, 0.85), max_width=4.0, spindle=True)
        if i == 4:
            draw_spindle_meteor(frame, (750, 298), (940, 560), (0.95, 0.45, 0.82), max_width=3.8, spindle=True)
        # 帧 2-5：连续 4 帧的卫星轨迹（必须剔除）
        if i in (2, 3, 4, 5):
            draw_spindle_meteor(frame, (150, 420), (520, 470), (0.9, 0.9, 0.9), max_width=2.0, spindle=False)
        # 帧 6：纯白无色直线（必须剔除）
        if i == 6:
            draw_spindle_meteor(frame, (560, 380), (820, 430), (0.85, 0.85, 0.85), max_width=2.0, spindle=False)

        drift_ang = (i - 4) * 0.85
        drift_scale = 1.0 + (i - 4) * 0.004
        drift_tx = (i - 4) * 6.5
        drift_ty = (i - 4) * -3.5
        frame_w = warp_stars_and_image(frame, drift_ang, drift_scale, drift_tx, drift_ty)
        frame_path = seq_dir / f"DSC_{i:04d}.jpg"
        cv2.imencode(".jpg", cv2.cvtColor(np.clip(frame_w * 255, 0, 255).astype(np.uint8), cv2.COLOR_RGB2BGR),
                     [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tofile(str(frame_path))

    # 开启自动地景遮罩 + 单条独立图层 + PTGui 多图层模式
    cfg = dict(DEFAULT_CONFIG)
    cfg["auto_foreground_mask"] = True
    cfg["export_individual_layers"] = True
    cfg["ptgui_layer_mode"] = "individual"

    report = run_pipeline(seq_dir, bg_path, out_dir, cfg)
    print("\n=== 自测结果汇总 ===")
    print(json.dumps({
        "seq_to_bg_rms_px": report["seq_to_bg_alignment"]["rms_px"],
        "seq_to_bg_inliers": report["seq_to_bg_alignment"]["inliers"],
        "foreground_coverage_ratio": report["foreground_coverage_ratio"],
        "meteors_accepted_count": report["meteors_accepted_count"],
        "individual_layers_count": report["individual_layers_count"],
        "ptgui_image_count": report["ptgui_image_count"],
    }, ensure_ascii=False, indent=2))

    # 验证自动地景遮罩成功裁剪掉落入山体内部的流星像素
    fg_saved = np.array(Image.open(out_dir / "foreground_mask.png"), dtype=np.float32) / 255.0
    combined_rgba = np.array(Image.open(out_dir / "meteors_layer.png"), dtype=np.float32) / 255.0
    deep_fg = gt_fg > 0.5
    # 深入山体内部 (向下 15px) 的流星 Alpha 应接近 0
    deep_fg_eroded = cv2.erode(deep_fg.astype(np.uint8), np.ones((25, 25), np.uint8)) > 0
    leak = float(combined_rgba[:, :, 3][deep_fg_eroded].max()) if np.any(deep_fg_eroded) else 0.0
    print(f"山体内部流星残留最大 Alpha: {leak:.4f}")

    assert report["seq_to_bg_alignment"]["rms_px"] < 1.5, "星点对齐误差过大"
    assert report["foreground_coverage_ratio"] > 0.2, "自动地景遮罩未检测到山体"
    assert report["individual_layers_count"] == 2, f"预期输出 2 个独立流星图层(1帧 + 2帧合并)，实际 {report['individual_layers_count']}"
    assert report["ptgui_image_count"] == 3, f"预期 PTGui 含背景+2条流星共3层，实际 {report['ptgui_image_count']}"
    assert leak < 0.02, f"地景遮罩裁剪不彻底，山体内部残留 Alpha={leak}"
    assert (out_dir / "foreground_mask.png").exists()
    assert (out_dir / "meteors_layer.png").exists()
    assert (out_dir / "meteor_project.pts").exists()
    print("\n全部自测断言通过!")


if __name__ == "__main__":
    main()
