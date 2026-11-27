"""Interactive PTY terminal pane (PyQt6, optional pyte VT emulation).

When the optional ``pyte`` package is installed, the pane is a real VT100/xterm
emulator: cursor addressing, erase/clear, the alternate screen (``lf``, ``vim``,
``less``, ``htop``), line-editor redraws (zsh ZLE, bash readline) and window
resizing all work. Without ``pyte`` it falls back to the legacy append-only
renderer, which handles plain line output and colours only.

Environment switches:
  AGEMACS_TERM_CLEAN=1   start bash/zsh without rc files (old behaviour)
  AGEMACS_TERM_LEGACY=1  force the legacy renderer even if pyte is installed
"""

import copy
import os
import re
import sys

from PyQt6.QtCore import QProcess, QRegularExpression, QSocketNotifier, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeyEvent,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
)
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

try:  # optional dependency
    import pyte  # type: ignore
except Exception:  # pragma: no cover - depends on environment
    pyte = None

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")

DEFAULT_FG = "#c9d1d9"
DEFAULT_BG = "#0d1117"

# Index order: black red green yellow blue magenta cyan white (normal, then bright)
_ANSI16 = [
    "#484f58", "#ff7b72", "#3fb950", "#d29922", "#58a6ff", "#bc8cff", "#39c5cf", "#c9d1d9",
    "#6e7681", "#ffa198", "#56d364", "#e3b341", "#79c0ff", "#d2a8ff", "#56d4dd", "#f0f6fc",
]
_PYTE_NAMES = ["black", "red", "green", "brown", "blue", "magenta", "cyan", "white"]
_PYTE_COLORS = {name: _ANSI16[i] for i, name in enumerate(_PYTE_NAMES)}
_PYTE_COLORS.update({"bright" + name: _ANSI16[8 + i] for i, name in enumerate(_PYTE_NAMES)})
_PYTE_COLORS["yellow"] = _ANSI16[3]
_PYTE_COLORS["brightyellow"] = _ANSI16[11]

_PALETTES = {
    "dark": ("#c9d1d9", "#0d1117", list(_ANSI16)),
    # GitHub-light-like palette: readable on white, no neon
    "light": ("#1f2328", "#ffffff", [
        "#24292f", "#cf222e", "#116329", "#7d4e00", "#0550ae", "#8250df", "#1b7c83", "#6e7781",
        "#57606a", "#a40e26", "#1a7f37", "#633c01", "#0969da", "#a475f9", "#3192aa", "#8c959f",
    ]),
}


def set_terminal_theme(light: bool) -> None:
    """Switch the palette used by every terminal (call TerminalPane.apply_theme afterwards)."""
    global DEFAULT_FG, DEFAULT_BG
    DEFAULT_FG, DEFAULT_BG, colors = _PALETTES["light" if light else "dark"]
    _ANSI16[:] = colors
    for i, name in enumerate(_PYTE_NAMES):
        _PYTE_COLORS[name] = colors[i]
        _PYTE_COLORS["bright" + name] = colors[8 + i]
    _PYTE_COLORS["yellow"], _PYTE_COLORS["brightyellow"] = colors[3], colors[11]

# Private DEC modes as pyte stores them (mode << 5)
_DECCKM = 1 << 5          # application cursor keys
_DECTCEM = 25 << 5        # cursor visible
_BRACKETED_PASTE = 2004 << 5
_ALT_SCREEN_MODES = (47, 1047, 1049)


def _pyte_color(value: str, default: str) -> str:
    if not value or value == "default":
        return default
    if value in _PYTE_COLORS:
        return _PYTE_COLORS[value]
    if len(value) == 6:
        return "#" + value
    return default


