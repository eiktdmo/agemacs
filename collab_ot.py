"""Operational transform for agemacs live documents (server-ordered, like Google Docs/Overleaf).

An edit is a list of primitives applied in order:
    ["i", pos, text]   insert text at pos
    ["d", pos, n]      delete n characters starting at pos

The server numbers every edit (rev). A client sends its edits together with the rev
they were made against; the server shifts them past the edits it accepted meanwhile
(transform) before applying them, and every client shifts incoming edits past its own
not-yet-confirmed ones. Both sides then hold the same text, whatever the timing.
relay/worker.js carries a line-for-line JavaScript copy of transform(); keep them in step.
"""
from __future__ import annotations

import hashlib
from collections import deque
from difflib import SequenceMatcher

LOG_SIZE = 4000  # accepted edits the server remembers for late clients


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def utf16_len(s: str) -> int:
    """Return length of *s* in UTF-16 code units (matches Qt QTextDocument & JS)."""
    if not s:
        return 0
    return len(s) if s.isascii() else (len(s.encode("utf-16-le")) // 2)


def _u16_to_cp(s: str, u16_pos: int, strict: bool = False) -> int:
    """Convert a UTF-16 code-unit offset in *s* to a Python str code-point index."""
    if u16_pos <= 0:
        if strict and u16_pos < 0:
            raise ValueError("op out of range")
        return 0
    if s.isascii():
        if strict and u16_pos > len(s):
            raise ValueError("op out of range")
        return min(u16_pos, len(s))
    u16 = 0
    for idx, ch in enumerate(s):
        if u16 == u16_pos:
            return idx
        step = 2 if ord(ch) > 0xFFFF else 1
        if u16 + step > u16_pos:
            return idx
        u16 += step
    if strict and u16_pos > u16:
        raise ValueError("op out of range")
    return len(s)


def _u16_slice(s: str, start_u16: int, end_u16: int | None = None) -> str:
    cp_start = _u16_to_cp(s, start_u16)
    if end_u16 is None:
        return s[cp_start:]
    cp_end = _u16_to_cp(s, end_u16)
    return s[cp_start:cp_end]


def normalize(ops) -> list[list]:
    out: list[list] = []
    for op in ops or ():
        if not isinstance(op, (list, tuple)) or len(op) != 3:
            raise ValueError("bad op")
        kind, pos = op[0], int(op[1])
        if pos < 0:
            raise ValueError("bad op")
        if kind == "i":
            if not isinstance(op[2], str):
                raise ValueError("bad op")
            if op[2]:
                out.append(["i", pos, op[2]])
        elif kind == "d":
            n = int(op[2])
            if n < 0:
                raise ValueError("bad op")
            if n:
                out.append(["d", pos, n])
        else:
            raise ValueError("bad op")
    return out


def from_delta(pos: int, removed: int, added: str) -> list[list]:
    ops: list[list] = []
    if removed > 0:
        ops.append(["d", pos, removed])
    if added:
        ops.append(["i", pos, added])
    return ops


def apply(text: str, ops, strict: bool = False) -> str:
    for kind, pos, arg in ops:
        total_u16 = utf16_len(text)
        if strict and pos > total_u16:
            raise ValueError("op out of range")
        pos_u16 = min(pos, total_u16)
        if kind == "i":
            cp = _u16_to_cp(text, pos_u16, strict=strict)
            text = text[:cp] + arg + text[cp:]
        else:
            if strict and pos_u16 + arg > total_u16:
                raise ValueError("op out of range")
            cp0 = _u16_to_cp(text, pos_u16, strict=strict)
            cp1 = _u16_to_cp(text, min(total_u16, pos_u16 + arg), strict=strict)
            text = text[:cp0] + text[cp1:]
    return text


def _dels(ops: list[list]) -> list[list]:
    return [op for op in ops if op[2] > 0]


def _pair(a: list, b: list) -> tuple[list[list], list[list]]:
    """a and b were made on the same text; b was accepted first (wins ties).
    Returns (a', b'): a' applies after b, b' applies after a."""
    if a[0] == "i" and b[0] == "i":
        if a[1] < b[1]:
            return [a], [["i", b[1] + utf16_len(a[2]), b[2]]]
        return [["i", a[1] + utf16_len(b[2]), a[2]]], [b]
    if a[0] == "i":  # b deletes
        ap, s, bp, bn = a[1], a[2], b[1], b[2]
        sl = utf16_len(s)
        if ap <= bp:
            return [a], [["d", bp + sl, bn]]
        if ap >= bp + bn:
            return [["i", ap - bn, s]], [b]
        return [["i", bp, s]], _dels([["d", bp, ap - bp], ["d", bp + sl, bp + bn - ap]])
    if b[0] == "i":  # a deletes
        ap, an, bp, s = a[1], a[2], b[1], b[2]
        sl = utf16_len(s)
        if bp <= ap:
            return [["d", ap + sl, an]], [b]
        if bp >= ap + an:
            return [a], [["i", bp - an, s]]
        return _dels([["d", ap, bp - ap], ["d", ap + sl, ap + an - bp]]), [["i", ap, s]]
    a0, a1, b0, b1 = a[1], a[1] + a[2], b[1], b[1] + b[2]

    def mp(x: int, s: int, e: int) -> int:
        return x if x <= s else (s if x < e else x - (e - s))

    ov = max(0, min(a1, b1) - max(a0, b0))
    return _dels([["d", mp(a0, b0, b1), a[2] - ov]]), _dels([["d", mp(b0, a0, a1), b[2] - ov]])


def transform(A: list[list], B: list[list]) -> tuple[list[list], list[list]]:
    """A and B are edit lists made on the same text, B accepted first.
    Returns (A', B') with apply(apply(t, B), A') == apply(apply(t, A), B')."""
    out_a: list[list] = []
    for a in A:
        pa = [a]
        new_b: list[list] = []
        for b in B:
            bl = [b]
            na: list[list] = []
            for x in pa:
                if not bl:
                    na.append(x)
                    continue
                # Only deletes split, and a delete only splits around an insert: while pa
                # holds several pieces they are deletes, so bl stays a single primitive.
                xs, bl = _pair(x, bl[0]) if len(bl) == 1 else _multi(x, bl)
                na.extend(xs)
            pa = na
            new_b.extend(bl)
        out_a.extend(pa)
        B = new_b
    return out_a, B


def _multi(x: list, bl: list[list]) -> tuple[list[list], list[list]]:
    # Defensive general case (not reached by the invariant above).
    xs, out = [x], []
    for b in bl:
        nxs: list[list] = []
        cur = [b]
        for y in xs:
            if not cur:
                nxs.append(y)
                continue
            ys, cur = _pair(y, cur[0]) if len(cur) == 1 else _multi(y, cur)
            nxs.extend(ys)
        xs = nxs
        out.extend(cur)
    return xs, out


def compact(ops: list[list]) -> list[list]:
    """Merge neighbouring primitives produced by ordinary typing (fewer, shorter messages)."""
    out: list[list] = []
    for op in ops:
        if out:
            last = out[-1]
            if op[0] == "i" and last[0] == "i" and op[1] == last[1] + utf16_len(last[2]):
                last[2] += op[2]
                continue
            if op[0] == "d" and last[0] == "d" and op[1] == last[1]:
                last[2] += op[2]
                continue
            if op[0] == "d" and last[0] == "d" and op[1] + op[2] == last[1]:
                last[1], last[2] = op[1], last[2] + op[2]
                continue
            if op[0] == "d" and last[0] == "i" and op[1] >= last[1] and op[1] + op[2] == last[1] + utf16_len(last[2]):
                last[2] = _u16_slice(last[2], 0, op[1] - last[1])  # backspace over just-typed text
                if not last[2]:
                    out.pop()
                continue
        out.append(list(op))
    return out


def diff_ops(old: str, new: str) -> list[list]:
    """Character-level edits turning old into new (changed lines refined per character, so a
    collaborator typing in a nearby part of the same line is not overwritten)."""
    ol, nl = old.splitlines(keepends=True), new.splitlines(keepends=True)
    offs = [0]
    for line in ol:
        offs.append(offs[-1] + utf16_len(line))
    hunks = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, ol, nl, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        start, old_s, new_s = offs[i1], "".join(ol[i1:i2]), "".join(nl[j1:j2])
        if tag == "replace" and len(old_s) + len(new_s) <= 20000:
            for t2, k1, k2, m1, m2 in SequenceMatcher(None, old_s, new_s, autojunk=False).get_opcodes():
                if t2 != "equal":
                    u16_start = start + utf16_len(old_s[:k1])
                    u16_rem = utf16_len(old_s[k1:k2])
                    hunks.append((u16_start, u16_rem, new_s[m1:m2]))
        else:
            hunks.append((start, utf16_len(old_s), new_s))
    ops: list[list] = []
    for pos, removed, added in reversed(hunks):  # back to front: earlier positions stay valid
        ops.extend(from_delta(pos, removed, added))
    return ops


class OTDoc:
    """Server side of one live document."""

    def __init__(self, text: str | None = None, rev: int = 0) -> None:
        self.text = text
        self.rev = rev
        self.log: deque = deque(maxlen=LOG_SIZE)  # (rev, ops | None for a full replace)

    def submit(self, base: int, ops) -> list[list] | None:
        """Accept a client's edits made at rev `base`. None: cannot place them (resync)."""
        try:
            ops = normalize(ops)
            base = int(base)
        except (TypeError, ValueError):
            return None
        if self.text is None or base > self.rev:
            return None
        if base < self.rev:
            if not self.log or self.log[0][0] > base + 1:
                return None
            for rev, logged in self.log:
                if rev <= base:
                    continue
                if logged is None:
                    return None
                ops, _ = transform(ops, logged)
        try:
            self.text = apply(self.text, ops, strict=True)
        except ValueError:
            return None
        self.rev += 1
        self.log.append((self.rev, ops))
        return ops

    def legacy_delta(self, pos: int, removed: int, added: str) -> list[list]:
        cur = self.text or ""
        total = utf16_len(cur)
        pos = max(0, min(int(pos), total))
        removed = max(0, min(int(removed), total - pos))
        ops = from_delta(pos, removed, str(added))
        self.text = apply(cur, ops)
        self.rev += 1
        self.log.append((self.rev, ops))
        return ops

    def replace(self, text: str) -> None:
        self.text = text
        self.rev += 1
        self.log.append((self.rev, None))


class OTClient:
    """Client side: the server text at the last known rev, plus our unconfirmed edits."""

    def __init__(self) -> None:
        self.reset(None, 0)

    def reset(self, text: str | None, rev: int) -> None:
        self.shadow = text          # server text at self.rev
        self.rev = rev
        self.inflight: list[list] | None = None  # sent, not yet confirmed
        self.buffer: list[list] = []              # typed while waiting for the confirmation

    @property
    def ready(self) -> bool:
        return self.shadow is not None

    def local_view(self) -> str | None:
        """Our text as the server will have it once our pending edits arrive."""
        if self.shadow is None:
            return None
        return apply(apply(self.shadow, self.inflight or []), self.buffer)

    def local(self, ops: list[list]) -> list[list] | None:
        """Our edits; returns what to send now (None while an earlier batch is unconfirmed)."""
        if not ops:
            return None
        if self.inflight is None:
            compacted = compact(ops)
            if not compacted:
                return None
            self.inflight = compacted
            return self.inflight
        self.buffer = compact(self.buffer + ops)
        return None

    def ack(self, rev: int) -> list[list] | None:
        if self.inflight is not None and self.shadow is not None:
            self.shadow = apply(self.shadow, self.inflight)
        self.rev = rev
        self.inflight = None
        if self.buffer:
            self.inflight, self.buffer = self.buffer, []
            return self.inflight
        return None

    def remote(self, ops: list[list], rev: int) -> list[list]:
        """Someone else's accepted edits; returns them shifted for our current text."""
        if self.shadow is not None:
            self.shadow = apply(self.shadow, ops)
        self.rev = rev
        if self.inflight:
            self.inflight, ops = transform(self.inflight, ops)
        if self.buffer:
            self.buffer, ops = transform(self.buffer, ops)
        return ops


def transform_span(start: int, end: int, ops: list[list]) -> tuple[int, int]:
    """Shift an anchor span [start, end] (UTF-16 offsets) across a sequence of OT ops."""
    s = max(0, int(start))
    e = max(s, int(end))
    for op in ops or ():
        kind = op[0]
        pos = int(op[1])
        if kind == "i":
            ins_len = utf16_len(str(op[2]))
            if pos <= s:
                s += ins_len
                e += ins_len
            elif pos < e:
                e += ins_len
        elif kind == "d":
            del_len = int(op[2])
            d_end = pos + del_len
            if d_end <= s:
                s -= del_len
                e -= del_len
            elif pos < e:
                if pos <= s:
                    s = pos
                    e = max(pos, e - del_len)
                else:
                    overlap = min(e, d_end) - pos
                    e = max(s, e - overlap)
    return s, max(s, e)
