#!/usr/bin/env python3
"""Lightweight pure-Python asyncio relay server for AgyEditor real-time collaboration."""

import argparse
import asyncio
import json


class CollabServer:
    def __init__(self):
        self.rooms: dict[str, set[asyncio.StreamWriter]] = {}
        self.room_text: dict[str, str] = {}

    async def handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        room = "default"
        try:
            while not reader.at_eof():
                raw = await reader.readline()
                if not raw:
                    break
                try:
                    msg = json.loads(raw.decode("utf-8"))
                except json.JSONDecodeError:
                    continue

                mtype = msg.get("type")
                if mtype == "join":
                    room = msg.get("room", "default")
                    self.rooms.setdefault(room, set()).add(writer)
                    if room in self.room_text:
                        snap = json.dumps({"type": "sync", "text": self.room_text[room]}) + "\n"
                        writer.write(snap.encode("utf-8"))
                        await writer.drain()
                    elif "text" in msg:
                        self.room_text[room] = msg["text"]
                elif mtype == "delta":
                    cur = self.room_text.get(room, "")
                    pos = max(0, min(int(msg.get("pos", 0)), len(cur)))
                    rem = max(0, int(msg.get("removed", 0)))
                    add = msg.get("added", "")
                    self.room_text[room] = cur[:pos] + add + cur[pos + rem :]
                    payload = (json.dumps(msg) + "\n").encode("utf-8")
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(payload)
                            await peer.drain()
                elif mtype == "update":
                    self.room_text[room] = msg.get("text", "")
                    payload = (json.dumps(msg) + "\n").encode("utf-8")
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(payload)
                            await peer.drain()
                elif mtype == "cursor":
                    payload = (json.dumps(msg) + "\n").encode("utf-8")
                    for peer in list(self.rooms.get(room, ())):
                        if peer is not writer:
                            peer.write(payload)
                            await peer.drain()
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            if room in self.rooms:
                self.rooms[room].discard(writer)
            writer.close()


async def run_server(host: str, port: int) -> None:
    srv = CollabServer()
    server = await asyncio.start_server(srv.handle_client, host, port)
    print(f"AgyEditor Collab Server listening on {host}:{port}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="AgyEditor Real-Time Collaboration Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    args = parser.parse_args()
    asyncio.run(run_server(args.host, args.port))
