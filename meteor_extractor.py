#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
流星雨自动识别、星点对齐、地景遮罩、单条独立图层提取与 PTGui 工程导出工具
Meteor Shower Extractor & PTGui Exporter

流程：
1. 读取背景图、可选地景遮罩（或自动地景分割）与流星序列图（支持 EXIF 时间排序、中文路径）。
2. 星点检测（自动排除地景区域）+ 三角星象几何匹配（平移 / 旋转 / 缩放 / 透视变换），先序列内对齐，再与背景图对齐。
3. 基于相邻帧中值背景差分检测突然变亮区域，按三大物理特征筛选流星：
   - 纺锤状（细长比 + 线性度 + 两端收尖/中间更亮）
   - 有颜色（去背景后的 HSV 饱和度 / RGB 色度）
   - 序列中最多连续出现 2 帧（剔除卫星、飞机等 >=3 帧连续轨迹）
4. 应用地景遮罩，将每条流星分别输出为独立 RGBA 透明 PNG 图层（同一条跨 2 帧流星自动合并），同时输出合并总图层 meteors_layer.png。
5. 导出 PTGui 可直接打开的 .pts 工程文件（支持背景 + 单条独立流星图层，或背景 + 合并图层，默认输出 PSD_mask 分层格式）。
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import ExifTags, Image
from scipy.spatial import cKDTree


RAW_EXTS = {
    ".arw", ".cr2", ".cr3", ".nef", ".nrw", ".raf",
    ".dng", ".orf", ".rw2", ".pef", ".srw", ".3fr", ".iiq",
}
FITS_EXTS = {".fit", ".fits", ".fts"}
HEIF_EXTS = {".heic", ".heif", ".avif"}
TIFF_EXTS = {".tif", ".tiff"}
PSD_EXTS = {".psd"}

