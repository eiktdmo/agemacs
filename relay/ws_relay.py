#!/usr/bin/env python3
"""Pure-Python stdlib asyncio WebSocket relay server for AgyEditor (agemacs)."""

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import struct

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_WS_FRAME_BYTES = 16 * 1024 * 1024


def _encode_ws_text(text: str) -> bytes:
    data = text.encode("utf-8")
    n = len(data)
    if n < 126:
        header = bytes([0x81, n])
    elif n < 65536:
        header = struct.pack("!BBH", 0x81, 126, n)
    else:
        header = struct.pack("!BBQ", 0x81, 127, n)
    return header + data


async def _read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    try:
        b1, b2 = await reader.readexactly(2)
    except asyncio.IncompleteReadError:
        return None
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    if length > MAX_WS_FRAME_BYTES:
        raise ValueError("frame too large")
    mask = await reader.readexactly(4) if masked else b""
    payload = bytearray(await reader.readexactly(length))
    if masked:
        for i in range(length):
            payload[i] ^= mask[i % 4]
    return opcode, bytes(payload)


class WsCollabServer:
    def __init__(self, auth_token: str = ""):
        self.rooms: dict[str, dict[asyncio.StreamWriter, dict]] = {}
        self.room_text: dict[str, str] = {}
        self.auth_token = (auth_token or "").strip()

    async def _broadcast_presence(self, room: str) -> None:
        peers = self.rooms.get(room, {})
        users = [dict(info) for info in peers.values() if info.get("name")]
        out = _encode_ws_text(json.dumps({"type": "presence", "users": users}))
        for peer in list(peers):
            try:
                peer.write(out)
                await peer.drain()
            except (ConnectionError, RuntimeError):
                pass

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        room = "default"
        try:
            req = await reader.readuntil(b"\r\n\r\n")
            lines = req.decode("utf-8", errors="replace").split("\r\n")
            path = lines[0].split(" ")[1] if len(lines[0].split(" ")) > 1 else "/"
            url_room = path.split("?")[0].strip("/") or "default"
            headers = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            authenticated = not bool(self.auth_token)
            if self.auth_token:
                auth_hdr = headers.get("authorization", "")
                hdr_tok = auth_hdr[7:].strip() if auth_hdr.lower().startswith("bearer ") else ""
                if hdr_tok:
                    if not hmac.compare_digest(hdr_tok, self.auth_token):
                        writer.write(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 12\r\n\r\nUnauthorized")
                        await writer.drain()
                        return
                    authenticated = True
            key = headers.get("sec-websocket-key")
            if not key:
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nOK")
                await writer.drain()
                return
            accept = base64.b64encode(hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()).decode("ascii")
            resp = (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
            )
            writer.write(resp.encode("ascii"))
            await writer.drain()

            while True:
                frame = await _read_ws_frame(reader)
                if frame is None:
                    break
                opcode, payload = frame
                if opcode == 0x8:  # close
                    break
                if opcode == 0x9:  # ping
                    n = len(payload)
                    if n < 126:
                        hdr = bytes([0x8A, n])
                    elif n < 65536:
                        hdr = bytes([0x8A, 126]) + n.to_bytes(2, "big")
                    else:
                        hdr = bytes([0x8A, 127]) + n.to_bytes(8, "big")
                    writer.write(hdr + payload)
                    await writer.drain()
                    continue
                if opcode != 0x1:
                    continue
                try:
                    msg = json.loads(payload.decode("utf-8"))
                except json.JSONDecodeError:
                    continue
                mtype = msg.get("type")
                if mtype == "join":
                    if self.auth_token and not authenticated:
                        join_tok = str(msg.get("token", "")).strip()
                        if not join_tok or not hmac.compare_digest(join_tok, self.auth_token):
                            writer.write(_encode_ws_text(json.dumps({"type": "error", "message": "Unauthorized"})))
                            await writer.drain()
                            break
                        authenticated = True
                    room = msg.get("room") or url_room
                    peers = self.rooms.setdefault(room, {})
                    peers[writer] = {
                        "cid": str(msg.get("cid", "")),
                        "name": str(msg.get("sender", "user"))[:64],
                        "path": str(msg.get("path") or room),
                        "line": 1,
                        "col": 1,
                    }
                    # No edit numbering here: agemacs falls back to plain deltas right away.
                    writer.write(_encode_ws_text(json.dumps({"type": "hello", "proto": 1, "features": ["presence"]})))
                    await writer.drain()
                    if room in self.room_text:
                        writer.write(_encode_ws_text(json.dumps({"type": "sync", "text": self.room_text[room]})))
                        await writer.drain()
                    elif "text" in msg:
                        self.room_text[room] = msg["text"]
                    await self._broadcast_presence(room)
                elif self.auth_token and not authenticated:
                    writer.write(_encode_ws_text(json.dumps({"type": "error", "message": "Unauthorized"})))
                    await writer.drain()
                    break
                elif mtype == "delta":
                    cur = self.room_text.get(room, "")
                    pos = max(0, min(int(msg.get("pos", 0)), len(cur)))
                    rem = max(0, int(msg.get("removed", 0)))
                    add = msg.get("added", "")
                    self.room_text[room] = cur[:pos] + add + cur[pos + rem :]
                    info = self.rooms.get(room, {}).get(writer)
                    if info is not None:
                        info["line"] = int(msg.get("line", 1))
                        info["col"] = int(msg.get("col", 1))
                    out = _encode_ws_text(json.dumps(msg))
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(out)
                            await peer.drain()
                elif mtype == "update":
                    self.room_text[room] = msg.get("text", "")
                    out = _encode_ws_text(json.dumps(msg))
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(out)
                            await peer.drain()
                elif mtype == "cursor":
                    info = self.rooms.get(room, {}).get(writer)
                    if info is not None:
                        info["line"] = int(msg.get("line", 1))
                        info["col"] = int(msg.get("col", 1))
                    out = _encode_ws_text(json.dumps(msg))
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(out)
                            await peer.drain()
                elif mtype == "focus":
                    info = self.rooms.get(room, {}).get(writer)
                    if info is not None:
                        info["path"] = str(msg.get("path", ""))
                        info["line"] = int(msg.get("line", 1))
                        info["col"] = int(msg.get("col", 1))
                    await self._broadcast_presence(room)
        except (asyncio.IncompleteReadError, ConnectionResetError, asyncio.CancelledError, ValueError):
            pass
        finally:
            if room in self.rooms and self.rooms[room].pop(writer, None) is not None:
                await self._broadcast_presence(room)
            writer.close()


async def run_ws_server(host: str, port: int, auth_token: str = "") -> None:
    srv = WsCollabServer(auth_token=auth_token)
    server = await asyncio.start_server(srv.handle_client, host, port)
    print(f"AgyEditor WebSocket Collab Relay listening on ws://{host}:{port}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AgyEditor WebSocket Collaboration Relay")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--token", default="")
    args = parser.parse_args()
    asyncio.run(run_ws_server(args.host, args.port, auth_token=args.token))
