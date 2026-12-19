from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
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
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .core import (
    VideoInfo,
    build_assignments,
    display_name,
    extract_thumbnail,
    ffmpeg_executable,
    is_video_file,
    normalize_crop,
    probe_video,
    safe_output_path,
)
from .widgets import OverlayPreviewTile, TopBottomPreviewTile
from .workers import ExportWorker


class ThumbnailSignals(QObject):
    loaded = Signal(str, object, object, str)


class ThumbnailTask(QRunnable):
    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.signals = ThumbnailSignals()

    def run(self) -> None:
        try:
            info = probe_video(self.path)
            image = extract_thumbnail(self.path, info.duration)
            self.signals.loaded.emit(self.path, info, image, "")
        except Exception as exc:
            self.signals.loaded.emit(self.path, None, None, str(exc))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Batch Video Studio | تدوین گروهی ویدیو")
        self.resize(1500, 960)
        self.setMinimumSize(1120, 760)
        self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.setAcceptDrops(True)

        # ── Overlay mode state ──────────────────────────────
        self.ov_sources: dict[str, dict[str, Any]] = {}
        self.ov_replacements: list[str] = []
        self.ov_replacement_thumbs: dict[str, Any] = {}
        self.ov_planned: dict[str, str] = {}
        self.ov_tiles: dict[str, Any] = {}
        self.ov_global_crop: dict[str, float] = {
            "x": 0.0, "y": 31.7, "width": 100.0, "height": 68.3
        }

        # ── Top/Bottom mode state ───────────────────────────
        self.tb_tops: dict[str, dict[str, Any]] = {}
        self.tb_bottoms: list[str] = []
        self.tb_bottom_thumbs: dict[str, Any] = {}
        self.tb_planned: dict[str, str] = {}
        self.tb_tiles: dict[str, Any] = {}
        self.tb_split: int = 60

        # ── Shared ──────────────────────────────────────────
        self.thumbnail_tasks: list[ThumbnailTask] = []
        self.thumbnail_pool = QThreadPool.globalInstance()
        self.thumbnail_pool.setMaxThreadCount(max(2, min(6, self.thumbnail_pool.maxThreadCount())))
        self.worker: ExportWorker | None = None
        self.project_path: str | None = None
        self._current_mode = "overlay"

        self._build_ui()
        self._apply_style()

    # ─────────────────────────────────────────────────────────
    # UI BUILD
    # ─────────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 14, 16, 12)
        root.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("Batch Video Studio")
        title.setObjectName("mainTitle")
        subtitle = QLabel("جایگزینی کادری + حالت بالا/پایین")
        subtitle.setObjectName("subtitle")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box, 1)

        self.open_project_btn = QPushButton("📂 باز کردن پروژه")
        self.open_project_btn.clicked.connect(self._load_project)
        header.addWidget(self.open_project_btn)
        self.save_project_btn = QPushButton("💾 ذخیره پروژه")
        self.save_project_btn.clicked.connect(self._save_project)
        header.addWidget(self.save_project_btn)
        root.addLayout(header)

        # Tab widget
        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.tabs, 1)

        # ── Tab 1: Overlay ──────────────────────────────────
        self.ov_tab = self._build_overlay_tab()
        self.tabs.addTab(self.ov_tab, "🎯 جایگزینی کادری")

        # ── Tab 2: Top/Bottom ───────────────────────────────
        self.tb_tab = self._build_topbottom_tab()
        self.tabs.addTab(self.tb_tab, "🎬 بالا + پایین")

        # Footer (shared)
        footer = QVBoxLayout()
        progress_row = QHBoxLayout()
        self.progress_label = QLabel("آماده.")
        self.progress_label.setObjectName("mutedLabel")
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        progress_row.addWidget(self.progress_label, 1)
        progress_row.addWidget(self.progress_bar, 1)
        footer.addLayout(progress_row)

        action_row = QHBoxLayout()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(300)
        self.log_view.setMaximumHeight(95)
        action_row.addWidget(self.log_view, 1)
        action_buttons = QVBoxLayout()
        self.export_button = QPushButton("▶ شروع خروجی‌گیری")
        self.export_button.setObjectName("primaryButton")
        self.export_button.setMinimumHeight(46)
        self.export_button.clicked.connect(self._start_export)
        self.cancel_button = QPushButton("لغو")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel_export)
        action_buttons.addWidget(self.export_button)
        action_buttons.addWidget(self.cancel_button)
        action_row.addLayout(action_buttons)
        footer.addLayout(action_row)
        root.addLayout(footer)

    def _build_overlay_tab(self) -> QWidget:
        """Build the overlay/replacement tab."""
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Sidebar
        sidebar = QScrollArea()
        sidebar.setWidgetResizable(True)
        sidebar.setFrameShape(QFrame.Shape.NoFrame)
        sidebar.setMinimumWidth(340)
        sidebar.setMaximumWidth(420)
        sidebar_content = QWidget()
        sb = QVBoxLayout(sidebar_content)
        sb.setContentsMargins(0, 0, 8, 0)
        sb.setSpacing(10)

        # Sources
        sg = QGroupBox("ویدیوهای اصلی")
        sl = QVBoxLayout(sg)
        self.ov_source_count = QLabel("۰ ویدیو")
        self.ov_source_count.setObjectName("mutedLabel")
        sl.addWidget(self.ov_source_count)
        sl.addWidget(QLabel("ویدیوهایی که قرار است ویرایش شوند."))
        add_src = QPushButton("＋ افزودن ویدیوهای اصلی")
        add_src.setObjectName("primaryButton")
        add_src.clicked.connect(self._ov_add_sources)
        sl.addWidget(add_src)
        clear_src = QPushButton("پاک کردن همه")
        clear_src.clicked.connect(self._ov_clear_sources)
        sl.addWidget(clear_src)
        sb.addWidget(sg)

        # Replacements
        rg = QGroupBox("کلیپ‌های جایگزین")
        rl = QVBoxLayout(rg)
        self.ov_repl_count = QLabel("۰ کلیپ")
        self.ov_repl_count.setObjectName("mutedLabel")
        rl.addWidget(self.ov_repl_count)
        self.ov_repl_list = QListWidget()
        self.ov_repl_list.setMinimumHeight(100)
        rl.addWidget(self.ov_repl_list)
        rb = QHBoxLayout()
        add_repl = QPushButton("افزودن")
        add_repl.clicked.connect(self._ov_add_replacements)
        rm_repl = QPushButton("حذف")
        rm_repl.clicked.connect(self._ov_remove_replacement)
        rb.addWidget(add_repl)
        rb.addWidget(rm_repl)
        rl.addLayout(rb)
        sb.addWidget(rg)

        # Assignment mode
        ag = QGroupBox("روش تخصیص")
        al = QVBoxLayout(ag)
        self.ov_mode = QComboBox()
        self.ov_mode.addItem("تصادفی", "random")
        self.ov_mode.addItem("چرخشی", "cycle")
        self.ov_mode.addItem("دستی", "manual")
        self.ov_mode.addItem("ترکیبی", "mixed")
        self.ov_mode.currentIndexChanged.connect(self._ov_rebuild)
        al.addWidget(self.ov_mode)
        reroll = QPushButton("تخصیص دوباره")
        reroll.clicked.connect(self._ov_rebuild)
        al.addWidget(reroll)
        sb.addWidget(ag)

        # Crop
        cg = QGroupBox("کادر جایگزین")
        cl = QVBoxLayout(cg)
        cl.addWidget(QLabel("مقادیر درصدی. روی هر کارت خط قرمز را بکشید. Ctrl+Click = بازنشانی."))
        self.ov_crop_spins: dict[str, QDoubleSpinBox] = {}
        cgrid = QGridLayout()
        fields = [
            ("x", "X", 0.0), ("y", "Y", 31.7),
            ("width", "عرض", 100.0), ("height", "ارتفاع", 68.3),
        ]
        for i, (k, lbl, dflt) in enumerate(fields):
            spin = QDoubleSpinBox()
            spin.setRange(0.0, 100.0)
            spin.setDecimals(1)
            spin.setSingleStep(0.5)
            spin.setSuffix("٪")
            spin.setValue(dflt)
            spin.valueChanged.connect(self._ov_on_crop)
            self.ov_crop_spins[k] = spin
            r, c = divmod(i, 2)
            cgrid.addWidget(QLabel(lbl), r * 2, c)
            cgrid.addWidget(spin, r * 2 + 1, c)
        cl.addLayout(cgrid)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QPushButton("زیر متن", clicked=lambda: self._ov_set_crop(68.0)))
        preset_row.addWidget(QPushButton("مرز شخص", clicked=lambda: self._ov_set_crop(68.5)))
        cl.addLayout(preset_row)
        reset_row = QHBoxLayout()
        reset_row.addWidget(QPushButton("🔄 بازنشانی همه کادرها", clicked=self._ov_reset_crops))
        cl.addLayout(reset_row)
        sb.addWidget(cg)

        # Output
        og = QGroupBox("خروجی")
        ol = QVBoxLayout(og)
        frow = QHBoxLayout()
        self.ov_out_folder = QLineEdit(str(Path.home() / "Videos" / "BVS_Overlay"))
        frow.addWidget(self.ov_out_folder, 1)
        frow.addWidget(QPushButton("انتخاب", clicked=self._ov_choose_folder))
        ol.addLayout(frow)
        self.ov_res = QComboBox()
        self.ov_res.addItem("1080×1920", "1080x1920")
        self.ov_res.addItem("720×1280", "720x1280")
        self.ov_res.addItem("480×854", "480x854")
        self.ov_res.addItem("سفارشی", "custom")
        self.ov_res.currentIndexChanged.connect(self._ov_on_res)
        ol.addWidget(self.ov_res)
        sz = QHBoxLayout()
        self.ov_w = QSpinBox()
        self.ov_w.setRange(240, 7680)
        self.ov_w.setSingleStep(2)
        self.ov_w.setValue(1080)
        self.ov_h = QSpinBox()
        self.ov_h.setRange(240, 7680)
        self.ov_h.setSingleStep(2)
        self.ov_h.setValue(1920)
        sz.addWidget(QLabel("عرض")); sz.addWidget(self.ov_w)
        sz.addWidget(QLabel("ارتفاع")); sz.addWidget(self.ov_h)
        ol.addLayout(sz)
        fps_row = QHBoxLayout()
        fps_row.addWidget(QLabel("FPS:"))
        self.ov_fps = QSpinBox()
        self.ov_fps.setRange(1, 120)
        self.ov_fps.setValue(30)
        fps_row.addWidget(self.ov_fps)
        ol.addLayout(fps_row)
        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("کیفیت:"))
        self.ov_quality = QComboBox()
        self.ov_quality.addItem("⚡ سریع", ("veryfast", 23))
        self.ov_quality.addItem("⚖️ متوسط", ("medium", 20))
        self.ov_quality.addItem("💎 بالا", ("slow", 18))
        q_row.addWidget(self.ov_quality, 1)
        ol.addLayout(q_row)
        sb.addWidget(og)
        sb.addStretch(1)

        sidebar.setWidget(sidebar_content)

        # Preview area
        preview = QWidget()
        pl = QVBoxLayout(preview)
        ph = QHBoxLayout()
        ph.addWidget(QLabel("پیش‌نمایش"))
        self.ov_preview_count = QLabel("۰")
        self.ov_preview_count.setObjectName("mutedLabel")
        ph.addWidget(self.ov_preview_count)
        ph.addStretch(1)
        pl.addLayout(ph)

        self.ov_scroll = QScrollArea()
        self.ov_scroll.setWidgetResizable(True)
        self.ov_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.ov_container = QWidget()
        self.ov_grid = QGridLayout(self.ov_container)
        self.ov_grid.setContentsMargins(4, 4, 4, 4)
        self.ov_grid.setHorizontalSpacing(12)
        self.ov_grid.setVerticalSpacing(12)
        self.ov_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.ov_scroll.setWidget(self.ov_container)
        pl.addWidget(self.ov_scroll, 1)

        splitter.addWidget(sidebar)
        splitter.addWidget(preview)
        splitter.setSizes([380, 1120])

        layout.addWidget(splitter)
        return tab

    def _build_topbottom_tab(self) -> QWidget:
        """Build the top/bottom tab."""
        tab = QWidget()
        layout = QHBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Sidebar
        sidebar = QScrollArea()
        sidebar.setWidgetResizable(True)
        sidebar.setFrameShape(QFrame.Shape.NoFrame)
        sidebar.setMinimumWidth(340)
        sidebar.setMaximumWidth(420)
        sc = QWidget()
        sb = QVBoxLayout(sc)
        sb.setContentsMargins(0, 0, 8, 0)
        sb.setSpacing(10)

        # Top videos
        tg = QGroupBox("ویدیوهای بالا (اصلی)")
        tl = QVBoxLayout(tg)
        self.tb_top_count = QLabel("۰ ویدیوی بالا")
        self.tb_top_count.setObjectName("mutedLabel")
        tl.addWidget(self.tb_top_count)
        tl.addWidget(QLabel("ویدیوهای اصلی که در قسمت بالا نمایش داده می‌شوند."))
        add_top = QPushButton("＋ افزودن ویدیوی بالا")
        add_top.setObjectName("primaryButton")
        add_top.clicked.connect(self._tb_add_tops)
        tl.addWidget(add_top)
        clear_top = QPushButton("پاک کردن همه")
        clear_top.clicked.connect(self._tb_clear_tops)
        tl.addWidget(clear_top)
        sb.addWidget(tg)

        # Bottom videos
        bg = QGroupBox("ویدیوهای پایین (ری‌اکشن)")
        bl = QVBoxLayout(bg)
        self.tb_bot_count = QLabel("۰ ویدیوی پایین")
        self.tb_bot_count.setObjectName("mutedLabel")
        bl.addWidget(self.tb_bot_count)
        bl.addWidget(QLabel("ویدیوهای پایین. کمتر از بالا باشند → چرخشی تکرار می‌شوند."))
        self.tb_bot_list = QListWidget()
        self.tb_bot_list.setMinimumHeight(80)
        bl.addWidget(self.tb_bot_list)
        bb = QHBoxLayout()
        add_bot = QPushButton("افزودن")
        add_bot.clicked.connect(self._tb_add_bottoms)
        rm_bot = QPushButton("حذف")
        rm_bot.clicked.connect(self._tb_remove_bottom)
        bb.addWidget(add_bot)
        bb.addWidget(rm_bot)
        bl.addLayout(bb)
        sb.addWidget(bg)

        # Assignment
        ag = QGroupBox("تخصیص ویدیوی پایین")
        al = QVBoxLayout(ag)
        self.tb_mode = QComboBox()
        self.tb_mode.addItem("چرخشی", "cycle")
        self.tb_mode.addItem("تصادفی", "random")
        self.tb_mode.addItem("دستی", "manual")
        self.tb_mode.currentIndexChanged.connect(self._tb_rebuild)
        al.addWidget(self.tb_mode)
        reroll = QPushButton("تخصیص دوباره")
        reroll.clicked.connect(self._tb_rebuild)
        al.addWidget(reroll)
        sb.addWidget(ag)

        # Output settings
        og = QGroupBox("خروجی")
        ol = QVBoxLayout(og)
        frow = QHBoxLayout()
        self.tb_out_folder = QLineEdit(str(Path.home() / "Videos" / "BVS_TopBottom"))
        frow.addWidget(self.tb_out_folder, 1)
        frow.addWidget(QPushButton("انتخاب", clicked=self._tb_choose_folder))
        ol.addLayout(frow)

        res_label = QLabel("ابعاد خروجی (پیش‌فرض یوتیوب ۱۰۸۰×۱۹۲۰):")
        ol.addWidget(res_label)
        self.tb_res = QComboBox()
        self.tb_res.addItem("1080×1920 · یوتیوب Full HD", "1080x1920")
        self.tb_res.addItem("720×1280 · HD", "720x1280")
        self.tb_res.addItem("480×854 · نمونه", "480x854")
        self.tb_res.addItem("سفارشی", "custom")
        self.tb_res.currentIndexChanged.connect(self._tb_on_res)
        ol.addWidget(self.tb_res)
        sz = QHBoxLayout()
        self.tb_w = QSpinBox()
        self.tb_w.setRange(240, 7680)
        self.tb_w.setSingleStep(2)
        self.tb_w.setValue(1080)
        self.tb_h = QSpinBox()
        self.tb_h.setRange(240, 7680)
        self.tb_h.setSingleStep(2)
        self.tb_h.setValue(1920)
        sz.addWidget(QLabel("عرض")); sz.addWidget(self.tb_w)
        sz.addWidget(QLabel("ارتفاع")); sz.addWidget(self.tb_h)
        ol.addLayout(sz)

        split_row = QHBoxLayout()
        split_row.addWidget(QLabel("درصد بخش بالا:"))
        self.tb_split_spin = QSpinBox()
        self.tb_split_spin.setRange(30, 80)
        self.tb_split_spin.setValue(60)
        self.tb_split_spin.setSuffix("٪")
        split_row.addWidget(self.tb_split_spin)
        ol.addLayout(split_row)

        fps_row = QHBoxLayout()
        fps_row.addWidget(QLabel("FPS:"))
        self.tb_fps = QSpinBox()
        self.tb_fps.setRange(1, 60)
        self.tb_fps.setValue(30)
        fps_row.addWidget(self.tb_fps)
        ol.addLayout(fps_row)

        q_row = QHBoxLayout()
        q_row.addWidget(QLabel("کیفیت:"))
        self.tb_quality = QComboBox()
        self.tb_quality.addItem("⚡ سریع", ("veryfast", 23))
        self.tb_quality.addItem("⚖️ متوسط", ("medium", 20))
        self.tb_quality.addItem("💎 بالا", ("slow", 18))
        q_row.addWidget(self.tb_quality, 1)
        ol.addLayout(q_row)
        sb.addWidget(og)
        sb.addStretch(1)

        sidebar.setWidget(sc)

        # Preview
        preview = QWidget()
        pl = QVBoxLayout(preview)
        pl.setContentsMargins(8, 0, 0, 0)
        ph = QHBoxLayout()
        ph.addWidget(QLabel("پیش‌نمایش"))
        self.tb_preview_count = QLabel("۰")
        self.tb_preview_count.setObjectName("mutedLabel")
        ph.addWidget(self.tb_preview_count)
        ph.addStretch(1)
        pl.addLayout(ph)

        self.tb_scroll = QScrollArea()
        self.tb_scroll.setWidgetResizable(True)
        self.tb_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.tb_container = QWidget()
        self.tb_grid = QGridLayout(self.tb_container)
        self.tb_grid.setContentsMargins(4, 4, 4, 4)
        self.tb_grid.setHorizontalSpacing(12)
        self.tb_grid.setVerticalSpacing(12)
        self.tb_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.tb_scroll.setWidget(self.tb_container)
        pl.addWidget(self.tb_scroll, 1)

        splitter.addWidget(sidebar)
        splitter.addWidget(preview)
        splitter.setSizes([380, 1120])

        layout.addWidget(splitter)
        return tab

    # ─────────────────────────────────────────────────────────
    # STYLE
    # ─────────────────────────────────────────────────────────

    def _apply_style(self) -> None:
        self.setStyleSheet(
            "QMainWindow, QWidget { background:#0b1220; color:#e5e7eb; }"
            "QLabel#mainTitle { font-size:22px; font-weight:700; color:#f8fafc; }"
            "QLabel#subtitle { color:#94a3b8; font-size:11px; }"
            "QLabel#mutedLabel { color:#94a3b8; }"
            "QGroupBox { border:1px solid #26364d; border-radius:10px; margin-top:10px; padding:10px; font-weight:700; color:#dbeafe; }"
            "QGroupBox::title { subcontrol-origin:margin; right:12px; padding:0 5px; }"
            "QPushButton { background:#243247; color:#e5e7eb; border:1px solid #40516b; border-radius:7px; padding:8px 11px; }"
            "QPushButton:hover { background:#33465f; }"
            "QPushButton:disabled { color:#64748b; background:#182235; border-color:#26364d; }"
            "QPushButton#primaryButton { background:#2563eb; color:white; border:1px solid #3b82f6; font-weight:700; }"
            "QPushButton#primaryButton:hover { background:#1d4ed8; }"
            "QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QListWidget, QPlainTextEdit { background:#111c2e; color:#e5e7eb; border:1px solid #35465f; border-radius:6px; padding:6px; }"
            "QListWidget::item { padding:5px; }"
            "QScrollArea { background:transparent; }"
            "QProgressBar { background:#111c2e; color:#e5e7eb; border:1px solid #35465f; border-radius:6px; text-align:center; }"
            "QProgressBar::chunk { background:#2563eb; border-radius:5px; }"
            "QSplitter::handle { background:#1e293b; width:5px; }"
            "QTabWidget::pane { border:1px solid #26364d; border-radius:8px; }"
            "QTabBar::tab { background:#182235; color:#94a3b8; padding:8px 16px; border-radius:6px 6px 0 0; }"
            "QTabBar::tab:selected { background:#2563eb; color:white; }"
            "QTabBar::tab:hover { background:#33465f; }"
        )

    # ─────────────────────────────────────────────────────────
    # TAB SWITCHING
    # ─────────────────────────────────────────────────────────

    def _on_tab_changed(self, index: int) -> None:
        self._current_mode = "overlay" if index == 0 else "topbottom"
        mode_name = "جایگزینی کادری" if index == 0 else "بالا + پایین"
        self._append_log(f"حالت: {mode_name}")

    # ─────────────────────────────────────────────────────────
    # OVERLAY TAB LOGIC
    # ─────────────────────────────────────────────────────────

    def _ov_add_sources(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "ویدیوهای اصلی", "",
            "Video files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.ts)")
        added = 0
        for p in paths:
            if not is_video_file(p) or p in self.ov_sources:
                continue
            tile = OverlayPreviewTile(p)
            tile.set_replacements(self.ov_replacements)
            tile.set_crop(self.ov_global_crop)
            tile.canvas._global_crop = dict(self.ov_global_crop)
            tile.assignmentChanged.connect(self._ov_on_assignment)
            tile.cropEdited.connect(self._ov_on_canvas_crop)
            tile.cropCardEdited.connect(self._ov_on_card_crop)
            tile.cropResetRequested.connect(self._ov_on_card_reset)
            tile.removeRequested.connect(self._ov_remove_source)
            self.ov_sources[p] = {"info": None, "thumb": None}
            self.ov_tiles[p] = tile
            self._schedule_thumb(p)
            added += 1
        if added:
            self._ov_layout_tiles()
            self._ov_update_counts()
            self._ov_rebuild()
            self._append_log(f"{added} ویدیوی اصلی اضافه شد.")

    def _ov_clear_sources(self) -> None:
        if not self.ov_sources:
            return
        if QMessageBox.question(self, "تأیید", "همه ویدیوهای اصلی حذف شوند؟") != QMessageBox.StandardButton.Yes:
            return
        for tile in self.ov_tiles.values():
            tile.setParent(None)
            tile.deleteLater()
        self.ov_sources.clear()
        self.ov_tiles.clear()
        self.ov_planned.clear()
        self._ov_layout_tiles()
        self._ov_update_counts()
        self._append_log("ویدیوهای اصلی پاک شد.")

    def _ov_remove_source(self, path: str) -> None:
        tile = self.ov_tiles.pop(path, None)
        if tile:
            tile.setParent(None)
            tile.deleteLater()
        self.ov_sources.pop(path, None)
        self.ov_planned.pop(path, None)
        self._ov_layout_tiles()
        self._ov_update_counts()
        self._ov_rebuild()

    def _ov_add_replacements(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "کلیپ‌های جایگزین", "",
            "Video files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.ts)")
        added = 0
        for p in paths:
            if not is_video_file(p) or p in self.ov_replacements:
                continue
            self.ov_replacements.append(p)
            item = QListWidgetItem(display_name(p, 42))
            item.setToolTip(p)
            item.setData(Qt.ItemDataRole.UserRole, p)
            self.ov_repl_list.addItem(item)
            self._schedule_thumb(p)
            added += 1
        if added:
            for tile in self.ov_tiles.values():
                tile.set_replacements(self.ov_replacements)
            self._ov_update_counts()
            self._ov_rebuild()
            self._append_log(f"{added} کلیپ جایگزین اضافه شد.")

    def _ov_remove_replacement(self) -> None:
        item = self.ov_repl_list.currentItem()
        if not item:
            return
        p = str(item.data(Qt.ItemDataRole.UserRole))
        self.ov_replacements = [x for x in self.ov_replacements if x != p]
        self.ov_replacement_thumbs.pop(p, None)
        self.ov_repl_list.takeItem(self.ov_repl_list.row(item))
        for tile in self.ov_tiles.values():
            tile.set_replacements(self.ov_replacements, "" if tile.manual_assignment() == p else None)
        self._ov_update_counts()
        self._ov_rebuild()

    def _ov_on_assignment(self, src: str, repl: str) -> None:
        self._ov_rebuild()

    def _ov_on_crop(self, _val: float) -> None:
        self.ov_global_crop = normalize_crop({k: s.value() for k, s in self.ov_crop_spins.items()})
        for tile in self.ov_tiles.values():
            if tile._custom_crop is None:
                tile.set_crop(self.ov_global_crop)

    def _ov_on_canvas_crop(self, crop: dict) -> None:
        self.ov_global_crop = normalize_crop(crop)
        for k, s in self.ov_crop_spins.items():
            s.blockSignals(True)
            s.setValue(self.ov_global_crop[k])
            s.blockSignals(False)

    def _ov_on_card_crop(self, path: str, crop: dict) -> None:
        tile = self.ov_tiles.get(path)
        if tile:
            tile._custom_crop = dict(crop)

    def _ov_on_card_reset(self, path: str) -> None:
        tile = self.ov_tiles.get(path)
        if tile:
            tile._custom_crop = None
            tile.set_crop(self.ov_global_crop)

    def _ov_set_crop(self, height: float) -> None:
        self.ov_crop_spins["x"].setValue(0.0)
        self.ov_crop_spins["y"].setValue(31.7)
        self.ov_crop_spins["width"].setValue(100.0)
        self.ov_crop_spins["height"].setValue(height)
        self._ov_on_crop(height)

    def _ov_reset_crops(self) -> None:
        for tile in self.ov_tiles.values():
            tile.reset_custom_crop()
        self._append_log("کادرها بازنشانی شد.")

    def _ov_rebuild(self, *_args) -> None:
        mode = str(self.ov_mode.currentData()) if hasattr(self, "ov_mode") else "random"
        manual = {p: t.manual_assignment() for p, t in self.ov_tiles.items()}
        self.ov_planned = build_assignments(
            list(self.ov_sources.keys()), self.ov_replacements, mode, manual
        )
        for src, tile in self.ov_tiles.items():
            repl = self.ov_planned.get(src, "")
            tile.set_planned_assignment(repl, self.ov_replacement_thumbs.get(repl))

    def _ov_layout_tiles(self) -> None:
        while self.ov_grid.count():
            item = self.ov_grid.takeAt(0)
            w = item.widget()
            if w and w not in self.ov_tiles.values():
                w.setParent(None)
        for i, p in enumerate(self.ov_sources):
            tile = self.ov_tiles.get(p)
            if tile:
                self.ov_grid.addWidget(tile, i // 3, i % 3)

    def _ov_update_counts(self) -> None:
        self.ov_source_count.setText(f"{len(self.ov_sources)} ویدیو")
        self.ov_repl_count.setText(f"{len(self.ov_replacements)} کلیپ جایگزین")
        self.ov_preview_count.setText(f"{len(self.ov_sources)} پیش‌نمایش")

    def _ov_choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "", self.ov_out_folder.text())
        if d:
            self.ov_out_folder.setText(d)

    def _ov_on_res(self, idx: int) -> None:
        v = self.ov_res.currentData()
        if v == "custom":
            return
        w, h = (int(x) for x in str(v).split("x"))
        self.ov_w.setValue(w)
        self.ov_h.setValue(h)

    # ─────────────────────────────────────────────────────────
    # TOP/BOTTOM TAB LOGIC
    # ─────────────────────────────────────────────────────────

    def _tb_add_tops(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "ویدیوهای بالا", "",
            "Video files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.ts)")
        added = 0
        for p in paths:
            if not is_video_file(p) or p in self.tb_tops:
                continue
            tile = TopBottomPreviewTile(p)
            tile.set_replacements(self.tb_bottoms)
            tile.assignmentChanged.connect(self._tb_on_assignment)
            tile.removeRequested.connect(self._tb_remove_top)
            self.tb_tops[p] = {"info": None, "thumb": None}
            self.tb_tiles[p] = tile
            self._schedule_thumb(p)
            added += 1
        if added:
            self._tb_layout_tiles()
            self._tb_update_counts()
            self._tb_rebuild()
            self._append_log(f"{added} ویدیوی بالا اضافه شد.")

    def _tb_clear_tops(self) -> None:
        if not self.tb_tops:
            return
        if QMessageBox.question(self, "تأیید", "همه ویدیوهای بالا حذف شوند؟") != QMessageBox.StandardButton.Yes:
            return
        for tile in self.tb_tiles.values():
            tile.setParent(None)
            tile.deleteLater()
        self.tb_tops.clear()
        self.tb_tiles.clear()
        self.tb_planned.clear()
        self._tb_layout_tiles()
        self._tb_update_counts()
        self._append_log("ویدیوهای بالا پاک شد.")

    def _tb_remove_top(self, path: str) -> None:
        tile = self.tb_tiles.pop(path, None)
        if tile:
            tile.setParent(None)
            tile.deleteLater()
        self.tb_tops.pop(path, None)
        self.tb_planned.pop(path, None)
        self._tb_layout_tiles()
        self._tb_update_counts()
        self._tb_rebuild()

    def _tb_add_bottoms(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, "ویدیوهای پایین", "",
            "Video files (*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.wmv *.flv *.ts)")
        added = 0
        for p in paths:
            if not is_video_file(p) or p in self.tb_bottoms:
                continue
            self.tb_bottoms.append(p)
            item = QListWidgetItem(display_name(p, 42))
            item.setToolTip(p)
            item.setData(Qt.ItemDataRole.UserRole, p)
            self.tb_bot_list.addItem(item)
            self._schedule_thumb(p)
            added += 1
        if added:
            for tile in self.tb_tiles.values():
                tile.set_replacements(self.tb_bottoms)
            self._tb_update_counts()
            self._tb_rebuild()
            self._append_log(f"{added} ویدیوی پایین اضافه شد.")

    def _tb_remove_bottom(self) -> None:
        item = self.tb_bot_list.currentItem()
        if not item:
            return
        p = str(item.data(Qt.ItemDataRole.UserRole))
        self.tb_bottoms = [x for x in self.tb_bottoms if x != p]
        self.tb_bottom_thumbs.pop(p, None)
        self.tb_bot_list.takeItem(self.tb_bot_list.row(item))
        for tile in self.tb_tiles.values():
            tile.set_replacements(self.tb_bottoms, "" if tile.manual_assignment() == p else None)
        self._tb_update_counts()
        self._tb_rebuild()

    def _tb_on_assignment(self, src: str, repl: str) -> None:
        self._tb_rebuild()

    def _tb_rebuild(self, *_args) -> None:
        mode = str(self.tb_mode.currentData()) if hasattr(self, "tb_mode") else "cycle"
        manual = {p: t.manual_assignment() for p, t in self.tb_tiles.items()}
        self.tb_planned = build_assignments(
            list(self.tb_tops.keys()), self.tb_bottoms, mode, manual
        )
        for top, tile in self.tb_tiles.items():
            bot = self.tb_planned.get(top, "")
            tile.set_planned_assignment(bot, self.tb_bottom_thumbs.get(bot))

    def _tb_layout_tiles(self) -> None:
        while self.tb_grid.count():
            item = self.tb_grid.takeAt(0)
            w = item.widget()
            if w and w not in self.tb_tiles.values():
                w.setParent(None)
        for i, p in enumerate(self.tb_tops):
            tile = self.tb_tiles.get(p)
            if tile:
                self.tb_grid.addWidget(tile, i // 3, i % 3)

    def _tb_update_counts(self) -> None:
        self.tb_top_count.setText(f"{len(self.tb_tops)} ویدیوی بالا")
        self.tb_bot_count.setText(f"{len(self.tb_bottoms)} ویدیوی پایین")
        self.tb_preview_count.setText(f"{len(self.tb_tops)} پیش‌نمایش")

    def _tb_choose_folder(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "", self.tb_out_folder.text())
        if d:
            self.tb_out_folder.setText(d)

    def _tb_on_res(self, idx: int) -> None:
        v = self.tb_res.currentData()
        if v == "custom":
            return
        w, h = (int(x) for x in str(v).split("x"))
        self.tb_w.setValue(w)
        self.tb_h.setValue(h)

    # ─────────────────────────────────────────────────────────
    # SHARED: THUMBNAILS
    # ─────────────────────────────────────────────────────────

    def _schedule_thumb(self, path: str) -> None:
        task = ThumbnailTask(path)
        task.signals.loaded.connect(self._on_thumb_loaded)
        self.thumbnail_tasks.append(task)
        self.thumbnail_pool.start(task)

    def _on_thumb_loaded(self, path: str, info: object, image: object, error: str) -> None:
        self.thumbnail_tasks = [t for t in self.thumbnail_tasks if t.path != path]
        if error:
            self._append_log(f"پیش‌نمایش بارگذاری نشد: {display_name(path)} — {error}")
            return

        # Overlay mode
        if path in self.ov_sources:
            self.ov_sources[path]["info"] = info
            self.ov_sources[path]["thumb"] = image
            tile = self.ov_tiles.get(path)
            if tile:
                tile.set_main_image(image)
        if path in self.ov_replacements:
            self.ov_replacement_thumbs[path] = image
            self._ov_rebuild()

        # Top/Bottom mode
        if path in self.tb_tops:
            self.tb_tops[path]["info"] = info
            self.tb_tops[path]["thumb"] = image
            tile = self.tb_tiles.get(path)
            if tile:
                tile.set_main_image(image)
        if path in self.tb_bottoms:
            self.tb_bottom_thumbs[path] = image
            self._tb_rebuild()

    # ─────────────────────────────────────────────────────────
    # EXPORT
    # ─────────────────────────────────────────────────────────

    def _start_export(self) -> None:
        if self._current_mode == "overlay":
            self._export_overlay()
        else:
            self._export_topbottom()

    def _export_overlay(self) -> None:
        if not self.ov_sources:
            QMessageBox.warning(self, "خطا", "ویدیوی اصلی اضافه کنید.")
            return
        if not self.ov_replacements:
            QMessageBox.warning(self, "خطا", "کلیپ جایگزین اضافه کنید.")
            return
        missing = [p for p in self.ov_planned.values() if not p]
        if missing:
            QMessageBox.warning(self, "تخصیص ناقص", "برای همه ویدیوها جایگزین انتخاب نشده.")
            return

        folder = self.ov_out_folder.text().strip()
        if not folder:
            QMessageBox.warning(self, "خطا", "پوشه خروجی را انتخاب کنید.")
            return
        try:
            ffmpeg = ffmpeg_executable()
        except Exception as exc:
            QMessageBox.critical(self, "FFmpeg", str(exc))
            return

        jobs = []
        reserved: set[str] = set()
        try:
            for src in self.ov_sources:
                info = self.ov_sources[src]["info"]
                if not isinstance(info, VideoInfo):
                    info = probe_video(src)
                repl = self.ov_planned[src]
                out = safe_output_path(folder, src, reserved)
                tile = self.ov_tiles.get(src)
                crop = tile.apply_custom_crop() if tile and tile.apply_custom_crop() else self.ov_global_crop
                settings = {
                    "output_width": self.ov_w.value(),
                    "output_height": self.ov_h.value(),
                    "fps": self.ov_fps.value(),
                    "preset": self.ov_quality.currentData()[0],
                    "crf": self.ov_quality.currentData()[1],
                    "crop": normalize_crop(crop),
                    "mode": "overlay",
                }
                jobs.append({"source": src, "replacement": repl, "output": out, "info": info, "settings": settings})
        except Exception as exc:
            QMessageBox.critical(self, "خطا", str(exc))
            return

        self._do_export(jobs, ffmpeg, folder)

    def _export_topbottom(self) -> None:
        if not self.tb_tops:
            QMessageBox.warning(self, "خطا", "ویدیوی بالا اضافه کنید.")
            return
        if not self.tb_bottoms:
            QMessageBox.warning(self, "خطا", "ویدیوی پایین اضافه کنید.")
            return
        missing = [p for p in self.tb_planned.values() if not p]
        if missing:
            QMessageBox.warning(self, "تخصیص ناقص", "برای همه ویدیوها پایین انتخاب نشده.")
            return

        folder = self.tb_out_folder.text().strip()
        if not folder:
            QMessageBox.warning(self, "خطا", "پوشه خروجی را انتخاب کنید.")
            return
        try:
            ffmpeg = ffmpeg_executable()
        except Exception as exc:
            QMessageBox.critical(self, "FFmpeg", str(exc))
            return

        jobs = []
        reserved: set[str] = set()
        try:
            for top in self.tb_tops:
                info = self.tb_tops[top]["info"]
                if not isinstance(info, VideoInfo):
                    info = probe_video(top)
                bottom = self.tb_planned[top]
                out = safe_output_path(folder, top, reserved)
                settings = {
                    "output_width": self.tb_w.value(),
                    "output_height": self.tb_h.value(),
                    "fps": self.tb_fps.value(),
                    "preset": self.tb_quality.currentData()[0],
                    "crf": self.tb_quality.currentData()[1],
                    "mode": "topbottom",
                    "split_ratio": self.tb_split_spin.value(),
                }
                jobs.append({"source": top, "replacement": bottom, "output": out, "info": info, "settings": settings})
        except Exception as exc:
            QMessageBox.critical(self, "خطا", str(exc))
            return

        self._do_export(jobs, ffmpeg, folder)

    def _do_export(self, jobs: list, ffmpeg: str, folder: str) -> None:
        self.progress_bar.setValue(0)
        self.progress_label.setText("در حال آماده‌سازی…")
        self.export_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self._append_log(f"شروع {len(jobs)} فایل در: {folder}")
        self.worker = ExportWorker(jobs, ffmpeg, {})
        self.worker.progress.connect(self._on_progress)
        self.worker.log.connect(self._append_log)
        self.worker.completed.connect(self._on_done)
        self.worker.start()

    def _on_progress(self, idx: int, total: int, src: str, pct: float) -> None:
        overall = int(((idx + pct / 100.0) / max(total, 1)) * 100)
        self.progress_bar.setValue(max(0, min(100, overall)))
        self.progress_label.setText(f"فایل {min(idx+1, total)}/{total}: {display_name(src, 36)} — {pct:.0f}٪")

    def _on_done(self, ok: bool, msg: str) -> None:
        self.export_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        if ok:
            self.progress_bar.setValue(100)
            self.progress_label.setText("تمام شد!")
            QMessageBox.information(self, "تمام", msg)
        else:
            self.progress_label.setText("خطا — گزارش را ببینید.")
            QMessageBox.warning(self, "خطا", msg)

    def _cancel_export(self) -> None:
        if self.worker and self.worker.isRunning():
            self.cancel_button.setEnabled(False)
            self.progress_label.setText("لغو درخواست شد…")
            self.worker.cancel()

    # ─────────────────────────────────────────────────────────
    # LOGGING
    # ─────────────────────────────────────────────────────────

    def _append_log(self, msg: str) -> None:
        self.log_view.appendPlainText(msg)

    # ─────────────────────────────────────────────────────────
    # PROJECT SAVE / LOAD
    # ─────────────────────────────────────────────────────────

    def _save_project(self) -> None:
        path = self.project_path
        if not path:
            path, _ = QFileDialog.getSaveFileName(
                self, "ذخیره پروژه", "project.bvsproj", "Batch Video Studio (*.bvsproj)")
            if not path:
                return
        payload = {
            "app_version": "2.0.0",
            "mode": self._current_mode,
            # Overlay
            "ov_sources": list(self.ov_sources.keys()),
            "ov_replacements": list(self.ov_replacements),
            "ov_planned": self.ov_planned,
            "ov_mode": self.ov_mode.currentData(),
            "ov_crop": self.ov_global_crop,
            "ov_out": self.ov_out_folder.text(),
            "ov_w": self.ov_w.value(),
            "ov_h": self.ov_h.value(),
            "ov_fps": self.ov_fps.value(),
            "ov_quality_idx": self.ov_quality.currentIndex(),
            "ov_res_idx": self.ov_res.currentIndex(),
            # TopBottom
            "tb_tops": list(self.tb_tops.keys()),
            "tb_bottoms": list(self.tb_bottoms),
            "tb_planned": self.tb_planned,
            "tb_mode": self.tb_mode.currentData(),
            "tb_out": self.tb_out_folder.text(),
            "tb_w": self.tb_w.value(),
            "tb_h": self.tb_h.value(),
            "tb_fps": self.tb_fps.value(),
            "tb_split": self.tb_split_spin.value(),
            "tb_quality_idx": self.tb_quality.currentIndex(),
            "tb_res_idx": self.tb_res.currentIndex(),
        }
        try:
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            self.project_path = path
            self._append_log(f"پروژه ذخیره شد.")
        except Exception as exc:
            QMessageBox.critical(self, "خطا", str(exc))

    def _load_project(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "باز کردن پروژه", "", "Batch Video Studio (*.bvsproj);;JSON (*.json)")
        if not path:
            return
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as exc:
            QMessageBox.critical(self, "خطا", str(exc))
            return

        # Clear both
        for d in [self.ov_tiles, self.tb_tiles]:
            for tile in d.values():
                tile.setParent(None)
                tile.deleteLater()
        self.ov_sources.clear()
        self.ov_tiles.clear()
        self.ov_replacements.clear()
        self.ov_repl_list.clear()
        self.ov_planned.clear()
        self.ov_replacement_thumbs.clear()
        self.tb_tops.clear()
        self.tb_tiles.clear()
        self.tb_bottoms.clear()
        self.tb_bot_list.clear()
        self.tb_planned.clear()
        self.tb_bottom_thumbs.clear()

        mode = payload.get("mode", "overlay")
        self.tabs.setCurrentIndex(0 if mode == "overlay" else 1)

        # Load overlay state
        for p in payload.get("ov_replacements", []):
            if is_video_file(p) and Path(p).is_file():
                self.ov_replacements.append(p)
                item = QListWidgetItem(display_name(p, 42))
                item.setToolTip(p)
                item.setData(Qt.ItemDataRole.UserRole, p)
                self.ov_repl_list.addItem(item)
                self._schedule_thumb(p)
        for p in payload.get("ov_sources", []):
            if is_video_file(p) and Path(p).is_file():
                tile = OverlayPreviewTile(p)
                tile.set_replacements(self.ov_replacements)
                tile.set_crop(payload.get("ov_crop", self.ov_global_crop))
                tile.assignmentChanged.connect(self._ov_on_assignment)
                tile.cropEdited.connect(self._ov_on_canvas_crop)
                tile.cropCardEdited.connect(self._ov_on_card_crop)
                tile.cropResetRequested.connect(self._ov_on_card_reset)
                tile.removeRequested.connect(self._ov_remove_source)
                self.ov_sources[p] = {"info": None, "thumb": None}
                self.ov_tiles[p] = tile
                self._schedule_thumb(p)
        self.ov_global_crop = normalize_crop(payload.get("ov_crop", self.ov_global_crop))
        for k, s in self.ov_crop_spins.items():
            s.setValue(self.ov_global_crop[k])
        mi = self.ov_mode.findData(payload.get("ov_mode", "random"))
        if mi >= 0:
            self.ov_mode.setCurrentIndex(mi)
        self.ov_out_folder.setText(payload.get("ov_out", self.ov_out_folder.text()))
        self.ov_w.setValue(payload.get("ov_w", 1080))
        self.ov_h.setValue(payload.get("ov_h", 1920))
        self.ov_fps.setValue(payload.get("ov_fps", 30))
        self.ov_quality.setCurrentIndex(payload.get("ov_quality_idx", 0))
        ri = self.ov_res.findData(f"{self.ov_w.value()}x{self.ov_h.value()}")
        if ri >= 0:
            self.ov_res.setCurrentIndex(ri)

        # Load top/bottom state
        for p in payload.get("tb_bottoms", []):
            if is_video_file(p) and Path(p).is_file():
                self.tb_bottoms.append(p)
                item = QListWidgetItem(display_name(p, 42))
                item.setToolTip(p)
                item.setData(Qt.ItemDataRole.UserRole, p)
                self.tb_bot_list.addItem(item)
                self._schedule_thumb(p)
        for p in payload.get("tb_tops", []):
            if is_video_file(p) and Path(p).is_file():
                tile = TopBottomPreviewTile(p)
                tile.set_replacements(self.tb_bottoms)
                tile.assignmentChanged.connect(self._tb_on_assignment)
                tile.removeRequested.connect(self._tb_remove_top)
                self.tb_tops[p] = {"info": None, "thumb": None}
                self.tb_tiles[p] = tile
                self._schedule_thumb(p)
        mi = self.tb_mode.findData(payload.get("tb_mode", "cycle"))
        if mi >= 0:
            self.tb_mode.setCurrentIndex(mi)
        self.tb_out_folder.setText(payload.get("tb_out", self.tb_out_folder.text()))
        self.tb_w.setValue(payload.get("tb_w", 1080))
        self.tb_h.setValue(payload.get("tb_h", 1920))
        self.tb_fps.setValue(payload.get("tb_fps", 30))
        self.tb_split_spin.setValue(payload.get("tb_split", 60))
        self.tb_quality.setCurrentIndex(payload.get("tb_quality_idx", 0))
        ri = self.tb_res.findData(f"{self.tb_w.value()}x{self.tb_h.value()}")
        if ri >= 0:
            self.tb_res.setCurrentIndex(ri)

        self.ov_planned = payload.get("ov_planned", {})
        self.tb_planned = payload.get("tb_planned", {})
        self._ov_layout_tiles()
        self._ov_update_counts()
        self._ov_rebuild()
        self._tb_layout_tiles()
        self._tb_update_counts()
        self._tb_rebuild()
        self.project_path = path
        self._append_log("پروژه بارگذاری شد.")

    # ─────────────────────────────────────────────────────────
    # DRAG & DROP
    # ─────────────────────────────────────────────────────────

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        dropped = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        if self._current_mode == "overlay":
            self._ov_drop(dropped)
        else:
            self._tb_drop(dropped)
        event.acceptProposedAction()

    def _ov_drop(self, paths: list) -> None:
        added = 0
        for p in paths:
            if not Path(p).is_file() or not is_video_file(p) or p in self.ov_sources:
                continue
            tile = OverlayPreviewTile(p)
            tile.set_replacements(self.ov_replacements)
            tile.set_crop(self.ov_global_crop)
            tile.canvas._global_crop = dict(self.ov_global_crop)
            tile.assignmentChanged.connect(self._ov_on_assignment)
            tile.cropEdited.connect(self._ov_on_canvas_crop)
            tile.cropCardEdited.connect(self._ov_on_card_crop)
            tile.cropResetRequested.connect(self._ov_on_card_reset)
            tile.removeRequested.connect(self._ov_remove_source)
            self.ov_sources[p] = {"info": None, "thumb": None}
            self.ov_tiles[p] = tile
            self._schedule_thumb(p)
            added += 1
        if added:
            self._ov_layout_tiles()
            self._ov_update_counts()
            self._ov_rebuild()
            self._append_log(f"{added} ویدیو اضافه شد.")

    def _tb_drop(self, paths: list) -> None:
        added = 0
        for p in paths:
            if not Path(p).is_file() or not is_video_file(p) or p in self.tb_tops:
                continue
            tile = TopBottomPreviewTile(p)
            tile.set_replacements(self.tb_bottoms)
            tile.assignmentChanged.connect(self._tb_on_assignment)
            tile.removeRequested.connect(self._tb_remove_top)
            self.tb_tops[p] = {"info": None, "thumb": None}
            self.tb_tiles[p] = tile
            self._schedule_thumb(p)
            added += 1
        if added:
            self._tb_layout_tiles()
            self._tb_update_counts()
            self._tb_rebuild()
            self._append_log(f"{added} ویدیو اضافه شد.")

    def closeEvent(self, event) -> None:
        if self.worker and self.worker.isRunning():
            ans = QMessageBox.question(
                self, "خروج", "عملیات در حال انجام است. لغو و خروج؟",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if ans != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.worker.cancel()
            self.worker.wait()
        event.accept()
