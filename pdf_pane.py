"""Embedded PDF preview pane for AgyEditor (agemacs)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class _PdfPageLabel(QLabel):
    """QLabel for a rendered PDF page that emits normalized coordinates on click/double-click."""

    clicked = pyqtSignal(int, float, float)
    double_clicked = pyqtSignal(int, float, float)

    def __init__(self, page_num: int, orig_w: int, orig_h: int, parent=None):
        super().__init__(parent)
        self.page_num = page_num
        self.orig_w = orig_w
        self.orig_h = orig_h

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            w = max(1, self.width())
            h = max(1, self.height())
            self.clicked.emit(self.page_num, event.position().x() / w, event.position().y() / h)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        w = max(1, self.width())
        h = max(1, self.height())
        self.double_clicked.emit(self.page_num, event.position().x() / w, event.position().y() / h)
        super().mouseDoubleClickEvent(event)


def has_pdf_backend() -> bool:
    """Return True if an in-memory PDF library (pypdfium2/PyMuPDF) or pdftoppm is available."""
    for mod in ("pypdfium2", "fitz"):
        try:
            __import__(mod)
            return True
        except ImportError:
            pass
    return bool(shutil.which("pdftoppm"))


def _render_pdf_in_memory(pdf_path: Path, dpi: int) -> list[QImage] | None:
    """Render PDF pages to QImages via pypdfium2 or PyMuPDF (fitz) if installed."""
    scale = dpi / 72.0
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except ImportError:
        pdfium = None
    if pdfium is not None:
        doc = None
        try:
            images: list[QImage] = []
            doc = pdfium.PdfDocument(str(pdf_path))
            for i in range(len(doc)):
                page = doc[i]
                bmp = page.render(scale=scale, rev_byteorder=True)
                if hasattr(bmp, "buffer"):
                    fmt_map = {
                        1: QImage.Format.Format_Grayscale8,
                        3: QImage.Format.Format_RGB888,
                        4: QImage.Format.Format_RGBA8888,
                    }
                    qfmt = fmt_map.get(getattr(bmp, "n_channels", 3))
                    if qfmt is not None:
                        images.append(
                            QImage(
                                bytes(bmp.buffer),
                                bmp.width,
                                bmp.height,
                                bmp.stride,
                                qfmt,
                            ).copy()
                        )
                        continue
                pil_img = bmp.to_pil().convert("RGBA")
                raw = pil_img.tobytes("raw", "RGBA")
                images.append(QImage(raw, pil_img.width, pil_img.height, QImage.Format.Format_RGBA8888).copy())
            return images
        except Exception:
            pass
        finally:
            if doc is not None and hasattr(doc, "close"):
                doc.close()

    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        fitz = None
    if fitz is not None:
        images = []
        doc = fitz.open(str(pdf_path))
        try:
            mat = fitz.Matrix(scale, scale)
            for page in doc:
                pix = page.get_pixmap(matrix=mat, alpha=True)
                images.append(
                    QImage(bytes(pix.samples), pix.width, pix.height, pix.stride, QImage.Format.Format_RGBA8888).copy()
                )
            return images
        finally:
            doc.close()
    return None


class _PdfRenderWorker(QThread):
    done = pyqtSignal(list)

    def __init__(self, pdf_path: Path, dpi: int, tmpdir: str, parent=None):
        super().__init__(parent)
        self._pdf_path = pdf_path
        self._dpi = dpi
        self._tmpdir = tmpdir

    def run(self) -> None:
        images = _render_pdf_in_memory(self._pdf_path, self._dpi)
        if images is not None:
            self.done.emit(images)
            return
        prefix = os.path.join(self._tmpdir, "page")
        try:
            subprocess.run(
                ["pdftoppm", "-png", "-r", str(self._dpi), str(self._pdf_path), prefix],
                check=False,
                timeout=60,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        paths = [str(p) for p in sorted(Path(self._tmpdir).glob("page-*.png"))]
        self.done.emit(paths)


class PdfViewerPane(QScrollArea):
    """Scrollable, zoomable PDF preview pane backed by pdftoppm."""

    clicked = pyqtSignal(int, float, float)
    double_clicked = pyqtSignal(int, float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.pixmaps: list[QPixmap] = []
        self.zoom_factor: float = 1.0
        self.fit_width_mode: bool = True
        self._crop_box: tuple[float, float] = (0.0, 1.0)
        self.dpi: int = 200
        self.invert_colors: bool = False
        self.current_pdf_path: Path | None = None
        self._cx_prefix: bool = False
        self._worker: _PdfRenderWorker | None = None

        self.container = QWidget()
        self.pdf_layout = QVBoxLayout(self.container)
        self.pdf_layout.setContentsMargins(0, 4, 0, 4)
        self.pdf_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        # Index 0 placeholder keeps page widgets at indices 1..N for SyncTeX compatibility.
        self._page_header_spacer = QWidget()
        self._page_header_spacer.setFixedHeight(0)
        self.pdf_layout.addWidget(self._page_header_spacer)

        self._toolbar_height = 34
        self._toolbar_widget = QWidget(self)
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        self.apply_theme(None, light=False)
        toolbar = QHBoxLayout(self._toolbar_widget)
        toolbar.setContentsMargins(8, 4, 8, 4)
        toolbar.setSpacing(6)
        btn_out = QPushButton("-")
        btn_out.setMinimumWidth(30)
        btn_out.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_out.setToolTip("Zoom Out (-)")
        btn_out.clicked.connect(lambda: self.zoom(0.85))
        btn_fit = QPushButton("Fit")
        btn_fit.setMinimumWidth(40)
        btn_fit.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_fit.setToolTip("Reset Zoom to 100% (0)")
        btn_fit.clicked.connect(lambda: self.zoom(0.0))
        self.btn_fit_width = QPushButton("Fit W")
        self.btn_fit_width.setCheckable(True)
        self.btn_fit_width.setChecked(True)
        self.btn_fit_width.setMinimumWidth(48)
        self.btn_fit_width.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_fit_width.setToolTip("Fit real text width (crops blank PDF side margins)")
        self.btn_fit_width.clicked.connect(self.fit_real_width)
        btn_in = QPushButton("+")
        btn_in.setMinimumWidth(30)
        btn_in.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_in.setToolTip("Zoom In (+)")
        btn_in.clicked.connect(lambda: self.zoom(1.18))
        self.zoom_label = QLabel("100%")
        self.page_label = QLabel("Page 0 / 0")
        self.btn_invert = QPushButton("Invert")
        self.btn_invert.setCheckable(True)
        self.btn_invert.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_invert.setToolTip("Invert PDF colors (Overleaf-style dark PDF)")
        self.btn_invert.toggled.connect(self.set_invert_colors)
        self.btn_autosync = QPushButton("Auto Sync")
        self.btn_autosync.setCheckable(True)
        self.btn_autosync.setChecked(True)
        self.btn_autosync.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_autosync.setToolTip("Automatic navigation: follow the cursor between source and PDF (View > Automatic Navigation)")
        self.btn_save_pdf = QPushButton("Save PDF")
        self.btn_save_pdf.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_save_pdf.setToolTip("Save a copy of the compiled PDF")
        self.btn_save_pdf.clicked.connect(self.save_pdf_as)
        toolbar.addWidget(btn_out)
        toolbar.addWidget(btn_fit)
        toolbar.addWidget(self.btn_fit_width)
        toolbar.addWidget(btn_in)
        toolbar.addWidget(self.btn_invert)
        toolbar.addWidget(self.btn_autosync)
        toolbar.addWidget(self.btn_save_pdf)
        toolbar.addWidget(self.zoom_label)
        toolbar.addStretch()
        toolbar.addWidget(self.page_label)

        self.setViewportMargins(0, self._toolbar_height, 0, 0)
        self.setWidget(self.container)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.timeout.connect(self.render_pages)
        self.verticalScrollBar().valueChanged.connect(self._render_visible_pages)

    def apply_theme(self, theme: dict | None = None, light: bool = False, ui_scale: float = 1.0) -> None:
        """Style the PDF toolbar to match the active editor theme."""
        scale = max(0.8, min(2.0, float(ui_scale)))
        small_px = max(10, int(round(11 * scale)))
        pad_v = max(2, int(round(2 * scale)))
        pad_h = max(6, int(round(8 * scale)))
        if light:
            bg, fg, btn_bg, btn_hover, border, muted = (
                "#f6f8fa", "#1f2328", "#ffffff", "#ddf4ff", "#afb8c1", "#24292f",
            )
        elif theme is not None:
            bg = theme["gutter_bg"]
            fg = theme["fg"]
            btn_bg = theme["line_hl"]
            btn_hover = theme["sel_bg"]
            border = theme["gutter_fg"]
            muted = theme["fg"]
        else:
            bg, fg, btn_bg, btn_hover, border, muted = (
                "#1e222a", "#e6edf3", "#2d333b", "#373e47", "#444c56", "#adbac7",
            )
        self._toolbar_height = max(34, int(round(36 * scale)))
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        self.setViewportMargins(0, self._toolbar_height, 0, 0)
        self._toolbar_widget.setGeometry(0, 0, self.width(), self._toolbar_height)
        self._toolbar_widget.setStyleSheet(
            f"QWidget {{ background: {bg}; border-bottom: 1px solid {border}; }}"
            f"QPushButton {{ background: {btn_bg}; color: {fg}; border: 1px solid {border};"
            f" border-radius: 3px; padding: {pad_v}px {pad_h}px; font-size: {small_px}px; }}"
            f"QPushButton:hover {{ background: {btn_hover}; color: {fg}; }}"
            f"QPushButton:pressed {{ background: {btn_hover}; color: {fg}; }}"
            f"QLabel {{ color: {muted}; font-size: {small_px}px; border: none; }}"
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toolbar_widget"):
            self._toolbar_widget.setGeometry(0, 0, self.width(), self._toolbar_height)
        if self.pixmaps:
            self.schedule_render()

    def schedule_render(self, delay_ms: int = 60) -> None:
        self._resize_timer.start(delay_ms)

    def load_pdf(self, pdf_path: Path, on_loaded: Callable[[], None] | None = None) -> None:
        self.current_pdf_path = pdf_path
        tmpdir = tempfile.mkdtemp()
        worker = _PdfRenderWorker(pdf_path, self.dpi, tmpdir, self)

        def _on_rendered(items: list) -> None:
            self.pixmaps = [QPixmap.fromImage(it) if isinstance(it, QImage) else QPixmap(it) for it in items]
            shutil.rmtree(tmpdir, ignore_errors=True)
            if self.fit_width_mode and self.pixmaps:
                self._crop_box = self._detect_horizontal_bounds()
                self.zoom_factor = 1.0
                if hasattr(self, "zoom_label"):
                    self.zoom_label.setText("100%")
                if hasattr(self, "btn_fit_width"):
                    self.btn_fit_width.setChecked(True)
            else:
                self._crop_box = (0.0, 1.0)
            if on_loaded is not None:
                on_loaded()

        worker.done.connect(_on_rendered)
        self._worker = worker
        worker.start()

    def save_pdf_as(self) -> None:
        if not self.current_pdf_path or not self.current_pdf_path.exists():
            return
        from PyQt6.QtWidgets import QFileDialog, QMessageBox

        dest, _ = QFileDialog.getSaveFileName(
            self,
            "Save PDF As",
            str(self.current_pdf_path.name),
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not dest:
            return
        try:
            shutil.copy2(self.current_pdf_path, dest)
        except OSError as exc:
            QMessageBox.warning(self, "Save PDF Failed", str(exc))

    def set_invert_colors(self, enabled: bool) -> None:
        self.invert_colors = bool(enabled)
        if hasattr(self, "btn_invert") and self.btn_invert.isChecked() != self.invert_colors:
            self.btn_invert.setChecked(self.invert_colors)
        self.render_pages()

    def zoom(self, factor: float) -> None:
        self.fit_width_mode = False
        if hasattr(self, "btn_fit_width"):
            self.btn_fit_width.setChecked(False)
        if factor == 0.0:
            self._crop_box = (0.0, 1.0)
            self.zoom_factor = 1.0
        else:
            self.zoom_factor = max(0.3, min(3.0, self.zoom_factor * factor))
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText(f"{int(round(self.zoom_factor * 100))}%")
        self.render_pages()

    def _detect_horizontal_bounds(self) -> tuple[float, float]:
        """Scan up to the first 3 pages and return (left_frac, right_frac) covering all non-white text + padding."""
        if not self.pixmaps:
            return (0.0, 1.0)
        global_min = 1.0
        global_max = 0.0
        for pm in self.pixmaps[:3]:
            img = pm.toImage()
            w, h = img.width(), img.height()
            if w <= 20 or h <= 20:
                continue
            step_y = max(1, h // 100)
            step_x = max(1, w // 240)
            min_x, max_x = w, 0
            for y in range(0, h, step_y):
                for x in range(0, w, step_x):
                    c = img.pixelColor(x, y)
                    if c.red() < 245 or c.green() < 245 or c.blue() < 245:
                        if x < min_x:
                            min_x = x
                        if x > max_x:
                            max_x = x
            if max_x > min_x:
                global_min = min(global_min, min_x / w)
                global_max = max(global_max, max_x / w)
        if global_max <= global_min or (global_max - global_min) < 0.2 or (global_max - global_min) > 0.94:
            return (0.0, 1.0)
        pad = 0.025
        return (max(0.0, global_min - pad), min(1.0, global_max + pad))

    def _crop_pixmap(self, pm: QPixmap) -> QPixmap:
        lf, rf = self._crop_box if self.fit_width_mode else (0.0, 1.0)
        if lf <= 0.001 and rf >= 0.999:
            return pm
        x0 = max(0, int(round(pm.width() * lf)))
        cw = max(1, min(pm.width() - x0, int(round(pm.width() * (rf - lf)))))
        return pm.copy(x0, 0, cw, pm.height())

    def fit_real_width(self) -> None:
        """Crop blank PDF side margins and fit full text width centered cleanly in the viewport."""
        self.fit_width_mode = True
        if hasattr(self, "btn_fit_width"):
            self.btn_fit_width.setChecked(True)
        self._crop_box = self._detect_horizontal_bounds()
        self.pdf_layout.setContentsMargins(0, 4, 0, 4)
        self.zoom_factor = 1.0
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText("100%")
        self.render_pages()
        self.horizontalScrollBar().setValue(0)

    def flash_position(self, page_num: int, yr: float = 0.5, duration_ms: int = 2500,
                       rect: tuple[float, float, float, float] | None = None) -> None:
        """Briefly highlight page_num. With rect = (x0, y0, x1, y1) as page fractions (from
        SyncTeX's boxes) the band covers exactly those text lines; otherwise a band at yr."""
        from PyQt6.QtCore import QTimer
        idx = page_num  # 0 is toolbar widget; pages are 1..N
        if idx < 1 or idx >= self.pdf_layout.count():
            return
        lbl = self.pdf_layout.itemAt(idx).widget()
        if not lbl:
            return
        # One band, reused: repeated jumps move it instead of stacking new ones.
        band = getattr(self, "_flash_band", None)
        try:
            if band is not None and band.parent() is not lbl:
                band.deleteLater()
                band = None
        except RuntimeError:
            band = None
        if band is None:
            band = QLabel(lbl)
            band.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            band.setStyleSheet("background-color: rgba(255, 200, 60, 90); border-left: 4px solid rgba(245, 158, 11, 230);")
            self._flash_band = band
            self._flash_timer = QTimer(self)
            self._flash_timer.setSingleShot(True)
            self._flash_timer.timeout.connect(lambda: self._flash_band.hide() if getattr(self, "_flash_band", None) else None)
        if rect is not None:
            x0, y0, x1, y1 = rect
            if self.fit_width_mode:  # the label shows only the cropped horizontal range
                lf, rf = self._crop_box
                span = max(1e-6, rf - lf)
                x0, x1 = (x0 - lf) / span, (x1 - lf) / span
            pad = 3
            bx = max(0, int(x0 * lbl.width()) - pad)
            by = max(0, int(y0 * lbl.height()) - pad)
            bw = min(lbl.width() - bx, int((x1 - x0) * lbl.width()) + 2 * pad)
            bh = min(lbl.height() - by, max(8, int((y1 - y0) * lbl.height()) + 2 * pad))
            band.setGeometry(bx, by, bw, bh)
        else:
            h_band = max(18, int(lbl.height() * 0.025))
            y_pos = max(0, min(lbl.height() - h_band, int(lbl.height() * yr) - h_band // 2))
            band.setGeometry(0, y_pos, lbl.width(), h_band)
        band.show()
        self._flash_timer.start(min(duration_ms, 1800))

    def _map_click_xr(self, xr: float) -> float:
        lf, rf = self._crop_box if self.fit_width_mode else (0.0, 1.0)
        return lf + xr * (rf - lf)

    def render_pages(self) -> None:
        while self.pdf_layout.count() > 1:
            item = self.pdf_layout.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        eff_zoom = 1.0 if self.fit_width_mode else self.zoom_factor
        target_w = max(200, int((self.viewport().width() - 20) * eff_zoom))
        lf, rf = self._crop_box if self.fit_width_mode else (0.0, 1.0)
        crop_span = max(0.1, rf - lf)
        for idx, pm in enumerate(self.pixmaps, start=1):
            lbl = _PdfPageLabel(idx, pm.width(), pm.height())
            eff_w = max(1.0, pm.width() * crop_span)
            target_h = max(1, int(pm.height() * (target_w / eff_w)))
            lbl.setFixedSize(target_w, target_h)
            lbl._scaled_w = 0
            lbl.clicked.connect(lambda p, xr, yr: self.clicked.emit(p, self._map_click_xr(xr), yr))
            lbl.double_clicked.connect(lambda p, xr, yr: self.double_clicked.emit(p, self._map_click_xr(xr), yr))
            self.pdf_layout.addWidget(lbl, 0, Qt.AlignmentFlag.AlignHCenter)
        self._render_visible_pages()
        if self.fit_width_mode:
            self.horizontalScrollBar().setValue(0)
        if hasattr(self, "page_label"):
            total = len(self.pixmaps)
            self.page_label.setText(f"Page 1 / {total}" if total else "Page 0 / 0")

    def _render_visible_pages(self, _val: int = 0) -> None:
        if not self.pixmaps or self.pdf_layout.count() <= 1:
            return
        vp_top = self.verticalScrollBar().value()
        vp_h = max(200, self.viewport().height())
        vp_center = vp_top + vp_h // 2
        win_top = max(0, vp_top - vp_h)
        win_bot = vp_top + 2 * vp_h
        eff_zoom = 1.0 if self.fit_width_mode else self.zoom_factor
        target_w = max(200, int((self.viewport().width() - 20) * eff_zoom))
        spacing = max(0, self.pdf_layout.spacing())
        cur_y = 0
        current_page = 1
        for i in range(1, self.pdf_layout.count()):
            lbl = self.pdf_layout.itemAt(i).widget()
            if not isinstance(lbl, _PdfPageLabel) or i - 1 >= len(self.pixmaps):
                continue
            h = lbl.height()
            y = lbl.y() if lbl.y() > 0 or i == 1 else cur_y
            cur_y = y + h + spacing
            if y <= vp_center:
                current_page = i
            if (y + h >= win_top and y <= win_bot) or len(self.pixmaps) <= 5:
                if getattr(lbl, "_scaled_w", 0) != target_w:
                    pm = self._crop_pixmap(self.pixmaps[i - 1])
                    if self.invert_colors:
                        img = pm.toImage()
                        img.invertPixels()
                        pm = QPixmap.fromImage(img)
                    dpr = max(1.0, float(self.devicePixelRatioF()))
                    phys_w = max(target_w, int(round(target_w * dpr)))
                    scaled_pm = pm.scaledToWidth(phys_w, Qt.TransformationMode.SmoothTransformation)
                    scaled_pm.setDevicePixelRatio(dpr)
                    lbl.setPixmap(scaled_pm)
                    lbl._scaled_w = target_w
        if hasattr(self, "page_label"):
            self.page_label.setText(f"Page {current_page} / {len(self.pixmaps)}")

    def handle_key(self, event, host) -> bool:
        vbar = self.verticalScrollBar()
        hbar = self.horizontalScrollBar()
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        step = 60
        page_step = max(100, self.viewport().height() - 40)

        if self._cx_prefix:
            self._cx_prefix = False
            if key == Qt.Key.Key_0:
                host.close_current_pane()
                return True
            if key == Qt.Key.Key_1:
                host.close_other_panes()
                return True
            if key == Qt.Key.Key_2:
                host.split_pane(Qt.Orientation.Vertical)
                return True
            if key == Qt.Key.Key_3:
                host.split_pane(Qt.Orientation.Horizontal)
                return True
            if key == Qt.Key.Key_O:
                host.focus_next_pane()
                return True
        if ctrl and key == Qt.Key.Key_X:
            self._cx_prefix = True
            host.statusBar().showMessage("C-x-", 2000)
            return True

        # Vim & Emacs vertical/horizontal motion
        if (not ctrl and not alt and key == Qt.Key.Key_J) or (ctrl and key == Qt.Key.Key_N):
            vbar.setValue(vbar.value() + step)
            return True
        if (not ctrl and not alt and key == Qt.Key.Key_K) or (ctrl and key == Qt.Key.Key_P):
            vbar.setValue(vbar.value() - step)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_H:
            hbar.setValue(hbar.value() - step)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_L:
            hbar.setValue(hbar.value() + step)
            return True

        # Half-page / full-page motion
        if ctrl and key == Qt.Key.Key_D:
            vbar.setValue(vbar.value() + page_step // 2)
            return True
        if ctrl and key == Qt.Key.Key_U:
            vbar.setValue(vbar.value() - page_step // 2)
            return True
        if (ctrl and key in (Qt.Key.Key_V, Qt.Key.Key_F)) or (not ctrl and not alt and key == Qt.Key.Key_Space):
            vbar.setValue(vbar.value() + page_step)
            return True
        if (alt and key == Qt.Key.Key_V) or (ctrl and key == Qt.Key.Key_B) or (not ctrl and not alt and key == Qt.Key.Key_Backspace):
            vbar.setValue(vbar.value() - page_step)
            return True

        # Top / Bottom
        if (not ctrl and not alt and not shift and key == Qt.Key.Key_G) or (alt and key == Qt.Key.Key_Less) or key == Qt.Key.Key_Home:
            vbar.setValue(vbar.minimum())
            return True
        if (not ctrl and not alt and shift and key == Qt.Key.Key_G) or (alt and key == Qt.Key.Key_Greater) or key == Qt.Key.Key_End:
            vbar.setValue(vbar.maximum())
            return True

        # Zoom shortcuts
        if not ctrl and not alt and key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom(1.18)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_Minus:
            self.zoom(0.85)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_0:
            self.zoom(0.0)
            return True
        if not ctrl and not alt and key in (Qt.Key.Key_Escape, Qt.Key.Key_Q):
            host.editor.setFocus()
            return True
        return False
