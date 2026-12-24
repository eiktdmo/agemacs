import json
import uuid
from PyQt6.QtCore import QObject, QTimer, QUrl, pyqtSignal
from PyQt6.QtNetwork import QAbstractSocket, QNetworkRequest, QTcpSocket
try:
    from PyQt6.QtWebSockets import QWebSocket
except ImportError:
    QWebSocket = None

from collab_ot import OTClient, normalize, text_hash


class CollabClient(QObject):
    """Pure-PyQt6 client supporting both TCP (host:port) and WebSocket (ws:// / wss://) collaboration."""

    remote_update = pyqtSignal(str, str, int, int)  # text, sender, line, col
    remote_delta = pyqtSignal(int, int, str, str, int, int)  # pos, removed, added, sender, line, col
    remote_cursor = pyqtSignal(str, int, int)  # sender, line, col
    status_changed = pyqtSignal(str)
    message = pyqtSignal(dict)  # protocol-2 messages: hello, presence, file_*, ...
    remote_ops = pyqtSignal(list, str, int, int)  # numbered edits, already shifted for our text
    legacy_mode = pyqtSignal()                    # the server does not number edits
    PROTO = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.last_sync_ts = 0  # relay timestamp (ms) of the room text in the last "sync"
        self.socket = QTcpSocket(self)
        self.socket.connected.connect(self._on_connected)
        self.socket.disconnected.connect(self._on_disconnected)
        self.socket.readyRead.connect(self._on_ready_read)
        self.socket.errorOccurred.connect(self._on_socket_error)

        if QWebSocket is not None:
            self.ws = QWebSocket("", parent=self)
            self.ws.connected.connect(self._on_connected)
            self.ws.disconnected.connect(self._on_disconnected)
            self.ws.textMessageReceived.connect(self._on_ws_text)
            self.ws.errorOccurred.connect(self._on_ws_error)
        else:
            self.ws = None

        self._use_ws = False
        self._buffer = b""
        self.room = "default"
        self.username = "user"
        self.auth_token = ""
        self._initial_text = ""
        self.cid = uuid.uuid4().hex[:12]  # distinguishes two users with the same name
        self.path = ""                    # project-relative path of the shared document
        self.server_proto = 0             # 0 until the server says hello (old relays never do)
        # Edit numbering (collab_ot). Only the live-document client asks for it.
        self.want_ot = False
        self._closing = False
        self.target_key = ""              # server + room: names the saved base text
        self.mode = "pending"             # "pending" until hello, then "ot" or "legacy"
        self.ot = OTClient()
        self.sync_base: str | None = None  # our last known server text when a sync arrives
        self.last_sync_resync = False
        self.last_sync_by = ""
        self._resync_asked = False
        self._line, self._col = 1, 1
        self._hello_timer = QTimer(self)
        self._hello_timer.setSingleShot(True)
        self._hello_timer.setInterval(2000)
        self._hello_timer.timeout.connect(self._no_hello)
        self.auto_reconnect = True
        self._reconnect_attempts = 0
        self._max_reconnect_attempts = 6
        self._last_connect_args: tuple | None = None
        self._reconnect_timer = QTimer(self)
        self._reconnect_timer.setSingleShot(True)
        self._reconnect_timer.timeout.connect(self._attempt_reconnect)
        self._ping_timer = QTimer(self)
        self._ping_timer.setInterval(30000)
        self._ping_timer.timeout.connect(self._send_ping)

    def is_connected(self) -> bool:
        if self._closing:  # leaving: nothing sent from now on could still arrive
            return False
        if self._use_ws:
            return self.ws is not None and self.ws.state() == QAbstractSocket.SocketState.ConnectedState
        return self.socket.state() == QTcpSocket.SocketState.ConnectedState

    @staticmethod
    def is_ws_target(target: str) -> bool:
        low = target.strip().lower()
        return low.startswith(("ws://", "wss://", "http://", "https://"))

    @staticmethod
    def normalize_target(target: str) -> str:
        """Add wss:// to relay addresses typed without a scheme (e.g. name.workers.dev/room)."""
        raw = target.strip()
        if not raw or CollabClient.is_ws_target(raw):
            return raw
        host = raw.split("/", 1)[0]
        hostname, _, port = host.partition(":")
        is_ip = hostname.replace(".", "").isdigit() or hostname in ("localhost",)
        if "." in hostname and not is_ip and not port:
            return "wss://" + raw
        return raw

    def _reset_session(self) -> None:
        self._closing = False
        self.server_proto = 0
        self.mode = "pending"
        self.ot.reset(None, 0)
        self.synced = False               # a sync (or a new room) told us the room text
        self.sync_base = None
        self._resync_asked = False

    def _no_hello(self) -> None:
        if self.mode == "pending" and self.is_connected():
            self.mode = "legacy"
            self.legacy_mode.emit()

    def connect_to_target(self, target: str, room: str, username: str, initial_text: str, token: str = "") -> None:
        self._last_connect_args = ("target", target, room, username, initial_text, token)
        self.auth_token = (token or "").strip()
        raw = self.normalize_target(target)
        self._reset_session()
        if self.is_ws_target(raw):
            if self.ws is None:
                self.status_changed.emit(
                    "Collab error: PyQt6.QtWebSockets not installed (run: sudo apt install python3-pyqt6.qtwebsockets)"
                )
                return
            if raw.lower().startswith("https://"):
                raw = "wss://" + raw[8:]
            elif raw.lower().startswith("http://"):
                raw = "ws://" + raw[7:]
            self._use_ws = True
            self.room = room
            self.target_key = f"{raw.rstrip('/').lower()}|{room}"
            self.username = username
            self._initial_text = initial_text
            self.socket.abort()
            self.ws.abort()
            if self.auth_token:
                req = QNetworkRequest(QUrl(raw))
                req.setRawHeader(b"Authorization", f"Bearer {self.auth_token}".encode("utf-8"))
                self.ws.open(req)
            else:
                self.ws.open(QUrl(raw))
            self.status_changed.emit(f"Collab: Connecting to {raw}...")
            return
        host, _, port_s = raw.partition(":")
        port = int(port_s) if port_s.isdigit() else 8765
        self.connect_to_room(host, port, room, username, initial_text, token=self.auth_token)

    def connect_to_room(self, host: str, port: int, room: str, username: str, initial_text: str, token: str = "") -> None:
        self._last_connect_args = ("room", host, port, room, username, initial_text, token)
        self.auth_token = (token or "").strip()
        self._use_ws = False
        self._reset_session()
        self.room = room
        self.target_key = f"{host.lower()}:{port}|{room}"
        self.username = username
        self._initial_text = initial_text
        self.socket.abort()
        if self.ws is not None:
            self.ws.abort()
        self.socket.connectToHost(host, port)
        self.status_changed.emit(f"Collab: Connecting to {host}:{port}...")

    def disconnect_room(self) -> None:
        self._closing = True
        self._hello_timer.stop()
        self._ping_timer.stop()
        self._reconnect_timer.stop()
        if self._use_ws:
            if self.ws is not None:
                self.ws.close()
                # Relays that never answer the close handshake would leave the socket half open.
                QTimer.singleShot(1500, lambda: self.ws.abort() if (self._closing and self.ws is not None) else None)
        else:
            self.socket.disconnectFromHost()

    def send_json(self, obj: dict) -> None:
        obj.setdefault("room", self.room)
        obj.setdefault("sender", self.username)
        self._send_json(obj)

    def _send_json(self, obj: dict) -> None:
        if not self.is_connected():
            return
        payload = json.dumps(obj)
        if self._use_ws:
            if self.ws is not None:
                self.ws.sendTextMessage(payload)
        else:
            self.socket.write((payload + "\n").encode("utf-8"))

    def send_delta(self, pos: int, removed: int, added: str, line: int, col: int) -> None:
        self._send_json({
            "type": "delta",
            "room": self.room,
            "sender": self.username,
            "pos": pos,
            "removed": removed,
            "added": added,
            "line": line,
            "col": col,
        })

    @property
    def ot_active(self) -> bool:
        return self.mode == "ot" and self.ot.ready

    def send_ops(self, ops: list, line: int, col: int) -> None:
        """Our edits (numbered mode). Sent at once, or after the previous batch is confirmed."""
        self._line, self._col = line, col
        if self._resync_asked:
            return
        batch = self.ot.local(ops)
        if batch:
            self._send_json({"type": "ops", "room": self.room, "sender": self.username, "rev": self.ot.rev,
                             "ops": batch, "line": line, "col": col})

    def request_resync(self) -> None:
        if not self._resync_asked:
            self._resync_asked = True
            self._send_json({"type": "resync", "room": self.room, "sender": self.username})

    def send_update(self, text: str, line: int, col: int) -> None:
        self._send_json({
            "type": "update",
            "room": self.room,
            "sender": self.username,
            "text": text,
            "line": line,
            "col": col,
        })

    def send_cursor(self, line: int, col: int) -> None:
        self._send_json({
            "type": "cursor",
            "room": self.room,
            "sender": self.username,
            "line": line,
            "col": col,
        })

    def _send_ping(self) -> None:
        if self.is_connected():
            self._send_json({"type": "ping"})

    def _attempt_reconnect(self) -> None:
        if self._closing or not self._last_connect_args or self.is_connected():
            return
        self._reconnect_attempts += 1
        kind = self._last_connect_args[0]
        live_shadow = self.ot.shadow if self.ot.ready else None
        if kind == "target":
            _, target, room, username, initial_text, token = self._last_connect_args
            self.connect_to_target(
                target, room, username, live_shadow if live_shadow is not None else initial_text, token=token
            )
        else:
            _, host, port, room, username, initial_text, token = self._last_connect_args
            self.connect_to_room(
                host, port, room, username, live_shadow if live_shadow is not None else initial_text, token=token
            )

    def _on_disconnected(self) -> None:
        self._ping_timer.stop()
        self.status_changed.emit("Collab: Disconnected")
        if (
            not self._closing
            and self.auto_reconnect
            and self._last_connect_args is not None
            and self._reconnect_attempts < self._max_reconnect_attempts
        ):
            delay_ms = min(30000, 2000 * (2 ** self._reconnect_attempts))
            self._reconnect_timer.start(delay_ms)
            self.status_changed.emit(f"Collab: Reconnecting in {delay_ms // 1000}s...")

    def _on_socket_error(self, _err) -> None:
        self.status_changed.emit(f"Collab error: {self.socket.errorString()}")

    def _on_ws_error(self, _err) -> None:
        if self.ws is not None:
            self.status_changed.emit(f"Collab error: {self.ws.errorString()}")

    def _on_connected(self) -> None:
        self._reconnect_timer.stop()
        self._ping_timer.start()
        join_msg = {
            "type": "join",
            "room": self.room,
            "sender": self.username,
            "text": self._initial_text,
            "cid": self.cid,
            "path": self.path,
            "proto": self.PROTO,
            "ot": self.want_ot,
        }
        if self.auth_token:
            join_msg["token"] = self.auth_token
        self._send_json(join_msg)
        self._hello_timer.start()
        self.status_changed.emit(f"Collab: Connected to '{self.room}' as {self.username}")

    def _handle_message(self, raw_text: str) -> None:
        if not raw_text:
            return
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            return
        mtype = msg.get("type")
        if mtype == "pong":
            return
        if mtype == "error":
            err_msg = str(msg.get("message") or "").lower()
            if "unauthorized" in err_msg or "auth" in err_msg:
                self._closing = True
                self._reconnect_timer.stop()
        if mtype == "hello":
            self._reconnect_attempts = 0
            try:
                self.server_proto = int(msg.get("proto", 0))
            except (TypeError, ValueError):
                self.server_proto = 0
            if self.mode == "pending":
                self._hello_timer.stop()
                self.mode = "ot" if self.want_ot and "ot" in (msg.get("features") or []) else "legacy"
                if self.mode == "legacy":
                    self.legacy_mode.emit()
        if mtype not in ("sync", "delta", "update", "cursor", "ops", "ack"):
            self.message.emit(msg)
            return
        if mtype == "ops":
            self._on_ops(msg)
            return
        if mtype == "ack":
            self._on_ack(msg)
            return
        if mtype == "sync":
            self._reconnect_attempts = 0
            try:
                self.last_sync_ts = int(msg.get("ts") or 0)
            except (TypeError, ValueError):
                self.last_sync_ts = 0
            self.last_sync_resync = bool(msg.get("resync"))
            self.last_sync_by = str(msg.get("by") or "")
            if self.mode == "ot" and "rev" in msg:
                self.sync_base = self.ot.shadow
                self.ot.reset(str(msg.get("text") or ""), int(msg.get("rev") or 0))
                self._resync_asked = False
            self.synced = True
            self.remote_update.emit(msg.get("text", ""), "server", 1, 1)
        elif mtype == "delta":
            self.remote_delta.emit(
                int(msg.get("pos", 0)),
                int(msg.get("removed", 0)),
                msg.get("added", ""),
                msg.get("sender", "peer"),
                int(msg.get("line", 1)),
                int(msg.get("col", 1)),
            )
        elif mtype == "update":
            self.remote_update.emit(
                msg.get("text", ""),
                msg.get("sender", "peer"),
                int(msg.get("line", 1)),
                int(msg.get("col", 1)),
            )
        elif mtype == "cursor":
            self.remote_cursor.emit(
                msg.get("sender", "peer"),
                int(msg.get("line", 1)),
                int(msg.get("col", 1)),
            )

    def _on_ops(self, msg: dict) -> None:
        if self.mode != "ot" or not self.ot.ready or self._resync_asked:
            return
        try:
            rev = int(msg.get("rev"))
            ops = normalize(msg.get("ops"))
        except (TypeError, ValueError):
            self.request_resync()
            return
        if rev != self.ot.rev + 1:  # a gap: something was lost
            self.request_resync()
            return
        mine = self.ot.remote(ops, rev)
        if msg.get("h") and text_hash(self.ot.shadow) != msg["h"]:
            self.request_resync()  # our copy of the server text drifted; merge back in
            return
        self.remote_ops.emit(mine, str(msg.get("sender") or "peer"), int(msg.get("line", 1)), int(msg.get("col", 1)))

    def _on_ack(self, msg: dict) -> None:
        if self.mode != "ot" or not self.ot.ready or self._resync_asked:
            return
        try:
            rev = int(msg.get("rev"))
        except (TypeError, ValueError):
            self.request_resync()
            return
        if rev != self.ot.rev + 1:
            self.request_resync()
            return
        nxt = self.ot.ack(rev)
        if msg.get("h") and text_hash(self.ot.shadow) != msg["h"]:
            self.request_resync()
            return
        if nxt:
            self._send_json({"type": "ops", "room": self.room, "sender": self.username, "rev": self.ot.rev,
                             "ops": nxt, "line": self._line, "col": self._col})

    def _on_ws_text(self, message: str) -> None:
        self._handle_message(message)

    def _on_ready_read(self) -> None:
        self._buffer += bytes(self.socket.readAll())
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            if line:
                self._handle_message(line.decode("utf-8", errors="replace"))
