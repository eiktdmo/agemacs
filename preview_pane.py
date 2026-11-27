"""Live Preview mixin and zoomable/syncable VisualPreviewPane for MainWindow."""

from __future__ import annotations

import base64
import csv
import html
import io
import json
import re

from PyQt6.QtCore import QPoint, Qt, QTimer
from PyQt6.QtGui import QColor, QTextCharFormat, QTextCursor
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextEdit,
    QWidget,
)

from codeeditor import THEMES


def _clean_preview_needle(line: str, ext: str = "") -> str:
    """Extract a clean searchable text needle from a source or preview line."""
    s = line.strip()
    if not s:
        return ""
    ext_l = (ext or "").lower()
    if ext_l in (".html", ".htm"):
        s = re.sub(r"<[^>]+>", " ", s)
    elif ext_l in (".csv", ".tsv"):
        delim = "\t" if ext_l == ".tsv" else ","
        parts = [p.strip() for p in s.split(delim) if p.strip()]
        s = " ".join(parts[:4])
    elif ext_l == ".json":
        s = re.sub(r'[{}\[\]",:]', " ", s)
    elif ext_l == ".tex":
        s = re.sub(r"\\(?:sub)*section\*?\{([^}]*)\}", r"\1", s)
        s = re.sub(r"\\textbf\{([^}]*)\}", r"\1", s)
        s = re.sub(r"\\textit\{([^}]*)\}", r"\1", s)
        s = re.sub(r"\\[a-zA-Z]+\*?", " ", s)
    else:
        # Markdown / plain text
        s = re.sub(r"^\s*(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s+|```.*$)", "", s)
        s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
        s = s.replace("**", "").replace("__", "").replace("`", "").replace("*", "")
    s = " ".join(s.split())
    return s[:48].strip()


def find_source_line_for_preview_text(
    src_text: str,
    snippet: str,
    ratio: float = 0.0,
    ext: str = "",
) -> int:
    """Map a clicked/scrolled preview snippet + proportional position to a 1-based source line."""
    lines = src_text.splitlines()
    total = len(lines)
    if total <= 1:
        return 1

    ext_l = (ext or "").lower()
    clean_snip = " ".join((snippet or "").split())

    # XYZ table rows start with 1-based atom index (#), which maps to line (idx + 2)
    if ext_l == ".xyz" and clean_snip:
        m_xyz = re.match(r"^(\d+)\b", clean_snip)
        if m_xyz:
            atom_idx = int(m_xyz.group(1))
            cand_line = atom_idx + 2
            if 1 <= cand_line <= total:
                return cand_line

    needle = _clean_preview_needle(clean_snip, ext_l).lower()
    if needle:
        short_needle = needle[:32]
        matches: list[int] = []
        for idx, raw in enumerate(lines, start=1):
            cleaned = _clean_preview_needle(raw, ext_l).lower()
            if not cleaned:
                continue
            if needle in cleaned or cleaned in needle or (len(short_needle) >= 4 and short_needle in cleaned):
                matches.append(idx)
        if matches:
            clamped = max(0.0, min(1.0, ratio))
            return min(
                matches,
                key=lambda ln: abs(((ln - 1) / max(1, total - 1)) - clamped),
            )

    clamped = max(0.0, min(1.0, ratio))
    return 1 + int(round(clamped * (total - 1)))


def find_preview_block_for_source_line(
    doc,
    src_lines: list[str],
    line_no: int,
    ext: str = "",
) -> int:
    """Map a 1-based source line to a 0-based QTextDocument block number."""
    block_count = max(1, doc.blockCount())
    total_src = max(1, len(src_lines))
    idx_0 = max(0, min(total_src - 1, line_no - 1))
    ratio = idx_0 / max(1, total_src - 1)
    ext_l = (ext or "").lower()

    # XYZ coordinate lines (line >= 3) correspond to row (line_no - 2) in the rendered table
    if ext_l == ".xyz" and line_no >= 3:
        atom_prefix = f"{line_no - 2}\t"
        atom_prefix_sp = f"{line_no - 2} "
        for b_num in range(block_count):
            b_txt = doc.findBlockByNumber(b_num).text().strip()
            if b_txt.startswith(atom_prefix) or b_txt.startswith(atom_prefix_sp):
                return b_num

    # Find nearest non-empty line within +-3 lines
    needle = ""
    for delta in (0, 1, -1, 2, -2, 3, -3):
        j = idx_0 + delta
        if 0 <= j < len(src_lines):
            cand = _clean_preview_needle(src_lines[j], ext_l).lower()
            if cand:
                needle = cand
                break

    if needle:
        short_needle = needle[:32]
        matches: list[int] = []
        for b_num in range(block_count):
            b_txt = " ".join(doc.findBlockByNumber(b_num).text().split()).lower()
            if not b_txt:
                continue
            if needle in b_txt or b_txt in needle or (len(short_needle) >= 4 and short_needle in b_txt):
                matches.append(b_num)
        if matches:
            return min(
                matches,
                key=lambda bn: abs((bn / max(1, block_count - 1)) - ratio),
            )

    return max(0, min(block_count - 1, int(round(ratio * (block_count - 1)))))


