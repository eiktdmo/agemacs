"""
Transparent chalkboard / whiteboard annotation overlay for the 3D MoleculeViewer.

Designed for teaching with a Wacom tablet & stylus (or mouse/trackpad):
- Supports Qt6 QTabletEvent sub-pixel positioning, stylus pressure sensitivity,
  and automatic eraser detection when flipping the Wacom stylus.
- Passes 100% of mouse/wheel/touch events through to the 3D OpenGL viewer when
  Annotate mode is turned off, while optionally keeping annotations visible.
- Includes a compact floating mini-toolbar (Pen, Highlighter, Eraser, colors,
  width, Undo, Clear, Save PNG with 3D molecule composite).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from PyQt6 import QtCore, QtGui, QtWidgets


@dataclass
class AnnotationStroke:
    """Single freehand stroke (pen, highlighter, or eraser)."""

    tool: str  # "pen" | "highlighter" | "eraser"
    color: QtGui.QColor
    base_width: float
    points: List[Tuple[QtCore.QPointF, float]] = field(default_factory=list)  # (pos, pressure)
    doc_locked: bool = False


class AnnotationOverlay(QtWidgets.QWidget):
    """Transparent drawing layer overlaid directly on top of MoleculeViewer."""

    drawing_mode_changed = QtCore.pyqtSignal(bool)

    PALETTE = [
        ("Red", "#ef4444"),
        ("Yellow", "#facc15"),
        ("Cyan", "#38bdf8"),
        ("Green", "#22c55e"),
        ("White", "#ffffff"),
        ("Black", "#111827"),
    ]

    def __init__(self, target_viewer: QtWidgets.QWidget):
        super().__init__(target_viewer)
        self._viewer = target_viewer
        self._drawing_enabled: bool = False
        self._tool: str = "pen"
        self._color: QtGui.QColor = QtGui.QColor("#ef4444")
        self._base_width: float = 3.5

        self._strokes: List[AnnotationStroke] = []
        self._redo_stack: List[AnnotationStroke] = []
        self._active_stroke: Optional[AnnotationStroke] = None
        self._stroke_cache: Optional[QtGui.QPixmap] = None
        self._stroke_cache_dirty: bool = True
        self._cached_stroke_count: int = -1
        self._tablet_down: bool = False
        self._shape_snap: bool = False
        self._eraser_mode: str = "stroke"  # "stroke" | "pixel"
        self._lock_to_text: bool = False
        self._temp_passthrough: bool = False
        self._connected_scrollbars: set[int] = set()
        self._selected_indices: set[int] = set()
        self._select_rect: Optional[QtCore.QRectF] = None
        self._select_origin: Optional[QtCore.QPointF] = None
        self._moving_selection: bool = False
        self._move_last_pos: Optional[QtCore.QPointF] = None

        # Transparent overlay attributes
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TabletTracking, False)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(False)

        # Keep geometry synced with the 3D viewer
        self._viewer.installEventFilter(self)
        self.setGeometry(self._viewer.rect())

        # Compact floating mini-toolbar (child of viewer so it stays interactive)
        self.toolbar = self._build_floating_toolbar(target_viewer)
        self.toolbar.hide()
        self.hide()

    # ------------------------------------------------------------------
    # Floating Mini-Toolbar
    # ------------------------------------------------------------------
    def _build_floating_toolbar(self, parent: QtWidgets.QWidget) -> QtWidgets.QFrame:
        bar = QtWidgets.QFrame(parent)
        bar.setObjectName("AnnotationMiniBar")
        bar.setStyleSheet(
            "QFrame#AnnotationMiniBar {"
            "  background-color: rgba(15, 23, 42, 225);"
            "  border: 1px solid #475569;"
            "  border-radius: 8px;"
            "}"
            "QFrame#AnnotationMiniBar QPushButton {"
            "  color: #f8fafc; background-color: #1e293b; border: 1px solid #475569;"
            "  border-radius: 4px; padding: 3px 7px; font-size: 11px; font-weight: bold;"
            "}"
            "QFrame#AnnotationMiniBar QPushButton:checked {"
            "  background-color: #0284c7; border: 1px solid #38bdf8;"
            "}"
            "QFrame#AnnotationMiniBar QPushButton:hover {"
            "  background-color: #334155;"
            "}"
        )

        lay = QtWidgets.QHBoxLayout(bar)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(4)

        self._tool_group = QtWidgets.QButtonGroup(bar)
        self._tool_group.setExclusive(True)

        self.btn_pen = QtWidgets.QPushButton("✏️ Pen")
        self.btn_pen.setCheckable(True)
        self.btn_pen.setChecked(True)
        self.btn_pen.setToolTip("Freehand pen (supports Wacom stylus pressure)")
        self.btn_pen.clicked.connect(lambda: self.set_tool("pen"))
        self._tool_group.addButton(self.btn_pen)
        lay.addWidget(self.btn_pen)

        self.btn_highlighter = QtWidgets.QPushButton("🖍 Highlight")
        self.btn_highlighter.setCheckable(True)
        self.btn_highlighter.setToolTip("Semi-transparent highlighter")
        self.btn_highlighter.clicked.connect(lambda: self.set_tool("highlighter"))
        self._tool_group.addButton(self.btn_highlighter)
        lay.addWidget(self.btn_highlighter)

        self.btn_eraser = QtWidgets.QPushButton("🧽 Stroke")
        self.btn_eraser.setCheckable(True)
        self.btn_eraser.setToolTip(
            "Eraser (click again or use dropdown to switch between Stroke and Pixel eraser)"
        )
        self.btn_eraser.clicked.connect(self._on_eraser_clicked)
        self._tool_group.addButton(self.btn_eraser)
        lay.addWidget(self.btn_eraser)

        self.combo_eraser_mode = QtWidgets.QComboBox()
        self.combo_eraser_mode.addItem("Stroke", "stroke")
        self.combo_eraser_mode.addItem("Pixel", "pixel")
        self.combo_eraser_mode.setFixedWidth(68)
        self.combo_eraser_mode.setToolTip(
            "Eraser mode: Stroke (delete whole stroke) or Pixel (erase part of a stroke)"
        )
        self.combo_eraser_mode.currentIndexChanged.connect(self._on_eraser_mode_changed)
        lay.addWidget(self.combo_eraser_mode)

        self.btn_select = QtWidgets.QPushButton("⬚ Select")
        self.btn_select.setCheckable(True)
        self.btn_select.setToolTip("Select region to move strokes or delete selection")
        self.btn_select.clicked.connect(lambda: self.set_tool("select"))
        self._tool_group.addButton(self.btn_select)
        lay.addWidget(self.btn_select)

        self.btn_shapes = QtWidgets.QPushButton("✨ Shapes")
        self.btn_shapes.setCheckable(True)
        self.btn_shapes.setToolTip(
            "Xournal++ style shape recognizer: snaps freehand lines, rectangles, and circles"
        )
        self.btn_shapes.toggled.connect(lambda on: setattr(self, "_shape_snap", bool(on)))
        lay.addWidget(self.btn_shapes)

        self.btn_arrow = QtWidgets.QPushButton("↗ Arrow")
        self.btn_arrow.setCheckable(True)
        self.btn_arrow.setToolTip(
            "Draw straight arrows (drag from tail to tip). Hold Space to use pen as mouse; Esc to close."
        )
        self.btn_arrow.clicked.connect(lambda: self.set_tool("arrow"))
        self._tool_group.addButton(self.btn_arrow)
        lay.addWidget(self.btn_arrow)

        # Color swatches (rendered as QIcon circles so theme QSS checks never flag ink colors)
        self._color_buttons: List[QtWidgets.QPushButton] = []
        for name, hex_col in self.PALETTE:
            btn_c = QtWidgets.QPushButton("")
            btn_c.setFixedSize(22, 22)
            btn_c.setToolTip(f"Ink color: {name}")
            pix = QtGui.QPixmap(14, 14)
            pix.fill(QtCore.Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            p.setBrush(QtGui.QColor(hex_col))
            p.setPen(QtGui.QPen(QtGui.QColor("#94a3b8"), 1.5))
            p.drawEllipse(1, 1, 12, 12)
            p.end()
            btn_c.setIcon(QtGui.QIcon(pix))
            btn_c.setIconSize(QtCore.QSize(14, 14))
            btn_c.clicked.connect(lambda _checked=False, c=hex_col: self.set_color(c))
            lay.addWidget(btn_c)
            self._color_buttons.append(btn_c)

        # Stroke width selector
        self.combo_width = QtWidgets.QComboBox()
        self.combo_width.addItem("Fine", 2.0)
        self.combo_width.addItem("Med", 3.5)
        self.combo_width.addItem("Bold", 6.5)
        self.combo_width.setCurrentIndex(1)
        self.combo_width.setToolTip("Base pen width (modulated by Wacom stylus pressure)")
        self.combo_width.setFixedWidth(64)
        self.combo_width.currentIndexChanged.connect(
            lambda _i: self.set_base_width(float(self.combo_width.currentData() or 3.5))
        )
        lay.addWidget(self.combo_width)

        self.btn_undo = QtWidgets.QPushButton("↩")
        self.btn_undo.setFixedWidth(28)
        self.btn_undo.setToolTip("Undo last stroke (Ctrl+Z)")
        self.btn_undo.clicked.connect(self.undo_stroke)
        lay.addWidget(self.btn_undo)
        QtGui.QShortcut(
            QtGui.QKeySequence("Ctrl+Z"),
            self,
            lambda: self.undo_stroke() if (self.isVisible() and self._drawing_enabled) else None,
            context=QtCore.Qt.ShortcutContext.WindowShortcut,
        )
        QtGui.QShortcut(
            QtGui.QKeySequence("Ctrl+Shift+Z"),
            self,
            lambda: self.redo_stroke() if (self.isVisible() and self._drawing_enabled) else None,
            context=QtCore.Qt.ShortcutContext.WindowShortcut,
        )
        QtGui.QShortcut(
            QtGui.QKeySequence("Ctrl+Y"),
            self,
            lambda: self.redo_stroke() if (self.isVisible() and self._drawing_enabled) else None,
            context=QtCore.Qt.ShortcutContext.WindowShortcut,
        )

        self.btn_redo = QtWidgets.QPushButton("↪")
        self.btn_redo.setFixedWidth(28)
        self.btn_redo.setToolTip("Redo undone stroke")
        self.btn_redo.clicked.connect(self.redo_stroke)
        lay.addWidget(self.btn_redo)

        self.btn_clear = QtWidgets.QPushButton("🗑")
        self.btn_clear.setFixedWidth(28)
        self.btn_clear.setToolTip("Delete selected strokes (or clear all if none selected)")
        self.btn_clear.clicked.connect(self.delete_selected_or_clear)
        lay.addWidget(self.btn_clear)

        self.btn_save = QtWidgets.QPushButton("📷 Save")
        self.btn_save.setToolTip("Save view + annotations as PNG image")
        self.btn_save.clicked.connect(self.save_annotated_png)
        lay.addWidget(self.btn_save)

        self.btn_lock_text = QtWidgets.QPushButton("📌 Lock to Text")
        self.btn_lock_text.setCheckable(True)
        self.btn_lock_text.setToolTip(
            "Bind annotations to Output Viewer text scroll so drawings move with the lines"
        )
        self.btn_lock_text.toggled.connect(self.set_lock_to_text)
        self.btn_lock_text.setVisible(False)
        lay.addWidget(self.btn_lock_text)

        self.btn_export_pdf = QtWidgets.QPushButton("📄 PDF")
        self.btn_export_pdf.setToolTip(
            "Export Output Viewer text + Lock-to-Text annotations as a multi-page PDF"
        )
        self.btn_export_pdf.clicked.connect(self.export_annotated_pdf)
        self.btn_export_pdf.setVisible(False)
        lay.addWidget(self.btn_export_pdf)

        self.btn_done = QtWidgets.QPushButton("✕")
        self.btn_done.setFixedWidth(26)
        self.btn_done.setToolTip("Exit Annotate mode (Esc · Hold Space to use pen as mouse)")
        self.btn_done.clicked.connect(lambda: self.set_drawing_enabled(False))
        lay.addWidget(self.btn_done)

        bar.adjustSize()
        return bar

    def _reposition_toolbar(self):
        if not self.toolbar:
            return
        self.toolbar.adjustSize()
        vw = max(1, self._viewer.width())
        bw = self.toolbar.width()
        x = max(6, (vw - bw) // 2)
        self.toolbar.move(x, 8)
        if self.toolbar.isVisible():
            self.toolbar.raise_()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def is_drawing_enabled(self) -> bool:
        return self._drawing_enabled

    def set_drawing_enabled(self, enabled: bool):
        enabled = bool(enabled)
        if self._drawing_enabled == enabled:
            return
        self._drawing_enabled = enabled
        self._temp_passthrough = False
        self._active_stroke = None
        self._tablet_down = False

        # Hide before flipping WA_TransparentForMouseEvents so Qt6/X11 cleanly
        # updates input pass-through and never leaves the overlay swallowing mouse events.
        self.releaseMouse()
        self.hide()
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, not enabled)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TabletTracking, enabled)
        if enabled:
            ed = self._find_text_editor()
            has_ed = ed is not None
            self.btn_lock_text.setVisible(has_ed)
            self.btn_export_pdf.setVisible(has_ed)
            if ed is not None:
                sb = ed.verticalScrollBar()
                if id(sb) not in self._connected_scrollbars:
                    sb.valueChanged.connect(lambda _v: self.update())
                    self._connected_scrollbars.add(id(sb))
            self.setGeometry(self._viewer.rect())
            self._update_cursor()
            self.show()
            self.raise_()
            self.toolbar.show()
            self._reposition_toolbar()
        else:
            self.unsetCursor()
            self.toolbar.hide()
            if self._strokes:
                self.show()
                self.raise_()
        self.drawing_mode_changed.emit(enabled)

    def _on_eraser_clicked(self):
        self.set_tool("eraser")

    def _on_eraser_mode_changed(self):
        mode = self.combo_eraser_mode.currentData()
        if mode in ("stroke", "pixel"):
            self._eraser_mode = mode
            self.btn_eraser.setText("🧽 Stroke" if mode == "stroke" else "🧽 Pixel")

    def set_eraser_mode(self, mode: str):
        if mode in ("stroke", "pixel"):
            self._eraser_mode = mode
            idx = self.combo_eraser_mode.findData(mode)
            if idx >= 0:
                self.combo_eraser_mode.setCurrentIndex(idx)
            self.btn_eraser.setText("🧽 Stroke" if mode == "stroke" else "🧽 Pixel")

    def _update_cursor(self):
        if not self._drawing_enabled:
            self.unsetCursor()
            return
        if self._tool == "select":
            self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
            return
        if self._tool == "eraser":
            sz = 20
            pix = QtGui.QPixmap(sz, sz)
            pix.fill(QtCore.Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            p.setPen(QtGui.QPen(QtGui.QColor("#f8fafc"), 1.5))
            p.setBrush(QtGui.QColor(15, 23, 42, 60))
            p.drawEllipse(2, 2, sz - 4, sz - 4)
            p.end()
            self.setCursor(QtGui.QCursor(pix, sz // 2, sz // 2))
            return
        if self._tool == "highlighter":
            sz = 18
            pix = QtGui.QPixmap(sz, sz)
            pix.fill(QtCore.Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pix)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            c = QtGui.QColor(self._color)
            c.setAlpha(130)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.0))
            p.setBrush(c)
            p.drawEllipse(2, 2, sz - 4, sz - 4)
            p.end()
            self.setCursor(QtGui.QCursor(pix, sz // 2, sz // 2))
            return
        # Pen: crisp small colored dot (never blocks text/molecule)
        sz = 12
        pix = QtGui.QPixmap(sz, sz)
        pix.fill(QtCore.Qt.GlobalColor.transparent)
        p = QtGui.QPainter(pix)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"), 1.0))
        p.setBrush(self._color)
        p.drawEllipse(3, 3, 6, 6)
        p.end()
        self.setCursor(QtGui.QCursor(pix, sz // 2, sz // 2))

    def set_temp_passthrough(self, passthrough: bool):
        """Temporarily pass pen/mouse events through to the underlying UI (e.g. while holding Space)."""
        passthrough = bool(passthrough)
        if not self._drawing_enabled or self._temp_passthrough == passthrough:
            return
        self._temp_passthrough = passthrough
        if passthrough:
            if self._active_stroke is not None:
                self._end_stroke()
            self._tablet_down = False
            self.releaseMouse()
            self.hide()
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TabletTracking, False)
            self.unsetCursor()
            if self._strokes:
                self.show()
                self.raise_()
            if self.toolbar.isVisible():
                self.toolbar.raise_()
        else:
            self.hide()
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TabletTracking, True)
            self._update_cursor()
            self.show()
            self.raise_()
            if self.toolbar.isVisible():
                self.toolbar.raise_()

    def is_temp_passthrough(self) -> bool:
        return self._temp_passthrough

    def set_lock_to_text(self, locked: bool):
        self._lock_to_text = bool(locked)
        if self._lock_to_text:
            ed = self._find_text_editor()
            if ed is not None:
                sb = ed.verticalScrollBar()
                if sb is not None and id(sb) not in self._connected_scrollbars:
                    sb.valueChanged.connect(lambda _v: self.update())
                    self._connected_scrollbars.add(id(sb))

    def _find_text_editor(self):
        """Return the primary (largest visible) QPlainTextEdit/QTextEdit inside the target window, if any."""
        if self._viewer is None:
            return None
        if isinstance(self._viewer, (QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit)):
            return self._viewer
        candidates = []
        for cls in (QtWidgets.QPlainTextEdit, QtWidgets.QTextEdit):
            candidates.extend(self._viewer.findChildren(cls))
        if not candidates:
            return None
        visible = [ed for ed in candidates if ed.isVisible()]
        pool = visible if visible else candidates
        return max(pool, key=lambda ed: ed.width() * ed.height())

    def _doc_viewport_origin_and_scroll(self) -> Tuple[QtCore.QPointF, float]:
        ed = self._find_text_editor()
        if ed is None:
            return QtCore.QPointF(0.0, 0.0), 0.0
        vp = ed.viewport()
        top_left = vp.mapTo(self._viewer, QtCore.QPoint(0, 0))
        sb = ed.verticalScrollBar()
        if isinstance(ed, QtWidgets.QPlainTextEdit):
            # QPlainTextEdit verticalScrollBar().value() is in block/line units, NOT pixels!
            # Convert to exact pixel offset so strokes stay locked to their text lines while scrolling.
            line_h = max(1.0, float(ed.fontMetrics().lineSpacing()))
            block_num = float(sb.value() if sb else 0)
            try:
                content_off_y = float(ed.contentOffset().y())
            except Exception:
                content_off_y = 0.0
            scroll_px = block_num * line_h - content_off_y
            return QtCore.QPointF(top_left.x(), top_left.y()), scroll_px
        return QtCore.QPointF(top_left.x(), top_left.y()), float(sb.value() if sb else 0.0)

    def _to_doc_pos(self, pos: QtCore.QPointF) -> QtCore.QPointF:
        origin, sy = self._doc_viewport_origin_and_scroll()
        return QtCore.QPointF(pos.x() - origin.x(), pos.y() - origin.y() + sy)

    def _to_screen_pos(self, pt: QtCore.QPointF) -> QtCore.QPointF:
        origin, sy = self._doc_viewport_origin_and_scroll()
        return QtCore.QPointF(pt.x() + origin.x(), pt.y() + origin.y() - sy)

    def export_annotated_pdf(self, out_path: Optional[str] = None) -> bool:
        """Export the Output Viewer document + Lock-to-Text annotations as a multi-page PDF."""
        ed = self._find_text_editor()
        if ed is None:
            return False
        if not out_path:
            out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self._viewer,
                "Export Annotated Output PDF",
                "agymol_annotated_output.pdf",
                "PDF Document (*.pdf)",
            )
            if not out_path:
                return False
            if not out_path.lower().endswith(".pdf"):
                out_path += ".pdf"

        writer = QtGui.QPdfWriter(out_path)
        writer.setPageSize(QtGui.QPageSize(QtGui.QPageSize.PageSizeId.Letter))
        writer.setResolution(96)
        doc = ed.document().clone()
        vp_w = max(400.0, float(ed.viewport().width()))
        page_rect = QtCore.QRectF(0, 0, writer.width(), writer.height())
        scale = page_rect.width() / vp_w
        doc_page_h = page_rect.height() / scale
        doc.setPageSize(QtCore.QSizeF(vp_w, doc_page_h))

        painter = QtGui.QPainter(writer)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.scale(scale, scale)

        page_count = max(1, doc.pageCount())
        for page_idx in range(page_count):
            if page_idx > 0:
                writer.newPage()
            y_off = page_idx * doc_page_h
            painter.save()
            painter.translate(0.0, -y_off)
            ctx = QtGui.QAbstractTextDocumentLayout.PaintContext()
            ctx.clip = QtCore.QRectF(0.0, y_off, vp_w, doc_page_h)
            doc.documentLayout().draw(painter, ctx)
            # Draw document-locked strokes at their exact (x_doc, y_doc) positions
            self._paint_strokes(painter, only_doc_locked=True, raw_doc_coords=True)
            painter.restore()
        painter.end()
        return True

    def set_tool(self, tool: str):
        if tool in ("pen", "highlighter", "eraser", "select", "arrow"):
            self._tool = tool
            if tool != "select":
                self._selected_indices.clear()
                self._select_rect = None
                self.update()
            if tool == "pen":
                self.btn_pen.setChecked(True)
            elif tool == "highlighter":
                self.btn_highlighter.setChecked(True)
            elif tool == "eraser":
                self.btn_eraser.setChecked(True)
            elif tool == "select":
                self.btn_select.setChecked(True)
            elif tool == "arrow":
                self.btn_arrow.setChecked(True)
            self._update_cursor()

    def set_color(self, hex_color: str):
        self._color = QtGui.QColor(hex_color)
        if self._tool == "eraser":
            self.set_tool("pen")
        else:
            self._update_cursor()

    def set_base_width(self, width: float):
        self._base_width = max(1.0, min(24.0, float(width)))

    def stroke_count(self) -> int:
        return len(self._strokes)

    def _cycle_pen_color(self):
        """Cycle through PALETTE ink colors (used by 2nd stylus barrel button / MiddleButton)."""
        colors = [hex_col for _name, hex_col in self.PALETTE]
        if not colors:
            return
        raw_cur = getattr(self, "_color", colors[0])
        cur = raw_cur.name().lower() if isinstance(raw_cur, QtGui.QColor) else str(raw_cur).lower()
        colors_lower = [c.lower() for c in colors]
        try:
            idx = (colors_lower.index(cur) + 1) % len(colors)
        except ValueError:
            idx = 0
        self.set_color(colors[idx])

    def undo_stroke(self):
        if self._strokes:
            self._redo_stack.append(self._strokes.pop())
            self._selected_indices.clear()
            self.update()
            if not self._strokes and not self._drawing_enabled:
                self.hide()

    def redo_stroke(self):
        if self._redo_stack:
            self._strokes.append(self._redo_stack.pop())
            self.update()

    def delete_selected_or_clear(self):
        if self._selected_indices:
            self._strokes = [
                s for i, s in enumerate(self._strokes) if i not in self._selected_indices
            ]
            self._selected_indices.clear()
            self._select_rect = None
            self.update()
        else:
            self.clear_annotations()

    def clear_annotations(self):
        self._strokes.clear()
        self._redo_stack.clear()
        self._selected_indices.clear()
        self._select_rect = None
        self._active_stroke = None
        self.update()
        if not self._drawing_enabled:
            self.hide()

    def render_composite_pixmap(self) -> QtGui.QPixmap:
        """Render the 3D viewer framebuffer with annotations composited on top."""
        if hasattr(self._viewer, "grabFramebuffer"):
            try:
                img = self._viewer.grabFramebuffer()
                if not img.isNull():
                    pix = QtGui.QPixmap.fromImage(img)
                else:
                    pix = self._viewer.grab()
            except Exception:
                pix = self._viewer.grab()
        else:
            pix = self._viewer.grab()

        if pix.isNull():
            pix = QtGui.QPixmap(max(1, self.width()), max(1, self.height()))
            pix.fill(QtCore.Qt.GlobalColor.transparent)

        if self._strokes and self.width() > 0 and self.height() > 0:
            buf = QtGui.QImage(self.size(), QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            buf.fill(QtCore.Qt.GlobalColor.transparent)
            bp = QtGui.QPainter(buf)
            bp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            self._paint_strokes(bp)
            bp.end()

            painter = QtGui.QPainter(pix)
            painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
            painter.drawImage(pix.rect(), buf)
            painter.end()
        return pix

    def save_annotated_png(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self._viewer,
            "Save Annotated View",
            "agymol_annotated.png",
            "PNG Image (*.png)",
        )
        if not path:
            return
        if not path.lower().endswith(".png"):
            path += ".png"
        pix = self.render_composite_pixmap()
        pix.save(path, "PNG")

    # ------------------------------------------------------------------
    # Event Filter (Resize sync + XWayland tablet routing fallback)
    # ------------------------------------------------------------------
    def eventFilter(self, obj, event):
        viewer = getattr(self, "_viewer", None)
        if viewer is None:
            return False
        if obj is viewer:
            etype = event.type()
            if etype == QtCore.QEvent.Type.Resize:
                self.setGeometry(viewer.rect())
                self._reposition_toolbar()
            elif (
                getattr(self, "_drawing_enabled", False)
                and not getattr(self, "_temp_passthrough", False)
                and etype
                in (
                    QtCore.QEvent.Type.TabletPress,
                    QtCore.QEvent.Type.TabletMove,
                    QtCore.QEvent.Type.TabletRelease,
                )
            ):
                # Never steal stylus taps aimed at the floating mini-toolbar
                tb = getattr(self, "toolbar", None)
                if (
                    tb is not None
                    and tb.isVisible()
                    and tb.geometry().contains(event.position().toPoint())
                ):
                    return False
                self._handle_tablet_event(event)
                return True
        return False

    # ------------------------------------------------------------------
    # Stroke Lifecycle, Stroke Eraser, Shape Recognizer & Region Select
    # ------------------------------------------------------------------
    def _erase_at(self, pos: QtCore.QPointF, radius: float = 14.0):
        """Delete any stroke whose points come within *radius* pixels of *pos*."""
        r2 = radius * radius
        kept = []
        removed = False
        for s in self._strokes:
            pts = [self._to_screen_pos(pt) if s.doc_locked else pt for pt, _ in s.points]
            if any((pt.x() - pos.x()) ** 2 + (pt.y() - pos.y()) ** 2 <= r2 for pt in pts):
                removed = True
            else:
                kept.append(s)
        if removed:
            self._strokes = kept
            self._selected_indices.clear()
            self.update()

    def _recognize_shape(self, stroke: AnnotationStroke):
        """Snap a freehand stroke to a clean line, rectangle, or circle/ellipse if close."""
        import math

        pts = [p for p, _ in stroke.points]
        if len(pts) < 4:
            return
        xs = [p.x() for p in pts]
        ys = [p.y() for p in pts]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        w = max_x - min_x
        h = max_y - min_y
        diag = math.hypot(w, h)
        if diag < 18.0:
            return

        # 1. Straight line check: max perpendicular distance to chord < 7% of chord length
        p0, p1 = pts[0], pts[-1]
        chord = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
        if chord > 20.0:
            ux, uy = (p1.x() - p0.x()) / chord, (p1.y() - p0.y()) / chord
            max_perp = max(abs((p.x() - p0.x()) * uy - (p.y() - p0.y()) * ux) for p in pts)
            if max_perp < max(8.0, 0.07 * chord):
                avg_pr = sum(pr for _, pr in stroke.points) / len(stroke.points)
                stroke.points = [(p0, avg_pr), (p1, avg_pr)]
                return

        # Closed shape check (start & end within 28% of diagonal)
        if chord < 0.30 * diag and w > 14.0 and h > 14.0:
            avg_pr = sum(pr for _, pr in stroke.points) / len(stroke.points)
            cx, cy = 0.5 * (min_x + max_x), 0.5 * (min_y + max_y)
            rx, ry = 0.5 * w, 0.5 * h
            # 2. Ellipse / Circle check
            ell_err = sum(
                abs(((p.x() - cx) / rx) ** 2 + ((p.y() - cy) / ry) ** 2 - 1.0) for p in pts
            ) / len(pts)
            if ell_err < 0.25:
                n_seg = 48
                stroke.points = [
                    (
                        QtCore.QPointF(
                            cx + rx * math.cos(2 * math.pi * k / n_seg),
                            cy + ry * math.sin(2 * math.pi * k / n_seg),
                        ),
                        avg_pr,
                    )
                    for k in range(n_seg + 1)
                ]
                return
            # 3. Triangle check (3 corners via furthest-point / RDP-style hull)
            if len(pts) >= 6:
                # Find 3 maximally separated vertices on the closed loop
                p_a = max(pts, key=lambda p: (p.x() - pts[0].x()) ** 2 + (p.y() - pts[0].y()) ** 2)
                p_b = max(pts, key=lambda p: (p.x() - p_a.x()) ** 2 + (p.y() - p_a.y()) ** 2)
                ab_len = math.hypot(p_b.x() - p_a.x(), p_b.y() - p_a.y())
                if ab_len > 15.0:
                    ux, uy = (p_b.x() - p_a.x()) / ab_len, (p_b.y() - p_a.y()) / ab_len
                    p_c = max(
                        pts, key=lambda p: abs((p.x() - p_a.x()) * uy - (p.y() - p_a.y()) * ux)
                    )
                    # Check if all points lie close to one of the 3 edges (a-b, b-c, c-a)
                    edges = [(p_a, p_b), (p_b, p_c), (p_c, p_a)]

                    def _dist_seg(pt, s0, s1):
                        vx, vy = s1.x() - s0.x(), s1.y() - s0.y()
                        l2 = vx * vx + vy * vy
                        if l2 < 1e-6:
                            return math.hypot(pt.x() - s0.x(), pt.y() - s0.y())
                        t = max(
                            0.0, min(1.0, ((pt.x() - s0.x()) * vx + (pt.y() - s0.y()) * vy) / l2)
                        )
                        return math.hypot(pt.x() - (s0.x() + t * vx), pt.y() - (s0.y() + t * vy))

                    max_edge_err = max(min(_dist_seg(p, e0, e1) for e0, e1 in edges) for p in pts)
                    if max_edge_err < max(10.0, 0.08 * diag):
                        stroke.points = [(p_a, avg_pr), (p_b, avg_pr), (p_c, avg_pr), (p_a, avg_pr)]
                        return
            # 4. Rectangle fallback
            stroke.points = [
                (QtCore.QPointF(min_x, min_y), avg_pr),
                (QtCore.QPointF(max_x, min_y), avg_pr),
                (QtCore.QPointF(max_x, max_y), avg_pr),
                (QtCore.QPointF(min_x, max_y), avg_pr),
                (QtCore.QPointF(min_x, min_y), avg_pr),
            ]

    def _begin_stroke(self, pos: QtCore.QPointF, pressure: float = 0.6, force_eraser: bool = False):
        tool = "eraser" if force_eraser else self._tool
        if tool == "eraser" and self._eraser_mode == "stroke":
            self._active_stroke = None
            self._erase_at(pos)
            return
        if tool == "select":
            if (
                self._select_rect is not None
                and self._select_rect.contains(pos)
                and self._selected_indices
            ):
                self._moving_selection = True
                self._move_last_pos = QtCore.QPointF(pos)
            else:
                self._moving_selection = False
                self._select_origin = QtCore.QPointF(pos)
                self._select_rect = QtCore.QRectF(pos, pos)
                self._selected_indices.clear()
            self.update()
            return

        self._redo_stack.clear()
        lock_doc = bool(self._lock_to_text and self._find_text_editor() is not None)
        pt0 = self._to_doc_pos(pos) if lock_doc else QtCore.QPointF(pos)
        stroke = AnnotationStroke(
            tool=tool,
            color=QtGui.QColor(self._color),
            base_width=self._base_width,
            points=[(pt0, max(0.05, min(1.0, float(pressure))))],
            doc_locked=lock_doc,
        )
        self._active_stroke = stroke
        self._strokes.append(stroke)
        self.update()

    def _extend_stroke(self, pos: QtCore.QPointF, pressure: float = 0.6):
        if self._tool == "eraser" and self._eraser_mode == "stroke" and self._active_stroke is None:
            self._erase_at(pos)
            return
        if self._tool == "select":
            if self._moving_selection and self._move_last_pos is not None:
                dx = pos.x() - self._move_last_pos.x()
                dy = pos.y() - self._move_last_pos.y()
                for idx in self._selected_indices:
                    if 0 <= idx < len(self._strokes):
                        self._strokes[idx].points = [
                            (QtCore.QPointF(pt.x() + dx, pt.y() + dy), pr)
                            for pt, pr in self._strokes[idx].points
                        ]
                if self._select_rect is not None:
                    self._select_rect.translate(dx, dy)
                self._move_last_pos = QtCore.QPointF(pos)
                self.update()
            elif self._select_origin is not None:
                self._select_rect = QtCore.QRectF(self._select_origin, pos).normalized()
                self.update()
            return
        if self._active_stroke is None:
            return
        cur_pos = self._to_doc_pos(pos) if self._active_stroke.doc_locked else pos
        pts = self._active_stroke.points
        if self._active_stroke.tool == "arrow":
            pr_val = max(0.05, min(1.0, float(pressure)))
            if len(pts) == 1:
                pts.append((QtCore.QPointF(cur_pos), pr_val))
            else:
                pts[-1] = (QtCore.QPointF(cur_pos), pr_val)
            self.update()
            return
        if pts:
            prev = pts[-1][0]
            if (cur_pos.x() - prev.x()) ** 2 + (cur_pos.y() - prev.y()) ** 2 < 0.75:
                return
        prev_pt = pts[-1][0] if pts else cur_pos
        pts.append((QtCore.QPointF(cur_pos), max(0.05, min(1.0, float(pressure)))))
        if (
            self._active_stroke.tool == "pen"
            and not self._active_stroke.doc_locked
            and self._stroke_cache is not None
            and len(pts) >= 2
        ):
            bp = QtGui.QPainter(self._stroke_cache)
            bp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
            p_prev, pr_prev = pts[-2]
            p_cur, pr_cur = pts[-1]
            w = max(1.0, self._active_stroke.base_width * (0.4 + 0.9 * ((pr_prev + pr_cur) * 0.5)))
            pen = QtGui.QPen(
                self._active_stroke.color,
                w,
                QtCore.Qt.PenStyle.SolidLine,
                QtCore.Qt.PenCapStyle.RoundCap,
                QtCore.Qt.PenJoinStyle.RoundJoin,
            )
            bp.setPen(pen)
            bp.drawLine(p_prev, p_cur)
            bp.end()
        pad = int(self._base_width * 2.5 + 16)
        p1 = self._to_screen_pos(prev_pt) if self._active_stroke.doc_locked else prev_pt
        p2 = self._to_screen_pos(cur_pos) if self._active_stroke.doc_locked else cur_pos
        dirty = QtCore.QRectF(p1, p2).normalized().adjusted(-pad, -pad, pad, pad).toAlignedRect()
        self.update(dirty)

    def _end_stroke(self):
        if self._tool == "select":
            if self._moving_selection:
                self._moving_selection = False
                self._move_last_pos = None
            elif self._select_rect is not None:
                sel_r = self._select_rect.normalized()
                self._selected_indices = set()
                for i, s in enumerate(self._strokes):
                    pts = [self._to_screen_pos(pt) if s.doc_locked else pt for pt, _ in s.points]
                    if not pts:
                        continue
                    xs = [p.x() for p in pts]
                    ys = [p.y() for p in pts]
                    s_box = QtCore.QRectF(
                        min(xs) - 4,
                        min(ys) - 4,
                        max(8.0, max(xs) - min(xs) + 8),
                        max(8.0, max(ys) - min(ys) + 8),
                    )
                    if sel_r.intersects(s_box):
                        self._selected_indices.add(i)
                self._select_origin = None
            self.update()
            return
        if (
            self._active_stroke is not None
            and self._shape_snap
            and self._active_stroke.tool in ("pen", "highlighter")
        ):
            self._recognize_shape(self._active_stroke)
        self._active_stroke = None
        self.update()

    def wheelEvent(self, event: QtGui.QWheelEvent):
        """Pass mouse-wheel scrolling straight through to the underlying pane even while F8 Annotate is active."""
        if self._viewer is not None:
            global_pos = event.globalPosition().toPoint()
            # Temporarily make overlay transparent to find the real scrollable widget underneath
            self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            target = QtWidgets.QApplication.widgetAt(global_pos)
            self.setAttribute(
                QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, not self._drawing_enabled
            )
            if target is not None and target is not self:
                local_pos = QtCore.QPointF(target.mapFromGlobal(global_pos))
                forwarded = QtGui.QWheelEvent(
                    local_pos,
                    event.globalPosition(),
                    event.pixelDelta(),
                    event.angleDelta(),
                    event.buttons(),
                    event.modifiers(),
                    event.phase(),
                    event.inverted(),
                )
                QtWidgets.QApplication.sendEvent(target, forwarded)
                event.accept()
                return
        event.ignore()

    # ------------------------------------------------------------------
    # Wacom Tablet / Stylus Events (Qt6 QTabletEvent — X11, XWayland & Wayland)
    # ------------------------------------------------------------------
    def _is_stylus_eraser_event(self, event) -> bool:
        if isinstance(event, QtGui.QTabletEvent):
            if event.pointerType() == QtGui.QPointingDevice.PointerType.Eraser:
                return True
        btns = event.buttons() | event.button()
        return bool(btns & QtCore.Qt.MouseButton.RightButton)

    def _handle_tablet_event(self, event: QtGui.QTabletEvent):
        etype = event.type()
        pos = event.position()
        # Let stylus taps on the floating toolbar click buttons normally
        if self.toolbar.isVisible() and self.toolbar.geometry().contains(pos.toPoint()):
            event.ignore()
            return

        raw_pressure = float(event.pressure())
        is_eraser = self._is_stylus_eraser_event(event)
        has_contact = raw_pressure > 0.0 or bool(
            event.buttons()
            & (
                QtCore.Qt.MouseButton.LeftButton
                | QtCore.Qt.MouseButton.RightButton
                | QtCore.Qt.MouseButton.MiddleButton
            )
        )
        pressure = raw_pressure if raw_pressure > 0.0 else 0.6

        if etype == QtCore.QEvent.Type.TabletPress:
            if event.button() in (
                QtCore.Qt.MouseButton.MiddleButton,
                QtCore.Qt.MouseButton.BackButton,
                QtCore.Qt.MouseButton.ForwardButton,
            ):
                self._cycle_pen_color()
                event.accept()
                return
            self._tablet_down = True
            self._begin_stroke(pos, pressure=pressure, force_eraser=is_eraser)
            event.accept()
        elif etype == QtCore.QEvent.Type.TabletMove:
            if self._tablet_down or has_contact:
                if not self._tablet_down:
                    self._tablet_down = True
                    self._begin_stroke(pos, pressure=pressure, force_eraser=is_eraser)
                else:
                    self._extend_stroke(pos, pressure=pressure)
            elif self._active_stroke is not None:
                self._tablet_down = False
                self._end_stroke()
            event.accept()
        elif etype == QtCore.QEvent.Type.TabletRelease:
            self._tablet_down = False
            self._end_stroke()
            event.accept()
        else:
            event.ignore()

    def tabletEvent(self, event: QtGui.QTabletEvent):
        if not self._drawing_enabled or self._temp_passthrough:
            event.ignore()
            return
        self._handle_tablet_event(event)

    # ------------------------------------------------------------------
    # Mouse & System-Synthesized Stylus Fallback (XWayland / libinput)
    # ------------------------------------------------------------------
    def _is_qt_synthesized_duplicate(self, event: QtGui.QMouseEvent) -> bool:
        return (
            self._tablet_down
            and event.source() == QtCore.Qt.MouseEventSource.MouseEventSynthesizedByQt
        )

    def mousePressEvent(self, event: QtGui.QMouseEvent):
        if (
            not self._drawing_enabled
            or self._temp_passthrough
            or self._is_qt_synthesized_duplicate(event)
        ):
            event.ignore()
            return
        if self.toolbar.isVisible() and self.toolbar.geometry().contains(
            event.position().toPoint()
        ):
            event.ignore()
            return
        is_eraser = self._is_stylus_eraser_event(event)
        if event.button() == QtCore.Qt.MouseButton.MiddleButton:
            self._cycle_pen_color()
            event.accept()
            return
        if event.button() == QtCore.Qt.MouseButton.LeftButton or is_eraser:
            self._begin_stroke(event.position(), pressure=0.6, force_eraser=is_eraser)
            event.accept()
        else:
            event.ignore()

    def mouseMoveEvent(self, event: QtGui.QMouseEvent):
        if (
            not self._drawing_enabled
            or self._temp_passthrough
            or self._is_qt_synthesized_duplicate(event)
        ):
            event.ignore()
            return
        is_eraser = self._is_stylus_eraser_event(event)
        if (event.buttons() & QtCore.Qt.MouseButton.LeftButton) or is_eraser:
            if self._active_stroke is None:
                self._begin_stroke(event.position(), pressure=0.6, force_eraser=is_eraser)
            else:
                self._extend_stroke(event.position(), pressure=0.6)
            event.accept()
        else:
            event.ignore()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent):
        if (
            not self._drawing_enabled
            or self._temp_passthrough
            or self._is_qt_synthesized_duplicate(event)
        ):
            event.ignore()
            return
        if event.button() in (
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.RightButton,
            QtCore.Qt.MouseButton.MiddleButton,
        ):
            self._tablet_down = False
            self._end_stroke()
            event.accept()
        else:
            event.ignore()

    # ------------------------------------------------------------------
    # Painting
    # ------------------------------------------------------------------
    def _paint_strokes(
        self,
        painter: QtGui.QPainter,
        only_doc_locked: bool = False,
        raw_doc_coords: bool = False,
        strokes: Optional[List[AnnotationStroke]] = None,
    ):
        target_strokes = self._strokes if strokes is None else strokes
        if not target_strokes:
            return
        clip_rect = painter.clipBoundingRect()
        has_clip = not clip_rect.isEmpty()
        for stroke in target_strokes:
            if only_doc_locked and not stroke.doc_locked:
                continue
            if stroke.doc_locked and not raw_doc_coords:
                pts = [(self._to_screen_pos(pt), pr) for pt, pr in stroke.points]
            else:
                pts = stroke.points
            if not pts:
                continue
            if has_clip:
                xs = [p.x() for p, _ in pts]
                ys = [p.y() for p, _ in pts]
                pad = max(20.0, stroke.base_width * 4.5)
                s_rect = QtCore.QRectF(min(xs) - pad, min(ys) - pad, (max(xs) - min(xs)) + 2 * pad, (max(ys) - min(ys)) + 2 * pad)
                if not s_rect.intersects(clip_rect):
                    continue

            if stroke.tool == "eraser":
                painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_Clear)
                col = QtGui.QColor(0, 0, 0, 255)
                width_mult = 4.0
            elif stroke.tool == "highlighter":
                painter.setCompositionMode(
                    QtGui.QPainter.CompositionMode.CompositionMode_SourceOver
                )
                col = QtGui.QColor(stroke.color)
                col.setAlpha(55)
                width_mult = 3.5
            else:
                painter.setCompositionMode(
                    QtGui.QPainter.CompositionMode.CompositionMode_SourceOver
                )
                col = QtGui.QColor(stroke.color)
                col.setAlpha(245)
                width_mult = 1.0

            if len(pts) == 1:
                p0, pr0 = pts[0]
                w = max(1.0, stroke.base_width * width_mult * (0.35 + 1.15 * pr0))
                pen = QtGui.QPen(
                    col, w, QtCore.Qt.PenStyle.SolidLine, QtCore.Qt.PenCapStyle.RoundCap
                )
                painter.setPen(pen)
                painter.drawPoint(p0)
                continue

            # Draw arrow: crisp straight shaft + filled triangular arrowhead
            if stroke.tool == "arrow" and len(pts) >= 2:
                import math

                p0 = pts[0][0]
                p1 = pts[-1][0]
                w = max(1.8, stroke.base_width)
                pen = QtGui.QPen(
                    col,
                    w,
                    QtCore.Qt.PenStyle.SolidLine,
                    QtCore.Qt.PenCapStyle.RoundCap,
                    QtCore.Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(pen)
                dx = p1.x() - p0.x()
                dy = p1.y() - p0.y()
                length = math.hypot(dx, dy)
                if length > 2.0:
                    ux, uy = dx / length, dy / length
                    head_len = min(max(12.0, w * 4.2), length * 0.45)
                    head_w = head_len * 0.48
                    base_x = p1.x() - ux * head_len
                    base_y = p1.y() - uy * head_len
                    painter.drawLine(p0, QtCore.QPointF(base_x, base_y))
                    left_pt = QtCore.QPointF(base_x - uy * head_w, base_y + ux * head_w)
                    right_pt = QtCore.QPointF(base_x + uy * head_w, base_y - ux * head_w)
                    poly = QtGui.QPolygonF([p1, left_pt, right_pt])
                    painter.setBrush(col)
                    painter.setPen(QtCore.Qt.PenStyle.NoPen)
                    painter.drawPolygon(poly)
                    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
                else:
                    painter.drawPoint(p0)
                continue

            # Draw highlighter as a single QPainterPath so alpha never stacks/blobs at joints
            if stroke.tool == "highlighter":
                path = QtGui.QPainterPath(pts[0][0])
                for pt, _ in pts[1:]:
                    path.lineTo(pt)
                w = max(6.0, stroke.base_width * width_mult)
                pen = QtGui.QPen(
                    col,
                    w,
                    QtCore.Qt.PenStyle.SolidLine,
                    QtCore.Qt.PenCapStyle.RoundCap,
                    QtCore.Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(pen)
                painter.drawPath(path)
                continue

            for idx in range(1, len(pts)):
                p0, pr0 = pts[idx - 1]
                p1, pr1 = pts[idx]
                pr = 0.5 * (pr0 + pr1)
                w = max(1.0, stroke.base_width * width_mult * (0.35 + 1.15 * pr))
                pen = QtGui.QPen(
                    col,
                    w,
                    QtCore.Qt.PenStyle.SolidLine,
                    QtCore.Qt.PenCapStyle.RoundCap,
                    QtCore.Qt.PenJoinStyle.RoundJoin,
                )
                painter.setPen(pen)
                painter.drawLine(p0, p1)

        painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceOver)

    def paintEvent(self, event: QtGui.QPaintEvent):
        if not self._strokes and self._select_rect is None and not self._selected_indices:
            return
        painter = QtGui.QPainter(self)
        if not event.rect().isEmpty():
            painter.setClipRect(event.rect())
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform, True)
        if self._strokes:
            # Cache committed strokes in a HiDPI QImage so active pen movement never
            # re-allocates or repaints the entire canvas on every stylus/mouse event.
            active = self._active_stroke
            has_active = active is not None and self._strokes[-1] is active
            committed = self._strokes[:-1] if has_active else self._strokes
            dpr = max(1.0, float(self.devicePixelRatioF()))
            w_px = max(1, int(round(self.width() * dpr)))
            h_px = max(1, int(round(self.height() * dpr)))
            if committed:
                if (
                    self._stroke_cache_dirty
                    or self._stroke_cache is None
                    or self._stroke_cache.width() != w_px
                    or self._stroke_cache.height() != h_px
                    or self._cached_stroke_count != len(committed)
                ):
                    buf = QtGui.QImage(
                        w_px, h_px, QtGui.QImage.Format.Format_ARGB32_Premultiplied
                    )
                    buf.setDevicePixelRatio(dpr)
                    buf.fill(QtCore.Qt.GlobalColor.transparent)
                    bp = QtGui.QPainter(buf)
                    bp.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
                    self._paint_strokes(bp, strokes=committed)
                    bp.end()
                    self._stroke_cache = QtGui.QPixmap.fromImage(buf)
                    self._stroke_cache_dirty = False
                    self._cached_stroke_count = len(committed)
                r = event.rect()
                if not r.isEmpty():
                    src = QtCore.QRectF(r.x() * dpr, r.y() * dpr, r.width() * dpr, r.height() * dpr)
                    painter.drawPixmap(QtCore.QRectF(r), self._stroke_cache, src)
                else:
                    painter.drawPixmap(0, 0, self._stroke_cache)
            if has_active and active is not None:
                if not (active.tool == "pen" and not active.doc_locked and self._stroke_cache is not None):
                    self._paint_strokes(painter, strokes=[active])

        # Highlight selected strokes with a clear dashed bounding box
        if self._selected_indices and self._drawing_enabled:
            sel_pts = [
                self._to_screen_pos(pt) if self._strokes[i].doc_locked else pt
                for i in self._selected_indices
                if 0 <= i < len(self._strokes)
                for pt, _ in self._strokes[i].points
            ]
            xs = [p.x() for p in sel_pts]
            ys = [p.y() for p in sel_pts]
            if xs and ys:
                sel_box = QtCore.QRectF(
                    min(xs) - 6, min(ys) - 6, (max(xs) - min(xs)) + 12, (max(ys) - min(ys)) + 12
                )
                painter.setPen(
                    QtGui.QPen(QtGui.QColor("#38bdf8"), 1.8, QtCore.Qt.PenStyle.DashLine)
                )
                painter.setBrush(QtGui.QColor(56, 189, 248, 22))
                painter.drawRect(sel_box)

        if (
            self._select_rect is not None
            and self._drawing_enabled
            and self._select_origin is not None
        ):
            pen_sel = QtGui.QPen(QtGui.QColor("#38bdf8"), 1.5, QtCore.Qt.PenStyle.DashLine)
            painter.setPen(pen_sel)
            painter.setBrush(QtGui.QColor(56, 189, 248, 28))
            painter.drawRect(self._select_rect)
        painter.end()


def get_or_create_overlay(window: QtWidgets.QWidget) -> AnnotationOverlay:
    """Return the AnnotationOverlay attached to *window*, creating one lazily if needed."""
    existing = getattr(window, "annotation_overlay", None)
    if isinstance(existing, AnnotationOverlay):
        return existing
    target = (
        window.centralWidget()
        if isinstance(window, QtWidgets.QMainWindow) and window.centralWidget() is not None
        else window
    )
    overlay = AnnotationOverlay(target)
    setattr(window, "annotation_overlay", overlay)
    return overlay


class GlobalAnnotationShortcutFilter(QtCore.QObject):
    """App-wide F8 toggle, Esc close, and hold-Space mouse passthrough for AnnotationOverlay."""

    def _active_overlay(self, obj) -> Optional[AnnotationOverlay]:
        active_win = QtWidgets.QApplication.activeWindow()
        win = obj.window() if isinstance(obj, QtWidgets.QWidget) else active_win
        if isinstance(win, QtWidgets.QWidget):
            ov = getattr(win, "annotation_overlay", None)
            if isinstance(ov, AnnotationOverlay):
                return ov
        if isinstance(active_win, QtWidgets.QWidget):
            ov = getattr(active_win, "annotation_overlay", None)
            if isinstance(ov, AnnotationOverlay):
                return ov
        return None

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype == QtCore.QEvent.Type.ShortcutOverride:
            key = event.key()
            mods = event.modifiers()
            if key == QtCore.Qt.Key.Key_Escape and mods == QtCore.Qt.KeyboardModifier.NoModifier:
                ov = self._active_overlay(obj)
                if ov is not None and ov.is_drawing_enabled():
                    event.accept()
                    return True
            elif key == QtCore.Qt.Key.Key_Space and mods == QtCore.Qt.KeyboardModifier.NoModifier:
                ov = self._active_overlay(obj)
                if ov is not None and ov.is_drawing_enabled():
                    event.accept()
                    return True
        elif etype == QtCore.QEvent.Type.KeyPress:
            key = event.key()
            mods = event.modifiers()
            if key == QtCore.Qt.Key.Key_F8 and mods == QtCore.Qt.KeyboardModifier.NoModifier:
                win = (
                    obj.window()
                    if isinstance(obj, QtWidgets.QWidget)
                    else QtWidgets.QApplication.activeWindow()
                )
                if isinstance(win, QtWidgets.QWidget):
                    overlay = get_or_create_overlay(win)
                    overlay.set_drawing_enabled(not overlay.is_drawing_enabled())
                    return True
            elif key == QtCore.Qt.Key.Key_Escape and mods == QtCore.Qt.KeyboardModifier.NoModifier:
                ov = self._active_overlay(obj)
                if ov is not None and ov.is_drawing_enabled():
                    ov.set_drawing_enabled(False)
                    return True
            elif key == QtCore.Qt.Key.Key_Space and mods == QtCore.Qt.KeyboardModifier.NoModifier:
                ov = self._active_overlay(obj)
                if ov is not None and ov.is_drawing_enabled():
                    if not event.isAutoRepeat():
                        ov.set_temp_passthrough(True)
                    return True
        elif etype == QtCore.QEvent.Type.KeyRelease:
            if event.key() == QtCore.Qt.Key.Key_Space:
                ov = self._active_overlay(obj)
                if ov is not None and ov.is_temp_passthrough():
                    if not event.isAutoRepeat():
                        ov.set_temp_passthrough(False)
                    return True
        return super().eventFilter(obj, event)


def install_global_annotation_shortcut(
    app: Optional[QtWidgets.QApplication] = None,
) -> Optional[GlobalAnnotationShortcutFilter]:
    """Install the app-wide F8 annotation toggle once per QApplication."""
    app = app or QtWidgets.QApplication.instance()
    if app is None:
        return None
    existing = getattr(app, "_agymol_annotation_filter", None)
    if isinstance(existing, GlobalAnnotationShortcutFilter):
        return existing
    flt = GlobalAnnotationShortcutFilter(app)
    app.installEventFilter(flt)
    setattr(app, "_agymol_annotation_filter", flt)
    return flt
