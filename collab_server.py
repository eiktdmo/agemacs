#!/usr/bin/env python3
"""Lightweight pure-Python asyncio relay server for agemacs real-time collaboration (LAN mode).

Speaks the same newline-delimited JSON protocol as relay/worker.js (protocol 2):
join/delta/update/cursor (compatible with older clients) plus hello, presence,
focus and project file sync (file_put/file_list/file_get). State is in memory.
"""
import argparse
import asyncio
import hmac
import json
import os
import time

from collab_ot import OTDoc, text_hash

PROTO = 2
MAX_FILE_BYTES = 50 * 1024 * 1024


def _safe_path(p) -> str | None:
    if not isinstance(p, str) or not p or len(p) > 400:
        return None
    if p.startswith("/") or "\\" in p or "\0" in p:
        return None
    if any(part in ("", ".", "..") for part in p.split("/")):
        return None
    return p


class Room:
    def __init__(self) -> None:
        self.sessions: dict[asyncio.StreamWriter, dict] = {}
        self.doc = OTDoc()                    # live text + numbered edit log (collab_ot)
        self.text_ts = 0
        self.files: dict[str, dict] = {}      # path -> {sha,size,n,by,ts}
        self.chunks: dict[str, str] = {}      # f"{sha}:{i}" -> base64 data
        self.uploads: dict[str, tuple[set[int], float]] = {}
        self.chat_history: list[dict] = []