IMAGE_EXTS = (
    {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
    | TIFF_EXTS
    | RAW_EXTS
    | HEIF_EXTS
    | FITS_EXTS
    | PSD_EXTS
)

# 自动注册 HEIC/HEIF/AVIF 解码插件到 Pillow（若环境已安装 pillow-heif）
try:
    import pillow_heif  # type: ignore
    pillow_heif.register_heif_opener()
except Exception:
    pass

DEFAULT_CONFIG = {
    # 星点检测与对齐参数
    "max_stars_detect": 300,
    "stars_for_triangles": 45,
    "star_sigma": 4.0,
    "star_min_area": 2,
    "star_max_area": 250,
    "triangle_tol": 0.015,
    "match_ransac_thresh": 3.5,
    "transform_mode": "homography",  # similarity | affine | homography

    # 地景遮罩参数（白色=地景遮挡，黑色=天空保留；若反向可设 mask_invert=true）
    "auto_foreground_mask": False,
    "mask_invert": False,
    "mask_feather_px": 2.0,

    # 突然变亮与候选区域检测参数
    "diff_sigma": 5.0,
    "min_diff_value": 0.055,         # [0, 1] 归一化亮度差阈值
    "neighbor_radius": 2,            # 使用前后各 N 帧中值作为背景
    "morph_close_px": 5,

    # 特征 1：纺锤状
    "min_length_px": 35.0,
    "min_aspect_ratio": 4.0,
    "min_linearity": 0.92,
    "min_spindle_ratio": 1.25,       # 中间亮度/两端亮度 >= 该值

    # 特征 2：有颜色
    "min_saturation": 0.16,          # 去背景核心区域的平均 HSV 饱和度
    "min_chroma_ratio": 0.12,        # (max(R,G,B)-min(R,G,B)) / (max+eps)

    # 特征 3：最多连续出现两帧
    "max_consecutive_frames": 2,
    "track_dist_px": 28.0,
    "track_angle_tol_deg": 20.0,

    # 提取与独立图层参数
    "mask_half_width_scale": 1.6,
    "gain": 1.15,
    "export_individual_layers": True,
    "merge_multiframe_meteor_layer": True,  # 跨 2 帧的同一条流星合并到单个独立图层
    "min_visible_alpha": 0.03,              # 地景遮罩裁剪后仍需保留的最低不透明度

    # PTGui 导出参数
    "ptgui_hfov_deg": 60.0,
    "ptgui_output_format": "PSD_mask",
    "ptgui_layer_mode": "individual",       # individual | combined
    "export_debug": True,
    "export_preview": True,
}


@dataclass
class MeteorCandidate:
    frame_idx: int
    frame_name: str
    cand_id: int
    bbox: Tuple[int, int, int, int]          # x, y, w, h (in seq_ref coords)
    centroid: Tuple[float, float]
    p1: Tuple[float, float]                  # endpoint 1
    p2: Tuple[float, float]                  # endpoint 2
    angle_deg: float
    length_px: float
    width_px: float
    aspect_ratio: float
    linearity: float
    spindle_ratio: float
    saturation: float
    chroma_ratio: float
    peak_diff: float
    mean_rgb: Tuple[float, float, float]
    accepted: bool = False
    track_id: int = -1
    track_len: int = 1
    reject_reasons: List[str] = field(default_factory=list)


def natural_sort_key(path: Path):
    parts = re.split(r"(\d+)", path.name)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def get_exif_datetime(path: Path) -> Optional[str]:
    """优先使用 Pillow，其次使用 exifread（支持相机 RAW 与 TIFF）提取拍摄时间。"""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                for tag_id, val in exif.items():
                    tag = ExifTags.TAGS.get(tag_id, tag_id)
                    if tag in ("DateTimeOriginal", "DateTime"):
                        return str(val)
    except Exception:
        pass
    try:
        import exifread  # type: ignore
        with open(path, "rb") as f:
            tags = exifread.process_file(f, details=False, stop_tag="EXIF DateTimeOriginal")
        for key in ("EXIF DateTimeOriginal", "Image DateTime"):
            if key in tags:
                return str(tags[key])
    except Exception:
        pass
    return None


def estimate_hfov_from_exif(path: Path, default_fov: float = 60.0) -> float:
    """尝试从背景图 EXIF（含 RAW）估算水平视角 (35mm 等效焦距)。"""
    f35 = None
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            if exif:
                for tag_id, val in exif.items():
                    if ExifTags.TAGS.get(tag_id) == "FocalLengthIn35mmFilm":
                        f35 = float(val)
                        break
    except Exception:
        pass
    if not f35:
        try:
            import exifread  # type: ignore
            with open(path, "rb") as f:
                tags = exifread.process_file(f, details=False)
            tag = tags.get("EXIF FocalLengthIn35mmFilm") or tags.get("EXIF FocalLength")
            if tag is not None:
                vals = getattr(tag, "values", None)
                if vals:
                    v0 = vals[0]
                    f35 = float(v0.num) / float(v0.den) if hasattr(v0, "num") and v0.den else float(v0)
        except Exception:
            pass
    if f35 and f35 > 1:
        return float(np.degrees(2.0 * np.arctan(36.0 / (2.0 * f35))))
    return default_fov


def _normalize_array_to_rgb_float(arr: np.ndarray) -> np.ndarray:
    """将任意位深/通道数的图像数组统一转换为 float32 RGB [0, 1]。"""
    if arr.ndim == 2:
        arr = np.stack([arr, arr, arr], axis=-1)
    elif arr.ndim == 3 and arr.shape[0] in (3, 4) and arr.shape[2] not in (3, 4):
        # FITS 常见 (C, H, W) 排列转换为 (H, W, C)
        arr = np.transpose(arr[:3], (1, 2, 0))
    elif arr.ndim == 3 and arr.shape[2] >= 4:
        arr = arr[:, :, :3]

    if arr.dtype == np.uint8:
        return np.clip(arr.astype(np.float32) / 255.0, 0.0, 1.0)
    if arr.dtype == np.uint16:
        return np.clip(arr.astype(np.float32) / 65535.0, 0.0, 1.0)
    f = arr.astype(np.float32)
    f = np.nan_to_num(f, nan=0.0, posinf=1.0, neginf=0.0)
    f_min, f_max = float(f.min()), float(f.max())
    if f_max > 1.0 or f_min < 0.0:
        if f_max > f_min:
            f = (f - f_min) / (f_max - f_min)
        else:
            f = np.zeros_like(f)
    return np.clip(f, 0.0, 1.0)


def load_image_rgb_float(path: Path) -> np.ndarray:
    """
    统一图像解码器：返回 float32 RGB [0, 1]，完整支持中文路径与以下格式：
    - 相机 RAW (.arw/.cr2/.cr3/.nef/.raf/.dng/.orf/.rw2 等，rawpy)
    - 16/32-bit 与压缩 TIFF (.tif/.tiff，tifffile + imagecodecs)
    - Apple HEIC/HEIF/AVIF & WebP (pillow-heif + Pillow)
    - Photoshop PSD (.psd，psd-tools)
    - 天文 FITS (.fit/.fits/.fts，astropy)
    - 常规 JPG / PNG / BMP (OpenCV + Pillow)
    """
    ext = path.suffix.lower()

    if ext in RAW_EXTS:
        try:
            import rawpy  # type: ignore
            with rawpy.imread(str(path)) as raw:
                rgb = raw.postprocess(use_camera_wb=True, output_bps=16, no_auto_bright=False)
            return _normalize_array_to_rgb_float(rgb)
        except ImportError as exc:
            raise RuntimeError(f"读取 RAW 文件 {path.name} 需要安装 rawpy：pip install rawpy") from exc

    if ext in FITS_EXTS:
        try:
            from astropy.io import fits  # type: ignore
            with fits.open(str(path)) as hdul:
                data = None
                for hdu in hdul:
                    if hdu.data is not None:
                        data = hdu.data
                        break
            if data is None:
                raise IOError(f"FITS 文件不包含图像数据: {path}")
            return _normalize_array_to_rgb_float(np.asarray(data))
        except ImportError as exc:
            raise RuntimeError(f"读取 FITS 文件 {path.name} 需要安装 astropy：pip install astropy") from exc

    if ext in PSD_EXTS:
        try:
            from psd_tools import PSDImage  # type: ignore
            psd = PSDImage.open(str(path))
            pil_img = psd.composite().convert("RGB")
            return _normalize_array_to_rgb_float(np.asarray(pil_img))
        except ImportError as exc:
            raise RuntimeError(f"读取 PSD 文件 {path.name} 需要安装 psd-tools：pip install psd-tools") from exc

    if ext in TIFF_EXTS:
        try:
            import tifffile  # type: ignore
            arr = tifffile.imread(str(path))
            return _normalize_array_to_rgb_float(np.asarray(arr))
        except Exception:
            pass

    if ext in HEIF_EXTS or ext == ".webp":
        try:
            with Image.open(path) as pil_img:
                return _normalize_array_to_rgb_float(np.asarray(pil_img.convert("RGB")))
        except Exception as exc:
            raise IOError(f"无法读取 {ext} 图像 {path.name}（请确认已安装 pillow-heif）: {exc}") from exc

    raw_bytes = np.fromfile(str(path), dtype=np.uint8)
    img = cv2.imdecode(raw_bytes, cv2.IMREAD_UNCHANGED)
    if img is not None:
        if img.ndim == 2:
            img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif img.shape[2] == 4:
            img = img[:, :, :3]
        rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        return _normalize_array_to_rgb_float(rgb)

    # 兜底使用 Pillow 解码
    with Image.open(path) as pil_img:
        return _normalize_array_to_rgb_float(np.asarray(pil_img.convert("RGB")))


def save_image_rgba_png(path: Path, rgba_float: np.ndarray) -> None:
    rgba_u8 = np.clip(rgba_float * 255.0 + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(rgba_u8, mode="RGBA").save(str(path), format="PNG")


def save_image_gray_png(path: Path, gray_float: np.ndarray) -> None:
    u8 = np.clip(gray_float * 255.0 + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(u8, mode="L").save(str(path), format="PNG")


def save_image_rgb_jpg(path: Path, rgb_float: np.ndarray, quality: int = 92) -> None:
    rgb_u8 = np.clip(rgb_float * 255.0 + 0.5, 0, 255).astype(np.uint8)
    Image.fromarray(rgb_u8, mode="RGB").save(str(path), format="JPEG", quality=quality)


def to_luminance(rgb: np.ndarray) -> np.ndarray:
    return 0.2126 * rgb[:, :, 0] + 0.7152 * rgb[:, :, 1] + 0.0722 * rgb[:, :, 2]


def robust_sigma(arr: np.ndarray) -> float:
    med = float(np.median(arr))
    mad = float(np.median(np.abs(arr - med)))
    return max(1e-6, 1.4826 * mad)


def list_sequence_images(seq_dir: Path) -> List[Path]:
    files = [p for p in seq_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    if not files:
        raise FileNotFoundError(f"序列目录中未找到图片文件: {seq_dir}")

    dated = []
    all_have_exif = True
    for p in files:
        dt = get_exif_datetime(p)
        if dt is None:
            all_have_exif = False
            break
        dated.append((dt, natural_sort_key(p), p))
    if all_have_exif and len(dated) == len(files):
        dated.sort(key=lambda x: (x[0], x[1]))
        return [x[2] for x in dated]
    files.sort(key=natural_sort_key)
    return files


# ---------------------------------------------------------------------------
# 0. 地景遮罩加载与自动地平线分割
# ---------------------------------------------------------------------------

def load_foreground_mask(
    mask_path: Path,
    target_hw: Tuple[int, int],
    invert: bool = False,
    feather_px: float = 2.0,
) -> np.ndarray:
    """
    读取地景遮罩，返回 float32 数组 [0, 1]，其中 1.0 表示地景（遮挡区），0.0 表示天空（保留区）。
    默认约定：输入图白色=地景、黑色=天空；若输入为天空选区蒙版（白色=天空），设置 invert=True。
    """
    raw_bytes = np.fromfile(str(mask_path), dtype=np.uint8)
    m = cv2.imdecode(raw_bytes, cv2.IMREAD_UNCHANGED)
    if m is None:
        # 兜底通过统一解码器读取 PSD / 16-bit TIFF / HEIC 蒙版
        rgb_m = load_image_rgb_float(mask_path)
        m = np.clip(to_luminance(rgb_m) * 255.0, 0, 255).astype(np.uint8)

    if m.ndim == 3:
        if m.shape[2] == 4:
            # 若 RGB 全黑且 Alpha 有内容，优先用 Alpha 作为遮罩
            if int(m[:, :, :3].max()) == 0 and int(m[:, :, 3].max()) > 0:
                m = m[:, :, 3]
            else:
                m = cv2.cvtColor(m[:, :, :3], cv2.COLOR_BGR2GRAY)
        else:
            m = cv2.cvtColor(m, cv2.COLOR_BGR2GRAY)

    if m.dtype == np.uint16:
        fg = m.astype(np.float32) / 65535.0
    else:
        fg = m.astype(np.float32) / 255.0

    th, tw = target_hw
    if fg.shape != (th, tw):
        fg = cv2.resize(fg, (tw, th), interpolation=cv2.INTER_LINEAR)

    if invert:
        fg = 1.0 - fg

    fg = np.clip(fg, 0.0, 1.0)
    if feather_px > 0.2:
        k = max(3, int(round(feather_px * 3)) | 1)
        fg = cv2.GaussianBlur(fg, (k, k), feather_px)
    return np.clip(fg, 0.0, 1.0)


def estimate_auto_foreground_mask(
    bg_rgb: np.ndarray,
    feather_px: float = 2.0,
) -> np.ndarray:
    """
    面向夜空/山体剪影场景的自动地景遮罩估计：
    1. 降采样平滑去星点，避免亮星干扰边缘。
    2. 结合“上方天空更亮/更偏蓝 + 下方地景更暗 + 垂直亮度跃变”用动态规划寻找平滑地平线 y(x)。
    返回 float32 [0, 1]（1.0 = 地景遮挡区，0.0 = 天空保留区）。
    """
    h, w = bg_rgb.shape[:2]
    scale = min(1.0, 480.0 / max(h, w))
    sw = max(64, int(round(w * scale)))
    sh = max(64, int(round(h * scale)))

    small = cv2.resize(bg_rgb, (sw, sh), interpolation=cv2.INTER_AREA)
    # 形态学开运算去除亮星，保留大尺度天空/山体亮度分布
    k_star = max(5, (min(sh, sw) // 45) | 1)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k_star, k_star))
    smooth_rgb = cv2.morphologyEx(small, cv2.MORPH_OPEN, kernel)
    smooth_rgb = cv2.GaussianBlur(smooth_rgb, (7, 7), 0)

    lum = to_luminance(smooth_rgb)
    # 蓝红差有助于区分夜空（偏蓝青）和暗剪影地景
    sky_score = lum + 0.35 * np.clip(smooth_rgb[:, :, 2] - smooth_rgb[:, :, 0], -0.2, 0.5)

    # 计算每一行作为地平线时的分割代价：上方应接近天空均亮，下方应接近暗地景
    top_ref = float(np.percentile(sky_score[: max(1, sh // 3), :], 60))
    bot_ref = float(np.percentile(sky_score[int(sh * 0.8):, :], 35))

    # 若上下几乎无亮度差异（纯天空画面），直接返回全 0（无地景）
    if top_ref - bot_ref < 0.012:
        return np.zeros((h, w), dtype=np.float32)

    # 垂直向下梯度（天空 -> 地景为负，取 -dy 为正边界响应）
    grad_y = -cv2.Sobel(sky_score, cv2.CV_32F, 0, 1, ksize=3)
    grad_norm = np.clip(grad_y, 0.0, None)
    g_max = float(np.percentile(grad_norm, 99)) + 1e-6
    grad_norm = np.clip(grad_norm / g_max, 0.0, 1.5)

    # 逐像素区域划分代价值（每列累积和）
    sky_err = (sky_score - top_ref) ** 2
    fg_err = (sky_score - bot_ref) ** 2
    cum_sky = np.cumsum(sky_err, axis=0)
    cum_fg_total = np.sum(fg_err, axis=0, keepdims=True)
    cum_fg_below = cum_fg_total - np.cumsum(fg_err, axis=0)
    region_cost = (cum_sky + cum_fg_below) / max(1, sh)
    r_scale = float(np.percentile(region_cost, 95)) + 1e-6
    node_cost = (region_cost / r_scale) - 0.55 * grad_norm

    # 限制地平线位于画面 15% ~ 98% 高度区间
    y_min = int(sh * 0.15)
    y_max = sh - 1
    dp = np.full((sh, sw), 1e9, dtype=np.float32)
    back = np.zeros((sh, sw), dtype=np.int32)
    dp[y_min:y_max + 1, 0] = node_cost[y_min:y_max + 1, 0]

    max_step = 4
    smooth_w = 0.045
    for x in range(1, sw):
        prev = dp[:, x - 1]
        for y in range(y_min, y_max + 1):
            y0 = max(y_min, y - max_step)
            y1 = min(y_max, y + max_step)
            cand = prev[y0:y1 + 1] + smooth_w * np.abs(np.arange(y0, y1 + 1) - y)
            best_rel = int(np.argmin(cand))
            dp[y, x] = node_cost[y, x] + float(cand[best_rel])
            back[y, x] = y0 + best_rel

    horizon = np.zeros(sw, dtype=np.int32)
    horizon[sw - 1] = y_min + int(np.argmin(dp[y_min:y_max + 1, sw - 1]))
    for x in range(sw - 2, -1, -1):
        horizon[x] = back[horizon[x + 1], x + 1]

    # 构造小图地景遮罩（y >= horizon[x] 为地景 1.0）
    mask_small = np.zeros((sh, sw), dtype=np.float32)
    for x in range(sw):
        mask_small[horizon[x]:, x] = 1.0

    fg_mask = cv2.resize(mask_small, (w, h), interpolation=cv2.INTER_LINEAR)
    if feather_px > 0.2:
        k = max(3, int(round(feather_px * 3)) | 1)
        fg_mask = cv2.GaussianBlur(fg_mask, (k, k), feather_px)
    return np.clip(fg_mask, 0.0, 1.0)


# ---------------------------------------------------------------------------
# 1. 星点检测与几何星象对齐
# ---------------------------------------------------------------------------

def detect_stars(
    rgb: np.ndarray,
    sigma: float = 4.0,
    min_area: int = 2,
    max_area: int = 250,
    max_stars: int = 300,
    sky_mask: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """检测星点亚像素质心 (N, 2) [x, y] 与亮度权重 (N,)，可选传入天空遮罩排除地景。"""
    lum = to_luminance(rgb)
    h, w = lum.shape
    k = max(15, (min(h, w) // 80) | 1)
    bg = cv2.GaussianBlur(lum, (k, k), 0)
    hp = np.clip(lum - bg, 0.0, None)

    if sky_mask is not None:
        valid_sky = sky_mask > 0.5
        if np.any(valid_sky):
            noise = robust_sigma(hp[valid_sky])
        else:
            noise = robust_sigma(hp)
        thresh = max(0.025, sigma * noise)
        mask = ((hp > thresh) & valid_sky).astype(np.uint8)
    else:
        noise = robust_sigma(hp)
        thresh = max(0.025, sigma * noise)
        mask = (hp > thresh).astype(np.uint8)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    coords: List[Tuple[float, float]] = []
    fluxes: List[float] = []

    for lbl in range(1, num_labels):
        area = int(stats[lbl, cv2.CC_STAT_AREA])
        if area < min_area or area > max_area:
            continue
        x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
        y0 = int(stats[lbl, cv2.CC_STAT_TOP])
        bw = int(stats[lbl, cv2.CC_STAT_WIDTH])
        bh = int(stats[lbl, cv2.CC_STAT_HEIGHT])
        if max(bw, bh) / max(1, min(bw, bh)) > 3.2 and max(bw, bh) > 8:
            continue

        patch_lbl = labels[y0:y0 + bh, x0:x0 + bw] == lbl
        patch_val = hp[y0:y0 + bh, x0:x0 + bw] * patch_lbl
        flux = float(patch_val.sum())
        if flux <= 0:
            continue
        ys, xs = np.mgrid[y0:y0 + bh, x0:x0 + bw]
        cx = float((xs * patch_val).sum() / flux)
        cy = float((ys * patch_val).sum() / flux)
        coords.append((cx, cy))
        fluxes.append(flux)

    if not coords:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0,), dtype=np.float32)

    coords_arr = np.array(coords, dtype=np.float32)
    flux_arr = np.array(fluxes, dtype=np.float32)
    order = np.argsort(flux_arr)[::-1][:max_stars]
    return coords_arr[order], flux_arr[order]


def _build_triangle_invariants(pts: np.ndarray, k_neighbors: int = 8) -> Tuple[np.ndarray, np.ndarray]:
    """构建基于局部近邻三角形的平移/旋转/缩放不变特征。"""
    n = len(pts)
    if n < 3:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)

    tree = cKDTree(pts)
    k = min(k_neighbors + 1, n)
    _, idxs = tree.query(pts, k=k)

    invariants = []
    triplets = []
    seen = set()

    for i in range(n):
        neigh = idxs[i, 1:]
        m = len(neigh)
        for a in range(m):
            for b in range(a + 1, m):
                j, l = int(neigh[a]), int(neigh[b])
                key = tuple(sorted((i, j, l)))
                if key in seen:
                    continue
                seen.add(key)

                d01 = float(np.linalg.norm(pts[key[0]] - pts[key[1]]))
                d12 = float(np.linalg.norm(pts[key[1]] - pts[key[2]]))
                d20 = float(np.linalg.norm(pts[key[2]] - pts[key[0]]))
                edge_pairs = [
                    (d12, key[0]),
                    (d20, key[1]),
                    (d01, key[2]),
                ]
                edge_pairs.sort(key=lambda t: t[0])
                e_min, v0 = edge_pairs[0]
                e_mid, v1 = edge_pairs[1]
                e_max, v2 = edge_pairs[2]
                if e_max < 12.0:
                    continue
                invariants.append((e_min / e_max, e_mid / e_max))
                triplets.append((v0, v1, v2))

    if not invariants:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 3), dtype=np.int32)
    return np.array(invariants, dtype=np.float32), np.array(triplets, dtype=np.int32)


def _match_stars_by_triangles(
    src_pts: np.ndarray,
    dst_pts: np.ndarray,
    max_stars: int = 45,
    tol: float = 0.015,
) -> Tuple[np.ndarray, np.ndarray]:
    """用三角星象匹配找出 src -> dst 的星点对应关系。"""
    s_pts = src_pts[:max_stars]
    d_pts = dst_pts[:max_stars]
    s_inv, s_tri = _build_triangle_invariants(s_pts)
    d_inv, d_tri = _build_triangle_invariants(d_pts)
    if len(s_inv) == 0 or len(d_inv) == 0:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 2), dtype=np.float32)

    tree = cKDTree(d_inv)
    matches = tree.query_ball_point(s_inv, r=tol)

    vote: Dict[Tuple[int, int], int] = {}
    for si, d_list in enumerate(matches):
        if len(d_list) > 5:
            continue
        sv = s_tri[si]
        for di in d_list:
            dv = d_tri[di]
            for k in range(3):
                pair = (int(sv[k]), int(dv[k]))
                vote[pair] = vote.get(pair, 0) + 1

    if not vote:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 2), dtype=np.float32)

    sorted_pairs = sorted(vote.items(), key=lambda kv: kv[1], reverse=True)
    used_s = set()
    used_d = set()
    matched_s = []
    matched_d = []
    for (si, di), cnt in sorted_pairs:
        if cnt < 2:
            break
        if si in used_s or di in used_d:
            continue
        used_s.add(si)
        used_d.add(di)
        matched_s.append(s_pts[si])
        matched_d.append(d_pts[di])

    if len(matched_s) < 4:
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 2), dtype=np.float32)
    return np.array(matched_s, dtype=np.float32), np.array(matched_d, dtype=np.float32)


def _refine_matches_with_transform(
    H: np.ndarray, src_all: np.ndarray, dst_all: np.ndarray, max_dist: float = 5.0
) -> Tuple[np.ndarray, np.ndarray]:
    """用初估变换矩阵回投所有星点，扩大高质量控制点集合。"""
    src_h = cv2.perspectiveTransform(src_all.reshape(-1, 1, 2), H).reshape(-1, 2)
    tree = cKDTree(dst_all)
    dists, idxs = tree.query(src_h, k=1)
    good = dists < max_dist
    if not np.any(good):
        return np.zeros((0, 2), dtype=np.float32), np.zeros((0, 2), dtype=np.float32)
    return src_all[good], dst_all[idxs[good]]


def estimate_star_transform(
    src_stars: np.ndarray,
    dst_stars: np.ndarray,
    cfg: dict,
) -> Tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """计算 src -> dst 的 3x3 变换矩阵 H。"""
    m_src, m_dst = _match_stars_by_triangles(
        src_stars,
        dst_stars,
        max_stars=int(cfg["stars_for_triangles"]),
        tol=float(cfg["triangle_tol"]),
    )
    if len(m_src) < 3:
        raise RuntimeError(f"星点匹配不足（仅匹配到 {len(m_src)} 对），请检查照片清晰度或调大 triangle_tol。")

    thresh = float(cfg["match_ransac_thresh"])
    mode = str(cfg["transform_mode"]).lower()

    aff_init, inl_init = cv2.estimateAffinePartial2D(
        m_src, m_dst, method=cv2.RANSAC, ransacReprojThreshold=thresh, maxIters=3000
    )
    if aff_init is None:
        raise RuntimeError("RANSAC 无法估计星点对齐变换矩阵。")
    H_init = np.eye(3, dtype=np.float64)
    H_init[:2, :] = aff_init

    r_src, r_dst = _refine_matches_with_transform(H_init, src_stars, dst_stars, max_dist=thresh * 1.8)
    if len(r_src) < 4:
        mask = inl_init.ravel().astype(bool) if inl_init is not None else np.ones(len(m_src), bool)
        r_src, r_dst = m_src[mask], m_dst[mask]

    H_final = H_init
    inlier_mask = np.ones(len(r_src), dtype=bool)

    if mode == "homography" and len(r_src) >= 6:
        H_cand, inl = cv2.findHomography(r_src, r_dst, cv2.RANSAC, ransacReprojThreshold=thresh)
        if H_cand is not None and inl is not None and int(inl.sum()) >= 5:
            H_final = H_cand
            inlier_mask = inl.ravel().astype(bool)
    elif mode == "affine" and len(r_src) >= 4:
        aff, inl = cv2.estimateAffine2D(r_src, r_dst, method=cv2.RANSAC, ransacReprojThreshold=thresh)
        if aff is not None and inl is not None and int(inl.sum()) >= 4:
            H_final = np.eye(3, dtype=np.float64)
            H_final[:2, :] = aff
            inlier_mask = inl.ravel().astype(bool)
    else:
        aff, inl = cv2.estimateAffinePartial2D(r_src, r_dst, method=cv2.RANSAC, ransacReprojThreshold=thresh)
        if aff is not None and inl is not None and int(inl.sum()) >= 3:
            H_final = np.eye(3, dtype=np.float64)
            H_final[:2, :] = aff
            inlier_mask = inl.ravel().astype(bool)

    in_src = r_src[inlier_mask]
    in_dst = r_dst[inlier_mask]
    proj = cv2.perspectiveTransform(in_src.reshape(-1, 1, 2), H_final).reshape(-1, 2)
    errs = np.linalg.norm(proj - in_dst, axis=1)
    rms = float(np.sqrt(np.mean(errs ** 2))) if len(errs) else float("inf")
    return H_final, in_src, in_dst, rms


# ---------------------------------------------------------------------------
# 2. 流星检测与三维特征筛选（纺锤状 + 有颜色 + <=2 帧）
# ---------------------------------------------------------------------------

def _distance_point_to_segment(
    pt: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]
) -> float:
    px, py = pt
    ax, ay = a
    bx, by = b
    vx, vy = bx - ax, by - ay
    denom = vx * vx + vy * vy
    if denom < 1e-8:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / denom))
    cx, cy = ax + t * vx, ay + t * vy
    return math.hypot(px - cx, py - cy)


