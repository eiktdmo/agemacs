import re
from pathlib import Path

from PyQt6.QtCore import Qt, QRect, QSize, QThread, QTimer, pyqtSignal, QStringListModel
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPainter,
    QPolygon,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QKeyEvent,
    QMouseEvent,
)
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget, QApplication, QCompleter

from keymodes import KeyModesMixin

DROPPABLE_IMAGE_EXTS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".pdf",
    ".eps",
    ".svg",
    ".webp",
    ".bmp",
    ".tif",
    ".tiff",
    ".gif",
}


THEMES = {
    "light": {
        "bg": "#ffffff",
        "fg": "#1e1e1e",
        "gutter_bg": "#f6f8fa",
        "gutter_fg": "#8c959f",
        "gutter_active": "#1f2328",
        "line_hl": "#f3f6fb",
        "sel_bg": "#cfe3ff",
    },
    "dark": {
        "bg": "#1e1e2e",
        "fg": "#cdd6f4",
        "gutter_bg": "#181825",
        "gutter_fg": "#6c7086",
        "gutter_active": "#f5c2e7",
        "line_hl": "#2a2b3d",
        "sel_bg": "#45475a",
    },
    "high_contrast": {
        "bg": "#000000",
        "fg": "#ffffff",
        "gutter_bg": "#0a0a0a",
        "gutter_fg": "#9e9e9e",
        "gutter_active": "#00e5ff",
        "line_hl": "#1a2433",
        "sel_bg": "#005f87",
    },
    "dracula": {
        "bg": "#282a36",
        "fg": "#f8f8f2",
        "gutter_bg": "#21222c",
        "gutter_fg": "#6272a4",
        "gutter_active": "#bd93f9",
        "line_hl": "#343746",
        "sel_bg": "#44475a",
    },
    "nord": {
        "bg": "#2e3440",
        "fg": "#eceff4",
        "gutter_bg": "#272c36",
        "gutter_fg": "#616e88",
        "gutter_active": "#88c0d0",
        "line_hl": "#3b4252",
        "sel_bg": "#434c5e",
    },
    "solarized_dark": {
        "bg": "#002b36",
        "fg": "#eee8d5",
        "gutter_bg": "#073642",
        "gutter_fg": "#586e75",
        "gutter_active": "#2aa198",
        "line_hl": "#073642",
        "sel_bg": "#264f5a",
    },
    "gruvbox_dark": {
        "bg": "#282828",
        "fg": "#ebdbb2",
        "gutter_bg": "#1d2021",
        "gutter_fg": "#7c6f64",
        "gutter_active": "#fabd2f",
        "line_hl": "#3c3836",
        "sel_bg": "#504945",
    },
}


class _GitGutterWorker(QThread):
    """Non-blocking background worker for git diff gutter computation."""

    finished_changes = pyqtSignal(str, dict)

    def __init__(self, file_path: str, parent=None):
        super().__init__(parent)
        self._file_path = file_path

    def run(self) -> None:
        from git_gutter import compute_git_line_changes

        changes = compute_git_line_changes(self._file_path)
        if not self.isInterruptionRequested():
            self.finished_changes.emit(self._file_path, changes)


class LineNumberArea(QWidget):
    """Left-margin widget that renders line numbers for CodeEditor."""

    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self.code_editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.code_editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:
        self.code_editor.line_number_area_paint_event(event)


