"""Lightweight JSON-RPC 2.0 LSP client (tinymist, texlab, ruff, pyright, rust-analyzer)."""
from __future__ import annotations

import json
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse


@dataclass
class LspServerSpec:
    name: str
    command: list[str]
    install_hint: str
    fallback_commands: list[list[str]] = field(default_factory=list)


@dataclass
class LspDiagnostic:
    line: int
    col: int
    end_line: int
    end_col: int
    severity: int
    message: str
    source: str = ""

    def to_dict(self) -> dict:
        return {
            "line": self.line,
            "col": self.col,
            "end_line": self.end_line,
            "end_col": self.end_col,
            "severity": self.severity,
            "message": self.message,
            "source": self.source,
        }


SUPPORTED_SERVERS: dict[str, LspServerSpec] = {
    "python": LspServerSpec(
        name="ruff / pyright",
        command=["ruff", "server"],
        fallback_commands=[["pyright-langserver", "--stdio"]],
        install_hint="pip install ruff  # or: npm i -g pyright",
    ),
    "latex": LspServerSpec(
        name="texlab",
        command=["texlab"],
        install_hint="cargo install --locked texlab  # or: sudo apt install texlab",
    ),
    "typst": LspServerSpec(
        name="tinymist",
        command=["tinymist"],
        install_hint="cargo install --locked tinymist",
    ),
    "rust": LspServerSpec(
        name="rust-analyzer",
        command=["rust-analyzer"],
        install_hint="rustup component add rust-analyzer",
    ),
}

_EXT_TO_LANGUAGE: dict[str, str] = {
    ".py": "python",
    ".pyw": "python",
    ".tex": "latex",
    ".ltx": "latex",
    ".dtx": "latex",
    ".typ": "typst",
    ".rs": "rust",
}


def language_for_path(path: str | Path | None) -> str | None:
    """Return LSP language id for a file path, or None if unsupported."""
    if not path:
        return None
    return _EXT_TO_LANGUAGE.get(Path(path).suffix.lower())


def path_to_uri(path: str | Path) -> str:
    """Convert a local filesystem path to a file:// URI."""
    p = Path(path)
    try:
        p = p.resolve()
    except OSError:
        p = Path(str(path))
    return p.as_uri()


def uri_to_path(uri: str) -> Path:
    """Convert a file:// URI back to a local Path."""
    if not uri.startswith("file://"):
        return Path(uri)
    parsed = urlparse(uri)
    raw = unquote(parsed.path)
    if len(raw) >= 3 and raw[0] == "/" and raw[2] == ":":
        raw = raw[1:]
    return Path(raw)


def detect_lsp_server(
    language: str,
    override_cmd: str | list[str] | None = None,
) -> tuple[list[str] | None, str]:
    """Return (command_list, install_hint) for the requested language."""
    spec = SUPPORTED_SERVERS.get(language)
    hint = spec.install_hint if spec else ""
    if override_cmd:
        parts = shlex.split(override_cmd) if isinstance(override_cmd, str) else list(override_cmd)
        if parts:
            exe = shutil.which(parts[0]) or (parts[0] if Path(parts[0]).is_file() else None)
            if exe:
                return [exe] + parts[1:], hint
    if spec is None:
        return None, ""
    for candidate in [spec.command, *spec.fallback_commands]:
        if not candidate:
            continue
        exe = shutil.which(candidate[0])
        if exe:
            return [exe] + candidate[1:], spec.install_hint
    return None, spec.install_hint


def encode_lsp_message(payload: dict) -> bytes:
    """Encode a JSON-RPC 2.0 LSP message with Content-Length header."""
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
    return header + body


def decode_lsp_messages(buffer: bytes | bytearray) -> tuple[list[dict], bytes]:
    """Parse complete Content-Length framed JSON-RPC messages from buffer.

    Returns (parsed_messages, remaining_unparsed_bytes).
    """
    data = bytes(buffer)
    messages: list[dict] = []
    pos = 0
    n = len(data)
    while pos < n:
        sep = data.find(b"\r\n\r\n", pos)
        sep_len = 4
        if sep == -1:
            sep = data.find(b"\n\n", pos)
            sep_len = 2
        if sep == -1:
            break
        header_bytes = data[pos:sep]
        content_len: int | None = None
        for line in header_bytes.decode("ascii", errors="ignore").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                if k.strip().lower() == "content-length":
                    try:
                        content_len = int(v.strip())
                    except ValueError:
                        content_len = None
        if content_len is None or content_len < 0:
            # Skip malformed header block
            pos = sep + sep_len
            continue
        body_start = sep + sep_len
        body_end = body_start + content_len
        if body_end > n:
            break
        raw_body = data[body_start:body_end]
        pos = body_end
        try:
            obj = json.loads(raw_body.decode("utf-8", errors="replace"))
            if isinstance(obj, dict):
                messages.append(obj)
        except json.JSONDecodeError:
            continue
    return messages, data[pos:]


