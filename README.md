# Meteor Compose Studio — 跨平台流星雨对齐与 PTGui 分层工具

支持 **macOS（Intel / Apple Silicon）** 与 **Windows 10/11** 的现代暗色摄影工作室桌面软件（基于 PySide6 / Qt 6），同时保留完整命令行接口与 macOS `.dmg` 一键打包脚本。

## 1. 界面与核心功能

- **现代三栏暗色工作室布局**：左侧拖拽素材与参数面板、中央可滚轮缩放/平移的交互画布（支持合成预览 / 检测标注 / 透明棋盘格流星层 / 地景遮罩一键切换）、右侧 2x2 质检 KPI 卡片与单条流星独立图层浏览器。
- **地景遮罩**：支持自动山体地平线分割 (`--auto-mask`) 与 Photoshop 黑白蒙版导入 (`--mask` / `--invert-mask` / 边缘羽化)。
- **两阶段星点对齐**：三角星象几何匹配（平移 / 旋转 / 缩放 / 透视），先序列内对齐再与背景图对齐，并避开地景灯火干扰。
- **流星三维特征筛选**：纺锤状 + 有颜色 + 最多连续 2 帧（自动剔除卫星与飞机轨迹）。
- **单条独立透明图层 + PTGui 分层工程**：每条流星输出独立 RGBA PNG（跨 2 帧同一流星自动合并），默认导出含背景与全部独立流星图层的 `meteor_project.pts`（`PSD_mask`），点击右上角即可一键在 PTGui 中打开。

## 2. 打包为 macOS `.dmg` 安装包（一键脚本）

在你的 Mac 终端进入解压目录后执行：

```bash
chmod +x build_macos_dmg.sh
./build_macos_dmg.sh
```

脚本会自动完成：
1. 创建隔离虚拟环境并安装依赖与 PyInstaller；
2. 生成 1024×1024 高清 `.icns` 圆角应用图标；
3. 编译 `dist/MeteorComposeStudio.app` 并配置 HiDPI `Info.plist` 与本机 Ad-Hoc 签名；
4. 封装带 `Applications` 拖拽快捷方式的可安装磁盘映像 `dist/MeteorComposeStudio-2.0.0-macOS-<架构>.dmg`（如果本机安装过 `brew install create-dmg`，还会自动应用精美安装窗口布局；未安装则直接调用 macOS 原生 `hdiutil`）。

> 提示：双击生成的 `.dmg` 将图标拖入 `Applications` 即可完成安装；首次打开若提示“无法验证开发者”，右键图标选择「打开」或在「系统设置 → 隐私与安全性」中允许即可。

## 3. 直接运行桌面界面（开发/测试模式）

### macOS

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 meteor_gui.py
```

### Windows (PowerShell)

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python meteor_gui.py
```

Windows 打包为独立 `.exe`：

```powershell
pip install pyinstaller
python make_icon.py
python build_desktop.py
```