if pyte is not None:

    class _VTScreen(pyte.Screen):
        """pyte screen with scrollback capture, alternate screen and DSR replies."""

        def __init__(self, columns: int, lines: int, reply_fn):
            super().__init__(columns, lines)
            self._reply = reply_fn
            self.scrolled_out: list = []   # rows that scrolled off the top, not yet rendered
            self.clear_scrollback = False
            self.in_alt = False
            self._saved_main = None
            self.title = ""

        # Scrollback: remember the top row before a full-screen scroll pushes it out.
        def index(self) -> None:
            top, bottom = self.margins or pyte.screens.Margins(0, self.lines - 1)
            if not self.in_alt and top == 0 and self.cursor.y == bottom:
                self.scrolled_out.append(copy.copy(self.buffer[0]))
            super().index()

        def erase_in_display(self, how: int = 0, *args, **kwargs) -> None:
            if how == 3:
                self.clear_scrollback = True
                self.scrolled_out.clear()
                how = 2
            super().erase_in_display(how, *args, **kwargs)

        def set_mode(self, *modes: int, **kwargs) -> None:
            if kwargs.get("private") and any(m in _ALT_SCREEN_MODES for m in modes):
                if not self.in_alt:
                    self._saved_main = (copy.deepcopy(self.buffer), copy.copy(self.cursor))
                    self.in_alt = True
                    self.erase_in_display(2)
            super().set_mode(*modes, **kwargs)

        def reset_mode(self, *modes: int, **kwargs) -> None:
            if kwargs.get("private") and any(m in _ALT_SCREEN_MODES for m in modes):
                if self.in_alt:
                    self.in_alt = False
                    if self._saved_main is not None:
                        buf, cur = self._saved_main
                        self.buffer.clear()
                        self.buffer.update(buf)
                        self.cursor = cur
                        self._saved_main = None
                    self.dirty.update(range(self.lines))
            super().reset_mode(*modes, **kwargs)

        def resize(self, lines=None, columns=None) -> None:
            self._saved_main = None if self.in_alt else self._saved_main
            super().resize(lines, columns)

        def select_graphic_rendition(self, *attrs: int, **kwargs) -> None:
            # pyte 0.8 passes private=True for xterm "CSI > ... m" (modifyOtherKeys);
            # those are not colours, ignore them.
            if kwargs.get("private"):
                return
            super().select_graphic_rendition(*attrs)

        def write_process_input(self, data: str) -> None:
            self._reply(data.encode("utf-8"))

        def set_title(self, param: str) -> None:
            self.title = param


class _TerminalHighlighter(QSyntaxHighlighter):
    """Subtle syntax highlighting for the legacy console renderer."""

    def __init__(self, doc):
        super().__init__(doc)
        self.rules: list[tuple[QRegularExpression, QTextCharFormat]] = []

        prompt_fmt = QTextCharFormat()
        prompt_fmt.setForeground(QColor("#7ee787"))
        prompt_fmt.setFontWeight(QFont.Weight.Bold)
        self.rules.append((QRegularExpression(r"^\$ "), prompt_fmt))

        flag_fmt = QTextCharFormat()
        flag_fmt.setForeground(QColor("#79c0ff"))
        self.rules.append((QRegularExpression(r"\s--?[a-zA-Z0-9_-]+"), flag_fmt))

        err_fmt = QTextCharFormat()
        err_fmt.setForeground(QColor("#ff7b72"))
        self.rules.append((QRegularExpression(r"\b(error|Error|ERROR|failed|No such file)\b"), err_fmt))

    def highlightBlock(self, text: str) -> None:
        for pat, fmt in self.rules:
            it = pat.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)