class CodeEditor(QPlainTextEdit, KeyModesMixin):
    """QPlainTextEdit with line numbers, Dual Mode (Standard/Emacs), and rectangle editing."""

    _shared_rect_buffer: list[str] = []
    _shared_kill_ring: list[str] = []
    _last_clipboard_seen: str = ""

    mode_changed = pyqtSignal(str)
    status_message = pyqtSignal(str, int)
    save_requested = pyqtSignal()
    save_as_requested = pyqtSignal()
    open_requested = pyqtSignal()
    switch_buffer_requested = pyqtSignal()
    kill_buffer_requested = pyqtSignal()
    next_error_requested = pyqtSignal()
    prev_error_requested = pyqtSignal()
    occur_requested = pyqtSignal()
    find_requested = pyqtSignal()
    find_prev_requested = pyqtSignal()
    replace_requested = pyqtSignal()
    goto_line_requested = pyqtSignal()
    split_h_requested = pyqtSignal()
    split_v_requested = pyqtSignal()
    next_pane_requested = pyqtSignal()
    close_other_panes_requested = pyqtSignal()
    close_current_pane_requested = pyqtSignal()
    synctex_forward_requested = pyqtSignal(int, int)
    preview_selection_requested = pyqtSignal()
    wikilink_clicked = pyqtSignal(str)
    image_dropped = pyqtSignal(str)
    goto_definition_requested = pyqtSignal()
    hover_docs_requested = pyqtSignal(int, int, object)
    completion_requested = pyqtSignal(int, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = "emacs"  # "standard", "emacs", or "vim"
        self._mark_pos: int | None = None
        self._kill_ring: list[str] = CodeEditor._shared_kill_ring
        self._kill_ring_idx: int = -1
        self._last_yank_range: tuple[int, int] | None = None
        self._universal_arg: int | None = None
        self._rect_buffer: list[str] = []
        self._prefix_state: str = ""  # "", "C-x", "C-x r", "M-g"
        self._macro_recording: bool = False
        self._macro_events: list[tuple[int, int, str]] = []
        self._vim_macros: dict[str, list[tuple[int, int, str]]] = {}
        self._vim_macro_reg: str = ""
        self._vim_state: str = (
            "NORMAL"  # "NORMAL", "INSERT", "VISUAL", "VISUAL_LINE", "COMMAND"
        )
        self._vim_pending: str = ""  # "", "d", "y", "g"
        self._vim_last_action: str = ""
        self._vim_cmd: str = ""
        self._vim_register: str = ""
        self._vim_reg_is_line: bool = False
        self._theme_name: str = "light"
        self._remote_cursors: dict[str, tuple[int, int]] = {}
        self._multi_cursors: list[QTextCursor] = []
        self._image_paste_handler = None
        self._diff_added_lines: set[int] = set()
        self._diff_removed_before: dict[int, list[str]] = {}
        self._rect_drag_origin: tuple[int, int] | None = None
        self._rect_selection_bounds: tuple[int, int, int, int] | None = None
        self._is_tex: bool = False
        self._is_typst: bool = False
        self._tex_dir: str = ""
        self._lsp_diagnostics: list[dict] = []
        self._lsp_completions: list[str] = []
        self._git_gutter_changes: dict[int, str] = {}
        self._git_gutter_enabled: bool = True
        self._git_gutter_worker: _GitGutterWorker | None = None
        self._git_gutter_timer = QTimer(self)
        self._git_gutter_timer.setSingleShot(True)
        self._git_gutter_timer.setInterval(400)
        self._git_gutter_timer.timeout.connect(self.refresh_git_gutter)
        self._lsp_hover_timer = QTimer(self)
        self._lsp_hover_timer.setSingleShot(True)
        self._lsp_hover_timer.setInterval(450)
        self._lsp_hover_timer.timeout.connect(self._on_lsp_hover_timeout)
        self._pending_lsp_hover: tuple[int, int, QPoint] | None = None
        self._base_tex_commands = [
            "\\section{}",
            "\\subsection{}",
            "\\subsubsection{}",
            "\\textbf{}",
            "\\textit{}",
            "\\emph{}",
            "\\cite{}",
            "\\ref{}",
            "\\label{}",
            "\\frac{}{}",
            "\\sqrt{}",
            "\\begin{equation}",
            "\\begin{align}",
            "\\begin{figure}",
            "\\begin{table}",
            "\\begin{itemize}",
            "\\begin{enumerate}",
            "\\includegraphics{}",
            "\\caption{}",
            "\\usepackage{}",
            "\\maketitle",
            "\\tableofcontents",
        ]
        self._completer = QCompleter(self._base_tex_commands, self)
        self._completer.setWidget(self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.activated.connect(self._insert_completion)

        # Monospace font (prefer IBM Plex Mono, then Hack, then system fixed font)
        font = QFont("IBM Plex Mono", 11)
        if font.family() != "IBM Plex Mono":
            font = QFont("Hack", 11)
        if font.family() not in ("IBM Plex Mono", "Hack"):
            font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
            font.setPointSize(11)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)

        # Line number area
        self.line_number_area = LineNumberArea(self)
        self.blockCountChanged.connect(self.update_line_number_area_width)
        self.updateRequest.connect(self.update_line_number_area)
        self.cursorPositionChanged.connect(self.highlight_current_line)
        self.textChanged.connect(self.schedule_git_gutter_refresh)

        self.update_line_number_area_width(0)
        self.set_theme("light")

        # Live spellcheck hover suggestions
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)
        self._spell_hover_enabled: bool = True
        self._last_hover_span: tuple[int, int, str] | None = None
        self._pending_hover_hit: tuple[int, int, str] | None = None
        self._pending_hover_gpos = None
        self._spell_menu = None
        self._spell_hover_timer = QTimer(self)
        self._spell_hover_timer.setSingleShot(True)
        self._spell_hover_timer.setInterval(320)
        self._spell_hover_timer.timeout.connect(self._on_spell_hover_timeout)

    @property
    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        if mode not in ("standard", "emacs", "vim"):
            raise ValueError(f"Unsupported mode: {mode}")
        self._mode = mode
        self._mark_pos = None
        self._prefix_state = ""
        self._vim_state = "NORMAL"
        self._vim_pending = ""
        self._vim_cmd = ""
        self.mode_changed.emit(mode)
        self._update_cursor_style()
        if mode == "vim":
            self.status_message.emit("Switched to Vim mode (NORMAL)", 2500)
        else:
            self.status_message.emit(f"Switched to {mode.capitalize()} mode", 2500)

    def _update_cursor_style(self) -> None:
        if self._mode == "vim" and self._vim_state in (
            "NORMAL",
            "VISUAL",
            "VISUAL_LINE",
            "VISUAL_BLOCK",
        ):
            w = max(8, self.fontMetrics().horizontalAdvance(" "))
            self.setCursorWidth(w)
        else:
            self.setCursorWidth(2)

    def toggle_mode(self) -> str:
        order = ("standard", "emacs", "vim")
        new_mode = order[(order.index(self._mode) + 1) % len(order)]
        self.set_mode(new_mode)
        return new_mode

    # ------------------------------------------------------------------
    # Line numbers & current line highlight
    # ------------------------------------------------------------------
    def line_number_area_width(self) -> int:
        digits = len(str(max(1, self.blockCount())))
        return 12 + self.fontMetrics().horizontalAdvance("9") * digits

    def update_line_number_area_width(self, _new_block_count: int) -> None:
        self.setViewportMargins(self.line_number_area_width() + 6, 0, 0, 0)

    def update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(
                0, rect.y(), self.line_number_area.width(), rect.height()
            )
        if rect.contains(self.viewport().rect()):
            self.update_line_number_area_width(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_number_area.setGeometry(
            QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height())
        )

    def set_theme(self, theme_name: str) -> None:
        if theme_name not in THEMES:
            return
        self._theme_name = theme_name
        t = THEMES[theme_name]
        self.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {t['bg']}; color: {t['fg']}; "
            f"selection-background-color: {t['sel_bg']}; selection-color: {t['fg']}; border: none; }}"
        )
        self.highlight_current_line()
        self.line_number_area.update()

    def line_number_area_paint_event(self, event) -> None:
        t = THEMES[self._theme_name]
        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), QColor(t["gutter_bg"]))

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = round(
            self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        )
        bottom = top + round(self.blockBoundingRect(block).height())
        line_h = max(8, self.fontMetrics().height())
        gutter_w = self.line_number_area.width()

        current_block = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                ln = block_number + 1
                number = str(ln)
                painter.setPen(
                    QColor(t["gutter_active"])
                    if block_number == current_block
                    else QColor(t["gutter_fg"])
                )
                painter.drawText(
                    0,
                    top,
                    gutter_w - 6,
                    line_h,
                    Qt.AlignmentFlag.AlignRight,
                    number,
                )
                if self._git_gutter_enabled and ln in self._git_gutter_changes:
                    kind = self._git_gutter_changes[ln]
                    gx = max(0, gutter_w - 4)
                    if kind == "added":
                        painter.fillRect(gx, top + 1, 3, max(4, line_h - 2), QColor("#22c55e"))
                    elif kind == "modified":
                        painter.fillRect(gx, top + 1, 3, max(4, line_h - 2), QColor("#3b82f6"))
                    elif kind == "deleted":
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(QColor("#ef4444"))
                        y_bot = top + line_h - 1
                        tri = QPolygon([
                            QPoint(gx, y_bot - 5),
                            QPoint(gx + 3, y_bot - 2),
                            QPoint(gx, y_bot),
                        ])
                        painter.drawPolygon(tri)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            block_number += 1

    def set_git_gutter_changes(self, changes: dict[int, str]) -> None:
        self._git_gutter_changes = dict(changes or {})
        self.line_number_area.update()

    def set_git_gutter_enabled(self, enabled: bool) -> None:
        self._git_gutter_enabled = bool(enabled)
        if not self._git_gutter_enabled:
            self._git_gutter_changes.clear()
            self.line_number_area.update()
        else:
            self.refresh_git_gutter()

    def schedule_git_gutter_refresh(self) -> None:
        if self._git_gutter_enabled and getattr(self, "_file_path", None):
            self._git_gutter_timer.start()

    def refresh_git_gutter(self) -> None:
        fp = getattr(self, "_file_path", None)
        if not self._git_gutter_enabled or not fp:
            self._git_gutter_changes.clear()
            self.line_number_area.update()
            return
        fp_str = str(fp)
        prev = self._git_gutter_worker
        if prev is not None:
            try:
                if prev.isRunning():
                    prev.requestInterruption()
                    prev.wait(100)
            except RuntimeError:
                pass
            self._git_gutter_worker = None
        worker = _GitGutterWorker(fp_str, self)
        worker.finished.connect(worker.deleteLater)
        worker.finished.connect(lambda w=worker: setattr(self, "_git_gutter_worker", None) if self._git_gutter_worker is w else None)
        worker.finished_changes.connect(self._on_git_gutter_ready)
        self._git_gutter_worker = worker
        worker.start()

    def _on_git_gutter_ready(self, file_path: str, changes: dict) -> None:
        cur_fp = getattr(self, "_file_path", None)
        if cur_fp and str(cur_fp) == file_path:
            self.set_git_gutter_changes(changes)

    def set_lsp_diagnostics(self, diagnostics: list[dict]) -> None:
        self._lsp_diagnostics = list(diagnostics or [])
        self.highlight_current_line()

    def clear_lsp_diagnostics(self) -> None:
        if self._lsp_diagnostics:
            self._lsp_diagnostics.clear()
            self.highlight_current_line()

    def _lsp_diagnostic_selections(self) -> list[QTextEdit.ExtraSelection]:
        if not self._lsp_diagnostics:
            return []
        doc = self.document()
        max_pos = max(0, doc.characterCount() - 1)
        out: list[QTextEdit.ExtraSelection] = []
        for d in self._lsp_diagnostics:
            try:
                l0 = max(0, int(d.get("line", 0)))
                c0 = max(0, int(d.get("col", 0)))
                l1 = max(l0, int(d.get("end_line", l0)))
                c1 = max(0, int(d.get("end_col", c0 + 1)))
                sev = int(d.get("severity", 1))
            except (TypeError, ValueError):
                continue
            b0 = doc.findBlockByNumber(l0)
            b1 = doc.findBlockByNumber(l1)
            if not b0.isValid():
                continue
            if not b1.isValid():
                b1 = b0
            start = min(b0.position() + min(c0, len(b0.text())), max_pos)
            end = min(b1.position() + min(c1, len(b1.text())), max_pos)
            if end <= start:
                end = min(start + 1, b0.position() + len(b0.text()), max_pos)
            if end <= start:
                continue
            sel = QTextEdit.ExtraSelection()
            sel.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
            sel.format.setUnderlineColor(QColor("#ef4444" if sev == 1 else "#f59e0b"))
            msg = str(d.get("message", ""))
            if msg:
                sel.format.setToolTip(msg)
            cur = self.textCursor()
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = cur
            out.append(sel)
        return out

    def _diagnostic_at_cursor(self, c: QTextCursor) -> dict | None:
        if not self._lsp_diagnostics:
            return None
        line = c.blockNumber()
        col = c.positionInBlock()
        for d in self._lsp_diagnostics:
            l0 = int(d.get("line", -1))
            l1 = int(d.get("end_line", l0))
            c0 = int(d.get("col", 0))
            c1 = int(d.get("end_col", c0 + 1))
            if l0 <= line <= l1:
                if l0 == l1 and not (c0 <= col <= max(c0 + 1, c1)):
                    continue
                return d
        return None

    def _multi_cursor_selections(self) -> list[QTextEdit.ExtraSelection]:
        if not self._multi_cursors:
            return []
        mc_color = QColor("#264f78") if self._theme_name == "dark" else QColor("#add6ff")
        out: list[QTextEdit.ExtraSelection] = []
        for mc in self._multi_cursors:
            sel = QTextEdit.ExtraSelection()
            sel.cursor = mc
            sel.format.setBackground(mc_color)
            out.append(sel)
        return out

    def _inline_diff_selections(self) -> list[QTextEdit.ExtraSelection]:
        if not self._diff_added_lines and not self._diff_removed_before:
            return []
        add_bg = QColor("#1e3a28") if self._theme_name == "dark" else QColor("#ddf4e4")
        del_bg = QColor("#4a1f24") if self._theme_name == "dark" else QColor("#ffebe9")
        doc = self.document()
        max_blk = max(0, doc.blockCount() - 1)
        out: list[QTextEdit.ExtraSelection] = []
        for ln in sorted(self._diff_added_lines):
            if 0 <= ln <= max_blk:
                blk = doc.findBlockByNumber(ln)
                sel = QTextEdit.ExtraSelection()
                sel.format.setBackground(add_bg)
                sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                sel.cursor = QTextCursor(blk)
                sel.cursor.clearSelection()
                out.append(sel)
        for ln in sorted(self._diff_removed_before):
            if ln in self._diff_added_lines:
                continue
            target_ln = min(ln, max_blk)
            blk = doc.findBlockByNumber(target_ln)
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(del_bg)
            sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.cursor = QTextCursor(blk)
            sel.cursor.clearSelection()
            out.append(sel)
        return out

    def highlight_current_line(self) -> None:
        extra_selections = []
        if not self.isReadOnly():
            t = THEMES[self._theme_name]
            selection = QTextEdit.ExtraSelection()
            selection.format.setBackground(QColor(t["line_hl"]))
            selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            selection.cursor = self.textCursor()
            selection.cursor.clearSelection()
            extra_selections.append(selection)
            extra_selections.extend(self._matching_brace_selections())
            extra_selections.extend(self._remote_cursor_selections())
            extra_selections.extend(self._rect_selections())
            extra_selections.extend(self._comment_selections())
            extra_selections.extend(self._lsp_diagnostic_selections())
            extra_selections.extend(self._multi_cursor_selections())
            extra_selections.extend(self._inline_diff_selections())
        self.setExtraSelections(extra_selections)

    def set_comment_highlights(self, ranges: list[tuple[int, int, int]]) -> None:
        self._comment_ranges = list(ranges)
        self.highlight_current_line()

    def _comment_selections(self) -> list[QTextEdit.ExtraSelection]:
        ranges = getattr(self, "_comment_ranges", None)
        if not ranges:
            return []
        doc = self.document()
        max_pos = max(0, doc.characterCount() - 1)
        out: list[QTextEdit.ExtraSelection] = []
        bg = QColor(255, 215, 0, 55)
        for line, start, end in ranges:
            sel = QTextEdit.ExtraSelection()
            sel.format.setBackground(bg)
            c = self.textCursor()
            if start >= 0 and end > start and start <= max_pos:
                c.setPosition(start)
                c.setPosition(min(end, max_pos), QTextCursor.MoveMode.KeepAnchor)
            else:
                blk = doc.findBlockByLineNumber(max(0, line - 1))
                if not blk.isValid():
                    continue
                c.setPosition(blk.position())
                sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            sel.cursor = c
            out.append(sel)
        return out

    def set_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self._remote_cursors[sender] = (line, col)
        self.highlight_current_line()
        self.viewport().update()

    def clear_remote_cursors(self) -> None:
        self._remote_cursors.clear()
        self.highlight_current_line()
        self.viewport().update()

    def _remote_cursor_color(self, sender: str) -> QColor:
        palette = ("#e06c75", "#61afef", "#98c379", "#c678dd", "#e5c07b", "#56b6c2")
        return QColor(palette[sum(ord(ch) for ch in sender) % len(palette)])

    def _remote_cursor_selections(self) -> list[QTextEdit.ExtraSelection]:
        res: list[QTextEdit.ExtraSelection] = []
        for sender, (line, col) in self._remote_cursors.items():
            block = self.document().findBlockByNumber(max(0, line - 1))
            if not block.isValid():
                continue
            pos = block.position() + min(max(0, col - 1), len(block.text()))
            sel = QTextEdit.ExtraSelection()
            color = self._remote_cursor_color(sender)
            tint = QColor(color)
            tint.setAlpha(45)
            sel.format.setBackground(tint)
            sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
            c = self.textCursor()
            c.setPosition(pos)
            c.clearSelection()
            sel.cursor = c
            res.append(sel)
        return res

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self._remote_cursors:
            return
        painter = QPainter(self.viewport())
        badge_font = QFont(self.font())
        badge_font.setPointSize(max(8, badge_font.pointSize() - 3))
        badge_font.setBold(True)
        painter.setFont(badge_font)
        fm = painter.fontMetrics()
        vp_w = self.viewport().width()
        for sender, (line, col) in list(self._remote_cursors.items()):
            block = self.document().findBlockByNumber(max(0, line - 1))
            if not block.isValid():
                continue
            pos = block.position() + min(max(0, col - 1), len(block.text()))
            c = self.textCursor()
            c.setPosition(pos)
            rect = self.cursorRect(c)
            if rect.bottom() < 0 or rect.top() > self.viewport().height():
                continue
            color = self._remote_cursor_color(sender)
            # Draw 2px vertical cursor bar (always visible, including at end of line)
            painter.fillRect(rect.left(), rect.top(), 2, max(12, rect.height()), color)
            # Draw Overleaf-style floating name badge
            label = sender[:14]
            tw = fm.horizontalAdvance(label) + 8
            th = fm.height() + 2
            bx = max(2, min(rect.left(), vp_w - tw - 2))
            by = rect.top() - th if rect.top() >= th else rect.bottom()
            painter.fillRect(bx, by, tw, th, color)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(bx + 4, by + fm.ascent() + 1, label)

    def _matching_brace_selections(self) -> list[QTextEdit.ExtraSelection]:
        doc = self.document()
        pos = self.textCursor().position()
        pairs = {"(": ")", "[": "]", "{": "}", ")": "(", "]": "[", "}": "{"}
        check_pos = None
        ch = ""
        for p in (pos, pos - 1):
            if 0 <= p < doc.characterCount() - 1:
                c = doc.characterAt(p)
                if c in pairs:
                    check_pos, ch = p, c
                    break
        if check_pos is None:
            return []
        forward = ch in "([{"
        target = pairs[ch]
        step = 1 if forward else -1
        depth = 0
        limit = (
            min(doc.characterCount() - 1, check_pos + 4000)
            if forward
            else max(-1, check_pos - 4000)
        )
        p = check_pos
        while p != limit:
            cur = doc.characterAt(p)
            if cur == ch:
                depth += 1
            elif cur == target:
                depth -= 1
                if depth == 0:
                    res = []
                    for mp in (check_pos, p):
                        sel = QTextEdit.ExtraSelection()
                        sel.format.setBackground(
                            QColor(
                                "#3e4451" if self._theme_name != "light" else "#dbeafe"
                            )
                        )
                        sel.format.setFontWeight(QFont.Weight.Bold)
                        c = self.textCursor()
                        c.setPosition(mp)
                        c.setPosition(mp + 1, QTextCursor.MoveMode.KeepAnchor)
                        sel.cursor = c
                        res.append(sel)
                    return res
            p += step
        return []

    def adjust_font_size(self, delta: int) -> None:
        font = self.font()
        new_size = max(7, min(36, font.pointSize() + delta))
        font.setPointSize(new_size)
        self.set_editor_font(font)
        self.status_message.emit(f"Font size: {new_size}pt", 1500)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = 1 if event.angleDelta().y() > 0 else -1
            self.adjust_font_size(delta)
            event.accept()
            return
        super().wheelEvent(event)

    def set_editor_font(self, font: QFont) -> None:
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.update_line_number_area_width(0)

    # ------------------------------------------------------------------
    # Mouse Column (Rectangle) Selection: Alt + Drag or Ctrl + Alt + Drag
    # ------------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            for url in event.mimeData().urls():
                if (
                    url.isLocalFile()
                    and Path(url.toLocalFile()).suffix.lower() in DROPPABLE_IMAGE_EXTS
                ):
                    event.acceptProposedAction()
                    return
        super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            imgs = [
                url.toLocalFile()
                for url in event.mimeData().urls()
                if url.isLocalFile()
                and Path(url.toLocalFile()).suffix.lower() in DROPPABLE_IMAGE_EXTS
            ]
            if imgs:
                for img_path in imgs:
                    self.image_dropped.emit(img_path)
                event.acceptProposedAction()
                return
        super().dropEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press_pos = event.pos()
        if (
            event.modifiers() & Qt.KeyboardModifier.AltModifier
        ) and event.button() == Qt.MouseButton.LeftButton:
            c = self.cursorForPosition(event.pos())
            self._rect_drag_origin = (c.blockNumber(), c.positionInBlock())
            self._rect_selection_bounds = None
            self.setTextCursor(c)
            event.accept()
            return
        self._rect_drag_origin = None
        self._rect_selection_bounds = None
        if (
            (event.modifiers() & Qt.KeyboardModifier.ControlModifier)
            and not (event.modifiers() & Qt.KeyboardModifier.AltModifier)
            and event.button() == Qt.MouseButton.LeftButton
        ):
            c = self.cursorForPosition(event.pos())
            line_txt = c.block().text()
            col = c.positionInBlock()
            for m in re.finditer(r"!?\[\[([^\]]+)\]\]", line_txt):
                if m.start() <= col <= m.end():
                    self.wikilink_clicked.emit(m.group(1).strip())
                    event.accept()
                    return
        super().mousePressEvent(event)

    def _misspelled_at_cursor(self, c: QTextCursor) -> tuple[int, int, str] | None:
        hl = getattr(self, "highlighter", None)
        if hl is not None and not getattr(hl, "spellcheck_enabled", True):
            return None
        from highlighter import find_misspelled_spans

        blk = c.block()
        if not blk.isValid():
            return None
        col = c.positionInBlock()
        for s, e, word in find_misspelled_spans(blk.text()):
            if s <= col <= e:
                return (blk.position() + s, blk.position() + e, word)
        return None

    def _replace_span(self, abs_start: int, abs_end: int, replacement: str) -> None:
        c = self.textCursor()
        c.beginEditBlock()
        c.setPosition(abs_start)
        c.setPosition(abs_end, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(replacement)
        c.endEditBlock()
        self.setTextCursor(c)

    def _rehighlight_all(self) -> None:
        win = self.window()
        panes = getattr(win, "panes", [self])
        for ed in panes:
            hl = getattr(ed, "highlighter", None)
            if hl is not None:
                hl.rehighlight()

    def _populate_spell_menu(
        self, menu, abs_start: int, abs_end: int, word: str
    ) -> None:
        from highlighter import SPELL_CHECKER

        suggestions = SPELL_CHECKER.suggest(word, limit=6)
        if suggestions:
            for sug in suggestions:
                act = menu.addAction(f"✓  {sug}")
                act.triggered.connect(
                    lambda _c=False, r=sug: self._replace_span(abs_start, abs_end, r)
                )
        else:
            act_none = menu.addAction(f"No suggestions for '{word}'")
            act_none.setEnabled(False)
        menu.addSeparator()
        act_add = menu.addAction(f"Add '{word}' to Dictionary")
        act_add.triggered.connect(
            lambda _c=False: (SPELL_CHECKER.add_word(word), self._rehighlight_all())
        )
        act_ign = menu.addAction(f"Ignore '{word}'")
        act_ign.triggered.connect(
            lambda _c=False: (SPELL_CHECKER.ignore_word(word), self._rehighlight_all())
        )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._rect_drag_origin is not None:
            c = self.cursorForPosition(event.pos())
            r1, c1 = self._rect_drag_origin
            r2, c2 = c.blockNumber(), c.positionInBlock()
            self._rect_selection_bounds = (
                min(r1, r2),
                max(r1, r2),
                min(c1, c2),
                max(c1, c2),
            )
            self._highlight_rectangle(self._rect_selection_bounds)
            event.accept()
            return
        if event.buttons() == Qt.MouseButton.NoButton:
            c_pos = self.cursorForPosition(event.pos())
            diag = self._diagnostic_at_cursor(c_pos)
            if diag is not None:
                from PyQt6.QtWidgets import QToolTip
                msg = str(diag.get("message", "")).strip()
                src = str(diag.get("source", "")).strip()
                prefix = f"[{src}] " if src else ""
                if msg:
                    QToolTip.showText(event.globalPosition().toPoint(), prefix + msg, self)
            if self._spell_hover_enabled:
                hit = self._misspelled_at_cursor(c_pos)
                if hit is not None:
                    if hit != self._last_hover_span:
                        self._pending_hover_hit = hit
                        self._pending_hover_gpos = event.globalPosition().toPoint()
                        self._spell_hover_timer.start()
                    self._lsp_hover_timer.stop()
                else:
                    self._spell_hover_timer.stop()
                    self._pending_hover_hit = None
                    self._last_hover_span = None
                    if getattr(self, "_file_path", None) and diag is None:
                        self._pending_lsp_hover = (
                            c_pos.blockNumber(),
                            c_pos.positionInBlock(),
                            event.globalPosition().toPoint(),
                        )
                        self._lsp_hover_timer.start()
            elif getattr(self, "_file_path", None) and diag is None:
                self._pending_lsp_hover = (
                    c_pos.blockNumber(),
                    c_pos.positionInBlock(),
                    event.globalPosition().toPoint(),
                )
                self._lsp_hover_timer.start()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._spell_hover_timer.stop()
        self._lsp_hover_timer.stop()
        self._pending_hover_hit = None
        self._pending_lsp_hover = None
        self._last_hover_span = None
        super().leaveEvent(event)

    def _on_lsp_hover_timeout(self) -> None:
        if self._pending_lsp_hover is None:
            return
        ln, col, gpos = self._pending_lsp_hover
        self.hover_docs_requested.emit(ln, col, gpos)

    def _on_spell_hover_timeout(self) -> None:
        if not self._spell_hover_enabled or self._pending_hover_hit is None:
            return
        if self._spell_menu is not None and self._spell_menu.isVisible():
            return
        hit = self._pending_hover_hit
        gpos = self._pending_hover_gpos
        if gpos is None:
            return
        vpos = self.viewport().mapFromGlobal(gpos)
        if not self.viewport().rect().contains(vpos):
            return
        cur_hit = self._misspelled_at_cursor(self.cursorForPosition(vpos))
        if cur_hit != hit:
            return
        from PyQt6.QtWidgets import QToolTip
        from highlighter import SPELL_CHECKER

        word = hit[2]
        suggs = SPELL_CHECKER.suggest(word, limit=4)
        hint = f"Suggestions: {', '.join(suggs)}" if suggs else "No suggestions"
        self._last_hover_span = hit
        QToolTip.showText(
            gpos, f"Misspelled '{word}' — {hint} (Right-click to fix)", self
        )

    def build_context_menu(self, pos):
        """Build an intuitively ordered context menu: Spellcheck -> Standard Edit -> Contextual Tools."""
        from PyQt6.QtWidgets import QMenu

        menu = QMenu(self)

        # 1. Immediate fix: Spellcheck suggestions (if cursor is on a misspelled word)
        cur_pos = self.cursorForPosition(pos)
        hit = self._misspelled_at_cursor(cur_pos)
        if hit is not None:
            self._populate_spell_menu(menu, *hit)
            menu.addSeparator()

        # 2. Standard editing actions (Undo/Redo | Cut/Copy/Paste/Delete | Select All)
        std_menu = self.createStandardContextMenu()
        for act in std_menu.actions():
            menu.addAction(act)

        # 3. Contextual Document & Chemistry actions (separated cleanly at the bottom)
        win = self.window()
        has_sel = self.textCursor().hasSelection()
        contextual_added = False

        def _ensure_sep() -> None:
            nonlocal contextual_added
            if not contextual_added:
                menu.addSeparator()
                contextual_added = True

        if has_sel:
            _ensure_sep()
            act_cmt = menu.addAction("Toggle Comment")
            act_cmt.triggered.connect(self.toggle_comment)
            if self._is_tex or "$" in self.textCursor().selectedText():
                act_prev = menu.addAction("Preview Selection (LaTeX)")
                act_prev.triggered.connect(self.preview_selection_requested.emit)
            if hasattr(win, "send_selection_to_agymolden"):
                act_mold = menu.addAction("Send Selection to AgyMolden")
                act_mold.triggered.connect(win.send_selection_to_agymolden)

        if getattr(self, "_file_path", None):
            _ensure_sep()
            act_def = menu.addAction("Go to Definition (Alt+.)")
            act_def.triggered.connect(
                lambda: (self.setTextCursor(cur_pos), self.goto_definition_requested.emit())
            )
            act_hover = menu.addAction("Show Hover Documentation")
            act_hover.triggered.connect(
                lambda: self.hover_docs_requested.emit(
                    cur_pos.blockNumber(),
                    cur_pos.positionInBlock(),
                    self.viewport().mapToGlobal(pos),
                )
            )

        if self._is_tex:
            _ensure_sep()
            act_sync = menu.addAction("Jump to PDF Page (SyncTeX)")
            act_sync.triggered.connect(
                lambda: self.synctex_forward_requested.emit(
                    cur_pos.blockNumber() + 1, cur_pos.positionInBlock() + 1
                )
            )
            blk_txt = cur_pos.block().text()
            if (
                "\\begin{" in blk_txt
                or "\\section" in blk_txt
                or "\\subsection" in blk_txt
            ):
                act_fold = menu.addAction("Fold / Unfold Block")
                act_fold.triggered.connect(self.toggle_fold_current_block)
        elif hasattr(win, "open_in_agymolden"):
            cur_f = getattr(win, "current_file", None)
            if cur_f and cur_f.suffix.lower() in (
                ".xyz",
                ".inp",
                ".gjf",
                ".com",
                ".out",
                ".log",
                ".pdb",
                ".cif",
                ".mol",
                ".mol2",
                ".sdf",
                ".molden",
            ):
                _ensure_sep()
                act_open_m = menu.addAction("Open in AgyMolden")
                act_open_m.triggered.connect(win.open_in_agymolden)

        win = self.window()
        if hasattr(win, "add_comment_at_cursor"):
            menu.addSeparator()
            act_comment = menu.addAction("Add Comment at Line...")

            def _add_comment_here() -> None:
                if not self.textCursor().hasSelection():
                    self.setTextCursor(self.cursorForPosition(pos))
                win.add_comment_at_cursor()

            act_comment.triggered.connect(_add_comment_here)
            if hasattr(win, "toggle_comments_panel"):
                act_toggle_comments = menu.addAction("Toggle Comments Panel")
                act_toggle_comments.triggered.connect(win.toggle_comments_panel)
        if self._is_tex and hasattr(win, "tex_compile_current_region"):
            if self.textCursor().hasSelection() and hasattr(
                win, "tex_compile_selection"
            ):
                act_comp_sel = menu.addAction("📄 Compile Selected Region")
                act_comp_sel.triggered.connect(win.tex_compile_selection)
            act_comp_sec = menu.addAction("📄 Compile Current Section")
            act_comp_sec.triggered.connect(win.tex_compile_current_region)
        if self.textCursor().hasSelection():
            if hasattr(win, "grammar_check_languagetool"):
                act_gram_sel = menu.addAction(
                    "Check Grammar on Selection (LanguageTool)"
                )
                act_gram_sel.triggered.connect(
                    lambda: win.grammar_check_languagetool(selection_only=True)
                )
            if hasattr(win, "grammar_check_proselint"):
                act_prose_sel = menu.addAction("Check Prose on Selection (proselint)")
                act_prose_sel.triggered.connect(
                    lambda: win.grammar_check_proselint(selection_only=True)
                )
        return menu

    def contextMenuEvent(self, event) -> None:
        menu = self.build_context_menu(event.pos())
        menu.exec(event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        super().mouseDoubleClickEvent(event)
        if self._is_tex:
            c = self.cursorForPosition(event.pos())
            self.synctex_forward_requested.emit(
                c.blockNumber() + 1, c.positionInBlock() + 1
            )

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if (
            self._rect_drag_origin is not None
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._rect_drag_origin = None
            if self._rect_selection_bounds is not None:
                r1, r2, c1, c2 = self._rect_selection_bounds
                b1 = self.document().findBlockByNumber(r1)
                b2 = self.document().findBlockByNumber(r2)
                if b1.isValid() and b2.isValid():
                    self._mark_pos = b1.position() + min(c1, len(b1.text()))
                    cur = self.textCursor()
                    cur.setPosition(b2.position() + min(c2, len(b2.text())))
                    self.setTextCursor(cur)
                self.status_message.emit(
                    "Column selected (Ctrl+C / C-x r M-w to copy, Ctrl+Shift+V / C-x r y to paste)",
                    3000,
                )
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.NoModifier
            and not self.textCursor().hasSelection()
        ):
            press_pos = getattr(self, "_press_pos", event.pos())
            if (event.pos() - press_pos).manhattanLength() <= 6:
                hit = self._misspelled_at_cursor(self.cursorForPosition(event.pos()))
                if hit is not None:
                    from PyQt6.QtWidgets import QMenu

                    menu = QMenu(self)
                    self._populate_spell_menu(menu, *hit)
                    menu.popup(event.globalPosition().toPoint())

    def _rect_selections(self) -> list[QTextEdit.ExtraSelection]:
        if self._rect_selection_bounds is None:
            return []
        r1, r2, c1, c2 = self._rect_selection_bounds
        t = THEMES[self._theme_name]
        extra: list[QTextEdit.ExtraSelection] = []
        for line_idx in range(r1, r2 + 1):
            block = self.document().findBlockByNumber(line_idx)
            if not block.isValid():
                continue
            text_len = len(block.text())
            s_col = min(c1, text_len)
            e_col = min(c2, text_len)
            if s_col < e_col:
                sel = QTextEdit.ExtraSelection()
                sel.format.setBackground(QColor(t["sel_bg"]))
                cur = QTextCursor(block)
                cur.setPosition(block.position() + s_col)
                cur.setPosition(
                    block.position() + e_col, QTextCursor.MoveMode.KeepAnchor
                )
                sel.cursor = cur
                extra.append(sel)
        return extra

    def _highlight_rectangle(self, bounds: tuple[int, int, int, int]) -> None:
        self._rect_selection_bounds = bounds
        self.highlight_current_line()

    def flash_line(self, line_number: int, duration_ms: int = 2500) -> None:
        """Temporarily highlight line_number for duration_ms so jumps are clearly visible."""
        from PyQt6.QtCore import QTimer
        from PyQt6.QtGui import QColor, QTextFormat
        from PyQt6.QtWidgets import QTextEdit

        block = self.document().findBlockByNumber(line_number - 1)
        if not block.isValid():
            return
        flash_color = QColor(255, 200, 60, 85)
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(flash_color)
        sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        sel.cursor = QTextCursor(block)
        sel.cursor.clearSelection()
        existing = [
            s
            for s in self.extraSelections()
            if s.format.background().color() != flash_color
        ]
        self.setExtraSelections(existing + [sel])
        timer = getattr(self, "_flash_timer", None)
        if timer is None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(self._clear_flash_line)
            self._flash_timer = timer
        timer.start(min(duration_ms, 1800))

    def _clear_flash_line(self) -> None:
        from PyQt6.QtGui import QColor

        flash_color = QColor(255, 200, 60, 85)
        self.setExtraSelections(
            [
                s
                for s in self.extraSelections()
                if s.format.background().color() != flash_color
            ]
        )

    def goto_line(self, line_number: int, flash: bool = True) -> None:
        """Move cursor to 1-based line_number and briefly highlight it."""
        if line_number < 1:
            return
        block = self.document().findBlockByNumber(line_number - 1)
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.centerCursor()
            if flash:
                self.flash_line(line_number)

    def toggle_fold_current_block(self) -> bool:
        """Fold or unfold the LaTeX \\begin{env}...\\end{env} or \\section{...} block at cursor."""
        import re as _re

        blk = self.textCursor().block()
        if not blk.isValid():
            return False
        txt = blk.text()
        m_env = _re.search(r"\\begin\{([^}]+)\}", txt)
        m_sec = _re.search(r"\\(section|subsection|subsubsection)\*?\{", txt)
        if not m_env and not m_sec:
            return False

        targets: list = []
        cur = blk.next()
        if m_env:
            env = m_env.group(1)
            depth = 1
            while cur.isValid():
                t = cur.text()
                depth += len(_re.findall(rf"\\begin\{{{_re.escape(env)}\}}", t))
                depth -= len(_re.findall(rf"\\end\{{{_re.escape(env)}\}}", t))
                targets.append(cur)
                if depth <= 0:
                    break
                cur = cur.next()
        else:
            lvl_map = {"section": 1, "subsection": 2, "subsubsection": 3}
            my_lvl = lvl_map[m_sec.group(1)]
            while cur.isValid():
                t = cur.text()
                ms = _re.search(r"\\(section|subsection|subsubsection)\*?\{", t)
                if ms and lvl_map[ms.group(1)] <= my_lvl:
                    break
                if "\\end{document}" in t:
                    break
                targets.append(cur)
                cur = cur.next()

        if not targets:
            return False
        fold = targets[0].isVisible()
        for b in targets:
            b.setVisible(not fold)
        self.document().markContentsDirty(
            blk.position(), max(1, targets[-1].position() - blk.position())
        )
        self.viewport().update()
        self.line_number_area.update()
        self.status_message.emit("Folded block" if fold else "Unfolded block", 1500)
        return True

    # ------------------------------------------------------------------
    # Keybinding handling
    # ------------------------------------------------------------------
    def _insert_completion(self, completion: str) -> None:
        c = self.textCursor()
        prefix = self._completer.completionPrefix()
        if prefix:
            c.movePosition(
                QTextCursor.MoveOperation.Left,
                QTextCursor.MoveMode.KeepAnchor,
                len(prefix),
            )
        c.insertText(completion)
        self.setTextCursor(c)

    def _handle_tex_env_autoclose(self, event: QKeyEvent) -> bool:
        """Auto-close LaTeX \\begin{env} when pressing Enter at end of line."""
        if event.key() not in (Qt.Key.Key_Return, Qt.Key.Key_Enter) or (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            return False
        c = self.textCursor()
        line_text = c.block().text()
        m_env = re.match(
            r"^[ \t]*\\begin\{([A-Za-z0-9_*]+)\}(?:\[[^\]]*\])?(?:\{[^}]*\})?[ \t]*$",
            line_text,
        )
        if not m_env or c.positionInBlock() < len(line_text.rstrip()):
            return False
        env = m_env.group(1)
        if env == "document":
            return False
        full_after = self.toPlainText()[c.position() :]
        if full_after.count(f"\\begin{{{env}}}") < full_after.count(f"\\end{{{env}}}"):
            return False
        indent = line_text[: len(line_text) - len(line_text.lstrip(" \t"))]
        c.beginEditBlock()
        c.insertText(f"\n{indent}    \n{indent}\\end{{{env}}}")
        c.movePosition(QTextCursor.MoveOperation.Up)
        c.movePosition(QTextCursor.MoveOperation.EndOfLine)
        c.endEditBlock()
        self.setTextCursor(c)
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._completer.popup().isVisible():
            if event.key() in (
                Qt.Key.Key_Enter,
                Qt.Key.Key_Return,
                Qt.Key.Key_Escape,
                Qt.Key.Key_Tab,
            ):
                event.ignore()
                return

        if self._multi_cursors:
            if event.key() == Qt.Key.Key_Escape:
                self.clear_multi_cursors()
                return
            if not (
                event.modifiers()
                & (
                    Qt.KeyboardModifier.ControlModifier
                    | Qt.KeyboardModifier.AltModifier
                    | Qt.KeyboardModifier.MetaModifier
                )
            ):
                if event.key() == Qt.Key.Key_Backspace:
                    self._apply_multi_cursor_edit("backspace")
                    return
                if event.key() == Qt.Key.Key_Delete:
                    self._apply_multi_cursor_edit("delete")
                    return
                if event.text() and (
                    event.text().isprintable()
                    or event.key()
                    in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab)
                ):
                    txt = (
                        "\n"
                        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                        else event.text()
                    )
                    self._apply_multi_cursor_edit("insert", txt)
                    return

        if self._macro_recording and not self._is_macro_control_key(event):
            self._macro_events.append(
                (event.key(), int(event.modifiers().value), event.text())
            )

        if self._mode == "standard":
            mods = event.modifiers()
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            if ctrl and not shift and event.key() == Qt.Key.Key_W:
                self.close_current_pane_requested.emit()
                return
            if ctrl and event.key() == Qt.Key.Key_Slash:
                self.toggle_comment()
                return
            if (
                ctrl
                and event.key() == Qt.Key.Key_C
                and self._rect_selection_bounds is not None
            ):
                self._copy_rectangle()
                return
            if (
                ctrl
                and event.key() == Qt.Key.Key_X
                and self._rect_selection_bounds is not None
            ):
                self._kill_rectangle()
                return
            if ctrl and shift and event.key() == Qt.Key.Key_V:
                self._yank_rectangle()
                return
            if self._handle_tex_env_autoclose(event):
                return
            super().keyPressEvent(event)
            self._handle_tex_assist(event)
            return
        if self._mode == "vim":
            handled = self._handle_vim_key(event)
            self._update_cursor_style()
            if handled:
                return
            if self._vim_state == "INSERT" and self._handle_tex_env_autoclose(event):
                return
            super().keyPressEvent(event)
            if self._vim_state == "INSERT":
                self._handle_tex_assist(event)
            return

        if self._handle_emacs_key(event):
            return
        if self._handle_auto_pair(event):
            return
        if self._handle_tex_env_autoclose(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            event.modifiers() & Qt.KeyboardModifier.ControlModifier
        ):
            c = self.textCursor()
            line_text = c.block().text()
            indent = line_text[: len(line_text) - len(line_text.lstrip(" \t"))]
            super().keyPressEvent(event)
            if indent:
                self.textCursor().insertText(indent)
            self._handle_tex_assist(event)
            return
        super().keyPressEvent(event)
        self._handle_tex_assist(event)

    def _handle_auto_pair(self, event: QKeyEvent) -> bool:
        pairs = {"{": "}", "[": "]", "(": ")", "$": "$"}
        ch = event.text()
        if ch in pairs and not (
            event.modifiers()
            & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        ):
            c = self.textCursor()
            if not c.hasSelection():
                c.insertText(ch + pairs[ch])
                c.movePosition(QTextCursor.MoveOperation.Left)
                self.setTextCursor(c)
                return True
        return False

    def set_lsp_completions(self, items: list[dict | str]) -> None:
        """Store LSP completion items and show popup if relevant."""
        labels: list[str] = []
        seen: set[str] = set()
        for it in items or []:
            val = str(it.get("insertText") or it.get("label") or "") if isinstance(it, dict) else str(it)
            if val and val not in seen:
                seen.add(val)
                labels.append(val)
        self._lsp_completions = labels
        if not labels:
            return
        c = self.textCursor()
        line = c.block().text()[: c.positionInBlock()]
        m = re.search(r"([A-Za-z0-9_\\@:-]+)$", line)
        prefix = m.group(1) if m else ""
        if prefix.startswith("@"):
            prefix = prefix[1:]
        merged = list(labels)
        if self._is_tex or self._is_typst:
            for k in self._collect_bib_keys():
                if k not in seen:
                    seen.add(k)
                    merged.append(k)
        self._completer.setModel(QStringListModel(merged))
        self._completer.setCompletionPrefix(prefix)
        cr = self.cursorRect()
        cr.setWidth(260)
        self._completer.complete(cr)

    def _collect_bib_keys(self, query: str = "") -> list[str]:
        """Collect citation keys from workspace .bib files using bib_pandoc_tools."""
        if not self._tex_dir:
            return []
        import os as _os
        import time as _time
        from bib_pandoc_tools import BibEntry, lookup_citations, parse_bib_file

        if not hasattr(self, "_tex_index_cache"):
            self._tex_index_cache: dict[tuple[str, str], tuple[float, list]] = {}
        now = _time.monotonic()
        cached_walk = getattr(self, "_bib_files_cache", None)
        dir_str = str(self._tex_dir)
        if cached_walk is not None and cached_walk[0] == dir_str and (now - cached_walk[1]) < 5.0:
            bib_paths = cached_walk[2]
        else:
            skip_dirs = {".git", ".venv", "venv", "__pycache__", "node_modules"}
            bib_paths = []
            for root, dirs, files in _os.walk(self._tex_dir):
                dirs[:] = [d for d in dirs if d not in skip_dirs]
                for fname in sorted(files):
                    if fname.endswith(".bib"):
                        bib_paths.append(Path(root) / fname)
            self._bib_files_cache = (dir_str, now, bib_paths)
        entries: list[BibEntry] = []
        for p in bib_paths:
            try:
                mtime = p.stat().st_mtime
                cache_k = (str(p), "bib")
                cached = self._tex_index_cache.get(cache_k)
                if cached and cached[0] == mtime:
                    entries.extend(cached[1])
                else:
                    parsed = parse_bib_file(p)
                    if not parsed:
                        raw_keys = re.findall(
                            r"@\w+\{([^,\s]+)",
                            p.read_text(encoding="utf-8", errors="ignore"),
                        )
                        parsed = [BibEntry(entry_type="misc", key=k) for k in raw_keys]
                    self._tex_index_cache[cache_k] = (mtime, parsed)
                    entries.extend(parsed)
            except (OSError, UnicodeDecodeError):
                pass
        if not entries:
            return []
        matched = lookup_citations(entries, query, limit=100) if query else entries
        seen: set[str] = set()
        out: list[str] = []
        for e in matched:
            if e.key and e.key not in seen:
                seen.add(e.key)
                out.append(e.key)
        return out

    def _handle_tex_assist(self, event: QKeyEvent) -> None:
        c = self.textCursor()
        line = c.block().text()[: c.positionInBlock()]

        # Typst @citation completion (offline .bib + LSP completions)
        if self._is_typst:
            m_typ_cite = re.search(r"@([A-Za-z0-9_:-]*)$", line)
            if m_typ_cite:
                prefix = m_typ_cite.group(1)
                keys = self._collect_bib_keys(prefix)
                merged = list(keys)
                for lc in self._lsp_completions:
                    if lc not in merged:
                        merged.append(lc)
                if merged:
                    self._completer.setModel(QStringListModel(merged))
                    self._completer.setCompletionPrefix(prefix)
                    cr = self.cursorRect()
                    cr.setWidth(240)
                    self._completer.complete(cr)
                    return
            if event.text() and (event.text().isalnum() or event.text() in ("#", ".", "@")):
                self.completion_requested.emit(c.blockNumber(), c.positionInBlock())
            elif not event.text().isalnum():
                self._completer.popup().hide()
            return

        if not self._is_tex:
            if getattr(self, "_file_path", None) and event.text() and (
                event.text().isalnum() or event.text() in (".", "_")
            ):
                m_id = re.search(r"([A-Za-z_][A-Za-z0-9_]{1,})$", line)
                if m_id or event.text() == ".":
                    self.completion_requested.emit(c.blockNumber(), c.positionInBlock())
            elif not (event.text() and (event.text().isalnum() or event.text() == "_")):
                if self._completer.popup().isVisible():
                    self._completer.popup().hide()
            return

        # LaTeX \cite{...} and \ref{...} smart autocomplete
        import os as _os
        from pathlib import Path as _Path

        _skip_dirs = {".git", ".venv", "venv", "__pycache__", "node_modules"}
        cite_m = re.search(
            r"\\(?:cite[pt]?|parencite|textcite|autocite|footcite|fullcite)\*?(?:\[[^\]]*\])*\{([^}]*)$",
            line,
        )
        if cite_m and self._tex_dir:
            if getattr(self, "_file_path", None):
                self.completion_requested.emit(c.blockNumber(), c.positionInBlock())
            prefix = cite_m.group(1).split(",")[-1].lstrip()
            keys = self._collect_bib_keys(prefix)
            if not keys:
                keys = self._collect_bib_keys("")
            for lc in self._lsp_completions:
                if lc not in keys:
                    keys.append(lc)
            if keys:
                self._completer.setModel(QStringListModel(keys))
                self._completer.setCompletionPrefix(prefix)
                cr = self.cursorRect()
                cr.setWidth(240)
                self._completer.complete(cr)
                return

        ref_m = re.search(
            r"\\(?:[Cc]?ref|eqref|pageref|autoref|vref)\*?\{([^}]*)$", line
        )
        if ref_m:
            if getattr(self, "_file_path", None):
                self.completion_requested.emit(c.blockNumber(), c.positionInBlock())
            if not hasattr(self, "_tex_index_cache"):
                self._tex_index_cache = {}
            all_labels: set[str] = set(
                re.findall(r"\\label\{([^}]+)\}", self.toPlainText())
            )
            if self._tex_dir:
                for root, dirs, files in _os.walk(self._tex_dir):
                    dirs[:] = [d for d in dirs if d not in _skip_dirs]
                    for fname in files:
                        if fname.endswith(".tex"):
                            p = _Path(root) / fname
                            try:
                                mtime = p.stat().st_mtime
                                cache_k = (str(p), "tex")
                                cached = self._tex_index_cache.get(cache_k)
                                if cached and cached[0] == mtime:
                                    all_labels.update(cached[1])
                                else:
                                    found = re.findall(
                                        r"\\label\{([^}]+)\}",
                                        p.read_text(encoding="utf-8", errors="ignore"),
                                    )
                                    self._tex_index_cache[cache_k] = (mtime, found)
                                    all_labels.update(found)
                            except OSError:
                                pass
            labels = sorted(all_labels)
            if labels:
                self._completer.setModel(QStringListModel(labels))
                self._completer.setCompletionPrefix(ref_m.group(1))
                cr = self.cursorRect()
                cr.setWidth(240)
                self._completer.complete(cr)
                return

        idx = line.rfind("\\")
        if idx != -1 and " " not in line[idx:] and len(line) - idx >= 2:
            if getattr(self, "_file_path", None):
                self.completion_requested.emit(c.blockNumber(), c.positionInBlock())
            cmds = list(self._base_tex_commands)
            if "mhchem" in self.toPlainText():
                cmds.extend(["\\ce{}", "\\pu{}", "\\cee{}"])
            for lc in self._lsp_completions:
                if lc not in cmds:
                    cmds.append(lc)
            self._completer.setModel(QStringListModel(cmds))
            prefix = line[idx:]
            self._completer.setCompletionPrefix(prefix)
            cr = self.cursorRect()
            cr.setWidth(220)
            self._completer.complete(cr)
        else:
            self._completer.popup().hide()

    def _is_macro_control_key(self, event: QKeyEvent) -> bool:
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if self._mode == "emacs":
            return (
                self._prefix_state == "C-x"
                and event.key()
                in (Qt.Key.Key_ParenLeft, Qt.Key.Key_ParenRight, Qt.Key.Key_E)
            ) or (ctrl and event.key() == Qt.Key.Key_X)
        if self._mode == "vim":
            return event.text() == "q" and self._vim_state == "NORMAL"
        return False

    def _replay_macro(self, events: list[tuple[int, int, str]]) -> None:
        if not events:
            self.status_message.emit("Macro is empty", 2000)
            return
        was_recording = self._macro_recording
        self._macro_recording = False
        try:
            for k, mods_val, txt in events:
                ev = QKeyEvent(
                    QKeyEvent.Type.KeyPress, k, Qt.KeyboardModifier(mods_val), txt
                )
                self.keyPressEvent(ev)
        finally:
            self._macro_recording = was_recording

    def clear_multi_cursors(self) -> None:
        """Clear all secondary multi-cursors and their highlights."""
        if not self._multi_cursors:
            return
        self._multi_cursors.clear()
        self._refresh_multi_cursor_highlights()

    def _refresh_multi_cursor_highlights(self) -> None:
        self.highlight_current_line()

    def select_next_occurrence(self) -> bool:
        """Select word under cursor, or add the next occurrence as a multi-cursor."""
        cur = self.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.SelectionType.WordUnderCursor)
            self.setTextCursor(cur)
            return cur.hasSelection()
        needle = cur.selectedText()
        if not needle:
            return False
        doc = self.document()
        last = self._multi_cursors[-1] if self._multi_cursors else cur
        nxt = doc.find(
            needle, last.selectionEnd(), QTextDocument.FindFlag.FindCaseSensitively
        )
        if nxt.isNull():
            nxt = doc.find(needle, 0, QTextDocument.FindFlag.FindCaseSensitively)
        if nxt.isNull():
            return False
        seen = {(cur.selectionStart(), cur.selectionEnd())} | {
            (c.selectionStart(), c.selectionEnd()) for c in self._multi_cursors
        }
        if (nxt.selectionStart(), nxt.selectionEnd()) in seen:
            return False
        self._multi_cursors.append(nxt)
        self._refresh_multi_cursor_highlights()
        return True

    def insertFromMimeData(self, source) -> None:
        if (
            source.hasImage()
            and not source.hasText()
            and callable(self._image_paste_handler)
        ):
            self._image_paste_handler()
            return
        super().insertFromMimeData(source)

    def _apply_multi_cursor_edit(self, op: str, text: str = "") -> None:
        all_cursors = [self.textCursor(), *self._multi_cursors]
        all_cursors.sort(key=lambda c: c.selectionStart(), reverse=True)
        primary = self.textCursor()
        primary.beginEditBlock()
        try:
            for c in all_cursors:
                if op == "insert":
                    c.insertText(text)
                elif op == "backspace":
                    if c.hasSelection():
                        c.removeSelectedText()
                    else:
                        c.deletePreviousChar()
                elif op == "delete":
                    if c.hasSelection():
                        c.removeSelectedText()
                    else:
                        c.deleteChar()
        finally:
            primary.endEditBlock()
        self._refresh_multi_cursor_highlights()

    def show_inline_diff(self, old_text: str, new_text: str) -> tuple[int, int]:
        """Highlight added/changed and deletion-adjacent lines in the editor."""
        from collab_pr import compute_line_diff_marks

        added, removed = compute_line_diff_marks(old_text, new_text)
        self._diff_added_lines = added
        self._diff_removed_before = removed
        self._refresh_diff_highlights()
        return len(added), sum(len(v) for v in removed.values())

    def clear_inline_diff(self) -> None:
        """Clear all inline diff highlights."""
        self._diff_added_lines.clear()
        self._diff_removed_before.clear()
        self._refresh_diff_highlights()

    def _refresh_diff_highlights(self) -> None:
        self.highlight_current_line()
