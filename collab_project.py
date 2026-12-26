"""Project-folder sharing and collaborator presence for agemacs collaboration.

A shared project has an id (``<folder-slug>-<token>``) stored in
``<project root>/.agemacs-collab.json``. Rooms on the relay / LAN server:

  <id>/<relative/path.tex>   live text of one document (classic collab protocol)
  <id>/.project              project files: figures, .bib, .sty, other .tex, ...

``ProjectSync`` keeps the project folder in sync in both directions using the
``file_*`` messages of protocol 2 (see relay/worker.js). Conflicts never
overwrite local work: the remote copy is saved next to it as
``name.<user>-conflict.ext``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QHBoxLayout, QToolButton, QWidget

from collab_client import CollabClient

STATE_FILE = ".agemacs-collab.json"
CHUNK = 64 * 1024
MAX_FILE = 25 * 1024 * 1024
MAX_TOTAL = 150 * 1024 * 1024
MAX_FILES = 600

SHARE_EXT = {
    # LaTeX sources and support
    ".tex", ".bib", ".bst", ".cls", ".sty", ".bbx", ".cbx", ".lbx", ".def", ".cfg", ".clo", ".ltx",
    ".dtx", ".ins", ".tikz", ".pgf", ".pdf_tex", ".latexmkrc",
    # figures
    ".png", ".jpg", ".jpeg", ".pdf", ".eps", ".ps", ".svg", ".gif", ".tif", ".tiff", ".bmp", ".webp",
    # data and notes
    ".csv", ".tsv", ".dat", ".txt", ".json", ".md", ".qmd", ".typ", ".xyz", ".inp", ".gjf", ".gp", ".py",
}
SHARE_NAMES = {"latexmkrc", ".latexmkrc", "Makefile"}
SKIP_DIRS = {".git", ".svn", ".hg", "__pycache__", "node_modules", ".venv", "venv", ".wrangler", "_minted", "auto", ".agemacs_snapshots", ".build", ".obsidian"}
TEXT_EXT = {".tex", ".bib", ".bst", ".cls", ".sty", ".md", ".qmd", ".typ", ".inp", ".gjf", ".txt", ".csv", ".tsv", ".json", ".py", ".dat", ".xyz"}


def remote_color(name: str) -> QColor:
    """Same colour as the remote caret drawn by CodeEditor."""
    palette = ("#e06c75", "#61afef", "#98c379", "#c678dd", "#e5c07b", "#56b6c2")
    return QColor(palette[sum(ord(ch) for ch in name) % len(palette)])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def find_project_root(path: Path) -> Path | None:
    """Nearest ancestor (up to 6 levels) that holds a shared-project state file."""
    for parent in [path.parent, *path.parent.parents][:6]:
        if (parent / STATE_FILE).is_file():
            return parent
    return None


def load_state(root: Path) -> dict:
    try:
        data = json.loads((root / STATE_FILE).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(root: Path, state: dict) -> None:
    try:
        (root / STATE_FILE).write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def unpushed_files(root: Path, state: dict | None = None) -> list[str]:
    """Return relative paths in *root* whose local SHA-256 differs from the last synced base."""
    st = state if isinstance(state, dict) else load_state(root)
    base = st.get("base") if isinstance(st.get("base"), dict) else {}
    if not base:
        return []
    dirty: list[str] = []
    for rel, base_sha in base.items():
        p = safe_local_path(root, rel)
        if p is None or not p.is_file():
            continue
        try:
            if sha256_file(p) != base_sha:
                dirty.append(rel)
        except OSError:
            pass
    return dirty


def new_project_id(root: Path) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", root.name).strip("-")[:24] or "project"
    return f"{slug}-{secrets.token_hex(12)}"


def is_shareable(rel: Path, tex_stems: set[str]) -> bool:
    name = rel.name
    if name == STATE_FILE or name.startswith("~") or name.endswith((".swp", ".tmp", "~")):
        return False
    if ".agemacs-conflict" in name or "-conflict." in name:
        return False
    suffix = rel.suffix.lower()
    if name in SHARE_NAMES:
        return True
    if suffix not in SHARE_EXT:
        return False
    # Compiled output of a .tex in the same folder is regenerated, not shared.
    if suffix in (".pdf", ".dvi", ".xdv") and str(rel.with_suffix("")) in tex_stems:
        return False
    return True


def scan_project(root: Path) -> dict[str, Path]:
    """Relative POSIX path -> absolute path of every shareable file (bounded)."""
    tex_stems: set[str] = set()
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in SKIP_DIRS and (not d.startswith(".") or d == ".agemacs_pr")
        )
        rel_dir = Path(dirpath).relative_to(root)
        if len(rel_dir.parts) > 5:
            dirnames[:] = []
            continue
        for fn in sorted(filenames):
            rel = rel_dir / fn
            if rel.suffix.lower() == ".tex":
                tex_stems.add(str(rel.with_suffix("")))
            found.append(rel)
    out: dict[str, Path] = {}
    total = 0
    for rel in found:
        if not is_shareable(rel, tex_stems):
            continue
        absf = root / rel
        try:
            size = absf.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE or total + size > MAX_TOTAL or len(out) >= MAX_FILES:
            continue
        total += size
        out[rel.as_posix()] = absf
    return out


def safe_local_path(root: Path, rel: str) -> Path | None:
    """Map a remote relative path into root, rejecting anything that escapes it."""
    if not rel or rel.startswith(("/", "\\")) or "\\" in rel or "\0" in rel or ":" in rel:
        return None
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    target = root.joinpath(*parts)
    try:
        target.resolve().relative_to(root.resolve())
    except ValueError:
        return None
    return target


def fetch_offline_presence(server: str, project_id: str, timeout: float = 3.0, token: str = "") -> list[dict]:
    """Query the relay's HTTP GET /presence endpoint without joining the room."""
    import urllib.parse
    import urllib.request

    srv = (server or "").strip().rstrip("/")
    pid = (project_id or "").strip()
    if not srv or not pid:
        return []
    if srv.startswith("wss://"):
        base = "https://" + srv[6:]
    elif srv.startswith("ws://"):
        base = "http://" + srv[5:]
    elif srv.startswith("https://") or srv.startswith("http://"):
        base = srv
    else:
        return []
    room = urllib.parse.quote(f"{pid}/.project", safe="")
    url = f"{base}/presence?room={room}"
    try:
        headers = {"User-Agent": "agemacs"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            users = data.get("users", [])
            return [u for u in users if isinstance(u, dict) and u.get("name")]
    except Exception:
        return []


class ProjectSync(QObject):
    """Two-way sync of a project folder through the '<id>/.project' room."""

    status = pyqtSignal(str)
    presence = pyqtSignal(list)           # users in the project: {cid,name,path,line,col}
    chat_received = pyqtSignal(dict)      # {user, text, ts}
    chat_history_received = pyqtSignal(list)  # [{user, text, ts}, ...]
    file_updated = pyqtSignal(str)        # rel path written locally from remote
    initial_sync_done = pyqtSignal()
    outdated_server = pyqtSignal()
    sync_alert = pyqtSignal(dict)
    file_deleted = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.client = CollabClient(self)
        self.client.message.connect(self._on_message)
        self.client.status_changed.connect(self._on_status)
        self.root: Path | None = None
        self.project_id = ""
        self.state: dict = {}
        self.remote: dict[str, dict] = {}
        self.live_paths: set[str] = set()   # documents edited live; never overwritten on disk
        self._incoming: dict[str, dict] = {}
        self._pending_downloads: set[str] = set()
        self._initial_done = False
        self._local_cache: dict[str, tuple[float, int, str]] = {}  # rel -> (mtime, size, sha)
        self._rescan = QTimer(self)
        self._rescan.setInterval(15000)
        self._rescan.timeout.connect(self.push_local_changes)
        self._hello_timer = QTimer(self)
        self._hello_timer.setSingleShot(True)
        self._hello_timer.setInterval(5000)
        self._hello_timer.timeout.connect(self._check_hello)

    # ----------------------------------------------------------- lifecycle
    def is_active(self) -> bool:
        return self.root is not None and self.client.is_connected()

    def send_chat(self, text: str) -> bool:
        cleaned = (text or "").strip()
        if not cleaned or not self.client.is_connected():
            return False
        self.client.send_json({"type": "chat", "text": cleaned})
        return True

    def start(self, server: str, project_id: str, root: Path, user: str, token: str = "") -> None:
        """server: 'wss://relay.example' or 'host:port' (LAN)."""
        self.stop()
        self.root = root
        self.project_id = project_id
        self.state = load_state(root)
        self.state.update({"project": project_id, "server": server, "user": user})
        self.state.setdefault("base", {})
        save_state(root, self.state)
        self._initial_done = False
        room = f"{project_id}/.project"
        if CollabClient.is_ws_target(server):
            self.client.connect_to_target(f"{server.rstrip('/')}/{project_id}/.project", room, user, "", token=token)
        else:
            host, _, port = server.partition(":")
            self.client.connect_to_room(host, int(port) if port.isdigit() else 8765, room, user, "", token=token)
        self._hello_timer.start()

    def stop(self) -> None:
        self._rescan.stop()
        self._hello_timer.stop()
        if self.client.is_connected():
            self.client.disconnect_room()
        self.root = None
        self.remote.clear()
        self._incoming.clear()
        self._pending_downloads.clear()

    def send_focus(self, rel: str, line: int, col: int) -> None:
        if self.client.is_connected():
            self.client.send_json({"type": "focus", "path": rel, "line": line, "col": col})

    def _check_hello(self) -> None:
        if self.client.is_connected() and self.client.server_proto < 2:
            self.status.emit(
                "Collab: this relay/server is an older version (no project file sharing). "
                "Redeploy it: Tools -> Set Cloud Relay URL -> Run Setup in Terminal."
            )
            self.outdated_server.emit()

    def _on_status(self, msg: str) -> None:
        if "Disconnected" in msg or "error" in msg.lower():
            self._rescan.stop()

    # ------------------------------------------------------------ helpers
    def _local_sha(self, rel: str, path: Path) -> str | None:
        try:
            st = path.stat()
        except OSError:
            return None
        cached = self._local_cache.get(rel)
        if cached and cached[0] == st.st_mtime and cached[1] == st.st_size:
            return cached[2]
        try:
            sha = sha256_file(path)
        except OSError:
            return None
        self._local_cache[rel] = (st.st_mtime, st.st_size, sha)
        return sha

    def _set_base(self, rel: str, sha: str) -> None:
        self.state.setdefault("base", {})[rel] = sha
        save_state(self.root, self.state)

    def _upload(self, rel: str, path: Path, sha: str) -> None:
        try:
            data = path.read_bytes()
        except OSError:
            return
        n = max(1, (len(data) + CHUNK - 1) // CHUNK)
        for i in range(n):
            chunk = base64.b64encode(data[i * CHUNK:(i + 1) * CHUNK]).decode("ascii")
            self.client.send_json({"type": "file_put", "path": rel, "sha": sha, "size": len(data), "i": i, "n": n, "data": chunk})
        self.remote[rel] = {"sha": sha, "size": len(data), "by": self.client.username}
        self._set_base(rel, sha)

    def _conflict_path(self, path: Path, by: str) -> Path:
        who = re.sub(r"[^A-Za-z0-9_-]+", "", by or "remote") or "remote"
        return path.with_name(f"{path.stem}.{who}-conflict{path.suffix}")

    def delete_file(self, rel: str) -> None:
        """Delete a synced file from the remote project room and local base state."""
        if not self.is_active():
            return
        self.client.send_json({"type": "file_delete", "path": rel})
        self.remote.pop(rel, None)
        base = self.state.get("base")
        if isinstance(base, dict) and rel in base:
            base.pop(rel, None)
            save_state(self.root, self.state)

    def send_sync_alert(self, action: str, files: list[str] | None = None) -> None:
        """Broadcast a sync hold/synced alert to all collaborators in the project room."""
        if self.is_active():
            self.client.send_json({
                "type": "sync_alert",
                "user": getattr(self.client, "username", "collaborator"),
                "action": action,
                "files": list(files or []),
            })

    # ------------------------------------------------------------- syncing
    def push_local_changes(self) -> None:
        """Upload local files that changed since the last sync (and new files)."""
        if not self.is_active() or self.client.server_proto < 2:
            return
        base = self.state.get("base", {})
        pushed: list[str] = []
        for rel, path in scan_project(self.root).items():
            sha = self._local_sha(rel, path)
            if not sha:
                continue
            remote_sha = self.remote.get(rel, {}).get("sha")
            if sha == remote_sha:
                if base.get(rel) != sha:
                    self._set_base(rel, sha)
                continue
            if remote_sha is None or base.get(rel) == remote_sha or rel in self.live_paths:
                self._upload(rel, path, sha)
                pushed.append(rel)
            # else: remote changed too; the incoming file_changed/file_list handles it
        if pushed:
            self.send_sync_alert("synced", pushed)

    def upload_now(self, rel: str) -> None:
        """Upload one file right away (called after saving it in the editor)."""
        if not self.is_active() or self.client.server_proto < 2 or self.root is None:
            return
        path = safe_local_path(self.root, rel)
        if path is None or not path.is_file():
            return
        sha = self._local_sha(rel, path)
        if sha and self.remote.get(rel, {}).get("sha") != sha:
            self._upload(rel, path, sha)

    def _reconcile(self, files: dict) -> None:
        self.remote = {k: v for k, v in files.items() if isinstance(v, dict)}
        base = self.state.get("base", {})
        local = scan_project(self.root)
        for rel, meta in self.remote.items():
            path = safe_local_path(self.root, rel)
            if path is None:
                continue
            lsha = self._local_sha(rel, path) if path.exists() else None
            rsha = meta.get("sha")
            if lsha == rsha:
                if base.get(rel) != rsha:
                    self._set_base(rel, rsha)
            elif lsha is None or lsha == base.get(rel):
                self._request(rel)                      # remote is newer
            elif base.get(rel) == rsha:
                self._upload(rel, path, lsha)           # local is newer
            else:
                self._request(rel, conflict_by=meta.get("by", "remote"))
        for rel, path in local.items():
            if rel not in self.remote:
                sha = self._local_sha(rel, path)
                if sha:
                    self._upload(rel, path, sha)
        if not self._pending_downloads:
            self._finish_initial()

    def _request(self, rel: str, conflict_by: str | None = None) -> None:
        self._incoming[rel] = {"chunks": {}, "conflict_by": conflict_by}
        self._pending_downloads.add(rel)
        self.client.send_json({"type": "file_get", "path": rel})

    def _finish_initial(self) -> None:
        if not self._initial_done:
            self._initial_done = True
            self._rescan.start()
            n = len(self.remote)
            self.status.emit(f"Collab: project synced ({n} file{'s' if n != 1 else ''})")
            self.initial_sync_done.emit()

    def _write_download(self, rel: str, info: dict, sha: str, n: int) -> None:
        data = b"".join(base64.b64decode(info["chunks"].get(i, "")) for i in range(n))
        if hashlib.sha256(data).hexdigest() != sha:
            self.status.emit(f"Collab: transfer of {rel} was corrupted; will retry")
            return
        path = safe_local_path(self.root, rel)
        if path is None:
            return
        if rel in self.live_paths and path.exists():
            self._set_base(rel, sha)   # the live editor owns this file
            return
        if info.get("conflict_by"):
            path = self._conflict_path(path, info["conflict_by"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".agemacs-part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as exc:
            self.status.emit(f"Collab: could not write {rel}: {exc}")
            return
        if info.get("conflict_by"):
            self.status.emit(f"Collab: {rel} changed on both sides; their copy saved as {path.name}")
        else:
            self._set_base(rel, sha)
            self._local_cache.pop(rel, None)
            self.file_updated.emit(rel)

    def _on_message(self, msg: dict) -> None:
        mtype = msg.get("type")
        if mtype == "hello":
            self._hello_timer.stop()
            if self.client.server_proto >= 2:
                self.client.send_json({"type": "file_list"})
        elif mtype == "presence":
            users = [u for u in msg.get("users", []) if isinstance(u, dict)]
            self.presence.emit(users)
        elif mtype == "chat":
            self.chat_received.emit(msg)
        elif mtype == "chat_history":
            msgs = [m for m in (msg.get("messages") or []) if isinstance(m, dict)]
            self.chat_history_received.emit(msgs)
        elif mtype == "file_list" and self.root is not None:
            self._reconcile(msg.get("files") or {})
        elif mtype == "file_changed" and self.root is not None:
            rel, sha = str(msg.get("path", "")), str(msg.get("sha", ""))
            self.remote[rel] = {"sha": sha, "size": msg.get("size", 0), "by": msg.get("by", "")}
            path = safe_local_path(self.root, rel)
            if path is None:
                return
            lsha = self._local_sha(rel, path) if path.exists() else None
            if lsha == sha:
                self._set_base(rel, sha)
            elif rel in self.live_paths:
                self._set_base(rel, sha)
            elif lsha is None or lsha == self.state.get("base", {}).get(rel):
                self._request(rel)
            else:
                self._request(rel, conflict_by=str(msg.get("by", "remote")))
        elif mtype == "file_data" and self.root is not None:
            rel = str(msg.get("path", ""))
            info = self._incoming.get(rel)
            if info is None:
                return
            n = int(msg.get("n", 1))
            info["chunks"][int(msg.get("i", 0))] = str(msg.get("data", ""))
            if len(info["chunks"]) >= n:
                self._incoming.pop(rel, None)
                self._pending_downloads.discard(rel)
                self._write_download(rel, info, str(msg.get("sha", "")), n)
                if not self._pending_downloads:
                    self._finish_initial()
        elif mtype == "file_missing":
            rel = str(msg.get("path", ""))
            self._incoming.pop(rel, None)
            self._pending_downloads.discard(rel)
            if not self._pending_downloads:
                self._finish_initial()
        elif mtype == "sync_alert":
            self.sync_alert.emit(msg)
        elif mtype == "file_deleted" and self.root is not None:
            rel = str(msg.get("path", ""))
            self.remote.pop(rel, None)
            base = self.state.get("base")
            old_base = base.pop(rel, None) if isinstance(base, dict) else None
            save_state(self.root, self.state)
            path = safe_local_path(self.root, rel)
            if path is not None and path.is_file() and old_base is not None:
                try:
                    if self._local_sha(rel, path) == old_base:
                        path.unlink(missing_ok=True)
                except OSError:
                    pass
            self.file_deleted.emit(rel)


class PresenceBar(QWidget):
    """Row of coloured clickable pill buttons, one per connected collaborator."""

    user_clicked = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(0, 0, 4, 0)
        self._lay.setSpacing(4)
        self._last_sig: tuple = ()
        self.hide()

    def set_users(self, users: list[dict]) -> None:
        sig = tuple(
            (str(u.get("name") or "?"), str(u.get("path") or ""), int(u.get("line") or 1))
            for u in users
        )
        if sig == self._last_sig and bool(users) == (not self.isHidden()):
            return
        self._last_sig = sig
        while self._lay.count():
            item = self._lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for user in users:
            name = str(user.get("name") or "?")
            display_name = (name[:18] + "…") if len(name) > 19 else name
            color = remote_color(name)
            fg = "#111111" if color.lightness() > 170 else "#ffffff"
            btn = QToolButton(self)
            btn.setText(f"● {display_name}")
            btn.setMinimumHeight(22)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            where = user.get("path") or ""
            line = user.get("line") or 1
            btn.setToolTip(f"{name}\n{where}  Ln {line}\nClick to jump to their cursor".strip())
            btn.setStyleSheet(
                f"QToolButton {{ background: {color.name()}; color: {fg}; border: none; border-radius: 10px;"
                " padding: 2px 9px; font-weight: bold; }"
                f"QToolButton:hover {{ border: 1px solid {fg}; }}"
            )
            btn.clicked.connect(lambda _=False, u=dict(user): self.user_clicked.emit(u))
            self._lay.addWidget(btn)
        self.setVisible(bool(users))