_SPECIAL_KEYS = {
    Qt.Key.Key_Return: b"\r",
    Qt.Key.Key_Enter: b"\r",
    Qt.Key.Key_Backspace: b"\x7f",
    Qt.Key.Key_Tab: b"\t",
    Qt.Key.Key_Backtab: b"\x1b[Z",
    Qt.Key.Key_Escape: b"\x1b",
    Qt.Key.Key_Insert: b"\x1b[2~",
    Qt.Key.Key_Delete: b"\x1b[3~",
    Qt.Key.Key_PageUp: b"\x1b[5~",
    Qt.Key.Key_PageDown: b"\x1b[6~",
    Qt.Key.Key_F1: b"\x1bOP",
    Qt.Key.Key_F2: b"\x1bOQ",
    Qt.Key.Key_F3: b"\x1bOR",
    Qt.Key.Key_F4: b"\x1bOS",
    Qt.Key.Key_F5: b"\x1b[15~",
    Qt.Key.Key_F6: b"\x1b[17~",
    Qt.Key.Key_F7: b"\x1b[18~",
    Qt.Key.Key_F8: b"\x1b[19~",
    Qt.Key.Key_F9: b"\x1b[20~",
    Qt.Key.Key_F10: b"\x1b[21~",
    Qt.Key.Key_F11: b"\x1b[23~",
    Qt.Key.Key_F12: b"\x1b[24~",
}
# Cursor keys: final byte; sent as CSI x normally, SS3 x in application mode.
_CURSOR_KEYS = {
    Qt.Key.Key_Up: b"A",
    Qt.Key.Key_Down: b"B",
    Qt.Key.Key_Right: b"C",
    Qt.Key.Key_Left: b"D",
    Qt.Key.Key_Home: b"H",
    Qt.Key.Key_End: b"F",
}


class _PtyConsole(QPlainTextEdit):
    """QPlainTextEdit that forwards keystrokes directly to a PTY fd."""

    def __init__(self, send_fn, parent=None):
        super().__init__(parent)
        self._send = send_fn
        self._cx_prefix = False
        self.app_cursor = lambda: False      # set by TerminalPane in VT mode
        self.bracketed_paste = lambda: False
        self.on_font_changed = None
        self.vt_mode = False
        font = QFont("IBM Plex Mono", 10)
        font.setStyleHint(QFont.StyleHint.TypeWriter)
        if "IBM Plex Mono" not in QFontDatabase.families():
            font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
            font.setPointSize(10)
        self.setFont(font)
        self.apply_colors()

    def apply_colors(self) -> None:
        self.setStyleSheet(f"background-color: {DEFAULT_BG}; color: {DEFAULT_FG}; border: none; padding: 6px;")

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            f = self.font()
            f.setPointSize(max(7, min(28, f.pointSize() + (1 if event.angleDelta().y() > 0 else -1))))
            self.setFont(f)
            if self.on_font_changed:
                self.on_font_changed()
            event.accept()
            return
        super().wheelEvent(event)

    def focusNextPrevChild(self, nxt: bool) -> bool:
        return False  # Tab goes to the shell, not to the next widget

    def _paste(self) -> None:
        clip = QApplication.clipboard().text()
        if not clip:
            return
        data = clip.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8")
        if self.bracketed_paste():
            data = b"\x1b[200~" + data + b"\x1b[201~"
        self._send(data)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        alt = bool(mods & Qt.KeyboardModifier.AltModifier)
        if ctrl and key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            event.ignore()
            return
        if self._cx_prefix:
            self._cx_prefix = False
            win = self.window()
            if key == Qt.Key.Key_0:
                self.parent()._close_self()
                return
            if key == Qt.Key.Key_1 and hasattr(win, "close_other_panes"):
                win.close_other_panes()
                return
            if key == Qt.Key.Key_2 and hasattr(win, "split_pane"):
                win.split_pane(Qt.Orientation.Vertical)
                return
            if key == Qt.Key.Key_3 and hasattr(win, "split_pane"):
                win.split_pane(Qt.Orientation.Horizontal)
                return
            if key == Qt.Key.Key_O and hasattr(win, "focus_next_pane"):
                win.focus_next_pane()
                return
            self._send(b"\x18")  # Forward Ctrl+X if not 0/1/2/3/o
        if ctrl and not shift and key == Qt.Key.Key_X:
            self._cx_prefix = True
            return
        # Clipboard: Ctrl+Shift+C / Ctrl+Shift+V, Shift+Insert
        if ctrl and shift and key == Qt.Key.Key_C:
            sel = self.textCursor().selectedText().replace(" ", "\n")
            if sel:
                QApplication.clipboard().setText(sel)
            return
        if (ctrl and shift and key == Qt.Key.Key_V) or (shift and key == Qt.Key.Key_Insert):
            self._paste()
            return
        # Local scrollback: Shift+PageUp / Shift+PageDown
        if shift and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            sb = self.verticalScrollBar()
            step = sb.pageStep() * (-1 if key == Qt.Key.Key_PageUp else 1)
            sb.setValue(sb.value() + step)
            return
        if ctrl and key == Qt.Key.Key_L and not self.vt_mode:
            # Legacy renderer cannot interpret the shell's clear sequence.
            self.clear()
            self._send(b"\x0c")
            return

        prefix = b"\x1b" if alt else b""
        if key in _CURSOR_KEYS:
            final = _CURSOR_KEYS[key]
            mod = 1 + (1 if shift else 0) + (2 if alt else 0) + (4 if ctrl else 0)
            if mod > 1:
                self._send(b"\x1b[1;" + str(mod).encode() + final)
            elif self.app_cursor():
                self._send(b"\x1bO" + final)
            else:
                self._send(b"\x1b[" + final)
            return
        if key in _SPECIAL_KEYS:
            seq = _SPECIAL_KEYS[key]
            if key == Qt.Key.Key_Backspace and ctrl:
                seq = b"\x08"
            self._send(prefix + seq)
            return
        if ctrl:
            # Ctrl+letter and the usual control punctuation
            if Qt.Key.Key_A <= key <= Qt.Key.Key_Z:
                self._send(prefix + bytes([key - Qt.Key.Key_A + 1]))
                return
            ctrl_map = {
                Qt.Key.Key_Space: b"\x00", Qt.Key.Key_At: b"\x00",
                Qt.Key.Key_BracketLeft: b"\x1b", Qt.Key.Key_Backslash: b"\x1c",
                Qt.Key.Key_BracketRight: b"\x1d", Qt.Key.Key_AsciiCircum: b"\x1e",
                Qt.Key.Key_Underscore: b"\x1f", Qt.Key.Key_Minus: b"\x1f",
                Qt.Key.Key_Slash: b"\x1f", Qt.Key.Key_Question: b"\x7f",
            }
            if key in ctrl_map:
                self._send(prefix + ctrl_map[key])
                return
        txt = event.text()
        if txt:
            self._send(prefix + txt.encode("utf-8"))


