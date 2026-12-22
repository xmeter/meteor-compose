---
name: meteor-compose
description: 从流星雨连续拍摄序列中自动识别并筛选流星、基于星点几何对齐序列与背景图、应用地景遮罩（支持外部蒙版或自动山体分割）、将单条流星分别提取为独立透明 RGBA PNG 图层与合并图层，并导出可直接用 PTGui 打开的分层 .pts 工程文件。适用于流星雨大片合成、流星自动筛选、星点对齐、地景遮挡处理、单条流星分层抠图、卫星/飞机轨迹剔除或生成 PTGui 分层工程等需求。
---

# meteor-compose

从流星雨连拍序列中自动对齐星点、应用地景遮罩、筛选真实流星、输出单条独立透明 PNG 图层与合并图层，并导出 PTGui 分层 `.pts` 工程文件的完整工作流（附跨平台 PySide6 桌面界面与 macOS `.dmg` 一键打包脚本）。

## When to Use

- 用户需要从一组流星雨连拍照片中自动找出流星并合成到指定背景图上。
- 用户需要按星点做旋转、缩放、平移或透视对齐（先序列内对齐，再与背景图对齐）。
- 用户需要对背景图中的山体、建筑或前景做地景遮罩（支持手动蒙版或自动分割），避免流星穿帮到地景上。
- 用户需要按流星特征（突然变亮、纺锤状、有颜色、最多连续出现 2 帧）过滤卫星、飞机或噪点干扰。
- 用户需要将每条流星分别输出为独立透明背景 PNG 图层，并导出可在 PTGui 中直接打开的分层 `.pts` 工程文件。

## Repository Files

- `meteor_extractor.py`: 核心命令行与算法流水线（全格式图像解码、地景遮罩、星点对齐、流星检测筛选、单条/合并 RGBA 抠图、PTGui 分层 `.pts` 导出）。
- `meteor_gui.py` & `ui_theme.py`: macOS / Windows 跨平台暗色工作室桌面界面（PySide6 / Qt 6）。
- `build_macos_dmg.sh` & `build_desktop.py` & `make_icon.py`: macOS `.dmg` 与 Windows `.exe` 一键打包及图标生成脚本。
- `config.example.json` & `requirements.txt`: 可调参数模板与全格式图像解析依赖清单。
- `test_synthetic.py`: 模拟山体地景与星场端到端验证脚本。

## Steps

1. **确认输入、遮罩方式与输出目录**

   确认流星序列图片文件夹 (`--seq`)、最终对齐基准背景图 (`--bg`) 以及输出目录 (`--out`)，并选择地景遮罩方式:

   - 外部蒙版: `--mask <遮罩图>`（默认白=地景、黑=天空；若白=天空则加 `--invert-mask`）。
   - 自动山体分割: `--auto-mask` 自动分割地平线并输出 `foreground_mask.png`。

2. **执行自动化流水线（或启动桌面界面）**

   命令行运行:

   ```bash
   python3 meteor_extractor.py \
     --seq <序列目录> \
     --bg <背景图路径> \
     --out <输出目录> \
     --auto-mask \
     --ptgui-layers individual
   ```

   桌面界面运行:

   ```bash
   python3 meteor_gui.py
   ```

3. **检查结果与交付**

   检查 `report.json`（对齐 RMS 误差与图层统计）、`foreground_mask.png`、`debug_detections.jpg` 与 `preview_composite.jpg`，最终交付 `meteors_individual/`（单条独立透明 PNG）、`meteors_layer.png` 与 `meteor_project.pts`。
