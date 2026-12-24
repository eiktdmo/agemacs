"""Emacs and Vim keybinding mode mixin for CodeEditor."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent, QTextCursor
from PyQt6.QtWidgets import QApplication


_MODIFIER_KEYS = (
    Qt.Key.Key_Shift,
    Qt.Key.Key_Control,
    Qt.Key.Key_Alt,
    Qt.Key.Key_Meta,
    Qt.Key.Key_AltGr,
)


class KeyModesMixin:
    """Provides Emacs (including rectangle ops) and Vim keybinding handlers."""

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
            self._universal_arg = None
            self._mark_pos = None
            cursor = self.textCursor()
            cursor.clearSelection()
            self.setTextCursor(cursor)
            self.status_message.emit("Quit", 1500)
            return True

        # Handle active prefix states
        if self._prefix_state:
            if key in _MODIFIER_KEYS:
                return True
        if self._prefix_state == "C-u":
            if ctrl and key == Qt.Key.Key_U:
                self._universal_arg = (self._universal_arg or 4) * 4
                self.status_message.emit(f"C-u {self._universal_arg} -", 2000)
                return True
            if not ctrl and not alt and event.text().isdigit():
                d = int(event.text())
                if getattr(self, "_u_digits", False):
                    self._universal_arg = (self._universal_arg or 0) * 10 + d
                else:
                    self._universal_arg = d
                    self._u_digits = True
                self.status_message.emit(f"C-u {self._universal_arg} -", 2000)
                return True
            self._prefix_state = ""
            self._u_digits = False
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
            if ctrl and key == Qt.Key.Key_X:
                self._exchange_point_and_mark()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_B:
                self.switch_buffer_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_K:
                self.kill_buffer_requested.emit()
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
            if not ctrl and not alt and key == Qt.Key.Key_N:
                self.next_error_requested.emit()
                return True
            if not ctrl and not alt and key == Qt.Key.Key_P:
                self.prev_error_requested.emit()
                return True
            return True

        if self._prefix_state == "M-s":
            self._prefix_state = ""
            if not ctrl and not alt and key == Qt.Key.Key_O:
                self.occur_requested.emit()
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

        # Start C-x / C-u prefix
        if ctrl and key == Qt.Key.Key_X:
            self._prefix_state = "C-x"
            self.status_message.emit("C-x -", 3000)
            return True
        if ctrl and key == Qt.Key.Key_U:
            self._prefix_state = "C-u"
            self._universal_arg = 4
            self._u_digits = False
            self.status_message.emit("C-u 4 -", 2000)
            return True

        rep = getattr(self, "_universal_arg", None)
        if rep is not None and key not in _MODIFIER_KEYS:
            self._universal_arg = None
            if not ctrl and not alt and event.text() and event.text().isprintable():
                self.textCursor().insertText(event.text() * max(1, rep))
                return True
        else:
            rep = 1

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
            for _ in range(max(1, rep)):
                self._move_emacs(QTextCursor.MoveOperation.Right)
            return True
        if ctrl and key == Qt.Key.Key_B:
            for _ in range(max(1, rep)):
                self._move_emacs(QTextCursor.MoveOperation.Left)
            return True
        if ctrl and key == Qt.Key.Key_N:
            for _ in range(max(1, rep)):
                self._move_emacs(QTextCursor.MoveOperation.Down)
            return True
        if ctrl and key == Qt.Key.Key_P:
            for _ in range(max(1, rep)):
                self._move_emacs(QTextCursor.MoveOperation.Up)
            return True

        # Word motion: Alt+F / Alt+B
        if alt and key == Qt.Key.Key_F:
            for _ in range(max(1, rep)):
                self._move_emacs(QTextCursor.MoveOperation.NextWord)
            return True
        if alt and key == Qt.Key.Key_B:
            for _ in range(max(1, rep)):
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

        # Go to line prefix: Alt+G, Search prefix: Alt+S
        if alt and key == Qt.Key.Key_G:
            self._prefix_state = "M-g"
            self.status_message.emit("M-g -", 2000)
            return True
        if alt and key == Qt.Key.Key_S:
            self._prefix_state = "M-s"
            self.status_message.emit("M-s -", 2000)
            return True
        if alt and key == Qt.Key.Key_Q:
            self._fill_paragraph()
            return True
        if alt and key == Qt.Key.Key_U:
            self._transform_word("upper")
            return True
        if alt and key == Qt.Key.Key_L:
            self._transform_word("lower")
            return True
        if alt and key == Qt.Key.Key_C:
            self._transform_word("cap")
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
        clip_txt = QApplication.clipboard().text()
        last_seen = getattr(type(self), "_last_clipboard_seen", "")
        if clip_txt and clip_txt != last_seen:
            text = clip_txt
            type(self)._last_clipboard_seen = clip_txt
        else:
            text = self._kill_ring[-1] if self._kill_ring else clip_txt
        if text:
            c = self.textCursor()
            start = c.position()
            c.insertText(text)
            self._last_yank_range = (start, c.position())
            self._last_yank_rev = self.document().revision()
            self._kill_ring_idx = len(self._kill_ring) - 1
            self._mark_pos = None

    def _yank_pop(self) -> None:
        if not self._kill_ring or self._last_yank_range is None:
            self.status_message.emit("No previous yank to cycle", 2000)
            return
        start, end = self._last_yank_range
        c = self.textCursor()
        if (
            self.document().revision() != getattr(self, "_last_yank_rev", -1)
            or c.position() != end
            or start < 0
            or end > self.document().characterCount()
        ):
            self._last_yank_range = None
            self.status_message.emit("No previous yank to cycle", 2000)
            return
        self._kill_ring_idx = (self._kill_ring_idx - 1) % len(self._kill_ring)
        new_text = self._kill_ring[self._kill_ring_idx]
        c.setPosition(start)
        c.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(new_text)
        self._last_yank_range = (start, c.position())
        self._last_yank_rev = self.document().revision()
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

    def _comment_token(self) -> str:
        fp = getattr(self, "_file_path", None)
        ext = fp.suffix.lower() if fp is not None else ""
        if getattr(self, "_is_tex", False) or ext in {".tex", ".ltx", ".sty", ".cls", ".bib", ".m"}:
            return "%"
        if getattr(self, "_is_typst", False) or ext in {
            ".typ", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp",
            ".js", ".ts", ".jsx", ".tsx", ".java", ".go", ".cs", ".swift", ".kt",
        }:
            return "//"
        if ext in {".el", ".lisp", ".scm", ".clj"}:
            return ";"
        if ext in {".f90", ".f95", ".f03", ".f08"}:
            return "!"
        if ext in {".sql", ".lua", ".hs"}:
            return "--"
        return "#"

    def toggle_comment(self) -> None:
        tok = self._comment_token()
        c = self.textCursor()
        start_pos = min(c.position(), c.anchor())
        end_pos = max(c.position(), c.anchor())
        start_block = self.document().findBlock(start_pos).blockNumber()
        end_block = self.document().findBlock(end_pos).blockNumber()

        c.beginEditBlock()
        all_commented = True
        for b_num in range(start_block, end_block + 1):
            txt = self.document().findBlockByNumber(b_num).text().lstrip()
            if txt and not txt.startswith(tok):
                all_commented = False
                break

        for b_num in range(start_block, end_block + 1):
            block = self.document().findBlockByNumber(b_num)
            bc = QTextCursor(block)
            if all_commented:
                idx = block.text().find(tok)
                if idx != -1:
                    bc.setPosition(block.position() + idx)
                    tlen = len(tok)
                    remove_len = tlen + 1 if block.text()[idx : idx + tlen + 1] == f"{tok} " else tlen
                    bc.setPosition(block.position() + idx + remove_len, QTextCursor.MoveMode.KeepAnchor)
                    bc.removeSelectedText()
            else:
                bc.insertText(f"{tok} ")
        c.endEditBlock()

    def _exchange_point_and_mark(self) -> None:
        if self._mark_pos is None:
            self.status_message.emit("No mark set", 1500)
            return
        cur = self.textCursor().position()
        target = max(0, min(self._mark_pos, self.document().characterCount() - 1))
        self._mark_pos = cur
        c = self.textCursor()
        c.setPosition(target)
        self.setTextCursor(c)

    def _transform_word(self, mode: str) -> None:
        c = self.textCursor()
        c.movePosition(QTextCursor.MoveOperation.NextWord, QTextCursor.MoveMode.KeepAnchor)
        w = c.selectedText()
        if not w:
            return
        if mode == "upper":
            nw = w.upper()
        elif mode == "lower":
            nw = w.lower()
        else:
            nw = w.capitalize()
        c.insertText(nw)
        self.setTextCursor(c)

    def _fill_paragraph(self, width: int = 80) -> None:
        import textwrap

        c = self.textCursor()
        doc = self.document()
        cur_bn = c.blockNumber()
        total = doc.blockCount()
        start_bn = cur_bn
        while start_bn > 0 and doc.findBlockByNumber(start_bn - 1).text().strip():
            start_bn -= 1
        end_bn = cur_bn
        while end_bn + 1 < total and doc.findBlockByNumber(end_bn + 1).text().strip():
            end_bn += 1
        lines = [doc.findBlockByNumber(i).text() for i in range(start_bn, end_bn + 1)]
        if not any(ln.strip() for ln in lines):
            return
        first_s = lines[0].lstrip()
        tok = self._comment_token() if hasattr(self, "_comment_token") else "#"
        prefix = f"{tok} " if first_s.startswith(tok) else ""
        if prefix:
            cleaned = [ln.lstrip()[len(tok):].lstrip() if ln.lstrip().startswith(tok) else ln.strip() for ln in lines]
        else:
            cleaned = [ln.strip() for ln in lines]
        body = " ".join(x for x in cleaned if x)
        wrapped = textwrap.fill(
            body,
            width=max(20, width - len(prefix)),
            initial_indent=prefix,
            subsequent_indent=prefix,
        )
        b0 = doc.findBlockByNumber(start_bn)
        b1 = doc.findBlockByNumber(end_bn)
        ec = QTextCursor(b0)
        ec.setPosition(b0.position())
        ec.setPosition(b1.position() + len(b1.text()), QTextCursor.MoveMode.KeepAnchor)
        ec.beginEditBlock()
        ec.insertText(wrapped)
        ec.endEditBlock()
        self.setTextCursor(ec)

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

        type(self)._shared_rect_buffer = rect_lines
        self._rect_buffer = rect_lines
        self._mark_pos = None
        c = self.textCursor()
        c.clearSelection()
        self.setTextCursor(c)

    def _yank_rectangle(self) -> None:
        buf = type(self)._shared_rect_buffer or self._rect_buffer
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
            if key in _MODIFIER_KEYS:
                return True
            pending = self._vim_pending
            self._vim_pending = ""
            if pending == "C-w" and text == "w":
                self.next_pane_requested.emit()
                return True
            if pending == "C-w" and text == "v":
                self.split_v_requested.emit()
                return True
            if pending == "C-w" and text == "s":
                self.split_h_requested.emit()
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
                self._vim_register = c.selectedText().replace("\u2029", "\n")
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
            self.window().vim_quit(save=False)
        elif cmd in ("wq", "x"):
            self.window().vim_quit(save=True)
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
