# -*- coding: utf-8 -*-
"""
Meteor Compose Studio - 现代暗色摄影工作室主题 (macOS / Windows 跨平台 QSS)
设计语言参考 Adobe Lightroom / Linear / macOS Sonoma Dark Mode：
- 深邃夜空灰底色 (#0D1117) 与层次化浮雕卡片 (#161B22)
- 细微 1px 描边 (#262E3B) 与克制的星空蓝紫主色 (#4F46E5 -> #0EA5E9)
- 跨平台原生无衬线字体栈（macOS PingFang SC / SF Pro，Windows Microsoft YaHei UI / Segoe UI）
"""

import platform


def get_ui_font_family() -> str:
    sys_name = platform.system()
    if sys_name == "Darwin":
        return '"SF Pro Text", "PingFang SC", "Helvetica Neue", sans-serif'
    if sys_name == "Windows":
        return '"Segoe UI", "Microsoft YaHei UI", sans-serif'
    return '"Noto Sans CJK SC", "Inter", sans-serif'


def get_mono_font_family() -> str:
    sys_name = platform.system()
    if sys_name == "Darwin":
        return '"SF Mono", "Menlo", monospace'
    if sys_name == "Windows":
        return '"Cascadia Mono", "Consolas", monospace'
    return '"JetBrains Mono", "DejaVu Sans Mono", monospace'


def build_stylesheet() -> str:
    font_ui = get_ui_font_family()
    font_mono = get_mono_font_family()

    return f"""
/* ================= 全局基础 ================= */
QMainWindow, QWidget {{
    background-color: #0D1117;
    color: #E6EDF3;
    font-family: {font_ui};
    font-size: 13px;
}}

QLabel {{
    background: transparent;
    color: #E6EDF3;
}}

QLabel[role="muted"] {{
    color: #8B949E;
    font-size: 12px;
}}

QLabel[role="section-title"] {{
    color: #F0F6FC;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.3px;
}}

QLabel[role="app-title"] {{
    color: #F8FAFC;
    font-size: 15px;
    font-weight: 700;
    letter-spacing: 0.4px;
}}

QLabel[role="badge"] {{
    background-color: rgba(56, 189, 248, 0.14);
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 0.28);
    border-radius: 9px;
    padding: 1px 8px;
    font-size: 11px;
    font-weight: 600;
}}

/* ================= 顶部工具栏 ================= */
QFrame#TopBar {{
    background-color: #11161F;
    border-bottom: 1px solid #212836;
}}

/* ================= 卡片容器 ================= */
QFrame[role="card"] {{
    background-color: #161B22;
    border: 1px solid #252D3A;
    border-radius: 10px;
}}

QFrame[role="kpi-card"] {{
    background-color: #161B22;
    border: 1px solid #252D3A;
    border-radius: 10px;
}}

QLabel[role="kpi-value"] {{
    color: #F8FAFC;
    font-size: 18px;
    font-weight: 700;
}}

QLabel[role="kpi-value-good"] {{
    color: #34D399;
    font-size: 18px;
    font-weight: 700;
}}

QLabel[role="kpi-label"] {{
    color: #8B949E;
    font-size: 11px;
}}

/* ================= 输入框与下拉框 ================= */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background-color: #0D1117;
    color: #E6EDF3;
    border: 1px solid #2D3646;
    border-radius: 7px;
    padding: 6px 10px;
    min-height: 18px;
    selection-background-color: #3B82F6;
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border: 1px solid #38BDF8;
    background-color: #0F1520;
}}

QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    background-color: #12161E;
    color: #556070;
    border-color: #1E2430;
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView {{
    background-color: #161B22;
    color: #E6EDF3;
    border: 1px solid #2D3646;
    border-radius: 6px;
    selection-background-color: #2563EB;
    outline: none;
}}

/* ================= 按钮体系 ================= */
QPushButton {{
    background-color: #21262D;
    color: #E6EDF3;
    border: 1px solid #30363D;
    border-radius: 7px;
    padding: 6px 13px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: #2B313B;
    border-color: #485366;
}}

QPushButton:pressed {{
    background-color: #1B2028;
}}

QPushButton:disabled {{
    background-color: #161B22;
    color: #4B5563;
    border-color: #21262D;
}}

QPushButton[role="primary"] {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #4F46E5, stop:1 #0EA5E9);
    color: #FFFFFF;
    border: none;
    border-radius: 8px;
    padding: 7px 18px;
    font-weight: 600;
}}

QPushButton[role="primary"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #6366F1, stop:1 #38BDF8);
}}

QPushButton[role="primary"]:disabled {{
    background: #252D3A;
    color: #6B7280;
}}

QPushButton[role="ghost"] {{
    background-color: transparent;
    border: 1px solid transparent;
    color: #9CA3AF;
    padding: 5px 10px;
}}

QPushButton[role="ghost"]:hover {{
    background-color: #1F2633;
    color: #F3F4F6;
}}

/* ================= 分段控制器 (Segmented Control) ================= */
QFrame[role="segmented"] {{
    background-color: #0B0F15;
    border: 1px solid #222A38;
    border-radius: 8px;
    padding: 2px;
}}

QPushButton[role="segment"] {{
    background-color: transparent;
    color: #8B949E;
    border: none;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 500;
}}

QPushButton[role="segment"]:hover {{
    color: #E6EDF3;
}}

QPushButton[role="segment"]:checked {{
    background-color: #212B3B;
    color: #38BDF8;
    font-weight: 600;
}}

/* ================= 复选框 ================= */
QCheckBox {{
    spacing: 8px;
    color: #D1D5DB;
    background: transparent;
}}

QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #3B4659;
    background-color: #0D1117;
}}

QCheckBox::indicator:checked {{
    background-color: #0EA5E9;
    border-color: #0EA5E9;
}}

/* ================= 滑块 ================= */
QSlider::groove:horizontal {{
    height: 4px;
    background: #262E3B;
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: #0EA5E9;
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: #F8FAFC;
    border: 2px solid #0EA5E9;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 7px;
}}

/* ================= 图层列表 ================= */
QListWidget {{
    background-color: #0D1117;
    border: 1px solid #222A38;
    border-radius: 8px;
    padding: 4px;
    outline: none;
}}

QListWidget::item {{
    padding: 8px 10px;
    border-radius: 6px;
    color: #D1D5DB;
    margin-bottom: 2px;
}}

QListWidget::item:hover {{
    background-color: #1A2230;
}}

QListWidget::item:selected {{
    background-color: rgba(14, 165, 233, 0.16);
    color: #38BDF8;
    border: 1px solid rgba(56, 189, 248, 0.35);
}}

/* ================= 进度条与日志 ================= */
QProgressBar {{
    background-color: #161B22;
    border: 1px solid #252D3A;
    border-radius: 4px;
    text-align: center;
    height: 7px;
    color: transparent;
}}

QProgressBar::chunk {{
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                stop:0 #4F46E5, stop:1 #38BDF8);
}}

QPlainTextEdit#LogConsole {{
    background-color: #090C10;
    color: #9BA7B4;
    border: 1px solid #1F2633;
    border-radius: 8px;
    font-family: {font_mono};
    font-size: 11.5px;
    padding: 6px;
}}

/* ================= 分割条与滚动条 ================= */
QSplitter::handle {{
    background-color: #1B222E;
    width: 1px;
    height: 1px;
}}

QScrollArea {{
    border: none;
    background: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: #2C3545;
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: #435066;
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: none;
    height: 0px;
}}
"""