def _segment_distance(c1: MeteorCandidate, c2: MeteorCandidate) -> float:
    return min(
        _distance_point_to_segment(c1.p1, c2.p1, c2.p2),
        _distance_point_to_segment(c1.p2, c2.p1, c2.p2),
        _distance_point_to_segment(c1.centroid, c2.p1, c2.p2),
        _distance_point_to_segment(c2.p1, c1.p1, c1.p2),
        _distance_point_to_segment(c2.p2, c1.p1, c1.p2),
        _distance_point_to_segment(c2.centroid, c1.p1, c1.p2),
    )


def _angle_diff_deg(a: float, b: float) -> float:
    d = abs((a - b) % 180.0)
    return min(d, 180.0 - d)


def _compute_color_metrics(diff_rgb_pixels: np.ndarray) -> Tuple[float, float, Tuple[float, float, float]]:
    if len(diff_rgb_pixels) == 0:
        return 0.0, 0.0, (0.0, 0.0, 0.0)

    pix = np.clip(diff_rgb_pixels, 0.0, None)
    max_c = pix.max(axis=1)
    min_c = pix.min(axis=1)
    sat = (max_c - min_c) / (max_c + 1e-6)
    chroma_ratio = float(np.median(sat))

    peak = max(1e-6, float(pix.max()))
    norm_u8 = np.clip((pix / peak) * 255.0, 0, 255).astype(np.uint8).reshape(-1, 1, 3)
    hsv = cv2.cvtColor(norm_u8, cv2.COLOR_RGB2HSV).reshape(-1, 3)
    sat_mean = float(np.median(hsv[:, 1]) / 255.0)
    mean_rgb = tuple(float(v) for v in pix.mean(axis=0))
    return sat_mean, chroma_ratio, mean_rgb


