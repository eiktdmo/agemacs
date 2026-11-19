import json
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtNetwork import QTcpSocket


class CollabClient(QObject):
    """Pure-PyQt6 QTcpSocket client for real-time AgyEditor collaboration."""

    remote_update = pyqtSignal(str, str, int, int)  # text, sender, line, col
    remote_delta = pyqtSignal(int, int, str, str, int, int)  # pos, removed, added, sender, line, col
    status_changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.socket = QTcpSocket(self)
        self.socket.connected.connect(self._on_connected)
        self.socket.disconnected.connect(lambda: self.status_changed.emit("Collab: Disconnected"))
        self.socket.readyRead.connect(self._on_ready_read)
        self.socket.errorOccurred.connect(lambda _err: self.status_changed.emit(f"Collab error: {self.socket.errorString()}"))

        self._buffer = b""
        self.room = "default"
        self.username = "user"
        self._initial_text = ""

    def connect_to_room(self, host: str, port: int, room: str, username: str, initial_text: str) -> None:
        self.room = room
        self.username = username
        self._initial_text = initial_text
        self.socket.abort()
        self.socket.connectToHost(host, port)
        self.status_changed.emit(f"Collab: Connecting to {host}:{port}...")

    def disconnect_room(self) -> None:
        self.socket.disconnectFromHost()

    def send_delta(self, pos: int, removed: int, added: str, line: int, col: int) -> None:
        if self.socket.state() != QTcpSocket.SocketState.ConnectedState:
            return
        payload = json.dumps({
            "type": "delta",
            "room": self.room,
            "sender": self.username,
            "pos": pos,
            "removed": removed,
            "added": added,
            "line": line,
            "col": col,
        }) + "\n"
        self.socket.write(payload.encode("utf-8"))

    def send_update(self, text: str, line: int, col: int) -> None:
        if self.socket.state() != QTcpSocket.SocketState.ConnectedState:
            return
        payload = json.dumps({
            "type": "update",
            "room": self.room,
            "sender": self.username,
            "text": text,
            "line": line,
            "col": col,
        }) + "\n"
        self.socket.write(payload.encode("utf-8"))

    def _on_connected(self) -> None:
        join_msg = json.dumps({
            "type": "join",
            "room": self.room,
            "sender": self.username,
            "text": self._initial_text,
        }) + "\n"
        self.socket.write(join_msg.encode("utf-8"))
        self.status_changed.emit(f"Collab: Connected to '{self.room}' as {self.username}")

    def _on_ready_read(self) -> None:
        self._buffer += bytes(self.socket.readAll())
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            if not line:
                continue
            try:
                msg = json.loads(line.decode("utf-8"))
            except json.JSONDecodeError:
                continue
            mtype = msg.get("type")
            if mtype == "sync":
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
