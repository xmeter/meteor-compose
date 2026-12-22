#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meteor Compose Studio - 跨平台桌面图形界面 (macOS / Windows)
基于 PySide6 (Qt 6)，集成流星雨星点对齐、地景遮罩、单条独立图层管理与 PTGui 工程导出。
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Dict, List, Optional

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QImage,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from meteor_extractor import DEFAULT_CONFIG, IMAGE_EXTS, run_pipeline
from ui_theme import build_stylesheet


def open_with_system(path: Path) -> None:
    """跨平台调用系统默认应用打开文件或文件夹（支持 macOS / Windows / Linux）。"""
    if not path.exists():
        return
    sys_name = platform.system()
    if sys_name == "Darwin":
        subprocess.Popen(["open", str(path)])
    elif sys_name == "Windows":
        os.startfile(str(path))  # type: ignore[attr-defined]
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


# ---------------------------------------------------------------------------
# 自定义组件：支持拖拽的路径选择器
# ---------------------------------------------------------------------------

class DropPathField(QWidget):
    path_changed = Signal(str)

    def __init__(
        self,
        title: str,
        placeholder: str,
        select_dir: bool = False,
        file_filter: str = "All Astro Images (*.jpg *.jpeg *.png *.tif *.tiff *.bmp *.webp *.heic *.heif *.psd *.fit *.fits *.arw *.cr2 *.cr3 *.nef *.raf *.dng *.orf *.rw2);;All (*.*)",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.select_dir = select_dir
        self.file_filter = file_filter
        self.setAcceptDrops(True)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        self.lbl_title = QLabel(title)
        self.lbl_title.setStyleSheet("color: #C9D1D9; font-size: 12px; font-weight: 500;")
        self.lbl_hint = QLabel("")
        self.lbl_hint.setProperty("role", "muted")
        header.addWidget(self.lbl_title)
        header.addStretch()
        header.addWidget(self.lbl_hint)
        root.addLayout(header)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.textChanged.connect(self._on_text_changed)

        self.btn = QPushButton("选择")
        self.btn.setFixedWidth(56)
        self.btn.clicked.connect(self._browse)

        row.addWidget(self.edit, 1)
        row.addWidget(self.btn)
        root.addLayout(row)

    def text(self) -> str:
        return self.edit.text().strip()

    def setText(self, val: str) -> None:
        self.edit.setText(val)

    def _on_text_changed(self, text: str) -> None:
        p = Path(text.strip()) if text.strip() else None
        if p and p.exists():
            if self.select_dir and p.is_dir():
                cnt = sum(1 for f in p.iterdir() if f.is_file() and f.suffix.lower() in IMAGE_EXTS)
                self.lbl_hint.setText(f"{cnt} 张图" if cnt else "目录有效")
            elif not self.select_dir and p.is_file():
                self.lbl_hint.setText(p.suffix.upper().lstrip("."))
            else:
                self.lbl_hint.setText("")
        else:
            self.lbl_hint.setText("")
        self.path_changed.emit(text.strip())

    def _browse(self) -> None:
        if self.select_dir:
            chosen = QFileDialog.getExistingDirectory(self, f"选择{self.lbl_title.text()}", self.text())
        else:
            chosen, _ = QFileDialog.getOpenFileName(
                self, f"选择{self.lbl_title.text()}", self.text(), self.file_filter
            )
        if chosen:
            self.edit.setText(chosen)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        urls = event.mimeData().urls()
        if not urls:
            return
        local = Path(urls[0].toLocalFile())
        if self.select_dir and local.is_file():
            local = local.parent
        self.edit.setText(str(local))


# ---------------------------------------------------------------------------
# 自定义组件：交互式缩放/平移图像画布（支持透明棋盘格底纹）
# ---------------------------------------------------------------------------

class ZoomableCanvas(QGraphicsView):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._pix_item: Optional[QGraphicsPixmapItem] = None
        self._has_image = False
        self._show_checkerboard = False
        self._checker_brush = self._create_checker_brush()

        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QBrush(QColor("#090C11")))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    @staticmethod
    def _create_checker_brush() -> QBrush:
        tile = QPixmap(24, 24)
        tile.fill(QColor("#141922"))
        p = QPainter(tile)
        p.fillRect(0, 0, 12, 12, QColor("#1D2430"))
        p.fillRect(12, 12, 12, 12, QColor("#1D2430"))
        p.end()
        return QBrush(tile)

    def load_image(self, path: Path, checkerboard: bool = False) -> bool:
        if not path.exists():
            return False
        img = QImage(str(path))
        if img.isNull():
            return False
        pix = QPixmap.fromImage(img)
        self._scene.clear()
        self._pix_item = self._scene.addPixmap(pix)
        self._scene.setSceneRect(pix.rect())
        self._has_image = True
        self._show_checkerboard = checkerboard
        self.setBackgroundBrush(self._checker_brush if checkerboard else QBrush(QColor("#090C11")))
        self.fit_to_view()
        return True

    def clear_canvas(self) -> None:
        self._scene.clear()
        self._pix_item = None
        self._has_image = False
        self.setBackgroundBrush(QBrush(QColor("#090C11")))

    def fit_to_view(self) -> None:
        if self._pix_item is not None:
            self.resetTransform()
            self.fitInView(self._pix_item, Qt.AspectRatioMode.KeepAspectRatio)

    def reset_100(self) -> None:
        if self._pix_item is not None:
            self.resetTransform()

    def zoom_step(self, factor: float) -> None:
        if self._has_image:
            self.scale(factor, factor)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if not self._has_image:
            return
        delta = event.angleDelta().y()
        if delta > 0:
            self.scale(1.16, 1.16)
        elif delta < 0:
            self.scale(1.0 / 1.16, 1.0 / 1.16)

    def mouseDoubleClickEvent(self, event) -> None:
        self.fit_to_view()
        super().mouseDoubleClickEvent(event)