def _compute_spindle_ratio(proj_t: np.ndarray, weights: np.ndarray) -> float:
    if len(proj_t) < 6:
        return 0.0
    t_min, t_max = float(proj_t.min()), float(proj_t.max())
    span = t_max - t_min
    if span < 1.0:
        return 0.0
    tn = (proj_t - t_min) / span

    mid_mask = (tn >= 0.25) & (tn <= 0.75)
    head_mask = tn <= 0.15
    tail_mask = tn >= 0.85

    if not (np.any(mid_mask) and np.any(head_mask) and np.any(tail_mask)):
        return 0.0

    nbins = 12
    bin_idx = np.clip((tn * nbins).astype(int), 0, nbins - 1)
    bin_energy = np.zeros(nbins, dtype=np.float32)
    for b in range(nbins):
        m = bin_idx == b
        if np.any(m):
            bin_energy[b] = float(weights[m].sum())

    mid_val = float(np.mean(bin_energy[3:9]))
    end_val = float(np.mean(np.concatenate([bin_energy[:2], bin_energy[-2:]])))
    return mid_val / (end_val + 1e-6)


def detect_meteors_in_sequence(
    aligned_frames: List[np.ndarray],
    valid_masks: List[np.ndarray],
    frame_names: List[str],
    cfg: dict,
) -> Tuple[List[MeteorCandidate], List[np.ndarray]]:
    n = len(aligned_frames)
    if n < 2:
        raise ValueError("流星序列至少需要 2 张照片才能进行帧间变亮对比。")

    radius = int(cfg["neighbor_radius"])
    diff_sigma = float(cfg["diff_sigma"])
    min_diff = float(cfg["min_diff_value"])
    morph_k = max(1, int(cfg["morph_close_px"]) | 1)

    all_cands: List[MeteorCandidate] = []
    diff_rgbs: List[np.ndarray] = []
    cand_counter = 0

    for i in range(n):
        neighbors = [j for j in range(max(0, i - radius), min(n, i + radius + 1)) if j != i]
        if len(neighbors) < 2 and n >= 3:
            if i == 0:
                neighbors = [1, 2]
            elif i == n - 1:
                neighbors = [n - 3, n - 2]

        bg_stack = np.stack([aligned_frames[j] for j in neighbors], axis=0)
        bg_rgb = np.median(bg_stack, axis=0)

        diff_rgb = np.clip(aligned_frames[i] - bg_rgb, 0.0, 1.0)
        diff_rgbs.append(diff_rgb)

        diff_lum = to_luminance(diff_rgb)
        vmask = valid_masks[i]
        vmask_eroded = cv2.erode(vmask.astype(np.uint8), np.ones((7, 7), np.uint8)) > 0
        valid_vals = diff_lum[vmask_eroded]
        if len(valid_vals) < 100:
            continue

        noise = robust_sigma(valid_vals)
        thresh = max(min_diff, float(np.median(valid_vals)) + diff_sigma * noise)
        bw = ((diff_lum > thresh) & vmask_eroded).astype(np.uint8)

        if morph_k > 1:
            kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (morph_k, morph_k))
            bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, kernel)

        num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(bw, connectivity=8)
        for lbl in range(1, num_labels):
            area = int(stats[lbl, cv2.CC_STAT_AREA])
            if area < 15:
                continue
            x0 = int(stats[lbl, cv2.CC_STAT_LEFT])
            y0 = int(stats[lbl, cv2.CC_STAT_TOP])
            w0 = int(stats[lbl, cv2.CC_STAT_WIDTH])
            h0 = int(stats[lbl, cv2.CC_STAT_HEIGHT])

            comp_mask = labels[y0:y0 + h0, x0:x0 + w0] == lbl
            ys_loc, xs_loc = np.where(comp_mask)
            xs = xs_loc.astype(np.float32) + x0
            ys = ys_loc.astype(np.float32) + y0
            vals = diff_lum[y0:y0 + h0, x0:x0 + w0][comp_mask]
            total_w = float(vals.sum())
            if total_w <= 0:
                continue

            cx = float((xs * vals).sum() / total_w)
            cy = float((ys * vals).sum() / total_w)
            pts = np.stack([xs - cx, ys - cy], axis=1)

            cov = (pts.T * vals) @ pts / total_w
            eigvals, eigvecs = np.linalg.eigh(cov)
            eigvals = np.maximum(eigvals, 1e-6)
            order = np.argsort(eigvals)[::-1]
            v_maj = eigvecs[:, order[0]]
            v_min = eigvecs[:, order[1]]
            linearity = float(eigvals[order[0]] / (eigvals[0] + eigvals[1]))

            proj_t = pts @ v_maj
            proj_n = pts @ v_min
            t_min, t_max = float(proj_t.min()), float(proj_t.max())
            length_px = max(1.0, t_max - t_min)
            width_px = max(1.0, float(np.percentile(proj_n, 95) - np.percentile(proj_n, 5)))
            aspect_ratio = length_px / width_px
            angle_deg = float(math.degrees(math.atan2(float(v_maj[1]), float(v_maj[0]))) % 180.0)

            p1 = (cx + t_min * float(v_maj[0]), cy + t_min * float(v_maj[1]))
            p2 = (cx + t_max * float(v_maj[0]), cy + t_max * float(v_maj[1]))

            spindle_ratio = _compute_spindle_ratio(proj_t, vals)

            peak_diff = float(vals.max())
            core_sel = vals >= 0.35 * peak_diff
            rgb_patch = diff_rgb[y0:y0 + h0, x0:x0 + w0][comp_mask][core_sel]
            sat_mean, chroma_ratio, mean_rgb = _compute_color_metrics(rgb_patch)

            reasons: List[str] = []
            if length_px < float(cfg["min_length_px"]):
                reasons.append(f"too_short({length_px:.1f}px)")
            if aspect_ratio < float(cfg["min_aspect_ratio"]):
                reasons.append(f"low_aspect({aspect_ratio:.2f})")
            if linearity < float(cfg["min_linearity"]):
                reasons.append(f"low_linearity({linearity:.3f})")
            if spindle_ratio < float(cfg["min_spindle_ratio"]):
                reasons.append(f"not_spindle({spindle_ratio:.2f})")
            if sat_mean < float(cfg["min_saturation"]) and chroma_ratio < float(cfg["min_chroma_ratio"]):
                reasons.append(f"low_color(sat={sat_mean:.2f},chr={chroma_ratio:.2f})")

            cand_counter += 1
            all_cands.append(
                MeteorCandidate(
                    frame_idx=i,
                    frame_name=frame_names[i],
                    cand_id=cand_counter,
                    bbox=(x0, y0, w0, h0),
                    centroid=(cx, cy),
                    p1=p1,
                    p2=p2,
                    angle_deg=angle_deg,
                    length_px=length_px,
                    width_px=width_px,
                    aspect_ratio=aspect_ratio,
                    linearity=linearity,
                    spindle_ratio=spindle_ratio,
                    saturation=sat_mean,
                    chroma_ratio=chroma_ratio,
                    peak_diff=peak_diff,
                    mean_rgb=mean_rgb,
                    accepted=(len(reasons) == 0),
                    reject_reasons=reasons,
                )
            )

    streak_indices = [
        idx for idx, c in enumerate(all_cands)
        if c.length_px >= float(cfg["min_length_px"]) and c.aspect_ratio >= float(cfg["min_aspect_ratio"])
    ]

    parent = {idx: idx for idx in streak_indices}

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    dist_tol = float(cfg["track_dist_px"])
    ang_tol = float(cfg["track_angle_tol_deg"])

    for ai in range(len(streak_indices)):
        ia = streak_indices[ai]
        ca = all_cands[ia]
        for bi in range(ai + 1, len(streak_indices)):
            ib = streak_indices[bi]
            cb = all_cands[ib]
            if abs(ca.frame_idx - cb.frame_idx) != 1:
                continue
            if _angle_diff_deg(ca.angle_deg, cb.angle_deg) > ang_tol:
                continue
            if _segment_distance(ca, cb) <= dist_tol:
                union(ia, ib)

    tracks: Dict[int, List[int]] = {}
    for idx in streak_indices:
        r = find(idx)
        tracks.setdefault(r, []).append(idx)

    max_frames = int(cfg["max_consecutive_frames"])
    track_id_counter = 0
    for _, member_idxs in tracks.items():
        track_id_counter += 1
        unique_frames = sorted({all_cands[i].frame_idx for i in member_idxs})
        t_len = len(unique_frames)
        for idx in member_idxs:
            c = all_cands[idx]
            c.track_id = track_id_counter
            c.track_len = t_len
            if t_len > max_frames:
                c.accepted = False
                reason = f"consecutive_frames({t_len}>{max_frames})"
                if reason not in c.reject_reasons:
                    c.reject_reasons.append(reason)

    return all_cands, diff_rgbs


