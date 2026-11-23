export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.headers.get("Upgrade") !== "websocket") {
      return new Response("AgyEditor (agemacs) WebSocket Collab Relay is running.", { status: 200 });
    }
    const rawRoom = url.searchParams.get("room") || url.pathname.replace(/^\/+/, "") || "default";
    const roomName = decodeURIComponent(rawRoom).slice(0, 128) || "default";
    const id = env.COLLAB_ROOM.idFromName(roomName);
    const stub = env.COLLAB_ROOM.get(id);
    return stub.fetch(request);
  },
};

export class CollabRoom {
  constructor(state) {
    this.state = state;
    this.sessions = new Set();
    this.text = null;
  }

  async _getText() {
    if (this.text === null) {
      this.text = (await this.state.storage.get("text")) ?? null;
    }
    return this.text;
  }

  async _saveText(val) {
    this.text = val;
    await this.state.storage.put("text", val);
  }

  async fetch(request) {
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    server.accept();
    this.sessions.add(server);

    server.addEventListener("message", async (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      const mtype = msg.type;
      if (mtype === "join") {
        const cur = await this._getText();
        if (cur !== null) {
          server.send(JSON.stringify({ type: "sync", text: cur }));
        } else if (typeof msg.text === "string") {
          await this._saveText(msg.text);
        }
      } else if (mtype === "delta") {
        const cur = (await this._getText()) ?? "";
        const pos = Math.max(0, Math.min(Number(msg.pos || 0), cur.length));
        const rem = Math.max(0, Number(msg.removed || 0));
        const add = String(msg.added || "");
        await this._saveText(cur.slice(0, pos) + add + cur.slice(pos + rem));
        const payload = JSON.stringify(msg);
        for (const peer of this.sessions) {
          if (peer !== server && peer.readyState === 1) {
            peer.send(payload);
          }
        }
      } else if (mtype === "update") {
        await this._saveText(String(msg.text || ""));
        const payload = JSON.stringify(msg);
        for (const peer of this.sessions) {
          if (peer !== server && peer.readyState === 1) {
            peer.send(payload);
          }
        }
      } else if (mtype === "cursor") {
        const payload = JSON.stringify(msg);
        for (const peer of this.sessions) {
          if (peer !== server && peer.readyState === 1) {
            peer.send(payload);
          }
        }
      }
    });

    const cleanup = () => this.sessions.delete(server);
    server.addEventListener("close", cleanup);
    server.addEventListener("error", cleanup);

    return new Response(null, { status: 101, webSocket: client });
  }
}
