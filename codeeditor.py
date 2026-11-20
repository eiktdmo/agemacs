from PyQt6.QtCore import Qt, QRect, QSize, QTimer, pyqtSignal, QStringListModel
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPainter, QTextCursor, QTextFormat, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import QPlainTextEdit, QTextEdit, QWidget, QApplication, QCompleter


THEMES = {
    "light": {
        "bg": "#ffffff",
        "fg": "#1e1e1e",
        "gutter_bg": "#f0f0f0",
        "gutter_fg": "#888888",
        "gutter_active": "#222222",
        "line_hl": "#f5f7ff",
        "sel_bg": "#cce0ff",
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


class LineNumberArea(QWidget):
    """Left-margin widget that renders line numbers for CodeEditor."""

    def __init__(self, editor: "CodeEditor"):
        super().__init__(editor)
        self.code_editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.code_editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:
        self.code_editor.line_number_area_paint_event(event)


class CodeEditor(QPlainTextEdit):
    """QPlainTextEdit with line numbers, Dual Mode (Standard/Emacs), and rectangle editing."""

    _shared_rect_buffer: list[str] = []

    mode_changed = pyqtSignal(str)
    status_message = pyqtSignal(str, int)
    save_requested = pyqtSignal()
    save_as_requested = pyqtSignal()
    open_requested = pyqtSignal()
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

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = "emacs"  # "standard", "emacs", or "vim"
        self._mark_pos: int | None = None
        self._kill_ring: list[str] = []
        self._kill_ring_idx: int = -1
        self._last_yank_range: tuple[int, int] | None = None
        self._rect_buffer: list[str] = []
        self._prefix_state: str = ""  # "", "C-x", "C-x r", "M-g"
        self._macro_recording: bool = False
        self._macro_events: list[tuple[int, int, str]] = []
        self._vim_macros: dict[str, list[tuple[int, int, str]]] = {}
        self._vim_macro_reg: str = ""
        self._vim_state: str = "NORMAL"  # "NORMAL", "INSERT", "VISUAL", "VISUAL_LINE", "COMMAND"
        self._vim_pending: str = ""  # "", "d", "y", "g"
        self._vim_last_action: str = ""
        self._vim_cmd: str = ""
        self._vim_register: str = ""
        self._vim_reg_is_line: bool = False
        self._theme_name: str = "light"
        self._remote_cursors: dict[str, tuple[int, int]] = {}
        self._rect_drag_origin: tuple[int, int] | None = None
        self._rect_selection_bounds: tuple[int, int, int, int] | None = None
        self._is_tex: bool = False
        self._tex_dir: str = ""
        self._base_tex_commands = [
            "\\section{}", "\\subsection{}", "\\subsubsection{}", "\\textbf{}", "\\textit{}",
            "\\emph{}", "\\cite{}", "\\ref{}", "\\label{}", "\\frac{}{}", "\\sqrt{}",
            "\\begin{equation}", "\\begin{align}", "\\begin{figure}", "\\begin{table}",
            "\\begin{itemize}", "\\begin{enumerate}", "\\includegraphics{}", "\\caption{}",
            "\\usepackage{}", "\\maketitle", "\\tableofcontents",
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
        if self._mode == "vim" and self._vim_state in ("NORMAL", "VISUAL", "VISUAL_LINE", "VISUAL_BLOCK"):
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
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def update_line_number_area(self, rect: QRect, dy: int) -> None:
        if dy:
            self.line_number_area.scroll(0, dy)
        else:
            self.line_number_area.update(0, rect.y(), self.line_number_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_line_number_area_width(0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self.line_number_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))

    def set_theme(self, theme_name: str) -> None:
        if theme_name not in THEMES:
            return
        self._theme_name = theme_name
        t = THEMES[theme_name]
        self.setStyleSheet(
            f"QPlainTextEdit {{ background-color: {t['bg']}; color: {t['fg']}; "
            f"selection-background-color: {t['sel_bg']}; border: none; }}"
        )
        self.highlight_current_line()
        self.line_number_area.update()

    def line_number_area_paint_event(self, event) -> None:
        t = THEMES[self._theme_name]
        painter = QPainter(self.line_number_area)
        painter.fillRect(event.rect(), QColor(t["gutter_bg"]))

        block = self.firstVisibleBlock()
        block_number = block.blockNumber()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        bottom = top + round(self.blockBoundingRect(block).height())

        current_block = self.textCursor().blockNumber()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                number = str(block_number + 1)
                painter.setPen(QColor(t["gutter_active"]) if block_number == current_block else QColor(t["gutter_fg"]))
                painter.drawText(
                    0,
                    top,
                    self.line_number_area.width() - 6,
                    self.fontMetrics().height(),
                    Qt.AlignmentFlag.AlignRight,
                    number,
                )
            block = block.next()
            top = bottom
            bottom = top + round(self.blockBoundingRect(block).height())
            block_number += 1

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
        self.setExtraSelections(extra_selections)

    def set_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self._remote_cursors[sender] = (line, col)
        self.highlight_current_line()

    def _remote_cursor_selections(self) -> list[QTextEdit.ExtraSelection]:
        palette = ("#e06c75", "#61afef", "#98c379", "#c678dd", "#e5c07b", "#56b6c2")
        res: list[QTextEdit.ExtraSelection] = []
        for sender, (line, col) in self._remote_cursors.items():
            block = self.document().findBlockByNumber(max(0, line - 1))
            if not block.isValid():
                continue
            pos = block.position() + min(max(0, col - 1), len(block.text()))
            sel = QTextEdit.ExtraSelection()
            color = palette[sum(ord(ch) for ch in sender) % len(palette)]
            sel.format.setBackground(QColor(color))
            sel.format.setForeground(QColor("#ffffff"))
            c = self.textCursor()
            c.setPosition(pos)
            if pos < block.position() + len(block.text()):
                c.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
            sel.cursor = c
            res.append(sel)
        return res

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
        limit = min(doc.characterCount() - 1, check_pos + 4000) if forward else max(-1, check_pos - 4000)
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
                        sel.format.setBackground(QColor("#3e4451" if self._theme_name != "light" else "#dbeafe"))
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
    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._press_pos = event.pos()
        if (event.modifiers() & Qt.KeyboardModifier.AltModifier) and event.button() == Qt.MouseButton.LeftButton:
            c = self.cursorForPosition(event.pos())
            self._rect_drag_origin = (c.blockNumber(), c.positionInBlock())
            self._rect_selection_bounds = None
            self.setTextCursor(c)
            event.accept()
            return
        self._rect_drag_origin = None
        self._rect_selection_bounds = None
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

    def _populate_spell_menu(self, menu, abs_start: int, abs_end: int, word: str) -> None:
        from highlighter import SPELL_CHECKER
        suggestions = SPELL_CHECKER.suggest(word, limit=6)
        if suggestions:
            for sug in suggestions:
                act = menu.addAction(f"✓  {sug}")
                act.triggered.connect(lambda _c=False, r=sug: self._replace_span(abs_start, abs_end, r))
        else:
            act_none = menu.addAction(f"No suggestions for '{word}'")
            act_none.setEnabled(False)
        menu.addSeparator()
        act_add = menu.addAction(f"Add '{word}' to Dictionary")
        act_add.triggered.connect(lambda _c=False: (SPELL_CHECKER.add_word(word), self._rehighlight_all()))
        act_ign = menu.addAction(f"Ignore '{word}'")
        act_ign.triggered.connect(lambda _c=False: (SPELL_CHECKER.ignore_word(word), self._rehighlight_all()))

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._rect_drag_origin is not None:
            c = self.cursorForPosition(event.pos())
            r1, c1 = self._rect_drag_origin
            r2, c2 = c.blockNumber(), c.positionInBlock()
            self._rect_selection_bounds = (min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2))
            self._highlight_rectangle(self._rect_selection_bounds)
            event.accept()
            return
        if self._spell_hover_enabled and event.buttons() == Qt.MouseButton.NoButton:
            hit = self._misspelled_at_cursor(self.cursorForPosition(event.pos()))
            if hit is not None:
                if hit != self._last_hover_span:
                    self._pending_hover_hit = hit
                    self._pending_hover_gpos = event.globalPosition().toPoint()
                    self._spell_hover_timer.start()
            else:
                self._spell_hover_timer.stop()
                self._pending_hover_hit = None
                self._last_hover_span = None
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        self._spell_hover_timer.stop()
        self._pending_hover_hit = None
        self._last_hover_span = None
        super().leaveEvent(event)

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
        from PyQt6.QtWidgets import QMenu
        menu = QMenu(self)
        self._populate_spell_menu(menu, *hit)
        self._last_hover_span = hit
        self._spell_menu = menu
        menu.popup(gpos)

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

        if self._is_tex:
            _ensure_sep()
            act_sync = menu.addAction("Jump to PDF Page (SyncTeX)")
            act_sync.triggered.connect(
                lambda: self.synctex_forward_requested.emit(
                    cur_pos.blockNumber() + 1, cur_pos.positionInBlock() + 1
                )
            )
            blk_txt = cur_pos.block().text()
            if "\\begin{" in blk_txt or "\\section" in blk_txt or "\\subsection" in blk_txt:
                act_fold = menu.addAction("Fold / Unfold Block")
                act_fold.triggered.connect(self.toggle_fold_current_block)
        elif hasattr(win, "open_in_agymolden"):
            cur_f = getattr(win, "current_file", None)
            if cur_f and cur_f.suffix.lower() in (".xyz", ".inp", ".gjf", ".com", ".out", ".log", ".pdb", ".cif", ".mol", ".mol2", ".sdf", ".molden"):
                _ensure_sep()
                act_open_m = menu.addAction("Open in AgyMolden")
                act_open_m.triggered.connect(win.open_in_agymolden)

        return menu

    def contextMenuEvent(self, event) -> None:
        menu = self.build_context_menu(event.pos())
        menu.exec(event.globalPos())

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        super().mouseDoubleClickEvent(event)
        if self._is_tex:
            c = self.cursorForPosition(event.pos())
            self.synctex_forward_requested.emit(c.blockNumber() + 1, c.positionInBlock() + 1)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._rect_drag_origin is not None and event.button() == Qt.MouseButton.LeftButton:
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
                self.status_message.emit("Column selected (Ctrl+C / C-x r M-w to copy, Ctrl+Shift+V / C-x r y to paste)", 3000)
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
                cur.setPosition(block.position() + e_col, QTextCursor.MoveMode.KeepAnchor)
                sel.cursor = cur
                extra.append(sel)
        return extra

    def _highlight_rectangle(self, bounds: tuple[int, int, int, int]) -> None:
        self._rect_selection_bounds = bounds
        self.highlight_current_line()

    def goto_line(self, line_number: int) -> None:
        """Move cursor to 1-based line_number."""
        if line_number < 1:
            return
        block = self.document().findBlockByNumber(line_number - 1)
        if block.isValid():
            cursor = QTextCursor(block)
            self.setTextCursor(cursor)
            self.centerCursor()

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
        self.document().markContentsDirty(blk.position(), max(1, targets[-1].position() - blk.position()))
        self.viewport().update()
        self.line_number_area.update()
        self.status_message.emit("Folded block" if fold else "Unfolded block", 1500)
        return True

    # ------------------------------------------------------------------
    # Keybinding handling
    # ------------------------------------------------------------------
    def _insert_completion(self, completion: str) -> None:
        c = self.textCursor()
        extra = len(completion) - len(self._completer.completionPrefix())
        c.movePosition(QTextCursor.MoveOperation.Left)
        c.movePosition(QTextCursor.MoveOperation.EndOfWord)
        c.insertText(completion[-extra:] if extra > 0 else "")
        self.setTextCursor(c)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self._completer.popup().isVisible():
            if event.key() in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab):
                event.ignore()
                return

        if self._macro_recording and not self._is_macro_control_key(event):
            self._macro_events.append((event.key(), int(event.modifiers().value), event.text()))

        if self._mode == "standard":
            mods = event.modifiers()
            ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            if ctrl and event.key() == Qt.Key.Key_Slash:
                self.toggle_comment()
                return
            if ctrl and event.key() == Qt.Key.Key_C and self._rect_selection_bounds is not None:
                self._copy_rectangle()
                return
            if ctrl and event.key() == Qt.Key.Key_X and self._rect_selection_bounds is not None:
                self._kill_rectangle()
                return
            if ctrl and shift and event.key() == Qt.Key.Key_V:
                self._yank_rectangle()
                return
            super().keyPressEvent(event)
            self._handle_tex_assist(event)
            return
        if self._mode == "vim":
            handled = self._handle_vim_key(event)
            self._update_cursor_style()
            if handled:
                return
            super().keyPressEvent(event)
            if self._vim_state == "INSERT":
                self._handle_tex_assist(event)
            return

        if self._handle_emacs_key(event):
            return
        if self._handle_auto_pair(event):
            return
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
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
        if ch in pairs and not (event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            c = self.textCursor()
            if not c.hasSelection():
                c.insertText(ch + pairs[ch])
                c.movePosition(QTextCursor.MoveOperation.Left)
                self.setTextCursor(c)
                return True
        return False

    def _handle_tex_assist(self, event: QKeyEvent) -> None:
        if not self._is_tex:
            return
        # Auto-close \begin{env} on Enter
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            c = self.textCursor()
            prev_block = c.block().previous()
            if prev_block.isValid():
                import re as _re
                m = _re.search(r"\\begin\{([^}]+)\}\s*$", prev_block.text())
                if m:
                    env = m.group(1)
                    pos = c.position()
                    c.insertText(f"\n\\end{{{env}}}")
                    c.setPosition(pos)
                    self.setTextCursor(c)
            return
        # LaTeX \command autocomplete
        c = self.textCursor()
        line = c.block().text()[: c.positionInBlock()]
        # LaTeX \cite{...} and \ref{...} smart autocomplete
        import os as _os
        import re as _re
        from pathlib import Path as _Path
        _skip_dirs = {".git", ".venv", "venv", "__pycache__", "node_modules"}
        cite_m = _re.search(
            r"\\(?:cite[pt]?|parencite|textcite|autocite|footcite|fullcite)\*?(?:\[[^\]]*\])*\{([^}]*)$",
            line,
        )
        if cite_m and self._tex_dir:
            if not hasattr(self, "_tex_index_cache"):
                self._tex_index_cache: dict[tuple[str, str], tuple[float, list[str]]] = {}
            keys: list[str] = []
            for root, dirs, files in _os.walk(self._tex_dir):
                dirs[:] = [d for d in dirs if d not in _skip_dirs]
                for fname in files:
                    if fname.endswith(".bib"):
                        p = _Path(root) / fname
                        try:
                            mtime = p.stat().st_mtime
                            cache_k = (str(p), "bib")
                            cached = self._tex_index_cache.get(cache_k)
                            if cached and cached[0] == mtime:
                                keys.extend(cached[1])
                            else:
                                found = _re.findall(r"@\w+\{([^,\s]+)", p.read_text(encoding="utf-8", errors="ignore"))
                                self._tex_index_cache[cache_k] = (mtime, found)
                                keys.extend(found)
                        except OSError:
                            pass
            if keys:
                prefix = cite_m.group(1).split(",")[-1].lstrip()
                self._completer.setModel(QStringListModel(sorted(set(keys))))
                self._completer.setCompletionPrefix(prefix)
                cr = self.cursorRect()
                cr.setWidth(240)
                self._completer.complete(cr)
                return

        ref_m = _re.search(r"\\(?:[Cc]?ref|eqref|pageref|autoref|vref)\*?\{([^}]*)$", line)
        if ref_m:
            if not hasattr(self, "_tex_index_cache"):
                self._tex_index_cache = {}
            all_labels: set[str] = set(_re.findall(r"\\label\{([^}]+)\}", self.toPlainText()))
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
                                    found = _re.findall(r"\\label\{([^}]+)\}", p.read_text(encoding="utf-8", errors="ignore"))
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
            cmds = list(self._base_tex_commands)
            if "mhchem" in self.toPlainText():
                cmds.extend(["\\ce{}", "\\pu{}", "\\cee{}"])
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
            return (self._prefix_state == "C-x" and event.key() in (Qt.Key.Key_ParenLeft, Qt.Key.Key_ParenRight, Qt.Key.Key_E)) or (ctrl and event.key() == Qt.Key.Key_X)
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
                ev = QKeyEvent(QKeyEvent.Type.KeyPress, k, Qt.KeyboardModifier(mods_val), txt)
                self.keyPressEvent(ev)
        finally:
            self._macro_recording = was_recording

    def _handle_emacs_key(self, event: QKeyEvent) -> bool:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)

        # Universal quick rectangle copy/cut/paste when column is selected
        if ctrl and key == Qt.Key.Key_C and self._rect_selection_bounds is not None:
            self._copy_rectangle()
            return True
        if ctrl and bool(mods & Qt.KeyboardModifier.ShiftModifier) and key == Qt.Key.Key_V:
            self._yank_rectangle()
            return True

        # Cancel prefix or mark with Ctrl+G
        if ctrl and key == Qt.Key.Key_G:
            self._prefix_state = ""
            self._mark_pos = None
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)
            self.status_message.emit("Quit", 1500)
            return True

        # Handle active prefix states
        if self._prefix_state == "C-x":
            self._prefix_state = ""
            if ctrl and key == Qt.Key.Key_S:
                self.save_requested.emit()
                return True
            if ctrl and key == Qt.Key.Key_W:
                self.save_as_requested.emit()
                return True
            if ctrl and key == Qt.Key.Key_C:
                self.window().close()
                return True
            if ctrl and key == Qt.Key.Key_F:
                self.open_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_R:
                self._prefix_state = "C-x r"
                self.status_message.emit("C-x r -", 3000)
                return True
            if not ctrl and not alt and key == Qt.Key.Key_2:
                self.split_h_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_3:
                self.split_v_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_O:
                self.next_pane_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_1:
                self.close_other_panes_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_0:
                self.close_current_pane_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_ParenLeft:
                self._macro_recording = True
                self._macro_events = []
                self.status_message.emit("Defining kbd macro...", 3000)
                return True
            if not ctrl and not alt and key == Qt.Key.Key_ParenRight:
                self._macro_recording = False
                self.status_message.emit(f"Kbd macro defined ({len(self._macro_events)} keys)", 2500)
                return True
            if not ctrl and not alt and key == Qt.Key.Key_E:
                self._replay_macro(self._macro_events)
                return True
            if not ctrl and not alt and key == Qt.Key.Key_H:
                self.selectAll()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_U:
                self.undo()
                return True
            self.status_message.emit("Unknown C-x command", 2000)
            return True

        if self._prefix_state == "M-g":
            self._prefix_state = ""
            if not ctrl and not alt and key == Qt.Key.Key_G:
                self.goto_line_requested.emit()
                return True
            return True

        if self._prefix_state == "C-x r":
            self._prefix_state = ""
            if not ctrl and not alt and key == Qt.Key.Key_K:
                self._kill_rectangle()
                return True
            if not alt and key == Qt.Key.Key_Y:
                self._yank_rectangle()
                return True
            if (alt or (not ctrl and not alt)) and key == Qt.Key.Key_W:
                self._copy_rectangle()
                return True
            self.status_message.emit("Unknown C-x r command (use k, w, M-w, or y)", 2500)
            return True

        # Start C-x prefix
        if ctrl and key == Qt.Key.Key_X:
            self._prefix_state = "C-x"
            self.status_message.emit("C-x -", 3000)
            return True

        # Set mark: Ctrl+Space
        if ctrl and key == Qt.Key.Key_Space:
            self._mark_pos = self.textCursor().position()
            self.status_message.emit("Mark set", 2000)
            return True

        # Line start / end: Ctrl+A / Ctrl+E
        if ctrl and key == Qt.Key.Key_A:
            self._move_emacs(QTextCursor.MoveOperation.StartOfLine)
            return True
        if ctrl and key == Qt.Key.Key_E:
            self._move_emacs(QTextCursor.MoveOperation.EndOfLine)
            return True

        # Character / Line motion: Ctrl+F, Ctrl+B, Ctrl+N, Ctrl+P
        if ctrl and key == Qt.Key.Key_F:
            self._move_emacs(QTextCursor.MoveOperation.Right)
            return True
        if ctrl and key == Qt.Key.Key_B:
            self._move_emacs(QTextCursor.MoveOperation.Left)
            return True
        if ctrl and key == Qt.Key.Key_N:
            self._move_emacs(QTextCursor.MoveOperation.Down)
            return True
        if ctrl and key == Qt.Key.Key_P:
            self._move_emacs(QTextCursor.MoveOperation.Up)
            return True

        # Word motion: Alt+F / Alt+B
        if alt and key == Qt.Key.Key_F:
            self._move_emacs(QTextCursor.MoveOperation.NextWord)
            return True
        if alt and key == Qt.Key.Key_B:
            self._move_emacs(QTextCursor.MoveOperation.PreviousWord)
            return True

        # Buffer start / end: Alt+< / Alt+>
        if alt and key == Qt.Key.Key_Less:
            self._move_emacs(QTextCursor.MoveOperation.Start)
            return True
        if alt and key == Qt.Key.Key_Greater:
            self._move_emacs(QTextCursor.MoveOperation.End)
            return True

        # Page down / up: Ctrl+V / Alt+V, Recenter: Ctrl+L
        if ctrl and key == Qt.Key.Key_V:
            self._page_emacs(down=True)
            return True
        if alt and key == Qt.Key.Key_V:
            self._page_emacs(down=False)
            return True
        if ctrl and key == Qt.Key.Key_L:
            self.centerCursor()
            return True

        # Delete char forward (Ctrl+D) / backward (Ctrl+H)
        if ctrl and key == Qt.Key.Key_D:
            c = self.textCursor()
            if not c.atEnd():
                c.deleteChar()
            return True
        if ctrl and key == Qt.Key.Key_H:
            c = self.textCursor()
            if not c.atStart():
                c.deletePreviousChar()
            return True
        # Kill to end of line: Ctrl+K
        if ctrl and key == Qt.Key.Key_K:
            self._kill_to_end_of_line()
            return True

        # Kill region: Ctrl+W
        if ctrl and key == Qt.Key.Key_W:
            self._kill_or_copy_region(delete=True)
            return True

        # Copy region: Alt+W
        if alt and key == Qt.Key.Key_W:
            self._kill_or_copy_region(delete=False)
            return True

        # Yank: Ctrl+Y, Kill-ring cycle: Alt+Y
        if ctrl and key == Qt.Key.Key_Y:
            self._yank()
            return True
        if alt and key == Qt.Key.Key_Y:
            self._yank_pop()
            return True

        # Incremental search: Ctrl+S / Ctrl+R
        if ctrl and key == Qt.Key.Key_S:
            self.find_requested.emit()
            return True
        if ctrl and key == Qt.Key.Key_R:
            self.find_prev_requested.emit()
            return True

        # Query Replace: Alt+%
        if alt and (key == Qt.Key.Key_Percent or event.text() == "%"):
            self.replace_requested.emit()
            return True

        # Kill word forward/backward: Alt+D / Alt+Backspace
        if alt and key == Qt.Key.Key_D:
            self._kill_word(forward=True)
            return True
        if alt and key == Qt.Key.Key_Backspace:
            self._kill_word(forward=False)
            return True

        # Comment/uncomment: Alt+;
        if alt and key == Qt.Key.Key_Semicolon:
            self.toggle_comment()
            return True

        # Go to line prefix: Alt+G
        if alt and key == Qt.Key.Key_G:
            self._prefix_state = "M-g"
            self.status_message.emit("M-g -", 2000)
            return True

        # Undo: Ctrl+/ or Ctrl+_
        if ctrl and key in (Qt.Key.Key_Slash, Qt.Key.Key_Underscore):
            self.undo()
            return True

        # Transpose chars / words: Ctrl+T / Alt+T
        if ctrl and key == Qt.Key.Key_T:
            self._transpose_chars()
            return True
        if alt and key == Qt.Key.Key_T:
            self._transpose_words()
            return True

        # Open line (Ctrl+O), Newline & indent (Ctrl+J), Back to indentation (Alt+M)
        if ctrl and key == Qt.Key.Key_O:
            c = self.textCursor()
            pos = c.position()
            c.insertText("\n")
            c.setPosition(pos)
            self.setTextCursor(c)
            return True
        if ctrl and key == Qt.Key.Key_J:
            c = self.textCursor()
            line_text = c.block().text()
            indent = line_text[: len(line_text) - len(line_text.lstrip(" \t"))]
            c.insertText("\n" + indent)
            self.setTextCursor(c)
            return True
        if alt and key == Qt.Key.Key_M:
            c = self.textCursor()
            block = c.block()
            text = block.text()
            offset = len(text) - len(text.lstrip(" \t"))
            c.setPosition(block.position() + offset)
            self.setTextCursor(c)
            return True

        return False

    def _move_emacs(self, operation: QTextCursor.MoveOperation) -> None:
        cursor = self.textCursor()
        move_mode = (
            QTextCursor.MoveMode.KeepAnchor
            if self._mark_pos is not None
            else QTextCursor.MoveMode.MoveAnchor
        )
        if self._mark_pos is not None and not cursor.hasSelection():
            cursor.setPosition(self._mark_pos)
            cursor.setPosition(self.textCursor().position(), QTextCursor.MoveMode.KeepAnchor)
        cursor.movePosition(operation, move_mode)
        self.setTextCursor(cursor)

    def _page_emacs(self, down: bool) -> None:
        sb = self.verticalScrollBar()
        step = sb.pageStep()
        sb.setValue(sb.value() + step if down else sb.value() - step)
        op = QTextCursor.MoveOperation.Down if down else QTextCursor.MoveOperation.Up
        cursor = self.textCursor()
        move_mode = (
            QTextCursor.MoveMode.KeepAnchor
            if self._mark_pos is not None
            else QTextCursor.MoveMode.MoveAnchor
        )
        for _ in range(max(1, self.viewport().height() // max(1, self.fontMetrics().height()) - 2)):
            cursor.movePosition(op, move_mode)
        self.setTextCursor(cursor)

    def _push_kill_ring(self, text: str) -> None:
        if text:
            self._kill_ring.append(text)
            QApplication.clipboard().setText(text)

    def _kill_to_end_of_line(self) -> None:
        cursor = self.textCursor()
        start = cursor.position()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
        if cursor.position() == start:
            # At end of line: kill the newline character if not at EOF
            cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor)
        text = cursor.selectedText().replace("\u2029", "\n")
        if text:
            self._push_kill_ring(text)
            cursor.removeSelectedText()
            self.setTextCursor(cursor)
            self._mark_pos = None

    def _kill_or_copy_region(self, delete: bool) -> None:
        cursor = self.textCursor()
        if not cursor.hasSelection() and self._mark_pos is not None:
            pos = cursor.position()
            cursor.setPosition(self._mark_pos)
            cursor.setPosition(pos, QTextCursor.MoveMode.KeepAnchor)
        if not cursor.hasSelection():
            self.status_message.emit("No region selected (set mark with Ctrl+Space)", 2000)
            return
        text = cursor.selectedText().replace("\u2029", "\n")
        self._push_kill_ring(text)
        if delete:
            cursor.removeSelectedText()
            self.status_message.emit("Killed region", 1500)
        else:
            cursor.clearSelection()
            self.status_message.emit("Copied region", 1500)
        self.setTextCursor(cursor)
        self._mark_pos = None

    def _yank(self) -> None:
        text = self._kill_ring[-1] if self._kill_ring else QApplication.clipboard().text()
        if text:
            c = self.textCursor()
            start = c.position()
            c.insertText(text)
            self._last_yank_range = (start, c.position())
            self._kill_ring_idx = len(self._kill_ring) - 1
            self._mark_pos = None

    def _yank_pop(self) -> None:
        if not self._kill_ring or self._last_yank_range is None:
            self.status_message.emit("No previous yank to cycle", 2000)
            return
        self._kill_ring_idx = (self._kill_ring_idx - 1) % len(self._kill_ring)
        new_text = self._kill_ring[self._kill_ring_idx]
        start, end = self._last_yank_range
        c = self.textCursor()
        c.setPosition(start)
        c.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(new_text)
        self._last_yank_range = (start, c.position())
        self.setTextCursor(c)

    def _kill_word(self, forward: bool) -> None:
        c = self.textCursor()
        op = QTextCursor.MoveOperation.NextWord if forward else QTextCursor.MoveOperation.PreviousWord
        c.movePosition(op, QTextCursor.MoveMode.KeepAnchor)
        text = c.selectedText().replace("\u2029", "\n")
        if text:
            self._push_kill_ring(text)
            c.removeSelectedText()
            self.setTextCursor(c)

    def toggle_comment(self) -> None:
        c = self.textCursor()
        start_pos = min(c.position(), c.anchor())
        end_pos = max(c.position(), c.anchor())
        start_block = self.document().findBlock(start_pos).blockNumber()
        end_block = self.document().findBlock(end_pos).blockNumber()

        c.beginEditBlock()
        all_commented = True
        for b_num in range(start_block, end_block + 1):
            txt = self.document().findBlockByNumber(b_num).text().lstrip()
            if txt and not txt.startswith("#"):
                all_commented = False
                break

        for b_num in range(start_block, end_block + 1):
            block = self.document().findBlockByNumber(b_num)
            bc = QTextCursor(block)
            if all_commented:
                idx = block.text().find("#")
                if idx != -1:
                    bc.setPosition(block.position() + idx)
                    remove_len = 2 if block.text()[idx : idx + 2] == "# " else 1
                    bc.setPosition(block.position() + idx + remove_len, QTextCursor.MoveMode.KeepAnchor)
                    bc.removeSelectedText()
            else:
                bc.insertText("# ")
        c.endEditBlock()

    def _transpose_chars(self) -> None:
        c = self.textCursor()
        pos = c.position()
        if pos < 1:
            return
        if c.atBlockEnd() and pos >= 2:
            pos -= 1
        c.setPosition(pos - 1)
        c.setPosition(pos + 1, QTextCursor.MoveMode.KeepAnchor)
        pair = c.selectedText()
        if len(pair) == 2 and "\u2029" not in pair:
            c.insertText(pair[1] + pair[0])
            self.setTextCursor(c)

    def _transpose_words(self) -> None:
        c = self.textCursor()
        c.movePosition(QTextCursor.MoveOperation.PreviousWord)
        w1_start = c.position()
        c.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
        w1 = c.selectedText()
        c.movePosition(QTextCursor.MoveOperation.NextWord)
        w2_start = c.position()
        c.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
        w2 = c.selectedText()
        if not w1 or not w2 or w1_start == w2_start:
            return
        c.beginEditBlock()
        c.setPosition(w2_start)
        c.setPosition(w2_start + len(w2), QTextCursor.MoveMode.KeepAnchor)
        c.insertText(w1)
        c.setPosition(w1_start)
        c.setPosition(w1_start + len(w1), QTextCursor.MoveMode.KeepAnchor)
        c.insertText(w2)
        c.endEditBlock()

    # ------------------------------------------------------------------
    # Rectangle (column / table) operations: C-x r k, C-x r M-w, C-x r y
    # ------------------------------------------------------------------
    def _get_rectangle_bounds(self) -> tuple[int, int, int, int] | None:
        """Return (start_line, end_line, start_col, end_col) using mark and cursor."""
        cursor = self.textCursor()
        if self._mark_pos is not None:
            mark_cursor = QTextCursor(self.document())
            mark_cursor.setPosition(self._mark_pos)
        elif cursor.hasSelection():
            mark_cursor = QTextCursor(self.document())
            mark_cursor.setPosition(cursor.anchor())
        else:
            self.status_message.emit("Set mark with Ctrl+Space first for rectangle", 2500)
            return None

        r1, c1 = mark_cursor.blockNumber(), mark_cursor.positionInBlock()
        r2, c2 = cursor.blockNumber(), cursor.positionInBlock()
        return min(r1, r2), max(r1, r2), min(c1, c2), max(c1, c2)

    def _kill_rectangle(self) -> None:
        self._extract_rectangle(delete=True)

    def _copy_rectangle(self) -> None:
        self._extract_rectangle(delete=False)

    def _extract_rectangle(self, delete: bool) -> None:
        bounds = self._get_rectangle_bounds()
        if bounds is None:
            return
        start_line, end_line, start_col, end_col = bounds
        if start_col == end_col:
            self.status_message.emit("Rectangle width is 0", 2000)
            return

        rect_lines: list[str] = []
        cursor = self.textCursor()
        if delete:
            cursor.beginEditBlock()

        for line_idx in range(start_line, end_line + 1):
            block = self.document().findBlockByNumber(line_idx)
            text = block.text()
            slice_text = text[start_col:end_col]
            # Pad with spaces if line is shorter than rectangle width
            if len(slice_text) < (end_col - start_col):
                slice_text = slice_text.ljust(end_col - start_col)
            rect_lines.append(slice_text)

            if delete and len(text) > start_col:
                del_start = block.position() + start_col
                del_end = block.position() + min(end_col, len(text))
                c = QTextCursor(self.document())
                c.setPosition(del_start)
                c.setPosition(del_end, QTextCursor.MoveMode.KeepAnchor)
                c.removeSelectedText()

        if delete:
            cursor.endEditBlock()
            self.status_message.emit(f"Killed rectangle ({len(rect_lines)} lines)", 2000)
        else:
            self.status_message.emit(f"Copied rectangle ({len(rect_lines)} lines)", 2000)

        CodeEditor._shared_rect_buffer = rect_lines
        self._rect_buffer = rect_lines
        self._mark_pos = None
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)

    def _yank_rectangle(self) -> None:
        buf = CodeEditor._shared_rect_buffer or self._rect_buffer
        if not buf:
            self.status_message.emit("Rectangle buffer is empty", 2000)
            return

        cursor = self.textCursor()
        start_line = cursor.blockNumber()
        col = cursor.positionInBlock()

        cursor.beginEditBlock()
        for offset, rect_line in enumerate(buf):
            target_line = start_line + offset
            block = self.document().findBlockByNumber(target_line)
            if not block.isValid():
                # Append a new line at the end of the document
                c = QTextCursor(self.document())
                c.movePosition(QTextCursor.MoveOperation.End)
                c.insertText("\n" + " " * col + rect_line)
            else:
                line_len = len(block.text())
                c = QTextCursor(block)
                if line_len < col:
                    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                    c.insertText(" " * (col - line_len) + rect_line)
                else:
                    c.setPosition(block.position() + col)
                    c.insertText(rect_line)
        cursor.endEditBlock()
        self.status_message.emit(f"Yanked rectangle ({len(buf)} lines)", 2000)

    # ------------------------------------------------------------------
    # Vim keybinding handling
    # ------------------------------------------------------------------
    def _handle_vim_key(self, event: QKeyEvent) -> bool:
        key = event.key()
        text = event.text()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)

        # Escape always returns to NORMAL mode
        if key == Qt.Key.Key_Escape:
            vbi = getattr(self, "_vblock_insert", None)
            if self._vim_state == "INSERT" and vbi is not None:
                self._vblock_insert = None
                top, bot, col, start_text_len = vbi
                doc = self.document()
                top_blk = doc.findBlockByNumber(top)
                if top_blk.isValid():
                    delta = len(top_blk.text()) - start_text_len
                    if delta > 0:
                        inserted = top_blk.text()[col:col + delta]
                        c = self.textCursor()
                        c.beginEditBlock()
                        for ln in range(top + 1, bot + 1):
                            blk = doc.findBlockByNumber(ln)
                            if blk.isValid():
                                tc = QTextCursor(blk)
                                tc.setPosition(blk.position() + min(col, len(blk.text())))
                                tc.insertText(inserted)
                        c.endEditBlock()
            self._vim_state = "NORMAL"
            self._vim_pending = ""
            self._vim_cmd = ""
            self._rect_selection_bounds = None
            c = self.textCursor()
            c.clearSelection()
            self.setTextCursor(c)
            self.highlight_current_line()
            self.status_message.emit("-- NORMAL --", 2000)
            return True

        if self._vim_state == "INSERT":
            return False  # Let QPlainTextEdit handle normal typing

        if self._vim_state == "COMMAND":
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                cmd = self._vim_cmd.strip()
                self._vim_state = "NORMAL"
                self._vim_cmd = ""
                self._execute_vim_command(cmd)
                return True
            if key == Qt.Key.Key_Backspace:
                self._vim_cmd = self._vim_cmd[:-1]
                self.status_message.emit(f":{self._vim_cmd}", 5000)
                return True
            if text:
                self._vim_cmd += text
                self.status_message.emit(f":{self._vim_cmd}", 5000)
            return True

        # Ctrl+W w (next pane), Ctrl+R (redo), Ctrl+D/U/F/B (scroll), Ctrl+T (transpose) in NORMAL mode
        if ctrl and key == Qt.Key.Key_R:
            self.redo()
            return True
        if ctrl and key == Qt.Key.Key_W:
            self._vim_pending = "C-w"
            return True
        if ctrl and key == Qt.Key.Key_V and self._vim_state in ("NORMAL", "VISUAL", "VISUAL_LINE"):
            c = self.textCursor()
            c.clearSelection()
            self.setTextCursor(c)
            self._vim_state = "VISUAL_BLOCK"
            r, col = c.blockNumber(), c.positionInBlock()
            self._vblock_anchor = (r, col)
            self._highlight_rectangle((r, r, col, col + 1))
            self.status_message.emit("-- VISUAL BLOCK --", 2000)
            return True
        if ctrl and key == Qt.Key.Key_T:
            self._transpose_chars()
            return True
        if ctrl and key == Qt.Key.Key_D:
            self._page_emacs(down=True)
            return True
        if ctrl and key == Qt.Key.Key_U:
            self._page_emacs(down=False)
            return True
        if ctrl and key == Qt.Key.Key_F:
            self._page_emacs(down=True)
            return True
        if ctrl and key == Qt.Key.Key_B:
            self._page_emacs(down=False)
            return True

        # Visual / Visual-Line / Visual-Block actions
        if self._vim_state == "VISUAL_BLOCK":
            if ctrl and key == Qt.Key.Key_V:
                self._vim_state = "NORMAL"
                self._rect_selection_bounds = None
                self.highlight_current_line()
                self.status_message.emit("-- NORMAL --", 1500)
                return True
            c = self.textCursor()
            r0, c0 = getattr(self, "_vblock_anchor", (c.blockNumber(), c.positionInBlock()))
            r1, c1 = c.blockNumber(), c.positionInBlock()
            top, bot = min(r0, r1), max(r0, r1)
            left, right = min(c0, c1), max(c0, c1) + 1
            if text in ("d", "x", "y", "c"):
                lines_out = []
                doc = self.document()
                c.beginEditBlock()
                for ln in range(top, bot + 1):
                    blk = doc.findBlockByNumber(ln)
                    if not blk.isValid():
                        continue
                    s_col = min(left, len(blk.text()))
                    e_col = min(right, len(blk.text()))
                    lines_out.append(blk.text()[s_col:e_col])
                    if text in ("d", "x", "c") and e_col > s_col:
                        tc = self.textCursor()
                        tc.setPosition(blk.position() + s_col)
                        tc.setPosition(blk.position() + e_col, QTextCursor.MoveMode.KeepAnchor)
                        tc.removeSelectedText()
                c.endEditBlock()
                self._vim_register = "\n".join(lines_out)
                self._vim_reg_is_line = False
                self._rect_selection_bounds = None
                self.highlight_current_line()
                if text == "c":
                    top_blk = doc.findBlockByNumber(top)
                    if top_blk.isValid():
                        ins_col = min(left, len(top_blk.text()))
                        tc = self.textCursor()
                        tc.setPosition(top_blk.position() + ins_col)
                        self.setTextCursor(tc)
                        self._vblock_insert = (top, bot, ins_col, len(top_blk.text()))
                    self._vim_state = "INSERT"
                    self.status_message.emit("-- INSERT (block) --", 2000)
                else:
                    self._vim_state = "NORMAL"
                    self.status_message.emit("-- NORMAL --", 1500)
                return True
            if text in ("I", "A"):
                doc = self.document()
                top_blk = doc.findBlockByNumber(top)
                if top_blk.isValid():
                    col = min(left if text == "I" else right, len(top_blk.text()))
                    tc = self.textCursor()
                    tc.setPosition(top_blk.position() + col)
                    self.setTextCursor(tc)
                    self._vblock_insert = (top, bot, col, len(top_blk.text()))
                self._rect_selection_bounds = None
                self.highlight_current_line()
                self._vim_state = "INSERT"
                self.status_message.emit("-- INSERT (block) --", 2000)
                return True
            moved = False
            if key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Home, Qt.Key.Key_End):
                op_map = {
                    Qt.Key.Key_Left: QTextCursor.MoveOperation.Left,
                    Qt.Key.Key_Right: QTextCursor.MoveOperation.Right,
                    Qt.Key.Key_Up: QTextCursor.MoveOperation.Up,
                    Qt.Key.Key_Down: QTextCursor.MoveOperation.Down,
                    Qt.Key.Key_Home: QTextCursor.MoveOperation.StartOfLine,
                    Qt.Key.Key_End: QTextCursor.MoveOperation.EndOfLine,
                }
                c.movePosition(op_map[key])
                self.setTextCursor(c)
                moved = True
            elif text and self._vim_move_cursor(text, keep_anchor=False):
                moved = True
            if moved:
                nc = self.textCursor()
                nr1, nc1 = nc.blockNumber(), nc.positionInBlock()
                self._highlight_rectangle((min(r0, nr1), max(r0, nr1), min(c0, nc1), max(c0, nc1) + 1))
            return True

        if self._vim_state in ("VISUAL", "VISUAL_LINE"):
            if text in ("d", "x"):
                self._vim_register = self.textCursor().selectedText().replace("\u2029", "\n")
                self._vim_reg_is_line = self._vim_state == "VISUAL_LINE"
                self.textCursor().removeSelectedText()
                self._vim_state = "NORMAL"
                self.status_message.emit("-- NORMAL --", 1500)
                return True
            if text == "y":
                self._vim_register = self.textCursor().selectedText().replace("\u2029", "\n")
                self._vim_reg_is_line = self._vim_state == "VISUAL_LINE"
                c = self.textCursor()
                c.clearSelection()
                self.setTextCursor(c)
                self._vim_state = "NORMAL"
                self.status_message.emit("Yanked selection", 1500)
                return True
            if self._vim_move_cursor(text, keep_anchor=True):
                return True
            return True

        # NORMAL mode pending two-key commands (dd, yy, gg, gcc, q<reg>, @<reg>, C-w w)
        if self._vim_pending:
            pending = self._vim_pending
            self._vim_pending = ""
            if pending == "C-w" and text == "w":
                self.next_pane_requested.emit()
                return True
            if pending == "C-w" and text == "v":
                self.split_right_requested.emit()
                return True
            if pending == "C-w" and text == "s":
                self.split_below_requested.emit()
                return True
            if pending == "C-w" and text in ("c", "q"):
                self.close_current_pane_requested.emit()
                return True
            if pending == "C-w" and text == "o":
                self.close_other_panes_requested.emit()
                return True
            if pending == "C-w" and text == "=":
                self.window().equalize_panes()
                return True
            if pending == "C-w" and text in ("h", "j", "k", "l"):
                self.window().focus_pane_direction(text)
                return True
            if pending == "C-w" and text == "x":
                self.window().exchange_panes()
                return True
            if pending == "C-w" and text in ("H", "L", "J", "K"):
                self.window().move_pane_edge(text)
                return True
            if pending == "q" and text:
                self._vim_macro_reg = text
                self._macro_recording = True
                self._macro_events = []
                self.status_message.emit(f"recording @{text}", 3000)
                return True
            if pending == "@" and text:
                self._replay_macro(self._vim_macros.get(text, []))
                return True
            if pending == "d" and text == "d":
                self._vim_last_action = "dd"
                self._vim_delete_line()
                return True
            if pending in ("d", "c") and text in ("w", "W"):
                c = self.textCursor()
                if text == "w":
                    c.movePosition(QTextCursor.MoveOperation.NextWord, QTextCursor.MoveMode.KeepAnchor)
                else:
                    line_txt = c.block().text()
                    pos = c.positionInBlock()
                    n = len(line_txt)
                    while pos < n and not line_txt[pos].isspace():
                        pos += 1
                    while pos < n and line_txt[pos].isspace():
                        pos += 1
                    c.setPosition(c.block().position() + pos, QTextCursor.MoveMode.KeepAnchor)
                self._vim_reg = c.selectedText()
                self._vim_reg_is_line = False
                c.removeSelectedText()
                self.setTextCursor(c)
                if pending == "c":
                    self._vim_state = "INSERT"
                    self.status_message.emit("-- INSERT --", 2000)
                return True
            if pending in ("d", "c") and text == "i":
                self._vim_pending = f"{pending}i"
                return True
            if pending in ("di", "ci") and text in ("w", '"'):
                self._vim_last_action = f"{pending}{text}"
                self._vim_text_object(pending[0], text)
                return True
            if pending == "y" and text == "y":
                self._vim_yank_line()
                return True
            if pending == "g" and text == "g":
                c = self.textCursor()
                c.movePosition(QTextCursor.MoveOperation.Start)
                self.setTextCursor(c)
                return True
            if pending == "g" and text == "c":
                self._vim_pending = "gc"
                return True
            if pending == "gc" and text == "c":
                self.toggle_comment()
                return True
            if pending == "z" and text == "z":
                self.centerCursor()
                return True
            return True

        # Enter COMMAND mode
        if text == ":":
            self._vim_state = "COMMAND"
            self._vim_cmd = ""
            self.status_message.emit(":", 5000)
            return True

        # Search
        if text == "/":
            self.find_requested.emit()
            return True
        if text == "?":
            self.find_prev_requested.emit()
            return True
        if text == "n":
            self.find_requested.emit()
            return True
        if text == "N":
            self.find_prev_requested.emit()
            return True

        # Vim macros: q<reg> to record, q to stop, @<reg> to replay
        if text == "q":
            if self._macro_recording:
                self._macro_recording = False
                self._vim_macros[self._vim_macro_reg] = list(self._macro_events)
                self.status_message.emit(f"Recorded @{self._vim_macro_reg}", 2000)
            else:
                self._vim_pending = "q"
            return True
        if text == "@":
            self._vim_pending = "@"
            return True

        # Enter INSERT mode variants
        if text == "i":
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "a":
            c = self.textCursor()
            if not c.atBlockEnd():
                c.movePosition(QTextCursor.MoveOperation.Right)
                self.setTextCursor(c)
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "I":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.StartOfLine)
            self.setTextCursor(c)
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "A":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.EndOfLine)
            self.setTextCursor(c)
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "o":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.EndOfLine)
            c.insertText("\n")
            self.setTextCursor(c)
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "O":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.StartOfLine)
            c.insertText("\n")
            c.movePosition(QTextCursor.MoveOperation.Up)
            self.setTextCursor(c)
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)
            return True

        # Visual modes
        if text == "D":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            self._vim_reg = c.selectedText()
            self._vim_reg_is_line = False
            c.removeSelectedText()
            self.setTextCursor(c)
            return True
        if text == "v":
            self._vim_state = "VISUAL"
            self.status_message.emit("-- VISUAL --", 2000)
            return True
        if text == "V":
            self._vim_state = "VISUAL_LINE"
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.StartOfLine)
            c.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
            self.setTextCursor(c)
            self.status_message.emit("-- VISUAL LINE --", 2000)
            return True

        # Editing in NORMAL mode
        if text == "x":
            c = self.textCursor()
            if not c.atBlockEnd():
                c.deleteChar()
            return True
        if text in ("D", "C"):
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
            self._vim_register = c.selectedText().replace("\u2029", "\n")
            self._vim_reg_is_line = False
            c.removeSelectedText()
            self.setTextCursor(c)
            if text == "C":
                self._vim_state = "INSERT"
                self.status_message.emit("-- INSERT --", 2000)
            return True
        if text == "Y":
            self._vim_yank_line()
            return True
        if text == "J":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.EndOfLine)
            if not c.atEnd():
                c.deleteChar()
                c.insertText(" ")
                self.setTextCursor(c)
            return True
        if text in ("d", "c", "y", "g", "z"):
            self._vim_pending = text
            return True
        if text == ".":
            if self._vim_last_action == "dd":
                self._vim_delete_line()
            elif self._vim_last_action in ("diw", "ciw", 'di"', 'ci"'):
                self._vim_text_object(self._vim_last_action[0], self._vim_last_action[2])
            return True
        if text == "p":
            self._vim_paste()
            return True
        if text == "u":
            self.undo()
            return True
        if text == "G":
            c = self.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            self.setTextCursor(c)
            return True

        # Navigation
        if self._vim_move_cursor(text, keep_anchor=False):
            return True

        return True  # Swallow unhandled keys in NORMAL mode

    def _vim_move_cursor(self, text: str, keep_anchor: bool) -> bool:
        mode = QTextCursor.MoveMode.KeepAnchor if keep_anchor else QTextCursor.MoveMode.MoveAnchor
        op_map = {
            "h": QTextCursor.MoveOperation.Left,
            "j": QTextCursor.MoveOperation.Down,
            "k": QTextCursor.MoveOperation.Up,
            "l": QTextCursor.MoveOperation.Right,
            "0": QTextCursor.MoveOperation.StartOfLine,
            "$": QTextCursor.MoveOperation.EndOfLine,
            "w": QTextCursor.MoveOperation.NextWord,
            "b": QTextCursor.MoveOperation.PreviousWord,
        }
        if text in op_map:
            c = self.textCursor()
            c.movePosition(op_map[text], mode)
            self.setTextCursor(c)
            return True
        return False

    def _vim_text_object(self, op: str, obj: str) -> None:
        c = self.textCursor()
        if obj == "w":
            c.select(QTextCursor.SelectionType.WordUnderCursor)
        elif obj == '"':
            line = c.block().text()
            col = c.positionInBlock()
            l_q = line.rfind('"', 0, col)
            r_q = line.find('"', col)
            if l_q == -1 or r_q == -1 or l_q == r_q:
                return
            c.setPosition(c.block().position() + l_q + 1)
            c.setPosition(c.block().position() + r_q, QTextCursor.MoveMode.KeepAnchor)
        self._vim_register = c.selectedText()
        self._vim_reg_is_line = False
        c.removeSelectedText()
        self.setTextCursor(c)
        if op == "c":
            self._vim_state = "INSERT"
            self.status_message.emit("-- INSERT --", 2000)

    def _vim_delete_line(self) -> None:
        c = self.textCursor()
        c.movePosition(QTextCursor.MoveOperation.StartOfLine)
        c.movePosition(QTextCursor.MoveOperation.EndOfLine, QTextCursor.MoveMode.KeepAnchor)
        self._vim_register = c.selectedText()
        self._vim_reg_is_line = True
        c.removeSelectedText()
        if not c.atEnd():
            c.deleteChar()
        self.setTextCursor(c)

    def _vim_yank_line(self) -> None:
        self._vim_register = self.textCursor().block().text()
        self._vim_reg_is_line = True
        self.status_message.emit("1 line yanked", 1500)

    def _vim_paste(self) -> None:
        if not self._vim_register:
            return
        c = self.textCursor()
        if self._vim_reg_is_line:
            c.movePosition(QTextCursor.MoveOperation.EndOfLine)
            c.insertText("\n" + self._vim_register)
        else:
            c.insertText(self._vim_register)
        self.setTextCursor(c)

    def _execute_vim_command(self, cmd: str) -> None:
        if cmd == "w":
            self.save_requested.emit()
        elif cmd == "q":
            self.window().close()
        elif cmd in ("wq", "x"):
            self.save_requested.emit()
            self.window().close()
        elif cmd in ("e", "o"):
            self.window().open_file_minibuffer()
        elif cmd.startswith(("e ", "o ")):
            path_arg = cmd[2:].strip()
            if path_arg:
                from pathlib import Path
                self.window().open_file(str(Path(path_arg).expanduser()))
        elif cmd in ("enew", "new"):
            self.window().new_file()
        elif cmd == "tabnew":
            self.window().new_tab()
        elif cmd.startswith("tabnew "):
            from pathlib import Path
            self.window().new_tab(str(Path(cmd[7:].strip()).expanduser()))
        elif cmd in ("tabn", "tabnext"):
            self.window().next_tab()
        elif cmd in ("tabp", "tabprev"):
            self.window().prev_tab()
        elif cmd in ("tabc", "tabclose"):
            win = self.window()
            win.close_tab(win._active_pane().tab_bar.currentIndex())
        elif cmd in ("term", "terminal"):
            self.window().open_terminal_pane()
        elif cmd == "sp":
            self.split_h_requested.emit()
        elif cmd == "vsp":
            self.split_v_requested.emit()
        elif cmd.isdigit():
            self.goto_line(int(cmd))
        else:
            self.status_message.emit(f"Unknown command: :{cmd}", 2000)
