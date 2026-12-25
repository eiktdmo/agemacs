#!/usr/bin/env python3
"""AgyEditor: Lightweight PyQt6 text editor with Dual Keybinding Mode and Rectangle editing."""

import argparse
import datetime
import faulthandler
import os
import sys
import traceback
from pathlib import Path

_ROOT_DIR = Path(__file__).resolve().parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

# Ensure PyQt6 is importable; if running in an environment without PyQt6, re-exec with local .venv or system python3
try:
    import PyQt6  # noqa: F401
except ImportError:
    if not os.environ.get("_AGEMACS_REEXEC"):
        os.environ["_AGEMACS_REEXEC"] = "1"
        for cand in (
            _ROOT_DIR / ".venv" / "bin" / "python",
            _ROOT_DIR / ".venv" / "Scripts" / "python.exe",
            Path("/usr/bin/python3"),
        ):
            if cand.is_file():
                os.execv(str(cand), [str(cand), str(Path(__file__).resolve())] + sys.argv[1:])
    sys.stderr.write("Error: PyQt6 is not installed. Run: python3 doctor.py --fix (or ./install.sh)\n")
    raise SystemExit(1)

from PyQt6.QtWidgets import QApplication

from mainwindow import MainWindow
from native_style import apply_native_style, configure_platform_env

def _default_error_log() -> Path:
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA", "").strip()
        if base:
            return Path(base) / "agemacs" / "error.log"
    else:
        xdg = os.environ.get("XDG_STATE_HOME", "").strip()
        if xdg:
            return Path(xdg) / "agemacs" / "error.log"
        return Path.home() / ".local" / "state" / "agemacs" / "error.log"
    return Path.home() / ".agemacs_error.log"


_ERROR_LOG = _default_error_log()
_CRASH_LOG_FH = None


def _install_crash_logger() -> None:
    global _CRASH_LOG_FH
    try:
        _ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        _CRASH_LOG_FH = open(_ERROR_LOG, "a", encoding="utf-8")
        faulthandler.enable(file=_CRASH_LOG_FH, all_threads=True)
    except OSError:
        pass

    def _hook(exc_type, exc_value, exc_tb):
        try:
            with open(_ERROR_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n--- {datetime.datetime.now().isoformat()} ---\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
        except OSError:
            pass
        sys.__excepthook__(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="agemacs - Lightweight PyQt6 Scientific Text Editor")
    parser.add_argument("files", nargs="*", help="Optional file path(s) to open")
    parser.add_argument("--line", type=int, default=None, help="1-based line number to jump to")
    parser.add_argument(
        "--new-window",
        action="store_true",
        help="Force opening a new window instead of reusing a running instance",
    )
    return parser.parse_args(argv)


def _try_reuse_running_instance(args: argparse.Namespace) -> bool:
    """Send IPC request to an already-running agemacs window for instant open."""
    try:
        import json

        from PyQt6.QtNetwork import QLocalSocket

        from companion_bridge import ipc_server_name

        sock = QLocalSocket()
        sock.connectToServer(ipc_server_name("agemacs_companion_ipc"))
        if not sock.waitForConnected(150):
            sock.abort()
            return False
        if len(args.files) == 1 and Path(args.files[0]).is_dir():
            payload = {"action": "open_dir", "dir": str(Path(args.files[0]).resolve())}
        elif args.files:
            payload = {
                "action": "open",
                "files": [str(Path(f).resolve()) for f in args.files],
                "source": "cli",
            }
            if args.line:
                payload["line"] = args.line
        else:
            payload = {"action": "focus"}
        data = (json.dumps(payload) + "\n").encode("utf-8")
        sock.write(data)
        sock.flush()
        sock.waitForBytesWritten(150)
        sock.disconnectFromServer()
        sock.waitForDisconnected(80)
        sock.deleteLater()
        return True
    except Exception:
        return False


def main() -> int:
    _install_crash_logger()
    configure_platform_env()
    args = parse_args(sys.argv[1:])
    app = QApplication(sys.argv)
    app.setApplicationName("agemacs")
    app.setDesktopFileName("agemacs")
    _icon_path = _ROOT_DIR / "assets" / "icon-256.png"
    if _icon_path.is_file():
        from PyQt6.QtGui import QIcon

        app.setWindowIcon(QIcon(str(_icon_path)))
    apply_native_style(app, mode="system", force_style=os.environ.get("AGEMACS_STYLE"))
    if not args.new_window and _try_reuse_running_instance(args):
        return 0
    first_file = args.files[0] if args.files else None
    window = MainWindow(file_path=first_file, line=args.line)
    for extra in args.files[1:]:
        window.open_file(extra)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
