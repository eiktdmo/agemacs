"""Zero-config smart output highlighting for agemacs terminal."""
from __future__ import annotations

import re

_PATTERNS = re.compile(
    r"(?P<url>https?://[^\s\"'<>]+)"
    r"|(?P<ip>\b(?:\d{1,3}\.){3}\d{1,3}\b)"
    r"|(?P<error>\b(?:ERROR|FAILED|FATAL|panic|Exception|Traceback)\b)"
    r"|(?P<warn>\b(?:WARN|WARNING|DEPRECATED)\b)"
    r"|(?P<ok>\b(?:OK|PASS|PASSED|SUCCEEDED|active\s*\(running\))\b)"
    r"|(?P<tool>\b(?:git|docker|systemctl|kubectl|sbatch|orca|rsync)\b)"
)


def classify_line_spans(line: str) -> list[tuple[int, int, str]]:
    """Return [(start, end, kind)] for smart terminal output highlighting."""
    spans: list[tuple[int, int, str]] = []
    for m in _PATTERNS.finditer(line):
        kind = m.lastgroup or "tool"
        spans.append((m.start(), m.end(), kind))
    return spans
