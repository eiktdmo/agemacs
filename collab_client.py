import json
import uuid
from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtNetwork import QAbstractSocket, QTcpSocket
from PyQt6.QtWebSockets import QWebSocket


class CollabClient(QObject):
    """Pure-PyQt6 client supporting both TCP (host:port) and WebSocket (ws:// / wss://) collaboration."""

    remote_update = pyqtSignal(str, str, int, int)  # text, sender, line, col
    remote_delta = pyqtSignal(int, int, str, str, int, int)  # pos, removed, added, sender, line, col
    remote_cursor = pyqtSignal(str, int, int)  # sender, line, col
    status_changed = pyqtSignal(str)
    message = pyqtSignal(dict)  # protocol-2 messages: hello, presence, file_*, ...
    PROTO = 2

    def __init__(self, parent=None):
        super().__init__(parent)
        self.last_sync_ts = 0  # relay timestamp (ms) of the room text in the last "sync"
        self.socket = QTcpSocket(self)
        self.socket.connected.connect(self._on_connected)
        self.socket.disconnected.connect(self._on_disconnected)
        self.socket.readyRead.connect(self._on_ready_read)
        self.socket.errorOccurred.connect(self._on_socket_error)

        self.ws = QWebSocket("", parent=self)
        self.ws.connected.connect(self._on_connected)
        self.ws.disconnected.connect(self._on_disconnected)
        self.ws.textMessageReceived.connect(self._on_ws_text)
        self.ws.errorOccurred.connect(self._on_ws_error)

        self._use_ws = False
        self._buffer = b""
        self.room = "default"
        self.username = "user"
        self._initial_text = ""
        self.cid = uuid.uuid4().hex[:12]  # distinguishes two users with the same name
        self.path = ""                    # project-relative path of the shared document
        self.server_proto = 0             # 0 until the server says hello (old relays never do)

    def is_connected(self) -> bool:
        if self._use_ws:
            return self.ws.state() == QAbstractSocket.SocketState.ConnectedState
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

    def connect_to_target(self, target: str, room: str, username: str, initial_text: str) -> None:
        raw = self.normalize_target(target)
        self.server_proto = 0
        if self.is_ws_target(raw):
            if raw.lower().startswith("https://"):
                raw = "wss://" + raw[8:]
            elif raw.lower().startswith("http://"):
                raw = "ws://" + raw[7:]
            self._use_ws = True
            self.room = room
            self.username = username
            self._initial_text = initial_text
            self.socket.abort()
            self.ws.abort()
            self.ws.open(QUrl(raw))
            self.status_changed.emit(f"Collab: Connecting to {raw}...")
            return
        host, _, port_s = raw.partition(":")
        port = int(port_s) if port_s.isdigit() else 8765
        self.connect_to_room(host, port, room, username, initial_text)

    def connect_to_room(self, host: str, port: int, room: str, username: str, initial_text: str) -> None:
        self._use_ws = False
        self.server_proto = 0
        self.room = room
        self.username = username
        self._initial_text = initial_text
        self.ws.abort()
        self.socket.abort()
        self.socket.connectToHost(host, port)
        self.status_changed.emit(f"Collab: Connecting to {host}:{port}...")

    def disconnect_room(self) -> None:
        if self._use_ws:
            self.ws.close()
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

    def _on_disconnected(self) -> None:
        self.status_changed.emit("Collab: Disconnected")

    def _on_socket_error(self, _err) -> None:
        self.status_changed.emit(f"Collab error: {self.socket.errorString()}")

    def _on_ws_error(self, _err) -> None:
        self.status_changed.emit(f"Collab error: {self.ws.errorString()}")

    def _on_connected(self) -> None:
        self._send_json({
            "type": "join",
            "room": self.room,
            "sender": self.username,
            "text": self._initial_text,
            "cid": self.cid,
            "path": self.path,
            "proto": self.PROTO,
        })
        self.status_changed.emit(f"Collab: Connected to '{self.room}' as {self.username}")

    def _handle_message(self, raw_text: str) -> None:
        if not raw_text:
            return
        try:
            msg = json.loads(raw_text)
        except json.JSONDecodeError:
            return
        mtype = msg.get("type")
        if mtype == "hello":
            try:
                self.server_proto = int(msg.get("proto", 0))
            except (TypeError, ValueError):
                self.server_proto = 0
        if mtype not in ("sync", "delta", "update", "cursor"):
            self.message.emit(msg)
            return
        if mtype == "sync":
            try:
                self.last_sync_ts = int(msg.get("ts") or 0)
            except (TypeError, ValueError):
                self.last_sync_ts = 0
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

    def _on_ws_text(self, message: str) -> None:
        self._handle_message(message)

    def _on_ready_read(self) -> None:
        self._buffer += bytes(self.socket.readAll())
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            if line:
                self._handle_message(line.decode("utf-8", errors="replace"))