# ---------------------------------------------------------------------------
# 3. 提取单条流星独立图层与合并图层（支持地景遮罩）
# ---------------------------------------------------------------------------

def _render_candidate_to_bg(
    c: MeteorCandidate,
    diff: np.ndarray,
    seq_shape: Tuple[int, int],
    bg_shape: Tuple[int, int],
    H_seq_to_bg: np.ndarray,
    sky_mask: Optional[np.ndarray],
    cfg: dict,
) -> Tuple[np.ndarray, np.ndarray]:
    """将单帧候选流星抠出、变换至背景图坐标系，并应用天空/地景遮罩。"""
    sh, sw = seq_shape
    bh, bw = bg_shape
    half_w_scale = float(cfg["mask_half_width_scale"])
    gain = float(cfg["gain"])

    x0, y0, w0, h0 = c.bbox
    pad = int(max(12, round(c.width_px * 2.5)))
    rx0 = max(0, x0 - pad)
    ry0 = max(0, y0 - pad)
    rx1 = min(sw, x0 + w0 + pad)
    ry1 = min(sh, y0 + h0 + pad)

    patch_rgb = np.zeros((sh, sw, 3), dtype=np.float32)
    patch_a = np.zeros((sh, sw), dtype=np.float32)

    sub_diff = diff[ry0:ry1, rx0:rx1]
    sub_lum = to_luminance(sub_diff)

    yy, xx = np.mgrid[ry0:ry1, rx0:rx1]
    ax, ay = c.p1
    bx, by = c.p2
    vx, vy = bx - ax, by - ay
    denom = max(1e-6, vx * vx + vy * vy)
    t = np.clip(((xx - ax) * vx + (yy - ay) * vy) / denom, 0.0, 1.0)
    proj_x = ax + t * vx
    proj_y = ay + t * vy
    dist = np.hypot(xx - proj_x, yy - proj_y)

    half_w = max(3.5, c.width_px * half_w_scale)
    spatial_mask = np.clip(1.0 - (dist / (half_w * 1.6)) ** 2, 0.0, 1.0)
    lum_norm = np.clip((sub_lum - 0.015) / max(0.05, c.peak_diff * 0.72), 0.0, 1.0)
    alpha = np.clip(spatial_mask * (lum_norm ** 0.75), 0.0, 1.0)
    alpha = cv2.GaussianBlur(alpha, (3, 3), 0)

    patch_rgb[ry0:ry1, rx0:rx1] = np.clip(sub_diff * gain, 0.0, 1.0)
    patch_a[ry0:ry1, rx0:rx1] = alpha

    warped_rgb = cv2.warpPerspective(
        patch_rgb, H_seq_to_bg, (bw, bh),
        flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0
    )
    warped_a = cv2.warpPerspective(
        patch_a, H_seq_to_bg, (bw, bh),
        flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0
    )

    if sky_mask is not None:
        warped_a = warped_a * sky_mask

    return np.clip(warped_rgb, 0.0, 1.0), np.clip(warped_a, 0.0, 1.0)