def _extract_hover_text(contents) -> str:
    """Extract clean plaintext/markdown from LSP hover contents."""
    if contents is None:
        return ""
    if isinstance(contents, str):
        return contents.strip()
    if isinstance(contents, dict):
        return str(contents.get("value", "")).strip()
    if isinstance(contents, list):
        parts = [_extract_hover_text(item) for item in contents]
        return "\n\n".join(p for p in parts if p)
    return str(contents).strip()


try:
    from PyQt6.QtCore import QObject, QProcess, pyqtSignal
except ImportError:  # pragma: no cover
    QObject = object  # type: ignore[assignment,misc]
    QProcess = None  # type: ignore[assignment]
    pyqtSignal = None  # type: ignore[assignment]


class LspJsonRpcClient(QObject):  # type: ignore[misc]
    """Persistent stdio JSON-RPC 2.0 client for a single language server."""

    if pyqtSignal is not None:
        initialized = pyqtSignal(str)
        diagnostics_received = pyqtSignal(str, list)
        definition_received = pyqtSignal(str, int, int)
        hover_received = pyqtSignal(str)
        completion_received = pyqtSignal(list)
        server_error = pyqtSignal(str)
        server_missing = pyqtSignal(str, str)

    def __init__(self, language: str, workspace_root: str | Path, parent=None) -> None:
        super().__init__(parent)
        self.language = language
        self.workspace_root = Path(workspace_root)
        self._process = None
        self._stdout_buf = bytearray()
        self._next_id = 1
        self._pending: dict[int, str] = {}
        self._is_initialized = False
        self._doc_versions: dict[str, int] = {}
        self._queued_messages: list[dict] = []

    @property
    def is_running(self) -> bool:
        if self._process is None or QProcess is None:
            return False
        return self._process.state() != QProcess.ProcessState.NotRunning

    @property
    def is_initialized(self) -> bool:
        return self._is_initialized

    def start(self, override_cmd: str | list[str] | None = None) -> bool:
        """Detect and launch the language server QProcess, then send initialize."""
        if self.is_running:
            return True
        cmd, hint = detect_lsp_server(self.language, override_cmd=override_cmd)
        if not cmd:
            if pyqtSignal is not None:
                self.server_missing.emit(self.language, hint)
            return False
        if QProcess is None:
            return False

        proc = QProcess(self)
        proc.setWorkingDirectory(str(self.workspace_root))
        proc.readyReadStandardOutput.connect(self._on_stdout_ready)
        proc.readyReadStandardError.connect(self._on_stderr_ready)
        proc.finished.connect(self._on_finished)
        self._process = proc
        self._stdout_buf.clear()
        self._is_initialized = False

        proc.start(cmd[0], cmd[1:])
        if not proc.waitForStarted(1500):
            err = proc.errorString() or f"Failed to start {cmd[0]}"
            if pyqtSignal is not None:
                self.server_error.emit(err)
            self.stop()
            return False

        self._send_request(
            "initialize",
            {
                "processId": None,
                "rootUri": path_to_uri(self.workspace_root),
                "rootPath": str(self.workspace_root),
                "capabilities": {
                    "textDocument": {
                        "hover": {"contentFormat": ["markdown", "plaintext"]},
                        "completion": {"completionItem": {"snippetSupport": False}},
                        "publishDiagnostics": {"relatedInformation": True},
                        "definition": {"linkSupport": False},
                    }
                },
            },
        )
        return True

    def stop(self) -> None:
        """Gracefully shut down and clean up the LSP QProcess."""
        proc = self._process
        self._process = None
        self._is_initialized = False
        self._pending.clear()
        self._queued_messages.clear()
        if proc is not None and QProcess is not None:
            if proc.state() != QProcess.ProcessState.NotRunning:
                try:
                    proc.write(encode_lsp_message({"jsonrpc": "2.0", "id": self._next_id, "method": "shutdown", "params": None}))
                    proc.write(encode_lsp_message({"jsonrpc": "2.0", "method": "exit", "params": None}))
                    proc.waitForBytesWritten(200)
                except Exception:
                    pass
                proc.terminate()
                if not proc.waitForFinished(500):
                    proc.kill()
                    proc.waitForFinished(300)
            proc.deleteLater()

    def _send_raw(self, payload: dict) -> None:
        if self._process is None or not self.is_running:
            return
        self._process.write(encode_lsp_message(payload))

    def _send_request(self, method: str, params: dict | None = None) -> int:
        req_id = self._next_id
        self._next_id += 1
        self._pending[req_id] = method
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        if method != "initialize" and not self._is_initialized:
            self._queued_messages.append(msg)
        else:
            self._send_raw(msg)
        return req_id

    def _send_notification(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if method != "initialized" and not self._is_initialized:
            self._queued_messages.append(msg)
        else:
            self._send_raw(msg)

    def did_open(self, file_path: str | Path, text: str, language_id: str | None = None) -> None:
        uri = path_to_uri(file_path)
        self._doc_versions[uri] = 1
        lang_id = language_id or self.language
        self._send_notification(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": uri,
                    "languageId": lang_id,
                    "version": 1,
                    "text": text,
                }
            },
        )

    def did_change(self, file_path: str | Path, text: str) -> None:
        uri = path_to_uri(file_path)
        ver = self._doc_versions.get(uri, 0) + 1
        self._doc_versions[uri] = ver
        self._send_notification(
            "textDocument/didChange",
            {
                "textDocument": {"uri": uri, "version": ver},
                "contentChanges": [{"text": text}],
            },
        )

    def did_save(self, file_path: str | Path, text: str | None = None) -> None:
        uri = path_to_uri(file_path)
        params: dict = {"textDocument": {"uri": uri}}
        if text is not None:
            params["text"] = text
        self._send_notification("textDocument/didSave", params)

    def request_definition(self, file_path: str | Path, line: int, character: int) -> int:
        return self._send_request(
            "textDocument/definition",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": max(0, line), "character": max(0, character)},
            },
        )

    def request_hover(self, file_path: str | Path, line: int, character: int) -> int:
        return self._send_request(
            "textDocument/hover",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": max(0, line), "character": max(0, character)},
            },
        )

    def request_completion(self, file_path: str | Path, line: int, character: int) -> int:
        return self._send_request(
            "textDocument/completion",
            {
                "textDocument": {"uri": path_to_uri(file_path)},
                "position": {"line": max(0, line), "character": max(0, character)},
            },
        )

    def _on_stdout_ready(self) -> None:
        if self._process is None:
            return
        chunk = bytes(self._process.readAllStandardOutput())
        if chunk:
            self._feed_stdout_bytes(chunk)

    def _on_stderr_ready(self) -> None:
        if self._process is None:
            return
        _ = bytes(self._process.readAllStandardError())

    def _on_finished(self, _exit_code: int, _status) -> None:
        self._is_initialized = False

    def _feed_stdout_bytes(self, chunk: bytes) -> None:
        self._stdout_buf.extend(chunk)
        msgs, rem = decode_lsp_messages(self._stdout_buf)
        self._stdout_buf = bytearray(rem)
        for msg in msgs:
            self._dispatch_message(msg)

    def _dispatch_message(self, msg: dict) -> None:
        if "method" in msg and "id" not in msg:
            # Notification from server
            method = msg["method"]
            params = msg.get("params") or {}
            if method == "textDocument/publishDiagnostics":
                uri = str(params.get("uri", ""))
                fpath = str(uri_to_path(uri)) if uri else ""
                diags = []
                for raw in params.get("diagnostics", []):
                    rng = raw.get("range", {})
                    st = rng.get("start", {})
                    en = rng.get("end", {})
                    diags.append(
                        LspDiagnostic(
                            line=int(st.get("line", 0)),
                            col=int(st.get("character", 0)),
                            end_line=int(en.get("line", st.get("line", 0))),
                            end_col=int(en.get("character", st.get("character", 0) + 1)),
                            severity=int(raw.get("severity", 1)),
                            message=str(raw.get("message", "")),
                            source=str(raw.get("source", "")),
                        ).to_dict()
                    )
                if pyqtSignal is not None:
                    self.diagnostics_received.emit(fpath, diags)
            return

        if "method" in msg and "id" in msg:
            self._send_raw({"jsonrpc": "2.0", "id": msg["id"], "result": None})
            return

        if "id" in msg:
            req_id = msg["id"]
            method = self._pending.pop(req_id, "")
            if "error" in msg and msg["error"]:
                err_msg = str(msg["error"].get("message", "LSP error"))
                if pyqtSignal is not None:
                    self.server_error.emit(err_msg)
                return
            result = msg.get("result")
            if method == "initialize":
                self._is_initialized = True
                self._send_raw({"jsonrpc": "2.0", "method": "initialized", "params": {}})
                queued = list(self._queued_messages)
                self._queued_messages.clear()
                for qm in queued:
                    self._send_raw(qm)
                if pyqtSignal is not None:
                    self.initialized.emit(self.language)
            elif method == "textDocument/definition" and result:
                loc = result[0] if isinstance(result, list) else result
                if isinstance(loc, dict):
                    uri = loc.get("uri") or loc.get("targetUri") or ""
                    rng = loc.get("range") or loc.get("targetSelectionRange") or loc.get("targetRange") or {}
                    st = rng.get("start", {})
                    line1 = int(st.get("line", 0)) + 1
                    col1 = int(st.get("character", 0)) + 1
                    if uri and pyqtSignal is not None:
                        self.definition_received.emit(str(uri_to_path(uri)), line1, col1)
            elif method == "textDocument/hover" and result:
                txt = _extract_hover_text(result.get("contents"))
                if txt and pyqtSignal is not None:
                    self.hover_received.emit(txt)
            elif method == "textDocument/completion" and result is not None:
                items = result.get("items", []) if isinstance(result, dict) else (result if isinstance(result, list) else [])
                parsed = [
                    {
                        "label": str(it.get("label", "")),
                        "detail": str(it.get("detail", "")),
                        "insertText": str(it.get("insertText") or it.get("label", "")),
                    }
                    for it in items
                    if isinstance(it, dict) and it.get("label")
                ]
                if pyqtSignal is not None:
                    self.completion_received.emit(parsed)
