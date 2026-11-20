"""Interactive PTY terminal pane (pure Python stdlib + PyQt6)."""

import os
import re
from PyQt6.QtCore import QProcess, QRegularExpression, QSocketNotifier, Qt
from PyQt6.QtGui import QColor, QFont, QKeyEvent, QSyntaxHighlighter, QTextCharFormat
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")


class _TerminalHighlighter(QSyntaxHighlighter):
    """Subtle syntax highlighting for the terminal console."""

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


class _PtyConsole(QPlainTextEdit):
    """QPlainTextEdit that forwards keystrokes directly to a PTY fd."""

    def __init__(self, send_fn, parent=None):
        super().__init__(parent)
        self._send = send_fn
        self._cx_prefix = False
        self.setFont(QFont("IBM Plex Mono", 10))
        self.setStyleSheet("background-color: #0d1117; color: #c9d1d9; border: none; padding: 6px;")

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            f = self.font()
            f.setPointSize(max(7, min(28, f.pointSize() + (1 if event.angleDelta().y() > 0 else -1))))
            self.setFont(f)
            event.accept()
            return
        super().wheelEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        if (mods & Qt.KeyboardModifier.ControlModifier) and key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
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
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_X:
            self._cx_prefix = True
            return
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_C:
            self._send(b"\x03")
            return
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_D:
            self._send(b"\x04")
            return
        if (mods & Qt.KeyboardModifier.ControlModifier) and key == Qt.Key.Key_L:
            self.clear()
            self._send(b"\n")
            return
        if (mods & Qt.KeyboardModifier.ControlModifier) and (mods & Qt.KeyboardModifier.ShiftModifier) and key == Qt.Key.Key_V:
            from PyQt6.QtWidgets import QApplication
            clip = QApplication.clipboard().text()
            if clip:
                self._send(clip.encode("utf-8"))
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._send(b"\n")
            return
        if key == Qt.Key.Key_Backspace:
            self._send(b"\x7f")
            return
        if key == Qt.Key.Key_Tab:
            self._send(b"\t")
            return
        if key == Qt.Key.Key_Up:
            self._send(b"\x1b[A")
            return
        if key == Qt.Key.Key_Down:
            self._send(b"\x1b[B")
            return
        if key == Qt.Key.Key_Right:
            self._send(b"\x1b[C")
            return
        if key == Qt.Key.Key_Left:
            self._send(b"\x1b[D")
            return
        if key == Qt.Key.Key_Home:
            self._send(b"\x01")
            return
        if key == Qt.Key.Key_End:
            self._send(b"\x05")
            return
        txt = event.text()
        if txt:
            self._send(txt.encode("utf-8"))