def _merge_rgba_into_canvas(
    canvas_rgb: np.ndarray,
    canvas_a: np.ndarray,
    add_rgb: np.ndarray,
    add_a: np.ndarray,
) -> Tuple[np.ndarray, np.ndarray]:
    mask_take = add_a > canvas_a
    canvas_rgb[mask_take] = add_rgb[mask_take]
    overlap = (~mask_take) & (add_a > 0.01)
    canvas_rgb[overlap] = np.maximum(canvas_rgb[overlap], add_rgb[overlap])
    canvas_a = np.maximum(canvas_a, add_a)
    return canvas_rgb, canvas_a


def extract_meteor_layers(
    accepted: List[MeteorCandidate],
    diff_rgbs: List[np.ndarray],
    seq_shape: Tuple[int, int],
    bg_shape: Tuple[int, int],
    H_seq_to_bg: np.ndarray,
    sky_mask: Optional[np.ndarray],
    cfg: dict,
) -> Tuple[np.ndarray, List[Dict]]:
    """
    提取合并透明图层 + 单条流星独立图层列表。
    返回:
      combined_rgba: (bh, bw, 4) float32
      individual_layers: list of dict {"layer_name", "frame_indices", "track_id", "rgba"}
    """
    bh, bw = bg_shape
    merge_multiframe = bool(cfg.get("merge_multiframe_meteor_layer", True))
    min_vis = float(cfg.get("min_visible_alpha", 0.03))

    # 分组：同一条跨 2 帧的流星（相同 track_id > 0）合并为同一个独立图层
    groups: List[List[MeteorCandidate]] = []
    if merge_multiframe:
        by_track: Dict[int, List[MeteorCandidate]] = {}
        singles: List[MeteorCandidate] = []
        for c in accepted:
            if c.track_id > 0:
                by_track.setdefault(c.track_id, []).append(c)
            else:
                singles.append(c)
        for tid in sorted(by_track.keys()):
            grp = sorted(by_track[tid], key=lambda x: x.frame_idx)
            groups.append(grp)
        for c in singles:
            groups.append([c])
        groups.sort(key=lambda g: (g[0].frame_idx, g[0].cand_id))
    else:
        groups = [[c] for c in sorted(accepted, key=lambda x: (x.frame_idx, x.cand_id))]

    combined_rgb = np.zeros((bh, bw, 3), dtype=np.float32)
    combined_a = np.zeros((bh, bw), dtype=np.float32)
    individual_layers: List[Dict] = []

    layer_num = 0
    for grp in groups:
        grp_rgb = np.zeros((bh, bw, 3), dtype=np.float32)
        grp_a = np.zeros((bh, bw), dtype=np.float32)

        for c in grp:
            w_rgb, w_a = _render_candidate_to_bg(
                c, diff_rgbs[c.frame_idx], seq_shape, bg_shape, H_seq_to_bg, sky_mask, cfg
            )
            grp_rgb, grp_a = _merge_rgba_into_canvas(grp_rgb, grp_a, w_rgb, w_a)

        # 若整条流星完全落在地景遮挡区内，跳过输出空图层
        if float(grp_a.max()) < min_vis:
            continue

        layer_num += 1
        frames = sorted({c.frame_idx for c in grp})
        frame_tag = f"F{frames[0]:02d}" if len(frames) == 1 else f"F{frames[0]:02d}-F{frames[-1]:02d}"
        layer_name = f"meteor_{layer_num:03d}_{frame_tag}.png"

        rgba = np.zeros((bh, bw, 4), dtype=np.float32)
        rgba[:, :, :3] = np.clip(grp_rgb, 0.0, 1.0)
        rgba[:, :, 3] = np.clip(grp_a, 0.0, 1.0)

        individual_layers.append({
            "layer_name": layer_name,
            "frame_indices": frames,
            "track_id": grp[0].track_id,
            "rgba": rgba,
        })
        combined_rgb, combined_a = _merge_rgba_into_canvas(combined_rgb, combined_a, grp_rgb, grp_a)

    combined_rgba = np.zeros((bh, bw, 4), dtype=np.float32)
    combined_rgba[:, :, :3] = np.clip(combined_rgb, 0.0, 1.0)
    combined_rgba[:, :, 3] = np.clip(combined_a, 0.0, 1.0)
    return combined_rgba, individual_layers


