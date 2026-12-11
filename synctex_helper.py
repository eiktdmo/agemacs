"""Helpers for SyncTeX output parsing and LaTeX equation extraction."""

from __future__ import annotations

import re

_MATH_PATTERN = re.compile(
    r"(?<!\\)\$\$(.+?)(?<!\\)\$\$"
    r"|(?<!\\)\\\[(.+?)(?<!\\)\\\]"
    r"|(?<!\\)\$(?!\$)([^\n$]+?)(?<!\\)\$",
    re.DOTALL,
)


def extract_equation_at_offset(text: str, offset: int) -> str | None:
    """Return the inline ($...$) or display ($$...$$ / \\[...\\]) equation containing offset."""
    if not text or offset < 0 or offset > len(text):
        return None
    for match in _MATH_PATTERN.finditer(text):
        start, end = match.span()
        if start <= offset <= end:
            return match.group(0)
    return None


def parse_synctex_view_output(output: str) -> tuple[str, int] | None:
    """Parse Input:<path> and Line:<int> from `synctex view` output."""
    if not output:
        return None
    input_path: str | None = None
    line_num: int | None = None
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if line.startswith("Input:") and input_path is None:
            candidate = line[len("Input:") :].strip()
            if candidate:
                input_path = candidate
        elif line.startswith("Line:") and line_num is None:
            raw_num = line[len("Line:") :].strip()
            try:
                line_num = int(raw_num)
            except ValueError:
                return None
        if input_path is not None and line_num is not None:
            return (input_path, line_num)
    return None