class TerminalPane(QWidget):
    """Embedded real PTY shell terminal pane."""

    def __init__(self, cwd: str, parent=None):
        super().__init__(parent)
        self._master_fd: int | None = None
        self._pid: int | None = None
        self._proc: QProcess | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QHBoxLayout()
        header.setContentsMargins(8, 4, 8, 4)
        title = QLabel("● Terminal")
        title.setStyleSheet("color: #58a6ff; font-weight: bold;")
        header.addWidget(title)
        header.addStretch()
        btn_close = QPushButton("✕")
        btn_close.setFixedWidth(24)
        btn_close.setStyleSheet("color: #8b949e; border: none;")
        btn_close.clicked.connect(self._close_self)
        header.addWidget(btn_close)

        self.console = _PtyConsole(self._write_bytes, self)
        self._highlighter = _TerminalHighlighter(self.console.document())
        self.input = self.console  # For focus compatibility
        layout.addLayout(header)
        layout.addWidget(self.console)

        self._win_pty = None
        if os.name == "nt":
            try:
                import winpty  # type: ignore
                self._win_pty = winpty.PtyProcess.spawn("cmd.exe", cwd=cwd)
                from PyQt6.QtCore import QTimer
                self._win_timer = QTimer(self)
                self._win_timer.timeout.connect(self._on_win_pty_read)
                self._win_timer.start(20)
            except Exception:
                self._win_pty = None
                self._proc = QProcess(self)
                self._proc.setWorkingDirectory(cwd)
                self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
                self._proc.readyReadStandardOutput.connect(self._on_win_output)
                self._proc.start("cmd.exe")
        else:
            import fcntl
            import pty
            import struct
            import termios
            master, slave = pty.openpty()
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
            pid = os.fork()
            if pid == 0:
                os.setsid()
                os.dup2(slave, 0)
                os.dup2(slave, 1)
                os.dup2(slave, 2)
                os.close(master)
                os.close(slave)
                os.chdir(cwd)
                os.environ["TERM"] = "xterm-256color"
                os.environ["COLORTERM"] = "truecolor"
                os.environ["PS1"] = "$ "
                os.environ["COLUMNS"] = "80"
                os.environ["LINES"] = "24"
                if getattr(__import__("sys"), "frozen", False):
                    os.environ.pop("QT_PLUGIN_PATH", None)
                    os.environ.pop("QML2_IMPORT_PATH", None)
                shell = os.environ.get("SHELL", "/bin/bash")
                shell_name = os.path.basename(shell)
                if shell_name == "bash":
                    os.execvp(shell, [shell, "--norc", "--noprofile", "-i"])
                elif shell_name == "zsh":
                    os.execvp(shell, [shell, "-f", "-i"])
                else:
                    os.execvp(shell, [shell, "-i"])
            os.close(slave)
            self._master_fd = master
            self._pid = pid
            self._notifier = QSocketNotifier(master, QSocketNotifier.Type.Read, self)
            self._notifier.activated.connect(self._on_pty_read)

    def _write_bytes(self, data: bytes) -> None:
        if self._master_fd is not None:
            os.write(self._master_fd, data)
        elif self._win_pty is not None:
            self._win_pty.write(data.decode("utf-8", errors="replace"))
        elif self._proc is not None:
            self._proc.write(data)

    def _on_win_pty_read(self) -> None:
        if self._win_pty is None:
            return
        try:
            if not self._win_pty.isalive():
                return
            chunk = self._win_pty.read(4096, blocking=False)
        except Exception:
            return
        if chunk:
            self._append_ansi_text(chunk)

    def _on_pty_read(self) -> None:
        if self._master_fd is None:
            return
        try:
            raw = os.read(self._master_fd, 4096)
        except OSError:
            return
        if raw:
            self._append_ansi_text(raw.decode("utf-8", errors="replace"))

    def _append_ansi_text(self, text: str) -> None:
        decoded = text.replace("\r\n", "\n").replace("\r", "").replace("\x07", "")
        # Strip non-SGR ANSI sequences (keep \x1b[...m for colors)
        decoded = re.sub(r"\x1b\[[0-9;?]*[a-ln-zA-Z]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)", "", decoded)
        ansi_colors = {
            30: "#484f58", 31: "#ff7b72", 32: "#3fb950", 33: "#d29922",
            34: "#58a6ff", 35: "#bc8cff", 36: "#39c5cf", 37: "#c9d1d9",
            90: "#6e7681", 91: "#ffa198", 92: "#56d364", 93: "#e3b341",
            94: "#79c0ff", 95: "#d2a8ff", 96: "#56d4dd", 97: "#f0f6fc",
        }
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
                            c_idx = (30 + n) if n < 8 else (90 + n - 8)
                            self._cur_fmt.setForeground(QColor(ansi_colors.get(c_idx, "#c9d1d9")))
                        elif 16 <= n <= 231:
                            n -= 16
                            r = (n // 36) * 51
                            g = ((n % 36) // 6) * 51
                            b = (n % 6) * 51
                            self._cur_fmt.setForeground(QColor(r, g, b))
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
            data = bytes(self._proc.readAllStandardOutput()).decode("utf-8", errors="replace")
            self.console.moveCursor(self.console.textCursor().MoveOperation.End)
            self.console.insertPlainText(data)
            self.console.ensureCursorVisible()

    def _close_self(self) -> None:
        if self._master_fd is not None:
            self._notifier.setEnabled(False)
            os.close(self._master_fd)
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
        self.setParent(None)
        self.deleteLater()
