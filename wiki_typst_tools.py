"""Utilities for parsing wiki-style links and building Typst/Quarto commands."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

_WIKI_LINK_RE = re.compile(r"\[\[([^\[\]\n|]+)(?:\|([^\[\]\n]*))?\]\]")


def parse_wiki_links(text: str) -> list[dict[str, str]]:
    """Extract ``[[target]]`` and ``[[target|alias]]`` wiki links from text.

    Returns a list of dicts with ``target``, ``alias``, and ``raw`` keys.
    Empty or malformed targets are ignored safely.
    """
    if not text:
        return []

    links: list[dict[str, str]] = []
    for match in _WIKI_LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not target:
            continue
        raw_alias = match.group(2)
        alias = raw_alias.strip() if raw_alias is not None and raw_alias.strip() else target
        links.append({"target": target, "alias": alias, "raw": match.group(0)})
    return links


def build_typst_command(input_path: str | Path, output_path: str | Path) -> list[str]:
    """Build a ``typst compile`` command, raising ``RuntimeError`` if typst is missing."""
    typst_bin = shutil.which("typst")
    if not typst_bin:
        raise RuntimeError(
            "typst executable not found in PATH. Install Typst to compile .typ documents."
        )
    return [typst_bin, "compile", str(input_path), str(output_path)]


def build_quarto_command(
    input_path: str | Path,
    output_path: str | Path,
    fmt: str = "html",
) -> list[str]:
    """Build a ``quarto render`` command, raising ``RuntimeError`` if quarto is missing."""
    quarto_bin = shutil.which("quarto")
    if not quarto_bin:
        raise RuntimeError(
            "quarto executable not found in PATH. Install Quarto to render .qmd documents."
        )
    return [quarto_bin, "render", str(input_path), "--to", str(fmt), "--output", str(output_path)]
