"""Line-based three-way merge and minimal in-place edits for live documents.

Used when a file changes on disk (for example an AI agent editing the .tex) while it is
open: the disk changes are merged into the buffer instead of asking the user.
"""
from difflib import SequenceMatcher


def _hunks(base: list[str], other: list[str]) -> list[tuple[int, int, list[str]]]:
    return [(i1, i2, other[j1:j2]) for tag, i1, i2, j1, j2
            in SequenceMatcher(None, base, other, autojunk=False).get_opcodes() if tag != "equal"]


def merge3(base: str, mine: str, theirs: str) -> tuple[str, bool]:
    """Return (merged, conflict). On overlapping changes the `theirs` side wins."""
    if mine == base:
        return theirs, False
    if theirs == base or theirs == mine:
        return mine, False
    b = base.splitlines(keepends=True)
    hm = _hunks(b, mine.splitlines(keepends=True))
    ht = _hunks(b, theirs.splitlines(keepends=True))

    def overlaps(x, y) -> bool:
        return (x[0] < y[1] and y[0] < x[1]) or (x[0] == y[0] and (x[0] == x[1] or y[0] == y[1]))

    conflict = False
    chosen = list(ht)
    for m in hm:
        if m in ht:  # the same change on both sides (e.g. a slightly stale base)
            continue
        if any(overlaps(m, t) for t in ht):
            conflict = True
        else:
            chosen.append(m)
    chosen.sort(key=lambda h: (h[0], h[1]))
    out, pos = [], 0
    for i1, i2, repl in chosen:
        if i1 < pos:  # should not happen after the overlap filter
            continue
        out.extend(b[pos:i1]); out.extend(repl); pos = i2
    out.extend(b[pos:])
    return "".join(out), conflict


def char_edits(old: str, new: str) -> list[tuple[int, int, str]]:
    """Edits (pos, removed, inserted) turning old into new, back to front, line-granular."""
    ol, nl = old.splitlines(keepends=True), new.splitlines(keepends=True)
    offs = [0]
    for line in ol:
        offs.append(offs[-1] + len(line))
    edits = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(None, ol, nl, autojunk=False).get_opcodes():
        if tag != "equal":
            edits.append((offs[i1], offs[i2] - offs[i1], "".join(nl[j1:j2])))
    return list(reversed(edits))
