#!/usr/bin/env bash
# ==============================================================================
# Meteor Compose Studio - macOS .app 与 .dmg 一键打包脚本
# 兼容 Intel (x86_64) 与 Apple Silicon (arm64) macOS
# 自动打包全部图像解析动态库（OpenCV / Pillow / rawpy LibRaw / pillow-heif /
# tifffile / imagecodecs / exifread / psd-tools / astropy / PySide6）
#
# 用法：
#   chmod +x build_macos_dmg.sh
#   ./build_macos_dmg.sh
# ==============================================================================

set -euo pipefail

APP_NAME="MeteorComposeStudio"
DISPLAY_NAME="Meteor Compose Studio"
BUNDLE_ID="com.meteorcompose.studio"
VERSION="2.0.0"
ARCH="$(uname -m)"
DMG_NAME="${APP_NAME}-${VERSION}-macOS-${ARCH}.dmg"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "错误：此脚本必须在 macOS 上运行（需要 Apple hdiutil / iconutil 生成 .app 与 .dmg）。"
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==> [1/5] 检查 Python 环境并安装全部图像解码与 GUI 依赖..."
PYTHON_BIN="${PYTHON_BIN:-python3}"
if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "错误：未找到 python3，请先安装 Python 3.10+。"
  exit 1
fi

if [[ ! -d ".venv_build" ]]; then
  "$PYTHON_BIN" -m venv .venv_build
fi
source .venv_build/bin/activate

pip install --upgrade pip >/dev/null
pip install -r requirements.txt >/dev/null

echo "==> [2/5] 生成 macOS 高清 .icns 应用图标..."
python3 make_icon.py
ICONSET_DIR="build/AppIcon.iconset"
rm -rf "$ICONSET_DIR"
mkdir -p "$ICONSET_DIR"

sips -z 16 16     app_icon.png --out "$ICONSET_DIR/icon_16x16.png" >/dev/null
sips -z 32 32     app_icon.png --out "$ICONSET_DIR/icon_16x16@2x.png" >/dev/null
sips -z 32 32     app_icon.png --out "$ICONSET_DIR/icon_32x32.png" >/dev/null
sips -z 64 64     app_icon.png --out "$ICONSET_DIR/icon_32x32@2x.png" >/dev/null
sips -z 128 128   app_icon.png --out "$ICONSET_DIR/icon_128x128.png" >/dev/null
sips -z 256 256   app_icon.png --out "$ICONSET_DIR/icon_128x128@2x.png" >/dev/null
sips -z 256 256   app_icon.png --out "$ICONSET_DIR/icon_256x256.png" >/dev/null
sips -z 512 512   app_icon.png --out "$ICONSET_DIR/icon_256x256@2x.png" >/dev/null
sips -z 512 512   app_icon.png --out "$ICONSET_DIR/icon_512x512.png" >/dev/null
cp app_icon.png   "$ICONSET_DIR/icon_512x512@2x.png"

iconutil -c icns "$ICONSET_DIR" -o build/app_icon.icns

echo "==> [3/5] 使用 PyInstaller 打包 ${APP_NAME}.app（内嵌全部图像解码原生库）..."
rm -rf "dist/${APP_NAME}" "dist/${APP_NAME}.app" "dist/${DMG_NAME}"

python3 -m PyInstaller \
  --noconfirm \
  --clean \
  --windowed \
  --name "$APP_NAME" \
  --icon "build/app_icon.icns" \
  --osx-bundle-identifier "$BUNDLE_ID" \
  --add-data "config.example.json:." \
  --collect-all rawpy \
  --collect-all pillow_heif \
  --collect-all imagecodecs \
  --collect-binaries cv2 \
  --hidden-import tifffile \
  --hidden-import exifread \
  --hidden-import psd_tools \
  --hidden-import astropy.io.fits \
  meteor_gui.py

APP_BUNDLE="dist/${APP_NAME}.app"
PLIST="${APP_BUNDLE}/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Set :CFBundleDisplayName '${DISPLAY_NAME}'" "$PLIST" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Add :CFBundleDisplayName string '${DISPLAY_NAME}'" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :CFBundleShortVersionString '${VERSION}'" "$PLIST" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Add :CFBundleShortVersionString string '${VERSION}'" "$PLIST"
/usr/libexec/PlistBuddy -c "Set :NSHighResolutionCapable true" "$PLIST" 2>/dev/null || \
  /usr/libexec/PlistBuddy -c "Add :NSHighResolutionCapable bool true" "$PLIST"

echo "==> [4/5] 本地 Ad-Hoc 签名（防止本机 Gatekeeper 报损坏）..."
codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true

echo "==> [5/5] 封装可安装磁盘映像 ${DMG_NAME}..."
if command -v create-dmg >/dev/null 2>&1; then
  create-dmg \
    --volname "$DISPLAY_NAME" \
    --volicon "build/app_icon.icns" \
    --window-pos 200 120 \
    --window-size 620 400 \
    --icon-size 110 \
    --icon "${APP_NAME}.app" 160 190 \
    --hide-extension "${APP_NAME}.app" \
    --app-drop-link 460 190 \
    "dist/${DMG_NAME}" \
    "dist/${APP_NAME}.app"
else
  STAGING_DIR="build/dmg_staging"
  rm -rf "$STAGING_DIR"
  mkdir -p "$STAGING_DIR"
  cp -R "$APP_BUNDLE" "$STAGING_DIR/"
  ln -s /Applications "$STAGING_DIR/Applications"

  hdiutil create \
    -volname "$DISPLAY_NAME" \
    -srcfolder "$STAGING_DIR" \
    -ov \
    -format UDZO \
    -imagekey zlib-level=9 \
    "dist/${DMG_NAME}"
fi

echo ""
echo "============================================================"
echo " 打包成功！"
echo " macOS 应用: ${SCRIPT_DIR}/${APP_BUNDLE}"
echo " 安装镜像:   ${SCRIPT_DIR}/dist/${DMG_NAME}"
echo "============================================================"
