#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一键打包脚本：使用 PyInstaller 生成 macOS (.app) 或 Windows (.exe) 独立桌面应用，
自动收集全部图像解码原生库（rawpy / pillow_heif / imagecodecs / OpenCV / tifffile / exifread / psd_tools / astropy）。
"""

import platform
import subprocess
import sys
from pathlib import Path


def main() -> None:
    sys_name = platform.system()
    sep = ";" if sys_name == "Windows" else ":"
    icon_arg = []
    if sys_name == "Windows" and Path("app_icon.ico").exists():
        icon_arg = ["--icon", "app_icon.ico"]

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--name", "MeteorComposeStudio",
        *icon_arg,
        "--add-data", f"config.example.json{sep}.",
        "--collect-all", "rawpy",
        "--collect-all", "pillow_heif",
        "--collect-all", "imagecodecs",
        "--collect-binaries", "cv2",
        "--hidden-import", "tifffile",
        "--hidden-import", "exifread",
        "--hidden-import", "psd_tools",
        "--hidden-import", "astropy.io.fits",
        "meteor_gui.py",
    ]
    if sys_name == "Darwin":
        cmd.extend(["--osx-bundle-identifier", "com.meteorcompose.studio"])

    print("执行打包命令:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    if sys_name == "Darwin":
        print("\n打包完成！macOS 应用位于: dist/MeteorComposeStudio.app（如需 .dmg 请运行 ./build_macos_dmg.sh）")
    elif sys_name == "Windows":
        print("\n打包完成！Windows 应用位于: dist\\MeteorComposeStudio\\MeteorComposeStudio.exe")
    else:
        print("\n打包完成！输出位于: dist/MeteorComposeStudio")


if __name__ == "__main__":
    main()
