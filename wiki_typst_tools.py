"""Utilities for parsing wiki-style links and building/watching Typst and Quarto documents."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

_WIKI_LINK_RE = re.compile(r"\[\[([^\[\]\n|]+)(?:\|([^\[\]\n]*))?\]\]")


def parse_wiki_links(text: str) -> list[dict[str, str]]:
    """Extract ``[[target]]`` and ``[[target|alias]]`` wiki links from text.

    Returns a list of dicts with ``target``, ``alias``, and ``raw`` keys.
    Empty or malformed targets are ignored safely.
    """
    if not text:
        return []

    links: list[dict[str, str]] = []
    for match in _WIKI_LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not target:
            continue
        raw_alias = match.group(2)
        alias = raw_alias.strip() if raw_alias is not None and raw_alias.strip() else target
        links.append({"target": target, "alias": alias, "raw": match.group(0)})
    return links


def typst_install_hint(platform_name: str | None = None) -> str:
    """Return an actionable cross-OS install instruction for Typst."""
    plat = platform_name or sys.platform
    if plat == "win32":
        return "Typst not found. Install via: winget install --id Typst.Typst (or: cargo install typst-cli)"
    if plat == "darwin":
        return "Typst not found. Install via: brew install typst (or: cargo install typst-cli)"
    return "Typst not found. Install via: cargo install --locked typst-cli (or: sudo pacman -S typst / snap install typst)"


def detect_typst_tools() -> dict[str, str | None]:
    """Locate Typst CLI and Tinymist LSP binaries on PATH."""
    return {
        "typst": shutil.which("typst"),
        "tinymist": shutil.which("tinymist"),
    }


def build_typst_command(input_path: str | Path, output_path: str | Path) -> list[str]:
    """Build a ``typst compile`` command, raising ``RuntimeError`` if typst is missing."""
    typst_bin = shutil.which("typst")
    if not typst_bin:
        raise RuntimeError(
            "typst executable not found in PATH. Install Typst to compile .typ documents."
        )
    return [typst_bin, "compile", str(input_path), str(output_path)]


def build_typst_watch_command(input_path: str | Path, output_path: str | Path) -> list[str]:
    """Build a ``typst watch`` command, raising ``RuntimeError`` if typst is missing."""
    typst_bin = shutil.which("typst")
    if not typst_bin:
        raise RuntimeError(typst_install_hint())
    return [typst_bin, "watch", str(input_path), str(output_path)]


def build_quarto_command(
    input_path: str | Path,
    output_path: str | Path,
    fmt: str = "html",
) -> list[str]:
    """Build a ``quarto render`` command, raising ``RuntimeError`` if quarto is missing."""
    quarto_bin = shutil.which("quarto")
    if not quarto_bin:
        raise RuntimeError(
            "quarto executable not found in PATH. Install Quarto to render .qmd documents."
        )
    return [quarto_bin, "render", str(input_path), "--to", str(fmt), "--output", str(output_path)]


try:
    from PyQt6.QtCore import QFileSystemWatcher, QObject, QProcess, QTimer, pyqtSignal
except ImportError:  # pragma: no cover - headless fallback without PyQt6
    QObject = object  # type: ignore[assignment,misc]
    QProcess = None  # type: ignore[assignment]
    QFileSystemWatcher = None  # type: ignore[assignment]
    QTimer = None  # type: ignore[assignment]
    pyqtSignal = None  # type: ignore[assignment]


class TypstWatchController(QObject):  # type: ignore[misc]
    """Manages live ``typst watch`` (or compile-on-save fallback) and PDF refresh signals."""

    if pyqtSignal is not None:
        pdf_updated = pyqtSignal(str)
        compile_error = pyqtSignal(str)
        status_message = pyqtSignal(str, int)
        missing_tool = pyqtSignal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._process = None
        self._watcher = QFileSystemWatcher(self) if QFileSystemWatcher is not None else None
        if self._watcher is not None:
            self._watcher.fileChanged.connect(self._on_watched_file_changed)
            self._watcher.directoryChanged.connect(self._on_watched_dir_changed)
        self._debounce_timer = QTimer(self) if QTimer is not None else None
        if self._debounce_timer is not None:
            self._debounce_timer.setSingleShot(True)
            self._debounce_timer.setInterval(120)
            self._debounce_timer.timeout.connect(self._check_pdf_update)
        self._poll_timer = QTimer(self) if QTimer is not None else None
        if self._poll_timer is not None:
            self._poll_timer.setInterval(650)
            self._poll_timer.timeout.connect(self._check_pdf_update)
        self._input_path: Path | None = None
        self._output_path: Path | None = None
        self._last_mtime: float = 0.0
        self._stderr_buf: list[str] = []

    @property
    def is_watching(self) -> bool:
        if self._process is None or QProcess is None:
            return False
        return self._process.state() != QProcess.ProcessState.NotRunning

    @property
    def input_path(self) -> Path | None:
        return self._input_path

    @property
    def output_path(self) -> Path | None:
        return self._output_path

    def start_watch(
        self,
        input_path: str | Path,
        output_path: str | Path | None = None,
    ) -> bool:
        """Start ``typst watch`` on ``input_path`` -> ``output_path``."""
        src = Path(input_path)
        pdf = Path(output_path) if output_path is not None else src.with_suffix(".pdf")
        if (
            self.is_watching
            and self._input_path is not None
            and self._input_path.resolve() == src.resolve()
            and self._output_path is not None
            and self._output_path.resolve() == pdf.resolve()
        ):
            return True

        self.stop()
        self._input_path = src
        self._output_path = pdf
        self._last_mtime = pdf.stat().st_mtime if pdf.exists() else 0.0
        self._stderr_buf.clear()

        try:
            cmd = build_typst_watch_command(src, pdf)
        except RuntimeError as exc:
            tools = detect_typst_tools()
            hint = str(exc)
            if tools.get("tinymist"):
                hint += " (tinymist LSP detected for diagnostics/completions)."
            self.missing_tool.emit(hint)
            self.status_message.emit(hint, 6000)
            return False

        if QProcess is None:
            return False

        proc = QProcess(self)
        proc.setWorkingDirectory(str(src.parent))
        proc.readyReadStandardOutput.connect(self._on_proc_output)
        proc.readyReadStandardError.connect(self._on_proc_error)
        proc.finished.connect(self._on_proc_finished)
        self._process = proc

        self._arm_watcher(pdf)
        if self._poll_timer is not None:
            self._poll_timer.start()
        proc.start(cmd[0], cmd[1:])
        if not proc.waitForStarted(1500):
            err = proc.errorString() or "Failed to start typst watch"
            self.compile_error.emit(err)
            self.stop()
            return False
        self.status_message.emit(f"Typst watch active: {src.name} -> {pdf.name}", 3000)
        return True

    def compile_once(
        self,
        input_path: str | Path,
        output_path: str | Path | None = None,
    ) -> tuple[bool, str]:
        """Compile a Typst file synchronously using ``typst compile``."""
        src = Path(input_path)
        pdf = Path(output_path) if output_path is not None else src.with_suffix(".pdf")
        try:
            cmd = build_typst_command(src, pdf)
        except RuntimeError as exc:
            msg = str(exc)
            self.missing_tool.emit(msg)
            self.status_message.emit(msg, 6000)
            return False, msg

        try:
            proc = subprocess.run(
                cmd,
                cwd=str(src.parent),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            msg = f"Typst compile failed: {exc}"
            self.compile_error.emit(msg)
            return False, msg

        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "Typst compilation error").strip()
            self.compile_error.emit(err)
            return False, err

        self._input_path = src
        self._output_path = pdf
        if pdf.exists():
            self._last_mtime = pdf.stat().st_mtime
            self.pdf_updated.emit(str(pdf))
        return True, str(pdf)

    def stop(self) -> None:
        """Cleanly terminate any running ``typst watch`` QProcess and timers."""
        if self._debounce_timer is not None:
            self._debounce_timer.stop()
        if self._poll_timer is not None:
            self._poll_timer.stop()
        if self._watcher is not None:
            files = self._watcher.files()
            dirs = self._watcher.directories()
            if files:
                self._watcher.removePaths(files)
            if dirs:
                self._watcher.removePaths(dirs)
        proc = self._process
        self._process = None
        if proc is not None and QProcess is not None:
            if proc.state() != QProcess.ProcessState.NotRunning:
                proc.terminate()
                if not proc.waitForFinished(800):
                    proc.kill()
                    proc.waitForFinished(400)
            proc.deleteLater()

    def _arm_watcher(self, pdf: Path) -> None:
        if self._watcher is None:
            return
        parent = str(pdf.parent)
        if pdf.parent.exists() and parent not in self._watcher.directories():
            self._watcher.addPath(parent)
        pdf_s = str(pdf)
        if pdf.exists() and pdf_s not in self._watcher.files():
            self._watcher.addPath(pdf_s)

    def _on_watched_file_changed(self, _path: str) -> None:
        if self._output_path is not None:
            self._arm_watcher(self._output_path)
        if self._debounce_timer is not None:
            self._debounce_timer.start()

    def _on_watched_dir_changed(self, _path: str) -> None:
        if self._output_path is not None and self._output_path.exists():
            self._arm_watcher(self._output_path)
            if self._debounce_timer is not None:
                self._debounce_timer.start()

    def _check_pdf_update(self) -> None:
        pdf = self._output_path
        if pdf is None or not pdf.exists():
            return
        try:
            st = pdf.stat()
        except OSError:
            return
        if st.st_size > 0 and st.st_mtime > self._last_mtime:
            self._last_mtime = st.st_mtime
            self._arm_watcher(pdf)
            self.pdf_updated.emit(str(pdf))

    def _on_proc_output(self) -> None:
        if self._process is None:
            return
        text = bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        if "compiled successfully" in text.lower() and self._debounce_timer is not None:
            self._debounce_timer.start()

    def _on_proc_error(self) -> None:
        if self._process is None:
            return
        text = bytes(self._process.readAllStandardError()).decode("utf-8", errors="replace").strip()
        if not text:
            return
        self._stderr_buf.append(text)
        low = text.lower()
        if "compiled successfully" in low:
            if self._debounce_timer is not None:
                self._debounce_timer.start()
        elif "error:" in low or "failed" in low:
            self.compile_error.emit(text)

    def _on_proc_finished(self, exit_code: int, _exit_status) -> None:
        if exit_code not in (0, 15, 9) and self._stderr_buf:
            self.compile_error.emit("\n".join(self._stderr_buf[-8:]))
