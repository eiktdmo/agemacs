// agemacs collaboration relay (Cloudflare Worker + Durable Object).
//
// One Durable Object per room. A room is the URL path, e.g.
//   wss://<worker>/<project-id>/main.tex      live text of one document
//   wss://<worker>/<project-id>/.project      shared project files (figures, .bib, ...)
// Older agemacs clients use rooms like wss://<worker>/main.tex and only send
// join/delta/update/cursor; those keep working unchanged.
//
// Protocol v2 additions (old clients ignore unknown message types):
//   server -> client  hello {proto, features}          after join
//   server -> all     presence {users:[{cid,name,path,line,col}]}
//   client -> server  focus {path,line,col}            where the user is
//   client -> server  file_put {path,sha,size,i,n,data}  data = base64 chunk
//   client -> server  file_list {}   -> file_list {files:{path:{sha,size,by,ts}}}
//   client -> server  file_get {path} -> file_data {path,sha,size,i,n,data} xN
//   server -> others  file_changed {path,sha,size,by}

const PROTO = 2;
const MAX_FILE_BYTES = 50 * 1024 * 1024;

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.headers.get("Upgrade") !== "websocket") {
      if (url.pathname === "/presence") {
        const rawRoom = url.searchParams.get("room") || "default";
        const roomName = decodeURIComponent(rawRoom).slice(0, 512) || "default";
        const id = env.COLLAB_ROOM.idFromName(roomName);
        return env.COLLAB_ROOM.get(id).fetch(request);
      }
      return new Response(`agemacs collab relay is running (protocol ${PROTO}).`, { status: 200 });
    }
    const rawRoom = url.searchParams.get("room") || url.pathname.replace(/^\/+/, "") || "default";
    const roomName = decodeURIComponent(rawRoom).slice(0, 512) || "default";
    const id = env.COLLAB_ROOM.idFromName(roomName);
    return env.COLLAB_ROOM.get(id).fetch(request);
  },
};

function safePath(p) {
  if (typeof p !== "string" || !p || p.length > 400) return null;
  if (p.startsWith("/") || p.includes("\\") || p.includes("\0")) return null;
  if (p.split("/").some((part) => part === "" || part === "." || part === "..")) return null;
  return p;
}

export class CollabRoom {
  constructor(state) {
    this.state = state;
    this.sessions = new Map(); // ws -> {cid, name, path, line, col}
    this.text = null;
    this.uploads = new Map(); // `${path}\n${sha}` -> received chunk count
  }

  async _getText() {
    if (this.text === null) {
      this.text = (await this.state.storage.get("text")) ?? null;
    }
    return this.text;
  }

  async _saveText(val) {
    this.text = val;
    this.textTs = Date.now();
    await this.state.storage.put({ text: val, text_ts: this.textTs });
  }

  _send(ws, obj) {
    try {
      if (ws.readyState === 1) ws.send(JSON.stringify(obj));
    } catch {}
  }

  _broadcast(from, payload) {
    const data = typeof payload === "string" ? payload : JSON.stringify(payload);
    for (const peer of this.sessions.keys()) {
      if (peer !== from && peer.readyState === 1) {
        try { peer.send(data); } catch {}
      }
    }
  }

  _presence() {
    const users = [];
    for (const info of this.sessions.values()) {
      if (info.name) users.push(info);
    }
    this._broadcast(null, { type: "presence", users });
  }

