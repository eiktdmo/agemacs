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
const OT_LOG = 4000;
const TEXT_CHUNK = 80000;

// ---- Operational transform: line-for-line copy of collab_ot.py (keep them in step).
// An edit is a list of ["i", pos, text] / ["d", pos, n], applied in order.
export function otNormalize(ops) {
  if (!Array.isArray(ops)) throw new Error("bad op");
  const out = [];
  for (const op of ops) {
    if (!Array.isArray(op) || op.length !== 3) throw new Error("bad op");
    const pos = Number(op[1]);
    if (!Number.isInteger(pos) || pos < 0) throw new Error("bad op");
    if (op[0] === "i") {
      if (typeof op[2] !== "string") throw new Error("bad op");
      if (op[2].length) out.push(["i", pos, op[2]]);
    } else if (op[0] === "d") {
      const n = Number(op[2]);
      if (!Number.isInteger(n) || n < 0) throw new Error("bad op");
      if (n) out.push(["d", pos, n]);
    } else throw new Error("bad op");
  }
  return out;
}

export function otApply(text, ops, strict = false) {
  for (const [kind, p0, arg] of ops) {
    if (strict && p0 > text.length) throw new Error("op out of range");
    const pos = Math.min(p0, text.length);
    if (kind === "i") text = text.slice(0, pos) + arg + text.slice(pos);
    else {
      if (strict && pos + arg > text.length) throw new Error("op out of range");
      text = text.slice(0, pos) + text.slice(pos + arg);
    }
  }
  return text;
}

const otDels = (ops) => ops.filter((op) => op[2] > 0);

function otPair(a, b) {
  if (a[0] === "i" && b[0] === "i") {
    if (a[1] < b[1]) return [[a], [["i", b[1] + a[2].length, b[2]]]];
    return [[["i", a[1] + b[2].length, a[2]]], [b]];
  }
  if (a[0] === "i") {
    const [, ap, s] = a, [, bp, bn] = b;
    if (ap <= bp) return [[a], [["d", bp + s.length, bn]]];
    if (ap >= bp + bn) return [[["i", ap - bn, s]], [b]];
    return [[["i", bp, s]], otDels([["d", bp, ap - bp], ["d", bp + s.length, bp + bn - ap]])];
  }
  if (b[0] === "i") {
    const [, ap, an] = a, [, bp, s] = b;
    if (bp <= ap) return [[["d", ap + s.length, an]], [b]];
    if (bp >= ap + an) return [[a], [["i", bp - an, s]]];
    return [otDels([["d", ap, bp - ap], ["d", ap + s.length, ap + an - bp]]), [["i", ap, s]]];
  }
  const a0 = a[1], a1 = a[1] + a[2], b0 = b[1], b1 = b[1] + b[2];
  const mp = (x, s, e) => (x <= s ? x : x < e ? s : x - (e - s));
  const ov = Math.max(0, Math.min(a1, b1) - Math.max(a0, b0));
  return [otDels([["d", mp(a0, b0, b1), a[2] - ov]]), otDels([["d", mp(b0, a0, a1), b[2] - ov]])];
}

function otMulti(x, bl) {
  let xs = [x];
  const out = [];
  for (const b of bl) {
    const nxs = [];
    let cur = [b];
    for (const y of xs) {
      if (!cur.length) { nxs.push(y); continue; }
      const [ys, c2] = cur.length === 1 ? otPair(y, cur[0]) : otMulti(y, cur);
      cur = c2;
      nxs.push(...ys);
    }
    xs = nxs;
    out.push(...cur);
  }
  return [xs, out];
}

export function otTransform(A, B) {
  const outA = [];
  for (const a of A) {
    let pa = [a];
    const newB = [];
    for (const b of B) {
      let bl = [b];
      const na = [];
      for (const x of pa) {
        if (!bl.length) { na.push(x); continue; }
        const [xs, b2] = bl.length === 1 ? otPair(x, bl[0]) : otMulti(x, bl);
        bl = b2;
        na.push(...xs);
      }
      pa = na;
      newB.push(...bl);
    }
    outA.push(...pa);
    B = newB;
  }
  return [outA, B];
}

