"""Embedded PDF preview pane for AgyEditor (agemacs)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable

from PyQt6.QtCore import Qt, QThread, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices, QImage, QPixmap
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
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


def _extract_pdf_metadata(pdf_path: Path) -> tuple[list[str], dict[int, list[dict]]]:
    """Extract per-page text and normalized link rects via pypdfium2 or PyMuPDF (fitz)."""
    page_texts: list[str] = []
    page_links: dict[int, list[dict]] = {}

    try:
        import fitz  # type: ignore[import-not-found]
    except ImportError:
        fitz = None
    if fitz is not None:
        doc = None
        try:
            doc = fitz.open(str(pdf_path))
            for idx, page in enumerate(doc, start=1):
                page_texts.append(page.get_text("text") or "")
                rect = page.rect
                pw = max(1.0, float(rect.width))
                ph = max(1.0, float(rect.height))
                links: list[dict] = []
                for lk in page.get_links():
                    r = lk.get("from")
                    if r is None:
                        continue
                    box = (
                        max(0.0, min(1.0, float(r.x0) / pw)),
                        max(0.0, min(1.0, float(r.y0) / ph)),
                        max(0.0, min(1.0, float(r.x1) / pw)),
                        max(0.0, min(1.0, float(r.y1) / ph)),
                    )
                    if lk.get("uri"):
                        links.append({"rect": box, "uri": str(lk["uri"])})
                    elif isinstance(lk.get("page"), int) and lk["page"] >= 0:
                        links.append({"rect": box, "dest_page": int(lk["page"]) + 1})
                if links:
                    page_links[idx] = links
            return page_texts, page_links
        except Exception:
            page_texts, page_links = [], {}
        finally:
            if doc is not None:
                doc.close()

    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except ImportError:
        pdfium = None
    if pdfium is not None:
        doc = None
        try:
            doc = pdfium.PdfDocument(str(pdf_path))
            for idx in range(len(doc)):
                page = doc[idx]
                try:
                    tp = page.get_textpage()
                    page_texts.append(tp.get_text_bounded() or "")
                except Exception:
                    page_texts.append("")
            return page_texts, page_links
        except Exception:
            return [], {}
        finally:
            if doc is not None and hasattr(doc, "close"):
                doc.close()

    return page_texts, page_links


def _render_pdf_page_sizes(pdf_path: Path, dpi: int) -> list[tuple[int, int]] | None:
    """Return [(width_px, height_px), ...] for each page without rendering all pages."""
    scale = dpi / 72.0
    for mod_name in ("pypdfium2", "fitz"):
        try:
            mod = __import__(mod_name)
        except ImportError:
            continue
        doc = None
        try:
            if mod_name == "pypdfium2":
                doc = mod.PdfDocument(str(pdf_path))
                sizes = []
                for i in range(len(doc)):
                    w_pt, h_pt = doc[i].get_size()
                    sizes.append((max(1, int(round(w_pt * scale))), max(1, int(round(h_pt * scale)))))
                return sizes
            doc = mod.open(str(pdf_path))
            return [
                (max(1, int(round(p.rect.width * scale))), max(1, int(round(p.rect.height * scale))))
                for p in doc
            ]
        except Exception:
            pass
        finally:
            if doc is not None and hasattr(doc, "close"):
                doc.close()
    return None


def _render_single_pdf_page(pdf_path: Path, page_idx: int, dpi: int) -> QImage | None:
    """Render a single 0-based PDF page to QImage on demand."""
    scale = dpi / 72.0
    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]
    except ImportError:
        pdfium = None
    if pdfium is not None:
        doc = None
        try:
            doc = pdfium.PdfDocument(str(pdf_path))
            if 0 <= page_idx < len(doc):
                bmp = doc[page_idx].render(scale=scale, rev_byteorder=True)
                if hasattr(bmp, "buffer"):
                    fmt_map = {
                        1: QImage.Format.Format_Grayscale8,
                        3: QImage.Format.Format_RGB888,
                        4: QImage.Format.Format_RGBA8888,
                    }
                    qfmt = fmt_map.get(getattr(bmp, "n_channels", 3))
                    if qfmt is not None:
                        return QImage(bytes(bmp.buffer), bmp.width, bmp.height, bmp.stride, qfmt).copy()
                pil_img = bmp.to_pil().convert("RGBA")
                raw = pil_img.tobytes("raw", "RGBA")
                return QImage(raw, pil_img.width, pil_img.height, QImage.Format.Format_RGBA8888).copy()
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
        doc = None
        try:
            doc = fitz.open(str(pdf_path))
            if 0 <= page_idx < len(doc):
                pix = doc[page_idx].get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=True)
                return QImage(bytes(pix.samples), pix.width, pix.height, pix.stride, QImage.Format.Format_RGBA8888).copy()
        except Exception:
            pass
        finally:
            if doc is not None:
                doc.close()
    return None


def _compute_crop_box_from_images(images: list[QImage]) -> tuple[float, float]:
    """Scan up to 3 QImages off the UI thread and return (left_frac, right_frac)."""
    if not images:
        return (0.0, 1.0)
    global_min = 1.0
    global_max = 0.0
    for img in images[:3]:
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


class _LazyPageWorker(QThread):
    page_ready = pyqtSignal(int, int, QImage)

    def __init__(self, pdf_path: Path, page_idx: int, dpi: int, gen: int, parent=None):
        super().__init__(parent)
        self._pdf_path = pdf_path
        self._page_idx = page_idx
        self._dpi = dpi
        self._gen = gen

    def run(self) -> None:
        img = _render_single_pdf_page(self._pdf_path, self._page_idx, self._dpi)
        if img is not None:
            self.page_ready.emit(self._gen, self._page_idx, img)


class _PdfRenderWorker(QThread):
    done = pyqtSignal(list)
    done_meta = pyqtSignal(int, list, list, list, dict, object)

    def __init__(self, pdf_path: Path, dpi: int, tmpdir: str, parent=None, gen: int = 0):
        super().__init__(parent)
        self._pdf_path = pdf_path
        self._dpi = dpi
        self._tmpdir = tmpdir
        self._gen = gen

    def run(self) -> None:
        page_texts, page_links = _extract_pdf_metadata(self._pdf_path)
        sizes = _render_pdf_page_sizes(self._pdf_path, self._dpi)
        if sizes is not None and len(sizes) > 12:
            initial_imgs: list[QImage] = []
            for idx in range(min(6, len(sizes))):
                im = _render_single_pdf_page(self._pdf_path, idx, self._dpi)
                if im is not None:
                    initial_imgs.append(im)
            crop_box = _compute_crop_box_from_images(initial_imgs)
            self.done_meta.emit(self._gen, initial_imgs, sizes, page_texts, page_links, crop_box)
            return

        images = _render_pdf_in_memory(self._pdf_path, self._dpi)
        if images is not None:
            crop_box = _compute_crop_box_from_images(images)
            self.done_meta.emit(self._gen, images, [], page_texts, page_links, crop_box)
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
        qimgs = [QImage(p) for p in paths[:3]]
        crop_box = _compute_crop_box_from_images(qimgs)
        self.done_meta.emit(self._gen, paths, [], page_texts, page_links, crop_box)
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
        self._load_gen: int = 0
        self._lazy_page_sizes: list[tuple[int, int]] = []
        self._lazy_pixmap_cache: dict[int, QPixmap] = {}
        self._lazy_cache_order: list[int] = []
        self._lazy_max_cache: int = 16
        self._page_texts: list[str] = []
        self._page_links: dict[int, list[dict]] = {}
        self._search_matches: list[tuple[int, float]] = []
        self._search_idx: int = -1

        self.container = QWidget()
        self.pdf_layout = QVBoxLayout(self.container)
        self.pdf_layout.setContentsMargins(0, 4, 0, 4)
        self.pdf_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        # Index 0 placeholder keeps page widgets at indices 1..N for SyncTeX compatibility.
        self._page_header_spacer = QWidget()
        self._page_header_spacer.setFixedHeight(0)
        self.pdf_layout.addWidget(self._page_header_spacer)

        self._toolbar_height = 34
        self._search_bar_height = 34
        self._toolbar_widget = QWidget(self)
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        self._search_bar_widget = QWidget(self)
        self._search_bar_widget.setFixedHeight(self._search_bar_height)
        self._search_bar_widget.hide()
        search_layout = QHBoxLayout(self._search_bar_widget)
        search_layout.setContentsMargins(8, 3, 8, 3)
        search_layout.setSpacing(6)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Find in PDF… (Enter: next, Shift+Enter: prev, Esc: close)")
        self.search_input.textChanged.connect(self.search_text)
        self.search_input.returnPressed.connect(self.find_next)
        self.search_input.installEventFilter(self)
        self.btn_search_prev = QPushButton("↑")
        self.btn_search_prev.setMinimumWidth(28)
        self.btn_search_prev.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_search_prev.setToolTip("Previous match")
        self.btn_search_prev.clicked.connect(self.find_prev)
        self.btn_search_next = QPushButton("↓")
        self.btn_search_next.setMinimumWidth(28)
        self.btn_search_next.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_search_next.setToolTip("Next match")
        self.btn_search_next.clicked.connect(self.find_next)
        self.search_status = QLabel("")
        self.btn_search_close = QPushButton("×")
        self.btn_search_close.setMinimumWidth(26)
        self.btn_search_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_search_close.setToolTip("Close PDF search (Esc)")
        self.btn_search_close.clicked.connect(lambda: self.toggle_search_bar(False))
        search_layout.addWidget(self.search_input, 1)
        search_layout.addWidget(self.btn_search_prev)
        search_layout.addWidget(self.btn_search_next)
        search_layout.addWidget(self.search_status)
        search_layout.addWidget(self.btn_search_close)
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
        self.btn_find = QPushButton("Find")
        self.btn_find.setCheckable(True)
        self.btn_find.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_find.setToolTip("Search text in PDF (/)")
        self.btn_find.clicked.connect(lambda checked: self.toggle_search_bar(checked))
        self.btn_open_external = QPushButton("Open")
        self.btn_open_external.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_open_external.setToolTip("Open PDF in external viewer (e.g. Okular)")
        self.btn_open_external.clicked.connect(self.open_external)
        toolbar.addWidget(btn_out)
        toolbar.addWidget(btn_fit)
        toolbar.addWidget(self.btn_fit_width)
        toolbar.addWidget(btn_in)
        toolbar.addWidget(self.btn_invert)
        toolbar.addWidget(self.btn_autosync)
        toolbar.addWidget(self.btn_save_pdf)
        toolbar.addWidget(self.btn_find)
        toolbar.addWidget(self.btn_open_external)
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
        self._search_bar_height = max(32, int(round(34 * scale)))
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        if hasattr(self, "_search_bar_widget"):
            self._search_bar_widget.setFixedHeight(self._search_bar_height)
        self._update_top_bars_geometry()
        bar_css = (
            f"QWidget {{ background: {bg}; border-bottom: 1px solid {border}; }}"
            f"QPushButton {{ background: {btn_bg}; color: {fg}; border: 1px solid {border};"
            f" border-radius: 3px; padding: {pad_v}px {pad_h}px; font-size: {small_px}px; }}"
            f"QPushButton:hover {{ background: {btn_hover}; color: {fg}; }}"
            f"QPushButton:pressed {{ background: {btn_hover}; color: {fg}; }}"
            f"QLineEdit {{ background: {btn_bg}; color: {fg}; border: 1px solid {border};"
            f" border-radius: 3px; padding: {pad_v}px 6px; font-size: {small_px}px; }}"
            f"QLabel {{ color: {muted}; font-size: {small_px}px; border: none; }}"
        )
        self._toolbar_widget.setStyleSheet(bar_css)
        if hasattr(self, "_search_bar_widget"):
            self._search_bar_widget.setStyleSheet(bar_css)

    def _update_top_bars_geometry(self) -> None:
        w = self.width()
        self._toolbar_widget.setGeometry(0, 0, w, self._toolbar_height)
        top_margin = self._toolbar_height
        if hasattr(self, "_search_bar_widget") and self._search_bar_widget.isVisible():
            self._search_bar_widget.setGeometry(0, self._toolbar_height, w, self._search_bar_height)
            top_margin += self._search_bar_height
        self.setViewportMargins(0, top_margin, 0, 0)

    def eventFilter(self, obj, event) -> bool:
        from PyQt6.QtCore import QEvent

        if obj is getattr(self, "search_input", None) and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.toggle_search_bar(False)
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            ):
                self.find_prev()
                return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toolbar_widget"):
            self._update_top_bars_geometry()
        if self.pixmaps or self._lazy_page_sizes:
            self.schedule_render()

    def schedule_render(self, delay_ms: int = 60) -> None:
        self._resize_timer.start(delay_ms)

    def _get_page_pixmap(self, idx: int) -> QPixmap | None:
        if idx < len(self.pixmaps):
            return self.pixmaps[idx]
        if idx in self._lazy_pixmap_cache:
            if idx in self._lazy_cache_order:
                self._lazy_cache_order.remove(idx)
            self._lazy_cache_order.append(idx)
            return self._lazy_pixmap_cache[idx]
        if self.current_pdf_path is None:
            return None
        img = _render_single_pdf_page(self.current_pdf_path, idx, self.dpi)
        if img is None:
            return None
        pm = QPixmap.fromImage(img)
        self._lazy_pixmap_cache[idx] = pm
        self._lazy_cache_order.append(idx)
        while len(self._lazy_cache_order) > self._lazy_max_cache:
            evict = self._lazy_cache_order.pop(0)
            self._lazy_pixmap_cache.pop(evict, None)
        return pm

    def load_pdf(self, pdf_path: Path, on_loaded: Callable[[], None] | None = None) -> None:
        self._load_gen += 1
        gen = self._load_gen
        prev_w = getattr(self, "_worker", None)
        if prev_w is not None:
            try:
                prev_w.done_meta.disconnect()
            except Exception:
                pass
            try:
                prev_w.requestInterruption()
            except RuntimeError:
                pass
        self.current_pdf_path = pdf_path
        tmpdir = tempfile.mkdtemp()
        worker = _PdfRenderWorker(pdf_path, self.dpi, tmpdir, self, gen=gen)
        worker.finished.connect(lambda td=tmpdir: shutil.rmtree(td, ignore_errors=True))
        worker.finished.connect(worker.deleteLater)

        def _on_rendered_meta(
            w_gen: int,
            items: list,
            sizes: list,
            page_texts: list,
            page_links: dict,
            crop_box: tuple,
        ) -> None:
            shutil.rmtree(tmpdir, ignore_errors=True)
            if w_gen != self._load_gen:
                return
            self._lazy_pixmap_cache.clear()
            self._lazy_cache_order.clear()
            self._lazy_page_sizes = list(sizes)
            self.pixmaps = [QPixmap.fromImage(it) if isinstance(it, QImage) else QPixmap(it) for it in items]
            self._page_texts, self._page_links = page_texts, page_links
            self._search_matches = []
            self._search_idx = -1
            if hasattr(self, "search_status"):
                self.search_status.setText("")
            if self.fit_width_mode and (self.pixmaps or self._lazy_page_sizes):
                self._crop_box = crop_box if isinstance(crop_box, tuple) and len(crop_box) == 2 else (0.0, 1.0)
                self.zoom_factor = 1.0
                if hasattr(self, "zoom_label"):
                    self.zoom_label.setText("100%")
                if hasattr(self, "btn_fit_width"):
                    self.btn_fit_width.setChecked(True)
            else:
                self._crop_box = (0.0, 1.0)
            if on_loaded is not None:
                on_loaded()

        worker.done_meta.connect(_on_rendered_meta)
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

    def open_external(self) -> bool:
        """Open the current PDF in the OS default external viewer (e.g., Okular)."""
        if not self.current_pdf_path or not self.current_pdf_path.exists():
            return False
        return bool(QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_pdf_path.resolve()))))

    def toggle_search_bar(self, show: bool | None = None) -> None:
        """Show or hide the compact in-PDF search bar."""
        if not hasattr(self, "_search_bar_widget"):
            return
        want = (not self._search_bar_widget.isVisible()) if show is None else bool(show)
        self._search_bar_widget.setVisible(want)
        if hasattr(self, "btn_find") and self.btn_find.isChecked() != want:
            self.btn_find.setChecked(want)
        self._update_top_bars_geometry()
        if want:
            self.search_input.setFocus()
            self.search_input.selectAll()
        else:
            self.setFocus()

    def scroll_to_page(self, page_num: int, yr: float = 0.0) -> bool:
        """Scroll the viewport to 1-based page_num at relative vertical position yr (0..1)."""
        if page_num < 1 or page_num >= self.pdf_layout.count():
            return False
        lbl = self.pdf_layout.itemAt(page_num).widget()
        if lbl is None:
            return False
        target_y = max(0, int(lbl.y() + lbl.height() * max(0.0, min(1.0, yr)) - self.viewport().height() * 0.25))
        self.verticalScrollBar().setValue(target_y)
        return True

    def search_text(self, query: str) -> list[tuple[int, float]]:
        """Case-insensitive search across extracted PDF page texts."""
        q = (query or "").strip().lower()
        self._search_matches = []
        self._search_idx = -1
        if not q:
            if hasattr(self, "search_status"):
                self.search_status.setText("")
            return []
        for idx, text in enumerate(self._page_texts, start=1):
            low = text.lower()
            pos = 0
            total_len = max(1, len(low))
            while True:
                found = low.find(q, pos)
                if found < 0:
                    break
                yr = max(0.05, min(0.95, found / total_len))
                self._search_matches.append((idx, yr))
                pos = found + len(q)
        if self._search_matches:
            self._search_idx = 0
            self._jump_to_current_match()
        elif hasattr(self, "search_status"):
            self.search_status.setText("No matches")
        return list(self._search_matches)

    def _jump_to_current_match(self) -> None:
        if not self._search_matches or self._search_idx < 0:
            return
        page_num, yr = self._search_matches[self._search_idx]
        if hasattr(self, "search_status"):
            self.search_status.setText(f"{self._search_idx + 1} / {len(self._search_matches)}")
        self.scroll_to_page(page_num, yr)
        self.flash_position(page_num, yr, duration_ms=1800)

    def find_next(self) -> None:
        if not self._search_matches:
            return
        self._search_idx = (self._search_idx + 1) % len(self._search_matches)
        self._jump_to_current_match()

    def find_prev(self) -> None:
        if not self._search_matches:
            return
        self._search_idx = (self._search_idx - 1) % len(self._search_matches)
        self._jump_to_current_match()

    def _handle_page_click(self, page_num: int, xr: float, yr: float) -> None:
        """Handle clickable PDF links first; fall back to normal SyncTeX clicked signal."""
        mapped_xr = self._map_click_xr(xr)
        for lk in self._page_links.get(page_num, ()):
            x0, y0, x1, y1 = lk["rect"]
            if x0 <= mapped_xr <= x1 and y0 <= yr <= y1:
                if "dest_page" in lk:
                    dest = int(lk["dest_page"])
                    self.scroll_to_page(dest, 0.0)
                    self.flash_position(dest, 0.08, duration_ms=1500)
                    return
                if "uri" in lk:
                    QDesktopServices.openUrl(QUrl(str(lk["uri"])))
                    return
        self.clicked.emit(page_num, mapped_xr, yr)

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
            self._flash_timer.timeout.connect(self._hide_flash_band)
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

    def _hide_flash_band(self) -> None:
        band = getattr(self, "_flash_band", None)
        if band is None:
            return
        try:
            band.hide()
        except RuntimeError:
            self._flash_band = None

    def _map_click_xr(self, xr: float) -> float:
        lf, rf = self._crop_box if self.fit_width_mode else (0.0, 1.0)
        return lf + xr * (rf - lf)

    def render_pages(self) -> None:
        if getattr(self, "_flash_timer", None) is not None:
            self._flash_timer.stop()
        self._flash_band = None
        while self.pdf_layout.count() > 1:
            item = self.pdf_layout.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        eff_zoom = 1.0 if self.fit_width_mode else self.zoom_factor
        target_w = max(200, int((self.viewport().width() - 20) * eff_zoom))
        lf, rf = self._crop_box if self.fit_width_mode else (0.0, 1.0)
        crop_span = max(0.1, rf - lf)
        page_dims = (
            self._lazy_page_sizes
            if self._lazy_page_sizes
            else [(pm.width(), pm.height()) for pm in self.pixmaps]
        )
        for idx, (pw, ph) in enumerate(page_dims, start=1):
            lbl = _PdfPageLabel(idx, pw, ph)
            eff_w = max(1.0, pw * crop_span)
            target_h = max(1, int(ph * (target_w / eff_w)))
            lbl.setFixedSize(target_w, target_h)
            lbl._scaled_w = 0
            lbl.clicked.connect(self._handle_page_click)
            lbl.double_clicked.connect(lambda p, xr, yr: self.double_clicked.emit(p, self._map_click_xr(xr), yr))
            self.pdf_layout.addWidget(lbl, 0, Qt.AlignmentFlag.AlignHCenter)
        self._render_visible_pages()
        if self.fit_width_mode:
            self.horizontalScrollBar().setValue(0)
        if hasattr(self, "page_label"):
            total = len(page_dims)
            self.page_label.setText(f"Page 1 / {total}" if total else "Page 0 / 0")

    def _render_visible_pages(self, _val: int = 0) -> None:
        total_pages = len(self._lazy_page_sizes) if self._lazy_page_sizes else len(self.pixmaps)
        if total_pages == 0 or self.pdf_layout.count() <= 1:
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
            if not isinstance(lbl, _PdfPageLabel) or i - 1 >= total_pages:
                continue
            h = lbl.height()
            y = lbl.y() if lbl.y() > 0 or i == 1 else cur_y
            cur_y = y + h + spacing
            if y <= vp_center:
                current_page = i
            if (y + h >= win_top and y <= win_bot) or total_pages <= 5:
                if getattr(lbl, "_scaled_w", 0) != target_w:
                    p_idx = i - 1
                    if p_idx >= len(self.pixmaps) and p_idx not in self._lazy_pixmap_cache:
                        self._request_lazy_page(p_idx)
                        continue
                    raw_pm = self._get_page_pixmap(p_idx)
                    if raw_pm is None:
                        continue
                    pm = self._crop_pixmap(raw_pm)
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
            elif total_pages > 8 and getattr(lbl, "_scaled_w", 0) != 0:
                lbl.clear()
                lbl._scaled_w = 0
        if hasattr(self, "page_label"):
            self.page_label.setText(f"Page {current_page} / {total_pages}")

    def stop_workers(self) -> None:
        w = getattr(self, "_worker", None)
        if w is not None:
            try:
                if w.isRunning():
                    w.requestInterruption()
                    w.quit()
                    w.wait(1000)
            except RuntimeError:
                pass
        for lw in list(getattr(self, "_lazy_workers", [])):
            try:
                if lw.isRunning():
                    lw.requestInterruption()
                    lw.quit()
                    lw.wait(500)
            except RuntimeError:
                pass
        if hasattr(self, "_lazy_workers"):
            self._lazy_workers.clear()
        if hasattr(self, "_lazy_in_flight"):
            self._lazy_in_flight.clear()

    def _request_lazy_page(self, idx: int) -> None:
        if self.current_pdf_path is None:
            return
        if not hasattr(self, "_lazy_in_flight"):
            self._lazy_in_flight: set[int] = set()
        if not hasattr(self, "_lazy_workers"):
            self._lazy_workers: list[QThread] = []
        if idx in self._lazy_in_flight:
            return
        self._lazy_in_flight.add(idx)
        gen = self._load_gen
        lw = _LazyPageWorker(self.current_pdf_path, idx, self.dpi, gen, self)

        def _on_ready(w_gen: int, page_idx: int, img: QImage) -> None:
            self._lazy_in_flight.discard(page_idx)
            if w_gen != self._load_gen:
                return
            pm = QPixmap.fromImage(img)
            self._lazy_pixmap_cache[page_idx] = pm
            self._lazy_cache_order.append(page_idx)
            while len(self._lazy_cache_order) > self._lazy_max_cache:
                evict = self._lazy_cache_order.pop(0)
                self._lazy_pixmap_cache.pop(evict, None)
            self._render_visible_pages()

        def _on_done(w=lw, page_idx=idx) -> None:
            self._lazy_in_flight.discard(page_idx)
            if w in self._lazy_workers:
                self._lazy_workers.remove(w)

        lw.page_ready.connect(_on_ready)
        lw.finished.connect(_on_done)
        lw.finished.connect(lw.deleteLater)
        self._lazy_workers.append(lw)
        lw.start()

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
        if not ctrl and not alt and key == Qt.Key.Key_Slash:
            self.toggle_search_bar(True)
            return True
        if not ctrl and not alt and key == Qt.Key.Key_Escape and hasattr(self, "_search_bar_widget") and self._search_bar_widget.isVisible():
            self.toggle_search_bar(False)
            return True
        if not ctrl and not alt and key in (Qt.Key.Key_Escape, Qt.Key.Key_Q):
            host.editor.setFocus()
            return True
        return False