  async fetch(request) {
    if (request.headers.get("Upgrade") !== "websocket") {
      const users = [];
      for (const info of this.sessions.values()) {
        if (info.name) users.push(info);
      }
      return new Response(JSON.stringify({ users, count: users.length }), {
        status: 200,
        headers: { "Content-Type": "application/json", "Access-Control-Allow-Origin": "*" },
      });
    }
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    server.accept();
    this.sessions.set(server, { cid: "", name: "", path: "", line: 1, col: 1 });

    server.addEventListener("message", async (event) => {
      let msg;
      try {
        msg = JSON.parse(event.data);
      } catch {
        return;
      }
      const info = this.sessions.get(server);
      const mtype = msg.type;
      if (mtype === "join") {
        info.cid = String(msg.cid || "");
        info.name = String(msg.sender || "user").slice(0, 64);
        info.path = String(msg.path || msg.room || "");
        this._send(server, { type: "hello", proto: PROTO, features: ["presence", "files", "focus", "chat"] });
        const chatHist = (await this.state.storage.get("chat_history")) || [];
        if (chatHist.length) {
          this._send(server, { type: "chat_history", messages: chatHist });
        }
        const cur = await this._getText();
        if (cur !== null) {
          const ts = this.textTs ?? ((await this.state.storage.get("text_ts")) || 0);
          this._send(server, { type: "sync", text: cur, ts });
        } else if (typeof msg.text === "string" && msg.text.length) {
          await this._saveText(msg.text);
        }
        this._presence();
      } else if (mtype === "delta") {
        const cur = (await this._getText()) ?? "";
        const pos = Math.max(0, Math.min(Number(msg.pos || 0), cur.length));
        const rem = Math.max(0, Number(msg.removed || 0));
        const add = String(msg.added || "");
        await this._saveText(cur.slice(0, pos) + add + cur.slice(pos + rem));
        info.line = Number(msg.line || 1);
        info.col = Number(msg.col || 1);
        this._broadcast(server, msg);
      } else if (mtype === "update") {
        await this._saveText(String(msg.text || ""));
        this._broadcast(server, msg);
      } else if (mtype === "cursor") {
        info.line = Number(msg.line || 1);
        info.col = Number(msg.col || 1);
        this._broadcast(server, msg);
      } else if (mtype === "focus") {
        info.path = String(msg.path || "");
        info.line = Number(msg.line || 1);
        info.col = Number(msg.col || 1);
        this._presence();
      } else if (mtype === "chat") {
        const text = String(msg.text || "").trim().slice(0, 2000);
        if (!text) return;
        const entry = {
          user: info.name || String(msg.sender || "user").slice(0, 64),
          text,
          ts: Date.now(),
        };
        const hist = (await this.state.storage.get("chat_history")) || [];
        hist.push(entry);
        if (hist.length > 100) hist.splice(0, hist.length - 100);
        await this.state.storage.put("chat_history", hist);
        this._broadcast(null, { type: "chat", ...entry });
      } else if (mtype === "file_list") {
        const files = {};
        const listed = await this.state.storage.list({ prefix: "f:" });
        for (const [key, meta] of listed) files[key.slice(2)] = meta;
        this._send(server, { type: "file_list", files });
      } else if (mtype === "file_put") {
        const path = safePath(msg.path);
        const n = Number(msg.n || 0);
        const i = Number(msg.i || 0);
        const size = Number(msg.size || 0);
        const sha = String(msg.sha || "");
        if (!path || !sha || n < 1 || i < 0 || i >= n || size > MAX_FILE_BYTES) return;
        await this.state.storage.put(`c:${sha}:${i}`, String(msg.data || ""));
        const key = `${path}\n${sha}`;
        const got = (this.uploads.get(key) || 0) + 1;
        this.uploads.set(key, got);
        if (got < n) return;
        this.uploads.delete(key);
        const old = await this.state.storage.get(`f:${path}`);
        const meta = { sha, size, n, by: info.name, ts: Date.now() };
        await this.state.storage.put(`f:${path}`, meta);
        if (old && old.sha !== sha) {
          const stillUsed = [...(await this.state.storage.list({ prefix: "f:" })).values()].some((m) => m.sha === old.sha);
          if (!stillUsed) {
            const keys = [];
            for (let k = 0; k < (old.n || 0); k++) keys.push(`c:${old.sha}:${k}`);
            for (let k = 0; k < keys.length; k += 100) await this.state.storage.delete(keys.slice(k, k + 100));
          }
        }
        this._send(server, { type: "file_saved", path, sha });
        this._broadcast(server, { type: "file_changed", path, sha, size, by: info.name });
      } else if (mtype === "file_get") {
        const path = safePath(msg.path);
        if (!path) return;
        const meta = await this.state.storage.get(`f:${path}`);
        if (!meta) {
          this._send(server, { type: "file_missing", path });
          return;
        }
        for (let i = 0; i < meta.n; i++) {
          const data = (await this.state.storage.get(`c:${meta.sha}:${i}`)) ?? "";
          this._send(server, { type: "file_data", path, sha: meta.sha, size: meta.size, i, n: meta.n, data });
        }
      }
    });

    const cleanup = () => {
      if (this.sessions.delete(server)) this._presence();
    };
    server.addEventListener("close", cleanup);
    server.addEventListener("error", cleanup);

    return new Response(null, { status: 101, webSocket: client });
  }
}