# ---------------------------------------------------------------------------
# 后台处理线程
# ---------------------------------------------------------------------------

class PipelineWorker(QThread):
    progress = Signal(int, str)
    finished_ok = Signal(dict)
    failed = Signal(str)

    def __init__(
        self,
        seq_dir: Path,
        bg_path: Path,
        out_dir: Path,
        cfg: dict,
        mask_path: Optional[Path] = None,
    ) -> None:
        super().__init__()
        self.seq_dir = seq_dir
        self.bg_path = bg_path
        self.out_dir = out_dir
        self.cfg = cfg
        self.mask_path = mask_path

    def run(self) -> None:
        try:
            report = run_pipeline(
                seq_dir=self.seq_dir,
                bg_path=self.bg_path,
                out_dir=self.out_dir,
                cfg=self.cfg,
                mask_path=self.mask_path,
                progress_callback=lambda pct, msg: self.progress.emit(pct, msg),
            )
            self.finished_ok.emit(report)
        except Exception as exc:
            detail = f"{exc}\n\n{traceback.format_exc()}"
            self.failed.emit(detail)


# ---------------------------------------------------------------------------
# 主窗口
# ---------------------------------------------------------------------------

class MeteorComposeWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Meteor Compose Studio — 流星雨智能对齐与 PTGui 分层工具")
        self.resize(1380, 860)
        self.setMinimumSize(1080, 700)

        self.worker: Optional[PipelineWorker] = None
        self.last_report: Optional[dict] = None
        self.last_out_dir: Optional[Path] = None
        self.current_view_mode: str = "composite"

        self._build_ui()

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 1. 顶部工具栏
        outer.addWidget(self._build_top_bar())

        # 2. 主体三栏工作区
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(self._build_left_sidebar())
        splitter.addWidget(self._build_center_workspace())
        splitter.addWidget(self._build_right_inspector())
        splitter.setSizes([330, 740, 310])
        outer.addWidget(splitter, 1)

        # 3. 底部状态与日志栏
        outer.addWidget(self._build_bottom_bar())

    def _build_top_bar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("TopBar")
        bar.setFixedHeight(54)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(10)

        # Logo 图标点 + 标题
        dot = QLabel("✦")
        dot.setStyleSheet("color: #38BDF8; font-size: 18px; font-weight: 700;")
        title = QLabel("Meteor Compose Studio")
        title.setProperty("role", "app-title")
        badge = QLabel("macOS · Windows")
        badge.setProperty("role", "badge")

        lay.addWidget(dot)
        lay.addWidget(title)
        lay.addWidget(badge)
        lay.addStretch()

        self.btn_open_out = QPushButton("打开输出目录")
        self.btn_open_out.setEnabled(False)
        self.btn_open_out.clicked.connect(self._open_output_dir)

        self.btn_open_ptgui = QPushButton("在 PTGui 中打开 .pts")
        self.btn_open_ptgui.setEnabled(False)
        self.btn_open_ptgui.clicked.connect(self._open_ptgui_project)

        self.btn_run = QPushButton("开始智能合成")
        self.btn_run.setProperty("role", "primary")
        self.btn_run.setMinimumWidth(132)
        self.btn_run.clicked.connect(self._start_pipeline)

        lay.addWidget(self.btn_open_out)
        lay.addWidget(self.btn_open_ptgui)
        lay.addWidget(self.btn_run)
        return bar

    def _make_card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setProperty("role", "card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 12, 14, 14)
        lay.setSpacing(10)
        lbl = QLabel(title)
        lbl.setProperty("role", "section-title")
        lay.addWidget(lbl)
        return card, lay

    def _build_left_sidebar(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumWidth(300)
        scroll.setMaximumWidth(400)

        container = QWidget()
        lay = QVBoxLayout(container)
        lay.setContentsMargins(12, 12, 10, 12)
        lay.setSpacing(12)

        # 卡片 1：素材路径（支持拖拽）
        c_io, io_lay = self._make_card("素材输入（支持拖拽）")
        self.f_seq = DropPathField("流星序列文件夹", "拖入或选择连拍文件夹...", select_dir=True)
        self.f_bg = DropPathField("背景基准图", "拖入或选择最终星点对齐背景图...", select_dir=False)
        self.f_out = DropPathField("输出目录", "留空将自动创建于背景图同级目录", select_dir=True)
        self.f_bg.path_changed.connect(self._auto_fill_output)
        io_lay.addWidget(self.f_seq)
        io_lay.addWidget(self.f_bg)
        io_lay.addWidget(self.f_out)
        lay.addWidget(c_io)

        # 卡片 2：地景遮罩
        c_mask, mask_lay = self._make_card("地景遮罩")
        seg_box = QFrame()
        seg_box.setProperty("role", "segmented")
        seg_lay = QHBoxLayout(seg_box)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)

        self.mask_mode_group = QButtonGroup(self)
        self.rb_mask_none = QPushButton("无遮罩")
        self.rb_mask_auto = QPushButton("自动山体")
        self.rb_mask_file = QPushButton("外部蒙版")
        for idx, b in enumerate((self.rb_mask_none, self.rb_mask_auto, self.rb_mask_file)):
            b.setProperty("role", "segment")
            b.setCheckable(True)
            self.mask_mode_group.addButton(b, idx)
            seg_lay.addWidget(b, 1)
        self.rb_mask_auto.setChecked(True)
        self.mask_mode_group.idClicked.connect(self._on_mask_mode_changed)
        mask_lay.addWidget(seg_box)

        self.f_mask = DropPathField("蒙版图（白=地景，黑=天空）", "选择 Photoshop 导出的黑白遮罩...", select_dir=False)
        self.chk_invert_mask = QCheckBox("反转蒙版（若白色代表天空）")
        feather_row = QHBoxLayout()
        feather_lbl = QLabel("边缘羽化")
        feather_lbl.setProperty("role", "muted")
        self.slider_feather = QSlider(Qt.Orientation.Horizontal)
        self.slider_feather.setRange(0, 80)  # 0.0 ~ 8.0 px
        self.slider_feather.setValue(20)
        self.lbl_feather_val = QLabel("2.0 px")
        self.lbl_feather_val.setFixedWidth(44)
        self.lbl_feather_val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.slider_feather.valueChanged.connect(lambda v: self.lbl_feather_val.setText(f"{v / 10:.1f} px"))
        feather_row.addWidget(feather_lbl)
        feather_row.addWidget(self.slider_feather, 1)
        feather_row.addWidget(self.lbl_feather_val)

        mask_lay.addWidget(self.f_mask)
        mask_lay.addWidget(self.chk_invert_mask)
        mask_lay.addLayout(feather_row)
        self._on_mask_mode_changed(1)
        lay.addWidget(c_mask)

        # 卡片 3：图层与 PTGui 导出
        c_exp, exp_lay = self._make_card("图层与 PTGui 导出")
        self.chk_indiv = QCheckBox("单条流星输出为独立透明 PNG")
        self.chk_indiv.setChecked(True)
        self.chk_merge_2f = QCheckBox("跨 2 帧同一流星合并为单层")
        self.chk_merge_2f.setChecked(True)

        grid_exp = QGridLayout()
        grid_exp.setHorizontalSpacing(10)
        grid_exp.setVerticalSpacing(8)
        grid_exp.addWidget(QLabel("PTGui 图层"), 0, 0)
        self.cmb_ptgui_mode = QComboBox()
        self.cmb_ptgui_mode.addItem("单条独立图层（推荐）", "individual")
        self.cmb_ptgui_mode.addItem("合并总图层（2 层）", "combined")
        grid_exp.addWidget(self.cmb_ptgui_mode, 0, 1)

        grid_exp.addWidget(QLabel("星点对齐模型"), 1, 0)
        self.cmb_transform = QComboBox()
        self.cmb_transform.addItem("透视 Homography（广角）", "homography")
        self.cmb_transform.addItem("仿射 Affine", "affine")
        self.cmb_transform.addItem("相似 Similarity（旋转+缩放）", "similarity")
        grid_exp.addWidget(self.cmb_transform, 1, 1)

        grid_exp.addWidget(QLabel("水平视角 HFOV"), 2, 0)
        self.spin_hfov = QDoubleSpinBox()
        self.spin_hfov.setRange(0.0, 180.0)
        self.spin_hfov.setValue(0.0)
        self.spin_hfov.setSpecialValueText("自动读 EXIF")
        self.spin_hfov.setSuffix(" °")
        grid_exp.addWidget(self.spin_hfov, 2, 1)

        exp_lay.addWidget(self.chk_indiv)
        exp_lay.addWidget(self.chk_merge_2f)
        exp_lay.addLayout(grid_exp)
        lay.addWidget(c_exp)

        # 卡片 4：流星筛选阈值
        c_flt, flt_lay = self._make_card("流星识别与过滤阈值")
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(8)

        g.addWidget(QLabel("变亮差分阈值"), 0, 0)
        self.spin_diff = QDoubleSpinBox()
        self.spin_diff.setRange(0.01, 0.40)
        self.spin_diff.setSingleStep(0.005)
        self.spin_diff.setDecimals(3)
        self.spin_diff.setValue(DEFAULT_CONFIG["min_diff_value"])
        g.addWidget(self.spin_diff, 0, 1)

        g.addWidget(QLabel("纺锤度下限"), 1, 0)
        self.spin_spindle = QDoubleSpinBox()
        self.spin_spindle.setRange(1.0, 5.0)
        self.spin_spindle.setSingleStep(0.05)
        self.spin_spindle.setValue(DEFAULT_CONFIG["min_spindle_ratio"])
        g.addWidget(self.spin_spindle, 1, 1)

        g.addWidget(QLabel("色彩饱和度"), 2, 0)
        self.spin_sat = QDoubleSpinBox()
        self.spin_sat.setRange(0.0, 1.0)
        self.spin_sat.setSingleStep(0.02)
        self.spin_sat.setValue(DEFAULT_CONFIG["min_saturation"])
        g.addWidget(self.spin_sat, 2, 1)

        g.addWidget(QLabel("最大连续帧数"), 3, 0)
        self.spin_frames = QSpinBox()
        self.spin_frames.setRange(1, 5)
        self.spin_frames.setValue(DEFAULT_CONFIG["max_consecutive_frames"])
        self.spin_frames.setSuffix(" 帧")
        g.addWidget(self.spin_frames, 3, 1)

        flt_lay.addLayout(g)
        lay.addWidget(c_flt)
        lay.addStretch()

        scroll.setWidget(container)
        return scroll

    def _build_center_workspace(self) -> QWidget:
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 12, 10, 12)
        lay.setSpacing(10)

        # 顶部视图模式切换 + 缩放控制
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)

        seg = QFrame()
        seg.setProperty("role", "segmented")
        seg_lay = QHBoxLayout(seg)
        seg_lay.setContentsMargins(2, 2, 2, 2)
        seg_lay.setSpacing(2)

        self.view_group = QButtonGroup(self)
        modes = [
            ("composite", "合成预览"),
            ("debug", "检测标注"),
            ("meteors", "透明流星层"),
            ("mask", "地景遮罩"),
        ]
        self.view_buttons: Dict[str, QPushButton] = {}
        for idx, (key, text) in enumerate(modes):
            b = QPushButton(text)
            b.setProperty("role", "segment")
            b.setCheckable(True)
            b.setProperty("view_key", key)
            self.view_group.addButton(b, idx)
            self.view_buttons[key] = b
            seg_lay.addWidget(b)
        self.view_buttons["composite"].setChecked(True)
        self.view_group.buttonClicked.connect(self._on_view_mode_clicked)

        toolbar.addWidget(seg)
        toolbar.addStretch()

        btn_zoom_out = QPushButton("−")
        btn_zoom_out.setFixedWidth(30)
        btn_zoom_out.clicked.connect(lambda: self.canvas.zoom_step(1.0 / 1.25))
        btn_fit = QPushButton("适应")
        btn_fit.clicked.connect(lambda: self.canvas.fit_to_view())
        btn_100 = QPushButton("100%")
        btn_100.clicked.connect(lambda: self.canvas.reset_100())
        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setFixedWidth(30)
        btn_zoom_in.clicked.connect(lambda: self.canvas.zoom_step(1.25))

        for b in (btn_zoom_out, btn_fit, btn_100, btn_zoom_in):
            toolbar.addWidget(b)

        lay.addLayout(toolbar)

        # 图像画布容器
        canvas_frame = QFrame()
        canvas_frame.setProperty("role", "card")
        c_lay = QVBoxLayout(canvas_frame)
        c_lay.setContentsMargins(2, 2, 2, 2)
        self.canvas = ZoomableCanvas()
        c_lay.addWidget(self.canvas)

        self.lbl_canvas_tip = QLabel("在左侧选择流星序列文件夹与背景图，点击右上角「开始智能合成」查看预览")
        self.lbl_canvas_tip.setProperty("role", "muted")
        self.lbl_canvas_tip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_canvas_tip.setFixedHeight(26)
        c_lay.addWidget(self.lbl_canvas_tip)

        lay.addWidget(canvas_frame, 1)
        return panel

    def _build_right_inspector(self) -> QWidget:
        panel = QWidget()
        panel.setMinimumWidth(260)
        panel.setMaximumWidth(360)
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(10, 12, 12, 12)
        lay.setSpacing(12)

        # 2x2 质检 KPI 网格
        kpi_grid = QGridLayout()
        kpi_grid.setSpacing(8)
        self.kpi_rms = self._make_kpi_card("对齐误差 RMS", "—")
        self.kpi_stars = self._make_kpi_card("匹配星点", "—")
        self.kpi_layers = self._make_kpi_card("独立流星层", "—")
        self.kpi_fg = self._make_kpi_card("地景占比", "—")
        kpi_grid.addWidget(self.kpi_rms[0], 0, 0)
        kpi_grid.addWidget(self.kpi_stars[0], 0, 1)
        kpi_grid.addWidget(self.kpi_layers[0], 1, 0)
        kpi_grid.addWidget(self.kpi_fg[0], 1, 1)
        lay.addLayout(kpi_grid)

        # 单条流星独立图层浏览器
        c_layers, l_lay = self._make_card("单条流星独立图层")
        hint = QLabel("点击任意图层可在中央画布单独查看透明抠图")
        hint.setProperty("role", "muted")
        hint.setWordWrap(True)
        l_lay.addWidget(hint)

        self.layer_list = QListWidget()
        self.layer_list.itemClicked.connect(self._on_layer_clicked)
        l_lay.addWidget(self.layer_list, 1)

        btn_back_comp = QPushButton("回到合成预览")
        btn_back_comp.clicked.connect(lambda: self._switch_view("composite"))
        l_lay.addWidget(btn_back_comp)

        lay.addWidget(c_layers, 1)
        return panel

    def _make_kpi_card(self, label: str, initial: str) -> tuple[QFrame, QLabel]:
        card = QFrame()
        card.setProperty("role", "kpi-card")
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(2)
        v = QLabel(initial)
        v.setProperty("role", "kpi-value")
        k = QLabel(label)
        k.setProperty("role", "kpi-label")
        lay.addWidget(v)
        lay.addWidget(k)
        return card, v

    def _build_bottom_bar(self) -> QWidget:
        wrapper = QFrame()
        wrapper.setStyleSheet("QFrame { background-color: #11161F; border-top: 1px solid #212836; }")
        lay = QVBoxLayout(wrapper)
        lay.setContentsMargins(14, 8, 14, 8)
        lay.setSpacing(6)

        row = QHBoxLayout()
        row.setSpacing(12)
        self.lbl_status = QLabel("就绪")
        self.lbl_status.setProperty("role", "muted")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedWidth(220)

        self.btn_toggle_log = QPushButton("展开日志")
        self.btn_toggle_log.setProperty("role", "ghost")
        self.btn_toggle_log.setCheckable(True)
        self.btn_toggle_log.toggled.connect(self._toggle_log)

        row.addWidget(self.lbl_status, 1)
        row.addWidget(self.progress_bar)
        row.addWidget(self.btn_toggle_log)
        lay.addLayout(row)

        self.log_console = QPlainTextEdit()
        self.log_console.setObjectName("LogConsole")
        self.log_console.setReadOnly(True)
        self.log_console.setFixedHeight(120)
        self.log_console.setVisible(False)
        lay.addWidget(self.log_console)
        return wrapper

    # -----------------------------------------------------------------------
    # 交互逻辑
    # -----------------------------------------------------------------------

    def _auto_fill_output(self, bg_text: str) -> None:
        if bg_text and not self.f_out.text():
            p = Path(bg_text)
            if p.exists():
                self.f_out.setText(str(p.parent / "meteor_output"))

    def _on_mask_mode_changed(self, mode_id: int) -> None:
        use_file = mode_id == 2
        use_any = mode_id in (1, 2)
        self.f_mask.setEnabled(use_file)
        self.chk_invert_mask.setEnabled(use_file)
        self.slider_feather.setEnabled(use_any)

    def _toggle_log(self, checked: bool) -> None:
        self.log_console.setVisible(checked)
        self.btn_toggle_log.setText("收起日志" if checked else "展开日志")

    def _collect_config(self) -> tuple[dict, Optional[Path]]:
        cfg = dict(DEFAULT_CONFIG)
        mask_mode = self.mask_mode_group.checkedId()
        mask_path: Optional[Path] = None
        cfg["auto_foreground_mask"] = mask_mode == 1
        cfg["mask_invert"] = self.chk_invert_mask.isChecked()
        cfg["mask_feather_px"] = self.slider_feather.value() / 10.0
        if mask_mode == 2:
            if not self.f_mask.text():
                raise ValueError("已选择「外部蒙版」，请先选择地景遮罩图片。")
            mask_path = Path(self.f_mask.text())

        cfg["export_individual_layers"] = self.chk_indiv.isChecked()
        cfg["merge_multiframe_meteor_layer"] = self.chk_merge_2f.isChecked()
        cfg["ptgui_layer_mode"] = self.cmb_ptgui_mode.currentData()
        cfg["transform_mode"] = self.cmb_transform.currentData()
        cfg["ptgui_hfov_deg"] = float(self.spin_hfov.value())

        cfg["min_diff_value"] = float(self.spin_diff.value())
        cfg["min_spindle_ratio"] = float(self.spin_spindle.value())
        cfg["min_saturation"] = float(self.spin_sat.value())
        cfg["max_consecutive_frames"] = int(self.spin_frames.value())
        return cfg, mask_path

    def _start_pipeline(self) -> None:
        seq_str = self.f_seq.text()
        bg_str = self.f_bg.text()
        out_str = self.f_out.text()
        if not seq_str or not Path(seq_str).is_dir():
            QMessageBox.warning(self, "缺少输入", "请先选择有效的流星序列照片文件夹。")
            return
        if not bg_str or not Path(bg_str).is_file():
            QMessageBox.warning(self, "缺少输入", "请先选择有效的背景基准图。")
            return
        if not out_str:
            out_str = str(Path(bg_str).parent / "meteor_output")
            self.f_out.setText(out_str)

        try:
            cfg, mask_path = self._collect_config()
        except ValueError as exc:
            QMessageBox.warning(self, "参数提示", str(exc))
            return

        self.log_console.clear()
        self.layer_list.clear()
        self.progress_bar.setValue(2)
        self.lbl_status.setText("正在启动流水线...")
        self.btn_run.setEnabled(False)
        self.btn_run.setText("处理中...")
        self.btn_open_out.setEnabled(False)
        self.btn_open_ptgui.setEnabled(False)

        self.worker = PipelineWorker(Path(seq_str), Path(bg_str), Path(out_str), cfg, mask_path)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_finished)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_progress(self, pct: int, msg: str) -> None:
        self.progress_bar.setValue(pct)
        self.lbl_status.setText(msg.strip())
        self.log_console.appendPlainText(msg)

    def _on_finished(self, report: dict) -> None:
        self.last_report = report
        self.last_out_dir = Path(report["output_dir"])
        self.btn_run.setEnabled(True)
        self.btn_run.setText("开始智能合成")
        self.btn_open_out.setEnabled(True)
        self.btn_open_ptgui.setEnabled(Path(report["ptgui_project"]).exists())

        rms = report["seq_to_bg_alignment"]["rms_px"]
        inliers = report["seq_to_bg_alignment"]["inliers"]
        n_layers = report["individual_layers_count"]
        fg_pct = report["foreground_coverage_ratio"] * 100.0

        self.kpi_rms[1].setText(f"{rms:.2f} px")
        self.kpi_rms[1].setProperty("role", "kpi-value-good" if rms < 1.5 else "kpi-value")
        self.kpi_rms[1].style().polish(self.kpi_rms[1])
        self.kpi_stars[1].setText(f"{inliers} 对")
        self.kpi_layers[1].setText(f"{n_layers} 条")
        self.kpi_fg[1].setText(f"{fg_pct:.1f}%" if fg_pct > 0 else "无")

        self.layer_list.clear()
        for item in report.get("individual_layers", []):
            p = Path(item["file"])
            frames = item["frame_indices"]
            f_txt = f"帧 {frames[0]}" if len(frames) == 1 else f"帧 {frames[0]}–{frames[-1]}"
            lw_item = QListWidgetItem(f"✦  {p.name}   ({f_txt})")
            lw_item.setData(Qt.ItemDataRole.UserRole, str(p))
            self.layer_list.addItem(lw_item)

        self._switch_view("composite")
        self.lbl_status.setText(f"完成：保留 {n_layers} 条独立流星图层，对齐误差 RMS {rms:.2f} px")

    def _on_failed(self, err_text: str) -> None:
        self.btn_run.setEnabled(True)
        self.btn_run.setText("开始智能合成")
        self.progress_bar.setValue(0)
        self.lbl_status.setText("处理失败，请展开日志查看详情")
        self.log_console.appendPlainText(err_text)
        self.btn_toggle_log.setChecked(True)
        QMessageBox.critical(self, "运行出错", err_text.splitlines()[0])

    def _on_view_mode_clicked(self, btn: QPushButton) -> None:
        key = btn.property("view_key")
        self._switch_view(key)

    def _switch_view(self, key: str) -> None:
        self.current_view_mode = key
        if key in self.view_buttons:
            self.view_buttons[key].setChecked(True)
        if not self.last_out_dir:
            return

        mapping = {
            "composite": (self.last_out_dir / "preview_composite.jpg", False, "合成预览（滤色叠加）"),
            "debug": (self.last_out_dir / "debug_detections.jpg", False, "绿框=保留流星  红框=连续帧>2剔除  黄框=形状/颜色未通过"),
            "meteors": (self.last_out_dir / "meteors_layer.png", True, "所有流星合并透明 RGBA 图层（棋盘格代表透明）"),
            "mask": (self.last_out_dir / "foreground_mask.png", False, "地景遮罩（白色=地景遮挡区，黑色=天空保留区）"),
        }
        path, checker, tip = mapping[key]
        if path.exists() and self.canvas.load_image(path, checkerboard=checker):
            self.lbl_canvas_tip.setText(tip)
        else:
            self.canvas.clear_canvas()
            self.lbl_canvas_tip.setText(f"当前运行未生成「{path.name}」")

    def _on_layer_clicked(self, item: QListWidgetItem) -> None:
        file_str = item.data(Qt.ItemDataRole.UserRole)
        if not file_str:
            return
        p = Path(file_str)
        if self.canvas.load_image(p, checkerboard=True):
            self.lbl_canvas_tip.setText(f"独立透明图层：{p.name}（滚轮缩放，双击适应窗口）")

    def _open_output_dir(self) -> None:
        if self.last_out_dir:
            open_with_system(self.last_out_dir)

    def _open_ptgui_project(self) -> None:
        if self.last_report:
            open_with_system(Path(self.last_report["ptgui_project"]))


def main() -> None:
    # 开启跨平台高分屏平滑缩放（macOS Retina / Windows 125%-200% DPI）
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("Meteor Compose Studio")
    app.setStyleSheet(build_stylesheet())

    win = MeteorComposeWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