# ---------------------------------------------------------------------------
# 4. 导出 PTGui .pts 工程文件（支持多图层）
# ---------------------------------------------------------------------------

def export_ptgui_pts(
    pts_path: Path,
    bg_path: Path,
    bg_wh: Tuple[int, int],
    meteor_layer_paths: List[Path],
    hfov_deg: float = 60.0,
    output_format: str = "PSD_mask",
    control_points: Optional[List[Tuple[float, float, float, float]]] = None,
) -> None:
    """
    导出经典 PTGui .pts 工程文件（兼容 PTGui 10 / 11 / 12 / 13）。
    支持背景图 + 1 个合并流星图层，或背景图 + N 个单条流星独立图层。
    """
    bw, bh = bg_wh
    bg_str = str(bg_path.resolve())
    total_imgs = 1 + len(meteor_layer_paths)

    lines = [
        "# ptGui project file",
        "#-fileversion 8",
        "#-jpegquality 95",
        "#-previewwidth 800",
        "#-previewheight 533",
        f"#-vfov {hfov_deg * bh / max(1, bw):.4f}",
        "#-fixaspect 1",
        "#-outputfile",
        "#-ccdcrop 1",
        "#-hasbeenoptimized 1",
        "#-morphmode 2",
        f"#-imgrotate{'0' * total_imgs}",
        "# Panorama settings:",
        f'p w{bw} h{bh} f0 v{hfov_deg:.4f} u20 n"{output_format}" m g1 i0 f0',
        "# input images:",
        "#-dummyimage",
        f"o w1 h1 y0 r0 p0 v{hfov_deg:.4f} a0 b0 c0 f0 d0 e0 g0 t0",
        f'#-imgfile {bw} {bh} "{bg_str}"',
        "o f0 y0 r0 p0 v=0 a=0 b=0 c=0 d=0 e=0 g=0 t0",
    ]

    for mp in meteor_layer_paths:
        lines.append(f'#-imgfile {bw} {bh} "{str(mp.resolve())}"')
        lines.append("o f0 y0 r0 p0 v=0 a=0 b=0 c=0 d=0 e=0 g=0 t0")

    lines.append("# Control points:")
    if control_points and meteor_layer_paths:
        # 经典 PTGui 格式中图片索引 0 为 dummy，1 为背景图，2..N+1 为流星图层
        for layer_idx in range(2, 2 + len(meteor_layer_paths)):
            for bx, by, mx, my in control_points[:12]:
                lines.append(f"c n1 N{layer_idx} x{bx:.2f} y{by:.2f} X{mx:.2f} Y{my:.2f} t0")

    lines.extend([
        "#-cpinactive",
        "#-imginactive",
        "#-previewinactive",
        "#-morphcp",
        "#-nooptcp",
        "# optimizer:",
        "v",
    ])

    pts_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# 5. 可视化调试图
# ---------------------------------------------------------------------------