class TerminalPane(QWidget):
    """Embedded real PTY shell terminal pane."""

    def __init__(self, cwd: str, parent=None):
        super().__init__(parent)
        self._master_fd: int | None = None
        self._pid: int | None = None
        self._proc: QProcess | None = None
        self._win_pty = None
        self._win_pipe_buf: str = ""
        self._notifier = None
        self._screen = None
        self._stream = None
        self._rows, self._cols = 24, 80
        self._scrollback_limit = 5000

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(8, 4, 8, 4)
        self._title = QLabel("● Terminal")
        self._title.setMinimumWidth(0)
        from PyQt6.QtWidgets import QSizePolicy
        self._title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._title.setStyleSheet("color: #58a6ff; font-weight: bold;")
        header.addWidget(self._title)
        header.addStretch()
        btn_close = QPushButton("✕")
        btn_close.setMinimumWidth(24)
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.setStyleSheet("background: transparent; color: #8b949e; border: none; padding: 0px;")
        btn_close.clicked.connect(self._close_self)
        header.addWidget(btn_close)

        self.console = _PtyConsole(self._write_bytes, self)
        self.input = self.console  # For focus compatibility
        layout.addLayout(header)
        layout.addWidget(self.console)

        use_vt = pyte is not None and os.environ.get("AGEMACS_TERM_LEGACY") != "1"
        if use_vt:
            self._setup_vt()
        else:
            self._highlighter = _TerminalHighlighter(self.console.document())

        # Coalesce bursts of output into one repaint.
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(8)
        self._render_timer.timeout.connect(self._render)

        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(30)
        self._resize_timer.timeout.connect(self._apply_size)

        if os.name == "nt":
            self._spawn_windows(cwd)
        else:
            self._spawn_posix(cwd)

    # ------------------------------------------------------------------ setup
    def _setup_vt(self) -> None:
        self._screen = _VTScreen(self._cols, self._rows, self._write_bytes)
        self._stream = pyte.ByteStream(self._screen)
        self._screen_blocks = 0
        c = self.console
        c.vt_mode = True
        c.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        c.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        c.setReadOnly(True)
        c.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        c.setCursorWidth(0)
        c.setUndoRedoEnabled(False)
        c.app_cursor = lambda: _DECCKM in self._screen.mode
        c.bracketed_paste = lambda: _BRACKETED_PASTE in self._screen.mode
        c.on_font_changed = self._schedule_resize
        c.document().setDocumentMargin(0)

    def _spawn_posix(self, cwd: str) -> None:
        import pty

        env = dict(os.environ)
        env["TERM"] = "xterm-256color"
        env["COLORTERM"] = "truecolor"
        env["TERM_PROGRAM"] = "agemacs"
        env.pop("COLUMNS", None)
        env.pop("LINES", None)
        if getattr(sys, "frozen", False):
            env.pop("QT_PLUGIN_PATH", None)
            env.pop("QML2_IMPORT_PATH", None)
        shell = env.get("SHELL") or ""
        if not shell or not os.access(shell, os.X_OK):
            shell = next((s for s in ("/bin/bash", "/bin/zsh", "/bin/sh") if os.access(s, os.X_OK)), "/bin/sh")
        name = os.path.basename(shell)
        args = [shell, "-i"]
        if env.get("AGEMACS_TERM_CLEAN") == "1":
            env["PS1"] = "$ "
            if name == "bash":
                args = [shell, "--norc", "--noprofile", "-i"]
            elif name == "zsh":
                args = [shell, "-f", "-i"]
        elif name in ("bash", "zsh") and sys.platform == "darwin":
            args = [shell, "-l", "-i"]  # macOS terminals start login shells

        # pty.fork() does setsid() + makes the slave the controlling terminal,
        # so job control, Ctrl+C and SIGWINCH work.
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.chdir(cwd)
            except OSError:
                pass
            try:
                os.execvpe(shell, args, env)
            finally:
                os._exit(127)
        self._master_fd = master
        self._pid = pid
        self._set_winsize(self._rows, self._cols)
        self._notifier = QSocketNotifier(master, QSocketNotifier.Type.Read, self)
        self._notifier.activated.connect(self._on_pty_read)

    def _spawn_windows(self, cwd: str) -> None:
        shell = os.environ.get("COMSPEC", "cmd.exe")
        try:
            import winpty  # type: ignore

            self._win_pty = winpty.PtyProcess.spawn(shell, cwd=cwd, dimensions=(self._rows, self._cols))
            if self._screen is not None:
                self._stream = pyte.Stream(self._screen)  # winpty yields str
            self._win_timer = QTimer(self)
            self._win_timer.timeout.connect(self._on_win_pty_read)
            self._win_timer.start(20)
        except Exception:
            self._win_pty = None
            # Plain pipes: no terminal semantics, use the legacy renderer.
            self._screen = None
            self.console.vt_mode = False
            self.console.setReadOnly(True)
            self.console.setCursorWidth(1)
            self._proc = QProcess(self)
            self._proc.setWorkingDirectory(cwd)
            self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
            self._proc.readyReadStandardOutput.connect(self._on_win_output)
            self._proc.finished.connect(lambda *_: self._on_child_exit())
            self._proc.start(shell)

    # ------------------------------------------------------------------- I/O
    def _write_win_pipe(self, data: bytes) -> None:
        """Buffer typed input for plain-pipe cmd.exe and submit lines with CRLF."""
        if not self._proc or data.startswith(b"\x1b"):
            return
        cur = self.console.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        for ch in data.decode("utf-8", errors="replace"):
            if ch in ("\r", "\n"):
                for _ in self._win_pipe_buf:
                    cur.deletePreviousChar()
                line = self._win_pipe_buf
                self._win_pipe_buf = ""
                self._proc.write((line + "\r\n").encode("utf-8"))
            elif ch in ("\x7f", "\x08"):
                if self._win_pipe_buf:
                    self._win_pipe_buf = self._win_pipe_buf[:-1]
                    cur.deletePreviousChar()
            elif ch == "\x03":
                for _ in self._win_pipe_buf:
                    cur.deletePreviousChar()
                self._win_pipe_buf = ""
                cur.insertText("^C\n")
            elif ch == "\t" or ch >= " ":
                self._win_pipe_buf += ch
                cur.insertText(ch)
        self.console.setTextCursor(cur)
        self.console.ensureCursorVisible()

    def _write_bytes(self, data: bytes) -> None:
        try:
            if self._master_fd is not None:
                while data:
                    n = os.write(self._master_fd, data)
                    data = data[n:]
            elif self._win_pty is not None:
                self._win_pty.write(data.decode("utf-8", errors="replace"))
            elif self._proc is not None:
                self._write_win_pipe(data)
        except OSError:
            pass
        if self._screen is not None:
            self._scroll_to_bottom()

    def _on_pty_read(self) -> None:
        if self._master_fd is None:
            return
        try:
            raw = os.read(self._master_fd, 65536)
        except OSError:
            raw = b""
        if not raw:  # EOF / EIO: shell exited
            self._on_child_exit()
            return
        self._feed(raw)

    def _on_win_pty_read(self) -> None:
        if self._win_pty is None:
            return
        try:
            if not self._win_pty.isalive():
                self._win_timer.stop()
                self._on_child_exit()
                return
            chunk = self._win_pty.read(65536, blocking=False)
        except Exception:
            return
        if chunk:
            self._feed(chunk)

    def _feed(self, data) -> None:
        if self._screen is not None:
            try:
                self._stream.feed(data)
            except Exception:  # never let a parser quirk kill the pane
                pass
            if not self._render_timer.isActive():
                self._render_timer.start()
        else:
            if isinstance(data, bytes):
                if not hasattr(self, "_legacy_decoder"):
                    import codecs

                    self._legacy_decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
                data = self._legacy_decoder.decode(data)
            self._append_ansi_text(data)

    def _on_child_exit(self) -> None:
        if self._notifier is not None:
            self._notifier.setEnabled(False)
        if self._pid is not None:
            try:
                os.waitpid(self._pid, os.WNOHANG)
            except OSError:
                pass
        if self._screen is not None:
            self._render()
        c = self.console.textCursor()
        c.movePosition(QTextCursor.MoveOperation.End)
        c.insertText("\n[process exited]")
        self._screen = None

    # ---------------------------------------------------------------- sizing
    def _set_winsize(self, rows: int, cols: int) -> None:
        if self._master_fd is not None:
            import fcntl
            import struct
            import termios

            try:
                fcntl.ioctl(self._master_fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            except OSError:
                pass
        elif self._win_pty is not None:
            try:
                self._win_pty.setwinsize(rows, cols)
            except Exception:
                pass

    def _schedule_resize(self) -> None:
        self._resize_timer.start()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._schedule_resize()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._schedule_resize()

    def _apply_size(self) -> None:
        vp = self.console.viewport()
        fm = self.console.fontMetrics()
        cw = max(1, fm.horizontalAdvance("M"))
        lh = max(1, fm.lineSpacing())
        cols = max(20, vp.width() // cw)
        rows = max(4, vp.height() // lh)
        if (rows, cols) == (self._rows, self._cols):
            return
        self._rows, self._cols = rows, cols
        if self._screen is not None:
            self._screen.resize(rows, cols)
            self._screen.dirty.update(range(rows))
            self._render()
        self._set_winsize(rows, cols)  # kernel sends SIGWINCH to the foreground job

    # ------------------------------------------------------------- rendering
    def _fmt_for(self, ch, is_cursor: bool) -> QTextCharFormat:
        fg = _pyte_color(ch.fg, DEFAULT_FG)
        bg = _pyte_color(ch.bg, DEFAULT_BG)
        if ch.bold and ch.fg in _PYTE_NAMES:
            fg = _PYTE_COLORS["bright" + ch.fg]
        if ch.reverse != is_cursor:
            fg, bg = bg, fg
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(fg))
        if bg != DEFAULT_BG:
            fmt.setBackground(QColor(bg))
        if ch.bold:
            fmt.setFontWeight(QFont.Weight.Bold)
        if ch.italics:
            fmt.setFontItalic(True)
        if ch.underscore:
            fmt.setFontUnderline(True)
        if ch.strikethrough:
            fmt.setFontStrikeOut(True)
        return fmt

    def _insert_row(self, cur: QTextCursor, row, cursor_x: int | None) -> None:
        cols = self._screen.columns
        default = self._screen.default_char
        # Trim trailing blank default cells (keeps selection/copy clean).
        last = -1
        for x in range(cols):
            ch = row[x]
            if ch.data not in ("", " ") or ch.bg != "default" or ch.reverse:
                last = x
        if cursor_x is not None:
            last = max(last, min(cursor_x, cols - 1))
        run_text, run_key, run_fmt = [], None, None
        for x in range(last + 1):
            ch = row[x] if x in row else default
            if ch.data == "":  # right half of a wide character
                continue
            is_cur = cursor_x is not None and x == cursor_x
            key = (ch.fg, ch.bg, ch.bold, ch.italics, ch.underscore, ch.strikethrough, ch.reverse, is_cur)
            if key != run_key:
                if run_text:
                    cur.insertText("".join(run_text), run_fmt)
                run_text, run_key, run_fmt = [], key, self._fmt_for(ch, is_cur)
            run_text.append(ch.data)
        if run_text:
            cur.insertText("".join(run_text), run_fmt)

    def _scroll_to_bottom(self) -> None:
        sb = self.console.verticalScrollBar()
        sb.setValue(sb.maximum())

    def apply_theme(self) -> None:
        """Re-colour after set_terminal_theme()."""
        self.console.apply_colors()
        if getattr(self, "_screen", None) is not None:
            self._screen.dirty.update(range(self._rows))
            self._render()

    def _render(self) -> None:
        scr = self._screen
        if scr is None:
            return
        doc = self.console.document()
        sb = self.console.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 2

        cur = QTextCursor(doc)
        cur.beginEditBlock()
        if scr.clear_scrollback:
            doc.clear()
            self._screen_blocks = 0
            scr.clear_scrollback = False
        # Remove the previously rendered live screen region.
        if self._screen_blocks:
            start_block = doc.findBlockByNumber(doc.blockCount() - self._screen_blocks)
            cur.setPosition(start_block.position())
            if start_block.blockNumber() > 0:
                cur.movePosition(QTextCursor.MoveOperation.Left)  # take the preceding newline too
            cur.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
            cur.removeSelectedText()
        else:
            cur.movePosition(QTextCursor.MoveOperation.End)
        first = doc.isEmpty()

        def newline():
            nonlocal first
            if first:
                first = False
            else:
                cur.insertBlock()

        # Commit rows that scrolled off into scrollback.
        for row in scr.scrolled_out:
            newline()
            self._insert_row(cur, row, None)
        scr.scrolled_out.clear()

        show_cursor = _DECTCEM in scr.mode
        cy, cx = scr.cursor.y, scr.cursor.x
        for y in range(scr.lines):
            newline()
            self._insert_row(cur, scr.buffer[y], cx if (show_cursor and y == cy) else None)
        self._screen_blocks = scr.lines
        scr.dirty.clear()

        # Bound scrollback.
        excess = doc.blockCount() - (self._scrollback_limit + scr.lines)
        if excess > 0:
            trim = QTextCursor(doc)
            trim.movePosition(QTextCursor.MoveOperation.Start)
            trim.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor, excess)
            trim.removeSelectedText()
        cur.endEditBlock()

        if scr.title:
            self._title.setText("● " + scr.title)
        if at_bottom:
            self._scroll_to_bottom()

    # ------------------------------------------------------- legacy renderer
    def _append_ansi_text(self, text: str) -> None:
        decoded = text.replace("\r\n", "\n").replace("\x07", "")
        # Minimal clear-screen support: \e[2J / \e[3J wipes the view.
        clears = list(re.finditer(r"\x1b\[[23]J", decoded))
        if clears:
            self.console.clear()
            decoded = decoded[clears[-1].end():]
        # Carriage return without newline: overwrite the current line.
        decoded = re.sub(r"[^\n]*\r(?!\n)", "", decoded)
        decoded = decoded.replace("\r", "")
        # Strip non-SGR ANSI sequences (keep \x1b[...m for colors)
        decoded = re.sub(r"\x1b\[[0-9;?]*[a-ln-zA-Z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", decoded)
        ansi_colors = {30 + i: _ANSI16[i] for i in range(8)}
        ansi_colors.update({90 + i: _ANSI16[8 + i] for i in range(8)})
        if not hasattr(self, "_cur_fmt"):
            self._cur_fmt = QTextCharFormat()
        c = self.console.textCursor()
        c.movePosition(c.MoveOperation.End)
        parts = re.split(r"(\x1b\[[0-9;]*m)", decoded)
        for part in parts:
            if part.startswith("\x1b[") and part.endswith("m"):
                codes = [int(x) for x in part[2:-1].split(";") if x.isdigit()] or [0]
                i = 0
                while i < len(codes):
                    code = codes[i]
                    if code == 0:
                        self._cur_fmt = QTextCharFormat()
                    elif code == 1:
                        self._cur_fmt.setFontWeight(QFont.Weight.Bold)
                    elif code == 39:
                        self._cur_fmt.clearForeground()
                    elif code in ansi_colors:
                        self._cur_fmt.setForeground(QColor(ansi_colors[code]))
                    elif code == 38 and i + 2 < len(codes) and codes[i + 1] == 5:
                        n = codes[i + 2]
                        if n < 16:
                            self._cur_fmt.setForeground(QColor(_ANSI16[n]))
                        elif 16 <= n <= 231:
                            n -= 16
                            self._cur_fmt.setForeground(QColor((n // 36) * 51, ((n % 36) // 6) * 51, (n % 6) * 51))
                        elif 232 <= n <= 255:
                            v = 8 + (n - 232) * 10
                            self._cur_fmt.setForeground(QColor(v, v, v))
                        i += 2
                    elif code == 38 and i + 4 < len(codes) and codes[i + 1] == 2:
                        self._cur_fmt.setForeground(QColor(codes[i + 2], codes[i + 3], codes[i + 4]))
                        i += 4
                    i += 1
                continue
            for ch in part:
                if ch == "\x08":
                    c.deletePreviousChar()
                else:
                    c.insertText(ch, self._cur_fmt)
        self.console.setTextCursor(c)
        self.console.ensureCursorVisible()

    def _on_win_output(self) -> None:
        if self._proc:
            data = (
                bytes(self._proc.readAllStandardOutput())
                .decode("utf-8", errors="replace")
                .replace("\r\n", "\n")
                .replace("\r", "")
            )
            self.console.moveCursor(self.console.textCursor().MoveOperation.End)
            self.console.insertPlainText(data)
            self.console.ensureCursorVisible()

    # ------------------------------------------------------------------ close
    def _close_self(self) -> None:
        if self._master_fd is not None:
            if self._notifier is not None:
                self._notifier.setEnabled(False)
            try:
                os.close(self._master_fd)
            except OSError:
                pass
            self._master_fd = None
        if self._pid is not None:
            import signal

            try:
                os.kill(self._pid, signal.SIGHUP)
                os.waitpid(self._pid, os.WNOHANG)
            except OSError:
                pass
            self._pid = None
        if getattr(self, "_win_pty", None) is not None:
            if hasattr(self, "_win_timer"):
                self._win_timer.stop()
            try:
                self._win_pty.close()
            except Exception:
                pass
            self._win_pty = None
        if self._proc is not None:
            self._proc.kill()
        self._screen = None
        self.setParent(None)
        self.deleteLater()