class CollabServer:
    def __init__(self, auth_token: str = "") -> None:
        self.rooms: dict[str, Room] = {}
        self.auth_token = (auth_token or "").strip()

    @staticmethod
    async def _send(writer: asyncio.StreamWriter, obj: dict) -> None:
        try:
            writer.write((json.dumps(obj) + "\n").encode("utf-8"))
            await writer.drain()
        except (ConnectionError, RuntimeError):
            pass

    async def _broadcast(self, room: Room, sender, obj: dict) -> None:
        for peer in list(room.sessions):
            if peer is not sender:
                await self._send(peer, obj)

    @staticmethod
    def _sync_msg(room: Room, resync: bool = False, sender: str = "") -> dict:
        msg = {"type": "sync", "text": room.doc.text, "ts": room.text_ts, "rev": room.doc.rev}
        if resync:
            msg["resync"] = True
        if sender:
            msg["by"] = sender
        return msg

    async def _fanout_ops(self, room: Room, sender, ops: list, name: str, line: int, col: int, h: str,
                          legacy_msg: dict | None = None) -> None:
        """Numbered edits to new clients; plain deltas (one per primitive) to older ones."""
        new = {"type": "ops", "rev": room.doc.rev, "ops": ops, "sender": name, "line": line, "col": col, "h": h}
        for peer, pinfo in list(room.sessions.items()):
            if peer is sender:
                continue
            if pinfo.get("_ot"):
                await self._send(peer, new)
            elif legacy_msg is not None:
                await self._send(peer, legacy_msg)
            else:
                for kind, pos, arg in ops:
                    await self._send(peer, {"type": "delta", "pos": pos, "removed": arg if kind == "d" else 0,
                                            "added": arg if kind == "i" else "", "sender": name,
                                            "line": line, "col": col})

    async def _presence(self, room: Room) -> None:
        users = [{k: v for k, v in info.items() if not k.startswith("_")}
                 for info in room.sessions.values() if info.get("name")]
        await self._broadcast(room, None, {"type": "presence", "users": users})

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        room: Room | None = None
        try:
            while not reader.at_eof():
                raw = await reader.readline()
                if not raw:
                    break
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue
                mtype = msg.get("type")
                if mtype == "join":
                    if self.auth_token and not hmac.compare_digest(str(msg.get("token", "")).strip(), self.auth_token):
                        await self._send(writer, {"type": "error", "message": "Unauthorized: invalid collab token"})
                        break
                    name = str(msg.get("room", "default"))[:512] or "default"
                    room = self.rooms.setdefault(name, Room())
                    room.sessions[writer] = {
                        "cid": str(msg.get("cid", "")),
                        "name": str(msg.get("sender", "user"))[:64],
                        "path": str(msg.get("path") or msg.get("room") or ""),
                        "line": 1,
                        "col": 1,
                    }
                    ot = bool(msg.get("ot"))
                    room.sessions[writer]["_ot"] = ot
                    await self._send(writer, {"type": "hello", "proto": PROTO, "features": ["presence", "files", "focus", "chat", "ot", "delete", "ping"]})
                    if room.chat_history:
                        await self._send(writer, {"type": "chat_history", "messages": room.chat_history})
                    if room.doc.text is None and isinstance(msg.get("text"), str) and (msg["text"] or ot):
                        room.doc.text, room.text_ts = msg["text"], int(time.time() * 1000)
                        if not ot:
                            await self._presence(room)
                            continue
                    if room.doc.text is not None:
                        await self._send(writer, self._sync_msg(room))
                    await self._presence(room)
                    continue
                if room is None:
                    continue
                info = room.sessions.get(writer, {})
                if mtype == "ops":
                    ops = room.doc.submit(msg.get("rev", -1), msg.get("ops"))
                    if ops is None:  # made against text we can no longer place: client merges
                        await self._send(writer, self._sync_msg(room, resync=True))
                        continue
                    room.text_ts = int(time.time() * 1000)
                    info["line"], info["col"] = int(msg.get("line", 1)), int(msg.get("col", 1))
                    h = text_hash(room.doc.text)
                    await self._send(writer, {"type": "ack", "rev": room.doc.rev, "h": h})
                    await self._fanout_ops(room, writer, ops, info.get("name", ""), info["line"], info["col"], h)
                elif mtype == "resync":
                    if room.doc.text is not None:
                        await self._send(writer, self._sync_msg(room, resync=True))
                elif mtype == "delta":  # older agemacs without edit numbering
                    ops = room.doc.legacy_delta(msg.get("pos", 0), msg.get("removed", 0), msg.get("added", ""))
                    room.text_ts = int(time.time() * 1000)
                    info["line"], info["col"] = int(msg.get("line", 1)), int(msg.get("col", 1))
                    await self._fanout_ops(room, writer, ops, str(msg.get("sender", "")), info["line"], info["col"],
                                           text_hash(room.doc.text), legacy_msg=msg)
                elif mtype == "update":
                    room.doc.replace(str(msg.get("text", "")))
                    room.text_ts = int(time.time() * 1000)
                    for peer, pinfo in list(room.sessions.items()):
                        if peer is writer:
                            continue
                        if pinfo.get("_ot"):
                            await self._send(peer, self._sync_msg(room, resync=True, sender=str(msg.get("sender", ""))))
                        else:
                            await self._send(peer, msg)
                elif mtype == "cursor":
                    info["line"], info["col"] = int(msg.get("line", 1)), int(msg.get("col", 1))
                    await self._broadcast(room, writer, msg)
                elif mtype == "focus":
                    info["path"] = str(msg.get("path", ""))
                    info["line"], info["col"] = int(msg.get("line", 1)), int(msg.get("col", 1))
                    await self._presence(room)
                elif mtype == "ping":
                    await self._send(writer, {"type": "pong", "ts": int(time.time() * 1000)})
                elif mtype == "sync_alert":
                    await self._broadcast(room, writer, {
                        "type": "sync_alert",
                        "user": info.get("name", "") or str(msg.get("user", "collaborator")),
                        "action": str(msg.get("action", "")),
                        "files": list(msg.get("files") or [])[:200],
                    })
                elif mtype == "chat":
                    text = str(msg.get("text", "")).strip()[:2000]
                    if not text:
                        continue
                    entry = {
                        "user": info.get("name", "") or str(msg.get("sender", "user"))[:64],
                        "text": text,
                        "ts": int(time.time() * 1000),
                    }
                    room.chat_history.append(entry)
                    if len(room.chat_history) > 100:
                        del room.chat_history[: len(room.chat_history) - 100]
                    await self._broadcast(room, None, {"type": "chat", **entry})
                elif mtype == "file_delete":
                    path = _safe_path(msg.get("path"))
                    if not path:
                        continue
                    old = room.files.pop(path, None)
                    if old and old.get("sha") and not any(m["sha"] == old["sha"] for m in room.files.values()):
                        for k in range(old.get("n", 0)):
                            room.chunks.pop(f"{old['sha']}:{k}", None)
                    await self._send(writer, {"type": "file_deleted", "path": path})
                    await self._broadcast(room, writer, {"type": "file_deleted", "path": path, "by": info.get("name", "")})
                elif mtype == "file_list":
                    await self._send(writer, {"type": "file_list", "files": room.files})
                elif mtype == "file_put":
                    path = _safe_path(msg.get("path"))
                    n, i = int(msg.get("n", 0)), int(msg.get("i", 0))
                    size, sha = int(msg.get("size", 0)), str(msg.get("sha", ""))
                    data_str = str(msg.get("data", ""))
                    if (
                        not path
                        or not re.fullmatch(r"[0-9a-f]{40,64}", sha)
                        or n < 1
                        or n > 512
                        or not 0 <= i < n
                        or size < 0
                        or size > MAX_FILE_BYTES
                        or len(data_str) > 128 * 1024
                    ):
                        continue
                    room.chunks[f"{sha}:{i}"] = data_str
                    now = time.time()
                    for uk in [k for k, (_, ts) in room.uploads.items() if now - ts > 600.0]:
                        del room.uploads[uk]
                    key = f"{path}\n{sha}"
                    if key not in room.uploads:
                        if len(room.uploads) >= 32:
                            oldest = next(iter(room.uploads))
                            del room.uploads[oldest]
                        room.uploads[key] = (set(), now)
                    seen, _ = room.uploads[key]
                    room.uploads[key] = (seen, now)
                    seen.add(i)
                    if len(seen) < n:
                        continue
                    del room.uploads[key]
                    old = room.files.get(path)
                    room.files[path] = {"sha": sha, "size": size, "n": n, "by": info.get("name", ""), "ts": int(time.time() * 1000)}
                    if old and old["sha"] != sha and not any(m["sha"] == old["sha"] for m in room.files.values()):
                        for k in range(old.get("n", 0)):
                            room.chunks.pop(f"{old['sha']}:{k}", None)
                    await self._send(writer, {"type": "file_saved", "path": path, "sha": sha})
                    await self._broadcast(room, writer, {"type": "file_changed", "path": path, "sha": sha, "size": size, "by": info.get("name", "")})
                elif mtype == "file_get":
                    path = _safe_path(msg.get("path"))
                    meta = room.files.get(path or "")
                    if not meta:
                        await self._send(writer, {"type": "file_missing", "path": path})
                        continue
                    for i in range(meta["n"]):
                        await self._send(writer, {
                            "type": "file_data", "path": path, "sha": meta["sha"], "size": meta["size"],
                            "i": i, "n": meta["n"], "data": room.chunks.get(f"{meta['sha']}:{i}", ""),
                        })
        except (ConnectionResetError, asyncio.CancelledError, ValueError):
            pass
        finally:
            if room is not None and room.sessions.pop(writer, None) is not None:
                await self._presence(room)
            writer.close()


async def run_server(host: str, port: int, auth_token: str = "") -> None:
    srv = CollabServer(auth_token=auth_token)
    server = await asyncio.start_server(srv.handle_client, host, port, limit=64 * 1024 * 1024)
    print(f"agemacs Collab Server listening on {host}:{port}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="agemacs Real-Time Collaboration Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--token", default=os.environ.get("AGEMACS_COLLAB_TOKEN", ""), help="Optional auth token")
    args = parser.parse_args()
    asyncio.run(run_server(args.host, args.port, auth_token=args.token))