def save_debug_image(
    path: Path,
    ref_rgb: np.ndarray,
    candidates: List[MeteorCandidate],
) -> None:
    canvas = np.clip(ref_rgb * 255.0, 0, 255).astype(np.uint8).copy()
    canvas_bgr = cv2.cvtColor(canvas, cv2.COLOR_RGB2BGR)

    for c in candidates:
        x, y, w, h = c.bbox
        if c.accepted:
            color = (0, 235, 80)
            label = f"METEOR F{c.frame_idx} L={c.length_px:.0f} sp={c.spindle_ratio:.2f} sat={c.saturation:.2f} tr={c.track_len}"
        else:
            if any(r.startswith("consecutive_frames") for r in c.reject_reasons):
                color = (0, 60, 255)
            else:
                color = (0, 200, 255)
            short_reason = c.reject_reasons[0] if c.reject_reasons else "rejected"
            label = f"REJ F{c.frame_idx} {short_reason}"

        cv2.rectangle(canvas_bgr, (x - 4, y - 4), (x + w + 4, y + h + 4), color, 2)
        cv2.putText(
            canvas_bgr, label, (max(2, x), max(16, y - 8)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA
        )

    cv2.imencode(".jpg", canvas_bgr, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tofile(str(path))


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run_pipeline(
    seq_dir: Path,
    bg_path: Path,
    out_dir: Path,
    cfg: dict,
    mask_path: Optional[Path] = None,
    progress_callback=None,
) -> dict:
    def _emit(pct: int, msg: str) -> None:
        print(msg)
        if progress_callback is not None:
            progress_callback(pct, msg)

    out_dir.mkdir(parents=True, exist_ok=True)
    seq_paths = list_sequence_images(seq_dir)
    _emit(5, f"[1/5] 读取背景图与 {len(seq_paths)} 张流星序列图...")

    bg_rgb = load_image_rgb_float(bg_path)
    bh, bw = bg_rgb.shape[:2]

    # 处理地景遮罩（1.0 = 地景遮挡区，0.0 = 天空保留区）
    fg_mask: Optional[np.ndarray] = None
    sky_mask: Optional[np.ndarray] = None
    fg_mask_source = "none"
    if mask_path is not None:
        fg_mask = load_foreground_mask(
            mask_path,
            (bh, bw),
            invert=bool(cfg.get("mask_invert", False)),
            feather_px=float(cfg.get("mask_feather_px", 2.0)),
        )
        fg_mask_source = f"file:{mask_path}"
        print(f"      已加载外部地景遮罩: {mask_path} (地景占比 {fg_mask.mean() * 100:.1f}%)")
    elif bool(cfg.get("auto_foreground_mask", False)):
        fg_mask = estimate_auto_foreground_mask(
            bg_rgb, feather_px=float(cfg.get("mask_feather_px", 2.0))
        )
        fg_mask_source = "auto"
        print(f"      已自动估计地景遮罩 (地景占比 {fg_mask.mean() * 100:.1f}%)")

    if fg_mask is not None:
        sky_mask = np.clip(1.0 - fg_mask, 0.0, 1.0)
        save_image_gray_png(out_dir / "foreground_mask.png", fg_mask)

    seq_imgs = [load_image_rgb_float(p) for p in seq_paths]
    ref_idx = len(seq_imgs) // 2
    ref_rgb = seq_imgs[ref_idx]
    sh, sw = ref_rgb.shape[:2]

    _emit(20, f"[2/5] 星点检测与对齐（参考帧: #{ref_idx} {seq_paths[ref_idx].name}）...")
    ref_stars, _ = detect_stars(
        ref_rgb,
        sigma=float(cfg["star_sigma"]),
        min_area=int(cfg["star_min_area"]),
        max_area=int(cfg["star_max_area"]),
        max_stars=int(cfg["max_stars_detect"]),
    )
    print(f"      参考帧检测到 {len(ref_stars)} 颗星点")

    aligned_frames: List[np.ndarray] = []
    valid_masks: List[np.ndarray] = []
    seq_align_stats = []

    for i, img in enumerate(seq_imgs):
        if i == ref_idx:
            aligned_frames.append(img)
            valid_masks.append(np.ones((sh, sw), dtype=bool))
            seq_align_stats.append({"frame": seq_paths[i].name, "inliers": int(len(ref_stars)), "rms_px": 0.0})
            continue
        stars_i, _ = detect_stars(
            img,
            sigma=float(cfg["star_sigma"]),
            min_area=int(cfg["star_min_area"]),
            max_area=int(cfg["star_max_area"]),
            max_stars=int(cfg["max_stars_detect"]),
        )
        H_i, in_src, _, rms_i = estimate_star_transform(stars_i, ref_stars, cfg)
        warped = cv2.warpPerspective(
            img, H_i, (sw, sh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0
        )
        vmask = cv2.warpPerspective(
            np.ones(img.shape[:2], dtype=np.uint8),
            H_i, (sw, sh), flags=cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=0
        ) > 0
        aligned_frames.append(warped)
        valid_masks.append(vmask)
        seq_align_stats.append({"frame": seq_paths[i].name, "inliers": int(len(in_src)), "rms_px": round(rms_i, 3)})
        print(f"      帧 #{i} ({seq_paths[i].name}): 星点匹配 {len(in_src)} 对, RMS={rms_i:.2f}px")

    # 背景图星点检测（传入 sky_mask 自动避开地景灯火/反光干扰）
    bg_stars, _ = detect_stars(
        bg_rgb,
        sigma=float(cfg["star_sigma"]),
        min_area=int(cfg["star_min_area"]),
        max_area=int(cfg["star_max_area"]),
        max_stars=int(cfg["max_stars_detect"]),
        sky_mask=sky_mask,
    )
    H_seq_to_bg, _, in_bg_pts, rms_bg = estimate_star_transform(ref_stars, bg_stars, cfg)
    _emit(52, f"      序列 -> 背景图对齐: 匹配 {len(in_bg_pts)} 对星点, RMS={rms_bg:.2f}px")

    _emit(60, "[3/5] 帧间变亮检测与流星特征筛选（纺锤状 / 有颜色 / <=2帧）...")
    all_cands, diff_rgbs = detect_meteors_in_sequence(
        aligned_frames, valid_masks, [p.name for p in seq_paths], cfg
    )
    accepted = [c for c in all_cands if c.accepted]
    rejected = [c for c in all_cands if not c.accepted]
    print(f"      候选总数: {len(all_cands)} | 通过流星帧段: {len(accepted)} | 剔除干扰: {len(rejected)}")

    _emit(78, "[4/5] 提取合并流星图层与单条流星独立图层（应用地景遮罩）...")
    combined_rgba, individual_layers = extract_meteor_layers(
        accepted, diff_rgbs, (sh, sw), (bh, bw), H_seq_to_bg, sky_mask, cfg
    )

    meteor_png_path = out_dir / "meteors_layer.png"
    save_image_rgba_png(meteor_png_path, combined_rgba)

    individual_paths: List[Path] = []
    if bool(cfg.get("export_individual_layers", True)):
        indiv_dir = out_dir / "meteors_individual"
        indiv_dir.mkdir(parents=True, exist_ok=True)
        for item in individual_layers:
            p = indiv_dir / item["layer_name"]
            save_image_rgba_png(p, item["rgba"])
            individual_paths.append(p)
        print(f"      已输出 {len(individual_paths)} 条独立流星透明图层 -> {indiv_dir}")

    if cfg.get("export_preview", True):
        a = combined_rgba[:, :, 3:4]
        comp = 1.0 - (1.0 - bg_rgb) * (1.0 - combined_rgba[:, :, :3] * a)
        save_image_rgb_jpg(out_dir / "preview_composite.jpg", np.clip(comp, 0.0, 1.0))

    if cfg.get("export_debug", True):
        bg_stack = np.stack(aligned_frames, axis=0)
        max_stack = np.max(bg_stack, axis=0)
        save_debug_image(out_dir / "debug_detections.jpg", max_stack, all_cands)

    _emit(92, "[5/5] 导出 PTGui 工程文件 (.pts)...")
    hfov = float(cfg["ptgui_hfov_deg"])
    exif_fov = estimate_hfov_from_exif(bg_path, -1.0)
    if exif_fov > 0:
        hfov = exif_fov
    elif hfov <= 0:
        hfov = 60.0

    cps = [(float(pt[0]), float(pt[1]), float(pt[0]), float(pt[1])) for pt in in_bg_pts[:40]]
    layer_mode = str(cfg.get("ptgui_layer_mode", "individual")).lower()
    if layer_mode == "individual" and individual_paths:
        pts_layers = individual_paths
    else:
        pts_layers = [meteor_png_path]

    pts_path = out_dir / "meteor_project.pts"
    export_ptgui_pts(
        pts_path=pts_path,
        bg_path=bg_path,
        bg_wh=(bw, bh),
        meteor_layer_paths=pts_layers,
        hfov_deg=hfov,
        output_format=str(cfg["ptgui_output_format"]),
        control_points=cps,
    )

    report = {
        "sequence_dir": str(seq_dir),
        "background_image": str(bg_path),
        "output_dir": str(out_dir),
        "foreground_mask_source": fg_mask_source,
        "foreground_coverage_ratio": round(float(fg_mask.mean()), 4) if fg_mask is not None else 0.0,
        "sequence_count": len(seq_paths),
        "seq_to_bg_alignment": {
            "inliers": int(len(in_bg_pts)),
            "rms_px": round(rms_bg, 3),
            "homography": H_seq_to_bg.tolist(),
        },
        "sequence_alignment": seq_align_stats,
        "meteors_accepted_count": len(accepted),
        "individual_layers_count": len(individual_paths),
        "individual_layers": [
            {
                "file": str(p),
                "frame_indices": item["frame_indices"],
                "track_id": item["track_id"],
            }
            for p, item in zip(individual_paths, individual_layers)
        ],
        "candidates_rejected_count": len(rejected),
        "ptgui_project": str(pts_path),
        "ptgui_layer_mode": layer_mode,
        "ptgui_image_count": 1 + len(pts_layers),
        "meteors_layer_png": str(meteor_png_path),
        "hfov_deg": round(hfov, 2),
        "candidates": [asdict(c) for c in all_cands],
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    _emit(100, f"完成！输出目录: {out_dir}")
    print(f"  - 合并流星图层: {meteor_png_path}")
    if individual_paths:
        print(f"  - 独立流星图层: {out_dir / 'meteors_individual'} ({len(individual_paths)} 个 PNG)")
    print(f"  - PTGui 工程文件: {pts_path} (含背景 + {len(pts_layers)} 个流星图层)")
    return report


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="从流星雨序列图中自动对齐星点、地景遮罩、筛选流星、输出独立/合并透明 PNG 并导出 PTGui 工程 (.pts)"
    )
    p.add_argument("--seq", required=True, type=Path, help="流星雨序列照片文件夹")
    p.add_argument("--bg", required=True, type=Path, help="背景图路径（最终星点对齐基准）")
    p.add_argument("--out", required=True, type=Path, help="输出目录")
    p.add_argument("--config", type=Path, default=None, help="可选 JSON 配置文件路径")
    p.add_argument("--mask", type=Path, default=None, help="可选地景遮罩图路径（默认白色=地景，黑色=天空）")
    p.add_argument("--auto-mask", action="store_true", help="自动分割背景图中的暗色山体/地景遮罩")
    p.add_argument("--invert-mask", action="store_true", help="反转外部遮罩（若白色代表天空则加上此参数）")
    p.add_argument("--mask-feather", type=float, default=None, help="地景遮罩边缘羽化半径（像素）")
    p.add_argument("--no-individual", action="store_true", help="不输出单条流星独立图层")
    p.add_argument("--ptgui-layers", choices=["individual", "combined"], default=None,
                   help="PTGui 工程中载入单条独立图层 (individual) 或合并图层 (combined)")
    p.add_argument("--transform", choices=["similarity", "affine", "homography"], default=None)
    p.add_argument("--hfov", type=float, default=None, help="PTGui 水平视角（度），不传则尝试读 EXIF")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    cfg = dict(DEFAULT_CONFIG)
    if args.config is not None:
        user_cfg = json.loads(args.config.read_text(encoding="utf-8"))
        cfg.update(user_cfg)
    if args.auto_mask:
        cfg["auto_foreground_mask"] = True
    if args.invert_mask:
        cfg["mask_invert"] = True
    if args.mask_feather is not None:
        cfg["mask_feather_px"] = args.mask_feather
    if args.no_individual:
        cfg["export_individual_layers"] = False
    if args.ptgui_layers is not None:
        cfg["ptgui_layer_mode"] = args.ptgui_layers
    if args.transform is not None:
        cfg["transform_mode"] = args.transform
    if args.hfov is not None:
        cfg["ptgui_hfov_deg"] = args.hfov
    run_pipeline(args.seq, args.bg, args.out, cfg, mask_path=args.mask)


if __name__ == "__main__":
    main()