export async function otHash(text) {
  const buf = await crypto.subtle.digest("SHA-1", new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((x) => x.toString(16).padStart(2, "0")).join("").slice(0, 16);
}
const MAX_FILE_BYTES = 50 * 1024 * 1024;
const UPLOAD_TTL_MS = 10 * 60 * 1000;
const MAX_ACTIVE_UPLOADS = 32;

function safeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
}

export default {
  async fetch(request, env) {
    if (env && env.RELAY_TOKEN) {
      const urlAuth = new URL(request.url);
      const auth = request.headers.get("Authorization") || "";
      const tok = auth.startsWith("Bearer ") ? auth.slice(7).trim() : (urlAuth.searchParams.get("token") || "");
      if (!safeEqual(tok, env.RELAY_TOKEN)) {
        return new Response("Unauthorized", { status: 401 });
      }
    }
    const url = new URL(request.url);
    if (request.headers.get("Upgrade") !== "websocket") {
      if (url.pathname === "/user-projects") {
        const rawUser = (url.searchParams.get("user") || "default").trim().toLowerCase().slice(0, 128) || "default";
        const id = env.COLLAB_ROOM.idFromName("__user__:" + rawUser);
        return env.COLLAB_ROOM.get(id).fetch(request);
      }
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
  constructor(state, env) {
    this.state = state;
    this.env = env || {};
    this.sessions = new Map(); // ws -> {cid, name, path, line, col}
    this.text = null;
    this.rev = null;  // number of the last accepted edit (stored with the text)
    this.log = [];    // [rev, ops | null] recent accepted edits, in memory only
    this.uploads = new Map(); // `${path}\n${sha}` -> received chunk count
  }

  async _getText() {
    if (this.text === null) {
      const n = Number((await this.state.storage.get("text_n")) || 0);
      if (n > 0) {
        const parts = [];
        for (let i = 0; i < n; i++) parts.push((await this.state.storage.get(`t:${i}`)) ?? "");
        this.text = parts.join("");
      } else {
        this.text = (await this.state.storage.get("text")) ?? null;
      }
    }
    return this.text;
  }

  async _getRev() {
    if (this.rev === null) this.rev = (await this.state.storage.get("rev")) || 0;
    return this.rev;
  }

  async _saveText(val, logged) {
    const curRev = await this._getRev();
    const nextRev = curRev + 1;
    const nextTs = Date.now();
    const oldN = Number((await this.state.storage.get("text_n")) || 0);
    if (val.length <= TEXT_CHUNK) {
      await this.state.storage.put({ text: val, text_n: 0, text_ts: nextTs, rev: nextRev });
    } else {
      const n = Math.ceil(val.length / TEXT_CHUNK);
      for (let i = 0; i < n; i++) {
        await this.state.storage.put(`t:${i}`, val.slice(i * TEXT_CHUNK, (i + 1) * TEXT_CHUNK));
      }
      await this.state.storage.put({ text_n: n, text_ts: nextTs, rev: nextRev });
      await this.state.storage.delete("text");
      for (let i = n; i < oldN; i++) await this.state.storage.delete(`t:${i}`);
    }
    this.text = val;
    this.textTs = nextTs;
    this.rev = nextRev;
    this.log.push([this.rev, logged === undefined ? null : logged]);
    if (this.log.length > OT_LOG) this.log.splice(0, this.log.length - OT_LOG);
  }

  // Place a client's edits made at rev `base`; null when they can no longer be placed.
  _otSubmit(cur, base, ops) {
    try { ops = otNormalize(ops); } catch { return null; }
    base = Number(base);
    if (!Number.isInteger(base) || base > this.rev) return null;
    if (base < this.rev) {
      if (!this.log.length || this.log[0][0] > base + 1) return null;
      for (const [rev, logged] of this.log) {
        if (rev <= base) continue;
        if (logged === null) return null;
        ops = otTransform(ops, logged)[0];
      }
    }
    try { return [ops, otApply(cur, ops, true)]; } catch { return null; }
  }

  async _syncMsg(resync = false, by = "") {
    const text = await this._getText();
    const ts = this.textTs ?? ((await this.state.storage.get("text_ts")) || 0);
    const msg = { type: "sync", text, ts, rev: await this._getRev() };
    if (resync) msg.resync = true;
    if (by) msg.by = by;
    return msg;
  }

  // Numbered edits to new clients; plain deltas (one per primitive) to older ones.
  _fanoutOps(from, ops, name, line, col, h, legacyMsg) {
    const fresh = JSON.stringify({ type: "ops", rev: this.rev, ops, sender: name, line, col, h });
    for (const [peer, pinfo] of this.sessions) {
      if (peer === from) continue;
      if (pinfo.ot) this._send(peer, fresh);
      else if (legacyMsg) this._send(peer, legacyMsg);
      else for (const [kind, pos, arg] of ops) {
        this._send(peer, { type: "delta", pos, removed: kind === "d" ? arg : 0, added: kind === "i" ? arg : "", sender: name, line, col });
      }
    }
  }

  _send(ws, obj) {
    try {
      if (ws.readyState === 1) ws.send(typeof obj === "string" ? obj : JSON.stringify(obj));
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
      if (info.name) users.push({ cid: info.cid, name: info.name, path: info.path, line: info.line, col: info.col });
    }
    this._broadcast(null, { type: "presence", users });
  }

  _corsHeaders() {
    const hdrs = { "Content-Type": "application/json" };
    if (this.env && this.env.ALLOWED_ORIGIN) {
      hdrs["Access-Control-Allow-Origin"] = String(this.env.ALLOWED_ORIGIN);
    } else if (!this.env || !this.env.RELAY_TOKEN) {
      hdrs["Access-Control-Allow-Origin"] = "*";
    }
    return hdrs;
  }

  async fetch(request) {
    if (request.headers.get("Upgrade") !== "websocket") {
      const url = new URL(request.url);
      if (url.pathname === "/user-projects") {
        const hdrs = this._corsHeaders();
        if (request.method === "POST") {
          let body = {};
          try { body = await request.json(); } catch {}
          const list = (await this.state.storage.get("user_projects")) || [];
          const key = body.project_id || body.invite_url || "";
          if (key) {
            const filtered = list.filter((p) => (p.project_id || p.invite_url) !== key);
            filtered.unshift({
              project_id: body.project_id || "",
              title: body.title || body.project_id || "Shared Project",
              invite_url: body.invite_url || "",
              role: body.role || "member",
              updated_at: body.updated_at || Date.now(),
            });
            const trimmed = filtered.slice(0, 200);
            await this.state.storage.put("user_projects", trimmed);
            return new Response(JSON.stringify({ ok: true, projects: trimmed }), { status: 200, headers: hdrs });
          }
          return new Response(JSON.stringify({ ok: false, error: "missing project_id/invite_url" }), { status: 400, headers: hdrs });
        }
        const list = (await this.state.storage.get("user_projects")) || [];
        return new Response(JSON.stringify({ projects: list }), { status: 200, headers: hdrs });
      }
      const users = [];
      for (const info of this.sessions.values()) {
        if (info.name) users.push(info);
      }
      return new Response(JSON.stringify({ users, count: users.length }), {
        status: 200,
        headers: this._corsHeaders(),
      });
    }
    const pair = new WebSocketPair();
    const [client, server] = Object.values(pair);
    server.accept();
    this.sessions.set(server, { cid: "", name: "", path: "", line: 1, col: 1 });

    // One message at a time per room, in arrival order: edits are numbered and must go out
    // in the order they were accepted, even across the awaits below.
    const handle = async (event) => {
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
        info.ot = !!msg.ot;
        this._send(server, { type: "hello", proto: PROTO, features: ["presence", "files", "focus", "chat", "ot", "delete", "ping"] });
        const chatHist = (await this.state.storage.get("chat_history")) || [];
        if (chatHist.length) {
          this._send(server, { type: "chat_history", messages: chatHist });
        }
        const cur = await this._getText();
        if (cur === null && typeof msg.text === "string" && (msg.text.length || info.ot)) {
          await this._saveText(msg.text);
          if (info.ot) this._send(server, await this._syncMsg());
        } else if (cur !== null) {
          this._send(server, await this._syncMsg());
        }
        this._presence();
      } else if (mtype === "ops") {
        const cur = await this._getText();
        await this._getRev();
        const placed = cur === null ? null : this._otSubmit(cur, msg.rev, msg.ops);
        if (!placed) {  // made against text we can no longer place: the client merges
          if (cur !== null) this._send(server, await this._syncMsg(true));
          return;
        }
        const [ops, text] = placed;
        await this._saveText(text, ops);
        info.line = Number(msg.line || 1);
        info.col = Number(msg.col || 1);
        const h = await otHash(text);
        this._send(server, { type: "ack", rev: this.rev, h });
        this._fanoutOps(server, ops, info.name, info.line, info.col, h, null);
      } else if (mtype === "resync") {
        if ((await this._getText()) !== null) this._send(server, await this._syncMsg(true));
      } else if (mtype === "delta") {  // older agemacs without edit numbering
        const cur = (await this._getText()) ?? "";
        const pos = Math.max(0, Math.min(Number(msg.pos || 0), cur.length));
        const rem = Math.max(0, Math.min(Number(msg.removed || 0), cur.length - pos));
        const add = String(msg.added || "");
        const ops = [];
        if (rem) ops.push(["d", pos, rem]);
        if (add) ops.push(["i", pos, add]);
        const text = cur.slice(0, pos) + add + cur.slice(pos + rem);
        await this._saveText(text, ops);
        info.line = Number(msg.line || 1);
        info.col = Number(msg.col || 1);
        this._fanoutOps(server, ops, info.name, info.line, info.col, await otHash(text), msg);
      } else if (mtype === "update") {
        await this._saveText(String(msg.text || ""), null);
        const resync = JSON.stringify(await this._syncMsg(true, String(msg.sender || "")));
        for (const [peer, pinfo] of this.sessions) {
          if (peer === server) continue;
          this._send(peer, pinfo.ot ? resync : msg);
        }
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
      } else if (mtype === "ping") {
        this._send(server, { type: "pong", ts: Date.now() });
      } else if (mtype === "sync_alert") {
        const alertMsg = {
          type: "sync_alert",
          user: info.name || String(msg.user || "collaborator"),
          action: String(msg.action || ""),
          files: Array.isArray(msg.files) ? msg.files.slice(0, 200) : [],
        };
        this._broadcast(server, alertMsg);
      } else if (mtype === "file_delete") {
        const path = safePath(msg.path);
        if (!path) return;
        const old = await this.state.storage.get(`f:${path}`);
        await this.state.storage.delete(`f:${path}`);
        if (old && old.sha) {
          const stillUsed = [...(await this.state.storage.list({ prefix: "f:" })).values()].some((m) => m.sha === old.sha);
          if (!stillUsed) {
            const keys = [];
            for (let k = 0; k < (old.n || 0); k++) keys.push(`c:${old.sha}:${k}`);
            for (let k = 0; k < keys.length; k += 100) await this.state.storage.delete(keys.slice(k, k + 100));
          }
        }
        this._send(server, { type: "file_deleted", path });
        this._broadcast(server, { type: "file_deleted", path, by: info.name });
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
        if (!path || !/^[0-9a-f]{16,128}$/i.test(sha) || typeof msg.data !== "string" || n < 1 || i < 0 || i >= n || size > MAX_FILE_BYTES) return;
        await this.state.storage.put(`c:${sha}:${i}`, msg.data);
        const now = Date.now();
        for (const [uk, uval] of this.uploads.entries()) {
          if (!uval || (now - (uval.ts || 0)) > UPLOAD_TTL_MS) this.uploads.delete(uk);
        }
        const key = `${path}\n${sha}`;
        let rec = this.uploads.get(key);
        if (!rec || !(rec.seen instanceof Set)) {
          if (this.uploads.size >= MAX_ACTIVE_UPLOADS) {
            const oldestKey = this.uploads.keys().next().value;
            if (oldestKey !== undefined) this.uploads.delete(oldestKey);
          }
          rec = { seen: new Set(), ts: now };
          this.uploads.set(key, rec);
        }
        rec.ts = now;
        rec.seen.add(i);
        if (rec.seen.size < n) return;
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
    };
    server.addEventListener("message", (event) => {
      this.queue = (this.queue || Promise.resolve()).then(() => handle(event)).catch((err) => {
        this._send(server, { type: "error", message: String((err && err.message) || err) });
      });
    });

    const cleanup = () => {
      try { server.close(1000, "bye"); } catch {}  // answer the client's close handshake
      if (this.sessions.delete(server)) this._presence();
    };
    server.addEventListener("close", cleanup);
    server.addEventListener("error", cleanup);

    return new Response(null, { status: 101, webSocket: client });
  }
}
