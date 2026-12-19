from __future__ import annotations

from typing import Iterable

from PySide6.QtCore import Qt, QPoint, QRect, QSize, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .core import display_name


# ═══════════════════════════════════════════════════════════════════
#  Overlay Preview Canvas – draws crop rectangle with 4-edge drag
# ═══════════════════════════════════════════════════════════════════

class OverlayPreviewCanvas(QWidget):
    """Canvas showing a main video frame with a draggable red crop rectangle.

    Coordinates are **normalised 0-100** (percentage of widget size).
    """

    cropChanged = Signal(dict)   # {"x":f,"y":f,"width":f,"height":f}
    cropResetRequested = Signal()

    _HANDLE = 10   # px half-size of each drag handle

    def __init__(self, parent=None):
        super().__init__(parent)
        self._crop = {"x": 0.0, "y": 31.7, "width": 100.0, "height": 68.3}
        self._main_image = QImage()
        self._repl_image = QImage()
        self._drag_edge = None   # "top","bottom","left","right","inside"
        self._drag_start_geom = None
        self._drag_start_pos = QPoint()
        self.setMouseTracking(True)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        policy.setWidthForHeight(False)
        self.setSizePolicy(policy)
        self.setMinimumSize(140, 250)

    # ── sizing (9 : 16) ────────────────────────────────────────────

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return int(w * 16 / 9)

    def sizeHint(self) -> QSize:
        return QSize(200, 355)

    # ── image API ──────────────────────────────────────────────────

    def set_images(self, main: QImage | None, repl: QImage | None = None) -> None:
        self._main_image = main if main else QImage()
        self._repl_image = repl if repl else QImage()
        self.update()

    def set_crop(self, crop: dict) -> None:
        self._crop = dict(crop)
        self.update()

    def get_crop(self) -> dict:
        return dict(self._crop)

    # ── painting ───────────────────────────────────────────────────

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#111827"))
        area = self.rect().adjusted(4, 4, -4, -4)
        if area.width() < 2 or area.height() < 2:
            p.end()
            return

        # ── background images ──────────────────────────────────────
        self._paint_bg(p, self._main_image, area, "#1f2937", "ویدیوی اصلی")
        if not self._repl_image.isNull():
            r = self._crop_rect(area)
            self._paint_bg(p, self._repl_image, r, "#1e3a5f", "", alpha=140)

        # ── dark overlay outside crop ──────────────────────────────
        r = self._crop_rect(area)
        if r.isValid() and r.width() > 2 and r.height() > 2:
            # top shade
            p.fillRect(area.left(), area.top(), area.width(), max(0, r.top() - area.top()),
                        QColor(0, 0, 0, 110))
            # bottom shade
            bot = r.bottom() + 1
            if bot < area.bottom():
                p.fillRect(area.left(), bot, area.width(), area.bottom() - bot + 1,
                            QColor(0, 0, 0, 110))
            # left shade
            if r.left() > area.left():
                p.fillRect(area.left(), r.top(), r.left() - area.left(), r.height(),
                            QColor(0, 0, 0, 110))
            # right shade
            if r.right() < area.right():
                p.fillRect(r.right() + 1, r.top(), area.right() - r.right(), r.height(),
                            QColor(0, 0, 0, 110))

        # ── crop rectangle border ──────────────────────────────────
        pen = QPen(QColor("#ef4444"), 2)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(QColor(239, 68, 68, 28))
        p.drawRect(r)

        # ── drag handles ───────────────────────────────────────────
        handles = self._handle_rects(r)
        p.setBrush(QColor("#ef4444"))
        p.setPen(QPen(QColor("#fff"), 1))
        for h in handles.values():
            p.drawEllipse(h)

        # ── placeholder text ───────────────────────────────────────
        if self._main_image.isNull():
            p.setPen(QColor("#9ca3af"))
            p.drawText(area, Qt.AlignmentFlag.AlignCenter, "در حال بارگذاری…")

        p.end()

    # ── helpers ────────────────────────────────────────────────────

    def _paint_bg(self, p: QPainter, img: QImage, r: QRect,
                  empty_colour: str, label: str, alpha: int = 255) -> None:
        if img.isNull() or r.width() <= 0 or r.height() <= 0:
            return
        if alpha < 255:
            p.fillRect(r, QColor(empty_colour + f"{alpha:02x}"))
            if label:
                p.setPen(QColor("#9ca3af"))
                p.drawText(r.adjusted(4, 4, -4, -4),
                           Qt.AlignmentFlag.AlignCenter, label)
            return
        scaled = img.scaled(
            r.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        sx = max(0, (scaled.width() - r.width()) // 2)
        sy = max(0, (scaled.height() - r.height()) // 2)
        p.drawImage(r.topLeft(), scaled.copy(sx, sy, r.width(), r.height()))
        if label:
            p.setPen(QColor("white"))
            p.drawText(r.adjusted(6, 6, -6, -6),
                       Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, label)

    def _crop_rect(self, area: QRect) -> QRect:
        c = self._crop
        x  = int(area.left()   + area.width()  * c["x"] / 100)
        y  = int(area.top()    + area.height() * c["y"] / 100)
        w  = max(10, int(area.width()  * c["width"]  / 100))
        h  = max(10, int(area.height() * c["height"] / 100))
        return QRect(x, y, w, h)

    @staticmethod
    def _handle_rects(r: QRect) -> dict:
        hs = OverlayPreviewCanvas._HANDLE
        return {
            "top":    QRect(r.center().x() - hs, r.top(),    hs*2, hs*2),
            "bottom": QRect(r.center().x() - hs, r.bottom()-hs*2+1, hs*2, hs*2),
            "left":   QRect(r.left(),  r.center().y() - hs, hs*2, hs*2),
            "right":  QRect(r.right()-hs*2+1, r.center().y()-hs, hs*2, hs*2),
        }

    def _handle_at(self, pos: QPoint, area: QRect) -> str | None:
        r = self._crop_rect(area)
        for name, hr in self._handle_rects(r).items():
            if hr.contains(pos):
                return name
        return None

    # ── mouse interaction ──────────────────────────────────────────

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        area = self.rect().adjusted(4, 4, -4, -4)
        edge = self._handle_at(event.position().toPoint(), area)
        if edge:
            self._drag_edge = edge
        elif self._crop_rect(area).contains(event.position().toPoint()):
            self._drag_edge = "inside"
        else:
            super().mousePressEvent(event)
            return
        self._drag_start_geom = dict(self._crop)
        self._drag_start_pos = event.position().toPoint()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_edge is None:
            # cursor hint
            area = self.rect().adjusted(4, 4, -4, -4)
            h = self._handle_at(event.position().toPoint(), area)
            if h == "top" or h == "bottom":
                self.setCursor(Qt.CursorShape.SizeVerCursor)
            elif h == "left" or h == "right":
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            super().mouseMoveEvent(event)
            return
        area = self.rect().adjusted(4, 4, -4, -4)
        dx = event.position().x() - self._drag_start_pos.x()
        dy = event.position().y() - self._drag_start_pos.y()
        dxp = round((dx / area.width())  * 100, 1) if area.width()  > 0 else 0.0
        dyp = round((dy / area.height()) * 100, 1) if area.height() > 0 else 0.0
        g = self._drag_start_geom
        c = dict(self._crop)

        if self._drag_edge == "inside":
            new_x = max(0.0, min(100.0 - c["width"],  g["x"] + dxp))
            new_y = max(0.0, min(100.0 - c["height"], g["y"] + dyp))
            c["x"], c["y"] = round(new_x, 1), round(new_y, 1)
        else:
            if self._drag_edge == "top":
                c["y"]     = max(0.0, min(g["y"] + g["height"] - 8.0, g["y"] + dyp))
                c["height"] = round(g["y"] + g["height"] - c["y"], 1)
            elif self._drag_edge == "bottom":
                c["height"] = max(8.0, min(100.0 - g["y"], g["height"] + dyp))
            elif self._drag_edge == "left":
                c["x"]      = max(0.0, min(g["x"] + g["width"] - 8.0, g["x"] + dxp))
                c["width"]  = round(g["x"] + g["width"] - c["x"], 1)
            elif self._drag_edge == "right":
                c["width"]  = max(8.0, min(100.0 - g["x"], g["width"] + dxp))
            c["x"]      = round(c["x"], 1)
            c["y"]      = round(c["y"], 1)
            c["width"]  = round(c["width"], 1)
            c["height"] = round(c["height"], 1)

        self._crop = c
        self.cropChanged.emit(c)
        self.update()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_edge is not None and event.button() == Qt.MouseButton.LeftButton:
            self.cropChanged.emit(self._crop)
            self._drag_edge = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        self.cropResetRequested.emit()
        super().mouseDoubleClickEvent(event)


# ═══════════════════════════════════════════════════════════════════
#  Overlay-mode preview tile
# ═══════════════════════════════════════════════════════════════════

class OverlayPreviewTile(QFrame):
    assignmentChanged = Signal(str, str)
    cropEdited      = Signal(dict)
    cropResetRequested = Signal(str)

    def __init__(self, source_path: str, parent=None):
        super().__init__(parent)
        self.source_path = source_path
        self._main_image  = QImage()
        self._crop: dict  = {"x": 0.0, "y": 31.7, "width": 100.0, "height": 68.3}
        self._custom_crop: dict | None = None
        self._replacements: list[str] = []
        self._updating = False
        self.setObjectName("previewTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "QFrame#previewTile { background:#182235; border:1px solid #34445f; border-radius:12px; }"
            "QLabel { color:#e5e7eb; }"
            "QComboBox { background:#0f172a; color:#e5e7eb; border:1px solid #475569; padding:6px; border-radius:6px; min-height:22px; }"
            "QPushButton#removeTile { background:transparent; color:#fca5a5; border:0; font-size:16px; padding:0 5px; }"
        )
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(9, 8, 9, 9)
        outer.setSpacing(7)

        # header
        hdr = QHBoxLayout()
        self.name_label = QLabel(display_name(self.source_path, 22))
        self.name_label.setToolTip(self.source_path)
        self.name_label.setStyleSheet("font-weight:600; color:#f8fafc;")
        self.name_label.setWordWrap(True)
        hdr.addWidget(self.name_label, 1)
        rm = QPushButton("×")
        rm.setObjectName("removeTile")
        rm.setFixedWidth(26)
        rm.clicked.connect(lambda: self.removeRequested.emit(self.source_path))
        hdr.addWidget(rm)
        outer.addLayout(hdr)

        # canvas
        self.canvas = OverlayPreviewCanvas()
        outer.addWidget(self.canvas, 1)

        # crop hint
        hint = QLabel("🔴 خط قرمز را بکشید · Ctrl+Click = بازنشانی")
        hint.setStyleSheet("color:#6b7280; font-size:10px;")
        outer.addWidget(hint)

        # replacement combo
        self.assignment_combo = QComboBox()
        self.assignment_combo.addItem("طبق روش تخصیص کلی", "")
        outer.addWidget(self.assignment_combo)

        # planned label
        self.planned_label = QLabel("جایگزین: در انتظار")
        self.planned_label.setStyleSheet("color:#94a3b8; font-size:11px;")
        self.planned_label.setWordWrap(True)
        outer.addWidget(self.planned_label)

    def _wire(self) -> None:
        self.canvas.cropChanged.connect(self._on_canvas_crop)
        self.canvas.cropResetRequested.connect(self._on_canvas_reset)
        self.assignment_combo.currentIndexChanged.connect(self._on_combo)

    # ── public API ─────────────────────────────────────────────────

    def set_replacements(self, paths: Iterable[str]) -> None:
        self._replacements = list(paths)
        cur = str(self.assignment_combo.currentData() or "")
        self.assignment_combo.blockSignals(True)
        self.assignment_combo.clear()
        self.assignment_combo.addItem("طبق روش تخصیص کلی", "")
        for p in paths:
            self.assignment_combo.addItem(display_name(p, 34), p)
        idx = self.assignment_combo.findData(cur)
        self.assignment_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.assignment_combo.blockSignals(False)

    def set_crop(self, crop: dict) -> None:
        """Set the crop rectangle for display (global crop from sidebar)."""
        self._crop = dict(crop)
        self.canvas.set_crop(crop)
        self.update()

    def set_main_image(self, image: QImage) -> None:
        self._main_image = image
        self._refresh_canvas()

    def set_planned_assignment(self, path: str, image: QImage | None = None) -> None:
        self._updating = True
        cur = str(self.assignment_combo.currentData() or "")
        if cur and path and cur != path:
            # user has manual selection → keep it
            pass
        elif path:
            # sync canvas replacement image
            self.canvas.set_images(self._main_image, image if image else QImage())
            self.planned_label.setText("جایگزین: " + display_name(path, 38))
            self.planned_label.setToolTip(path)
        else:
            self.canvas.set_images(self._main_image)
            self.planned_label.setText("جایگزین: تعریف نشده")
            self.planned_label.setToolTip("")
        self._updating = False

    def get_crop(self) -> dict:
        if self._custom_crop is not None:
            return dict(self._custom_crop)
        return dict(self._crop)

    def apply_custom_crop(self) -> dict | None:
        """Return custom crop dict if set, else None (caller uses global)."""
        return dict(self._custom_crop) if self._custom_crop is not None else None

    def reset_custom_crop(self) -> None:
        self._custom_crop = None
        self.canvas.set_crop(self._crop)

    # ── slots ──────────────────────────────────────────────────────

    def _on_canvas_crop(self, crop: dict) -> None:
        if self._custom_crop is None:
            self._crop = dict(crop)
        else:
            self._custom_crop = dict(crop)
        self.update()

    def _on_canvas_reset(self) -> None:
        self._custom_crop = None
        self.cropResetRequested.emit(self.source_path)

    def _on_combo(self, _idx: int) -> None:
        if self._updating:
            return
        self.assignmentChanged.emit(self.source_path,
                                    str(self.assignment_combo.currentData() or ""))

    def manual_assignment(self) -> str:
        return str(self.assignment_combo.currentData() or "")

    def _refresh_canvas(self) -> None:
        self.canvas.set_images(self._main_image)


# ═══════════════════════════════════════════════════════════════════
#  Top/Bottom-mode preview tile
# ═══════════════════════════════════════════════════════════════════

class TopBottomPreviewTile(QFrame):
    assignmentChanged = Signal(str, str)
    removeRequested   = Signal(str)

    def __init__(self, source_path: str, parent=None):
        super().__init__(parent)
        self.source_path = source_path
        self._top_image  = QImage()
        self._bottom_image = QImage()
        self._planned_bottom = ""
        self._replacements: list[str] = []
        self._updating = False
        self.setObjectName("previewTile")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setStyleSheet(
            "QFrame#previewTile { background:#182235; border:1px solid #34445f; border-radius:12px; }"
            "QLabel { color:#e5e7eb; }"
            "QComboBox { background:#0f172a; color:#e5e7eb; border:1px solid #475569; padding:6px; border-radius:6px; min-height:22px; }"
            "QPushButton#removeTile { background:transparent; color:#fca5a5; border:0; font-size:16px; padding:0 5px; }"
        )
        self._build_ui()
        self._wire()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(9, 8, 9, 9)
        outer.setSpacing(7)

        hdr = QHBoxLayout()
        self.name_label = QLabel(display_name(self.source_path, 22))
        self.name_label.setToolTip(self.source_path)
        self.name_label.setStyleSheet("font-weight:600; color:#f8fafc;")
        self.name_label.setWordWrap(True)
        hdr.addWidget(self.name_label, 1)
        rm = QPushButton("×")
        rm.setObjectName("removeTile")
        rm.setFixedWidth(26)
        rm.clicked.connect(lambda: self.removeRequested.emit(self.source_path))
        hdr.addWidget(rm)
        outer.addLayout(hdr)

        self.canvas = PreviewCanvas()
        outer.addWidget(self.canvas, 1)

        self.assignment_combo = QComboBox()
        self.assignment_combo.addItem("طبق روش تخصیص کلی", "")
        outer.addWidget(self.assignment_combo)

        self.planned_label = QLabel("پایین: در انتظار")
        self.planned_label.setStyleSheet("color:#94a3b8; font-size:11px;")
        self.planned_label.setWordWrap(True)
        outer.addWidget(self.planned_label)

    def _wire(self) -> None:
        self.assignment_combo.currentIndexChanged.connect(self._on_combo)

    # ── public API ─────────────────────────────────────────────────

    def set_replacements(self, bottoms: Iterable[str]) -> None:
        self._replacements = list(bottoms)
        cur = str(self.assignment_combo.currentData() or "")
        self.assignment_combo.blockSignals(True)
        self.assignment_combo.clear()
        self.assignment_combo.addItem("طبق روش تخصیص کلی", "")
        for p in bottoms:
            self.assignment_combo.addItem(display_name(p, 34), p)
        idx = self.assignment_combo.findData(cur)
        self.assignment_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.assignment_combo.blockSignals(False)

    def set_main_image(self, image: QImage) -> None:
        self._top_image = image
        self._refresh_canvas()

    def set_planned_assignment(self, path: str, image: QImage | None = None) -> None:
        self._updating = True
        cur = str(self.assignment_combo.currentData() or "")
        if cur and path and cur != path:
            pass  # keep manual selection
        elif path:
            self._bottom_image = image if image else QImage()
            self._planned_bottom = path
            self.canvas.set_images(self._top_image, self._bottom_image)
            self.planned_label.setText("پایین: " + display_name(path, 38))
            self.planned_label.setToolTip(path)
        else:
            self._bottom_image = QImage()
            self._planned_bottom = ""
            self.canvas.set_images(self._top_image)
            self.planned_label.setText("پایین: تعریف نشده")
            self.planned_label.setToolTip("")
        self._updating = False

    def manual_assignment(self) -> str:
        return str(self.assignment_combo.currentData() or "")

    # ── slots ──────────────────────────────────────────────────────

    def _on_combo(self, _idx: int) -> None:
        if self._updating:
            return
        self.assignmentChanged.emit(self.source_path,
                                    str(self.assignment_combo.currentData() or ""))

    def _refresh_canvas(self) -> None:
        self.canvas.set_images(self._top_image, self._bottom_image)


# ═══════════════════════════════════════════════════════════════════
#  Generic split-preview canvas (used by TopBottomPreviewTile)
# ═══════════════════════════════════════════════════════════════════

class PreviewCanvas(QWidget):
    """Shows top video (full) with bottom video preview in lower portion."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.top_image    = QImage()
        self.bottom_image = QImage()
        self.setMouseTracking(True)
        self.setMinimumSize(140, 250)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, w: int) -> int:
        return int(w * 16 / 9)

    def set_images(self, top: QImage | None, bottom: QImage | None = None) -> None:
        self.top_image    = top    if top    else QImage()
        self.bottom_image = bottom if bottom else QImage()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor("#111827"))
        area = self.rect().adjusted(5, 5, -5, -5)

        if self.top_image.isNull():
            painter.setPen(QColor("#9ca3af"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "در حال بارگذاری…")
            painter.end()
            return

        split_y = area.top() + int(area.height() * 0.6)

        # top video
        top_area = QRect(area.left(), area.top(), area.width(), split_y - area.top())
        self._draw_cover(painter, self.top_image, top_area)

        # divider
        painter.setPen(QPen(QColor("#2563eb"), 2))
        painter.drawLine(area.left(), split_y, area.right(), split_y)

        # bottom video
        bot_area = QRect(area.left(), split_y, area.width(), area.bottom() - split_y)
        if not self.bottom_image.isNull():
            self._draw_cover(painter, self.bottom_image, bot_area)
        else:
            painter.fillRect(bot_area, QColor(239, 68, 68, 58))
            painter.setPen(QColor("#fee2e2"))
            painter.drawText(bot_area.adjusted(4, 4, -4, -4),
                             Qt.AlignmentFlag.AlignCenter, "ویدیوی پایین")

        # labels
        painter.setPen(QColor("#2563eb"))
        painter.drawText(top_area.adjusted(6, 6, -6, -6),
                         Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft, "بالا")
        painter.setPen(QColor("#f59e0b"))
        painter.drawText(bot_area.adjusted(6, 6, -6, -6),
                         Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignLeft, "پایین")

        painter.end()

    @staticmethod
    def _draw_cover(painter: QPainter, image: QImage, target: QRect) -> None:
        if image.isNull() or target.width() <= 0 or target.height() <= 0:
            return
        scaled = image.scaled(
            target.size(),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation)
        sx = max(0, (scaled.width()  - target.width())  // 2)
        sy = max(0, (scaled.height() - target.height()) // 2)
        painter.drawImage(target, scaled, QRect(sx, sy, target.width(), target.height()))