class VisualPreviewPane(QTextEdit):
    """Zoomable, theme-aware visual preview pane with toolbar and sync highlighting."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.zoom_factor: float = 1.0
        self._base_font_pt: float = max(9.0, float(self.font().pointSizeF() or 11.0))
        self._highlight_color = QColor("#264f78")

        self._toolbar_height = 34
        self._toolbar_widget = QWidget(self)
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        toolbar = QHBoxLayout(self._toolbar_widget)
        toolbar.setContentsMargins(8, 4, 16, 4)
        toolbar.setSpacing(6)

        btn_out = QPushButton("-")
        btn_out.setMinimumWidth(30)
        btn_out.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_out.setToolTip("Zoom Out (Ctrl+-)")
        btn_out.clicked.connect(lambda: self.zoom(0.85))

        btn_reset = QPushButton("100%")
        btn_reset.setMinimumWidth(50)
        btn_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_reset.setToolTip("Reset Zoom to 100% (Ctrl+0)")
        btn_reset.clicked.connect(lambda: self.zoom(0.0))

        btn_in = QPushButton("+")
        btn_in.setMinimumWidth(30)
        btn_in.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_in.setToolTip("Zoom In (Ctrl++)")
        btn_in.clicked.connect(lambda: self.zoom(1.18))

        self.zoom_label = QLabel("100%")
        self.pos_label = QLabel("Visual")

        toolbar.addWidget(btn_out)
        toolbar.addWidget(btn_reset)
        toolbar.addWidget(btn_in)
        toolbar.addWidget(self.zoom_label)
        toolbar.addStretch()
        toolbar.addWidget(self.pos_label)

        self.setViewportMargins(0, self._toolbar_height, 0, 0)
        self.apply_theme(None, light=True)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_toolbar_widget"):
            vbar = self.verticalScrollBar()
            vbar_w = vbar.width() if vbar is not None and vbar.isVisible() else 0
            self._toolbar_widget.setGeometry(0, 0, max(100, self.width() - vbar_w), self._toolbar_height)

    def _apply_zoom_font(self) -> None:
        pt = max(6.0, self._base_font_pt * self.zoom_factor)
        f = self.font()
        f.setPointSizeF(pt)
        self.setFont(f)
        self.document().setDefaultFont(f)

    def zoom(self, factor: float) -> None:
        self.zoom_factor = 1.0 if factor == 0.0 else max(0.4, min(3.0, self.zoom_factor * factor))
        self._apply_zoom_font()
        if hasattr(self, "zoom_label"):
            self.zoom_label.setText(f"{int(round(self.zoom_factor * 100))}%")

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(1.12 if event.angleDelta().y() > 0 else 0.89)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event) -> None:
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if mods & Qt.KeyboardModifier.ControlModifier:
            key = event.key()
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self.zoom(1.18)
                event.accept()
                return
            if key == Qt.Key.Key_Minus:
                self.zoom(0.85)
                event.accept()
                return
            if key == Qt.Key.Key_0:
                self.zoom(0.0)
                event.accept()
                return
        super().keyPressEvent(event)

    def highlight_block(self, block_num: int) -> None:
        """Scroll block_num into view and highlight it subtly as the source-synced position."""
        doc = self.document()
        blk = doc.findBlockByNumber(max(0, min(doc.blockCount() - 1, block_num)))
        if not blk.isValid():
            return
        c = QTextCursor(blk)
        sel = QTextEdit.ExtraSelection()
        fmt = QTextCharFormat()
        fmt.setBackground(self._highlight_color)
        fmt.setProperty(QTextCharFormat.Property.FullWidthSelection, True)
        sel.format = fmt
        sel.cursor = c
        self.setExtraSelections([sel])

        rect = self.cursorRect(c)
        vbar = self.verticalScrollBar()
        vp_h = max(100, self.viewport().height())
        if rect.top() < 12 or rect.bottom() > vp_h - 12:
            target = vbar.value() + rect.top() - vp_h // 3
            vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target)))

    def apply_theme(self, theme: dict | None = None, light: bool = True, ui_scale: float = 1.0) -> None:
        scale = max(0.8, min(2.0, float(ui_scale)))
        small_px = max(10, int(round(11 * scale)))
        pad_v = max(2, int(round(2 * scale)))
        pad_h = max(6, int(round(8 * scale)))
        if light:
            bg, fg, g_bg, g_fg, btn_bg, btn_hover, muted = (
                "#ffffff", "#1f2328", "#f6f8fa", "#afb8c1", "#ffffff", "#ddf4ff", "#24292f",
            )
            self._highlight_color = QColor("#ddf4ff")
        elif theme is not None:
            bg = theme["bg"]
            fg = theme["fg"]
            g_bg = theme["gutter_bg"]
            g_fg = theme["gutter_fg"]
            btn_bg = theme["line_hl"]
            btn_hover = theme["sel_bg"]
            muted = fg
            self._highlight_color = QColor(theme["line_hl"])
        else:
            bg, fg, g_bg, g_fg, btn_bg, btn_hover, muted = (
                "#1e222a", "#e6edf3", "#1e222a", "#444c56", "#2d333b", "#373e47", "#adbac7",
            )
            self._highlight_color = QColor("#264f78")

        self.setStyleSheet(
            f"VisualPreviewPane {{ background-color: {bg}; color: {fg}; "
            f"border-left: 1px solid {g_fg}; padding: 12px; }}"
        )
        self._toolbar_height = max(34, int(round(36 * scale)))
        self._toolbar_widget.setFixedHeight(self._toolbar_height)
        self.setViewportMargins(0, self._toolbar_height, 0, 0)
        vbar_w = self.verticalScrollBar().width() if self.verticalScrollBar().isVisible() else 0
        self._toolbar_widget.setGeometry(0, 0, max(100, self.width() - vbar_w), self._toolbar_height)
        self._toolbar_widget.setStyleSheet(
            f"QWidget {{ background: {g_bg}; border-bottom: 1px solid {g_fg}; }}"
            f"QPushButton {{ background: {btn_bg}; color: {fg}; border: 1px solid {g_fg};"
            f" border-radius: 3px; padding: {pad_v}px {pad_h}px; font-size: {small_px}px; }}"
            f"QPushButton:hover {{ background: {btn_hover}; color: {fg}; }}"
            f"QPushButton:pressed {{ background: {btn_hover}; color: {fg}; }}"
            f"QLabel {{ color: {muted}; font-size: {small_px}px; border: none; }}"
        )


class LivePreviewMixin:
    """Provides side-by-side live preview rendering and bidirectional sync for MainWindow."""

    def toggle_markdown_preview(self, checked: bool) -> None:
        if checked:
            self.pdf_preview.hide()
            self._consolidate_vertical_panes_to_tabs()
        self.md_preview.setVisible(checked)
        if hasattr(self, "act_md_preview"):
            self.act_md_preview.setChecked(checked)
        if checked:
            self._apply_markdown_theme()
            self._render_preview()
            self._set_preview_half_window(self.md_preview)
            QTimer.singleShot(0, lambda: self._set_preview_half_window(self.md_preview))
            QTimer.singleShot(40, self._auto_sync_source_to_md)

    def _update_markdown_preview(self) -> None:
        if self.md_preview.isVisible():
            self._render_preview()

    def _render_preview(self) -> None:
        self._current_preview_source = self.current_file
        vbar = self.md_preview.verticalScrollBar()
        saved_scroll = vbar.value()
        prev_guard = getattr(self, "_sync_guard", False)
        self._sync_guard = True
        try:
            text = self.editor.toPlainText()
            ext = self.current_file.suffix.lower() if self.current_file else ".md"
            if ext in (".html", ".htm", ".xhtml"):
                self.md_preview.setHtml(text)
            elif ext == ".svg":
                b64 = base64.b64encode(text.encode("utf-8", errors="replace")).decode("ascii")
                self.md_preview.setHtml(f'<div style="padding:8px;"><img src="data:image/svg+xml;base64,{b64}"/></div>')
            elif ext in (".csv", ".tsv"):
                delim = "\t" if ext == ".tsv" else ","
                rows = list(csv.reader(io.StringIO(text), delimiter=delim))
                trs = "".join(
                    "<tr>" + "".join(f"<td style='padding:4px 8px;border:1px solid #666;'>{html.escape(c)}</td>" for c in r) + "</tr>"
                    for r in rows[:500]
                )
                self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{trs}</table>")
            elif ext == ".json":
                try:
                    pretty = json.dumps(json.loads(text), indent=2)
                except json.JSONDecodeError as exc:
                    pretty = f"JSON Error: {exc}\n\n{text}"
                self.md_preview.setPlainText(pretty)
            elif ext == ".xyz":
                lines = text.splitlines()
                trs = ["<tr><th>#</th><th>Atom</th><th>X</th><th>Y</th><th>Z</th></tr>"]
                for idx, line in enumerate(lines[2:], start=1):
                    parts = line.split()
                    if len(parts) >= 4:
                        trs.append(
                            "<tr>"
                            + "".join(
                                f"<td style='padding:2px 8px;'>{html.escape(v)}</td>"
                                for v in (str(idx), parts[0], parts[1], parts[2], parts[3])
                            )
                            + "</tr>"
                        )
                self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{''.join(trs)}</table>")
            elif ext in (".tex", ".ltx", ".dtx"):
                body = html.escape(text)
                body = re.sub(r"\\section\*?\{([^}]*)\}", r"<h2>\1</h2>", body)
                body = re.sub(r"\\subsection\*?\{([^}]*)\}", r"<h3>\1</h3>", body)
                body = re.sub(r"\\textbf\{([^}]*)\}", r"<b>\1</b>", body)
                body = re.sub(r"\\textit\{([^}]*)\}", r"<i>\1</i>", body)
                body = body.replace("\n\n", "<br><br>")
                self.md_preview.setHtml(body)
            elif ext in (".md", ".markdown", ".rst", ".txt", ".text", ""):
                self.md_preview.setMarkdown(text)
            else:
                self.md_preview.setHtml(
                    f"<pre style='white-space:pre-wrap;font-family:monospace;'>{html.escape(text)}</pre>"
                )
            if hasattr(self.md_preview, "_apply_zoom_font"):
                self.md_preview._apply_zoom_font()
            vbar.setValue(min(saved_scroll, vbar.maximum()))
        finally:
            self._sync_guard = prev_guard

    def _auto_sync_source_to_md(self) -> None:
        if getattr(self, "_sync_guard", False) or self.md_preview.isHidden():
            return
        cur_line = self.editor.textCursor().blockNumber() + 1
        src_lines = self.editor.toPlainText().splitlines()
        ext = self.current_file.suffix.lower() if self.current_file else ".md"
        self._sync_guard = True
        try:
            blk_num = find_preview_block_for_source_line(
                self.md_preview.document(),
                src_lines,
                cur_line,
                ext=ext,
            )
            if hasattr(self.md_preview, "highlight_block"):
                self.md_preview.highlight_block(blk_num)
            if hasattr(self.md_preview, "pos_label"):
                self.md_preview.pos_label.setText(f"Line {cur_line}")
        finally:
            QTimer.singleShot(120, lambda: setattr(self, "_sync_guard", False))

    def _auto_sync_md_to_source(self, from_cursor: bool = False) -> None:
        if getattr(self, "_sync_guard", False) or self.md_preview.isHidden():
            return
        src = getattr(self, "_current_preview_source", None) or self.current_file
        src_text = (
            src.read_text(encoding="utf-8", errors="ignore")
            if (src is not None and src.exists() and (not self.current_file or src.resolve() != self.current_file.resolve()))
            else self.editor.toPlainText()
        )
        ext = src.suffix.lower() if src is not None else ".md"
        doc = self.md_preview.document()
        if from_cursor:
            blk = self.md_preview.textCursor().block()
        else:
            probe_pt = QPoint(12, max(12, self.md_preview.viewport().height() // 3))
            blk = self.md_preview.cursorForPosition(probe_pt).block()

        vbar = self.md_preview.verticalScrollBar()
        if not from_cursor and vbar.maximum() > 0:
            ratio = vbar.value() / float(vbar.maximum())
        else:
            ratio = blk.blockNumber() / float(max(1, doc.blockCount() - 1))

        target_line = find_source_line_for_preview_text(
            src_text,
            blk.text().strip(),
            ratio=ratio,
            ext=ext,
        )
        self._sync_guard = True
        try:
            self.editor.goto_line(target_line)
            if hasattr(self.md_preview, "pos_label"):
                self.md_preview.pos_label.setText(f"Line {target_line}")
        finally:
            QTimer.singleShot(120, lambda: setattr(self, "_sync_guard", False))

    def toggle_markdown_theme(self) -> None:
        self._md_theme = "dark" if self._md_theme == "light" else "light"
        self._apply_markdown_theme()

    def _apply_markdown_theme(self) -> None:
        t = THEMES[self._md_theme]
        if hasattr(self.md_preview, "apply_theme"):
            self.md_preview.apply_theme(
                t,
                light=(self._md_theme == "light"),
                ui_scale=getattr(self, "_ui_scale", 1.0),
            )
        else:
            self.md_preview.setStyleSheet(
                f"QTextBrowser {{ background-color: {t['bg']}; color: {t['fg']}; "
                f"border-left: 1px solid {t['gutter_fg']}; padding: 12px; }}"
            )
