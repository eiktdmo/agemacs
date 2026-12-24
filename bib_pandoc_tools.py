"""Modular BibTeX citation parser and Pandoc export command helpers."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
from typing import Iterable


SUPPORTED_PANDOC_FORMATS = frozenset({"pdf", "docx", "html"})

_ENTRY_START_RE = re.compile(r"@([A-Za-z]+)\s*\{\s*([^,\s]+)\s*,", re.MULTILINE)
_FIELD_NAME_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*")


class PandocNotFoundError(FileNotFoundError):
    """Raised when the pandoc executable is not available on PATH."""


@dataclass(frozen=True)
class BibEntry:
    """Represents a parsed BibTeX entry."""

    entry_type: str
    key: str
    title: str = ""
    author: str = ""
    year: str = ""


def _extract_braced_block(text: str, open_brace_idx: int) -> tuple[str, int]:
    """Return content inside balanced `{...}` starting at `open_brace_idx` and next index."""
    depth = 0
    i = open_brace_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[open_brace_idx + 1 : i], i + 1
        i += 1
    return text[open_brace_idx + 1 :], n


def _extract_quoted_value(text: str, open_quote_idx: int) -> tuple[str, int]:
    """Return content inside `"..."` starting at `open_quote_idx` and next index."""
    i = open_quote_idx + 1
    n = len(text)
    chars: list[str] = []
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            chars.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            return "".join(chars), i + 1
        chars.append(ch)
        i += 1
    return "".join(chars), n


def _parse_fields(body: str) -> dict[str, str]:
    """Parse `field = value` pairs from a BibTeX entry body."""
    fields: dict[str, str] = {}
    i = 0
    n = len(body)
    while i < n:
        match = _FIELD_NAME_RE.search(body, i)
        if not match:
            break
        name = match.group(1).lower()
        val_start = match.end()
        while val_start < n and body[val_start].isspace():
            val_start += 1
        if val_start >= n:
            break

        if body[val_start] == "{":
            raw_val, next_idx = _extract_braced_block(body, val_start)
        elif body[val_start] == '"':
            raw_val, next_idx = _extract_quoted_value(body, val_start)
        else:
            comma_idx = body.find(",", val_start)
            if comma_idx == -1:
                raw_val = body[val_start:]
                next_idx = n
            else:
                raw_val = body[val_start:comma_idx]
                next_idx = comma_idx + 1

        fields[name] = " ".join(raw_val.split())
        i = next_idx
    return fields


def parse_bib_text(text: str) -> list[BibEntry]:
    """Parse BibTeX entries from raw `.bib` text."""
    entries: list[BibEntry] = []
    idx = 0
    n = len(text)
    while idx < n:
        match = _ENTRY_START_RE.search(text, idx)
        if not match:
            break
        entry_type = match.group(1).lower()
        key = match.group(2).strip()
        open_brace = text.find("{", match.start())
        body_with_key, next_idx = _extract_braced_block(text, open_brace)
        comma_pos = body_with_key.find(",")
        body = body_with_key[comma_pos + 1 :] if comma_pos != -1 else ""
        fields = _parse_fields(body)
        entries.append(
            BibEntry(
                entry_type=entry_type,
                key=key,
                title=fields.get("title", ""),
                author=fields.get("author", ""),
                year=fields.get("year", ""),
            )
        )
        idx = next_idx
    return entries


def parse_bib_file(path: str | Path, encoding: str = "utf-8") -> list[BibEntry]:
    """Read and parse BibTeX entries from a `.bib` file."""
    content = Path(path).read_text(encoding=encoding, errors="replace")
    return parse_bib_text(content)


def lookup_citations(
    entries: Iterable[BibEntry],
    query: str,
    *,
    limit: int = 20,
) -> list[BibEntry]:
    """Return entries matching `query` via prefix or substring lookup.

    Prefix matches on `key` are ranked first, followed by substring matches on
    `key`, and then substring matches on `author`, `title`, or `year`.
    """
    q = query.strip().lower()
    entry_list = list(entries)
    if not q:
        return entry_list[:limit]

    key_prefix: list[BibEntry] = []
    key_substring: list[BibEntry] = []
    meta_substring: list[BibEntry] = []

    for entry in entry_list:
        key_l = entry.key.lower()
        if key_l.startswith(q):
            key_prefix.append(entry)
        elif q in key_l:
            key_substring.append(entry)
        elif (
            q in entry.author.lower()
            or q in entry.title.lower()
            or q in entry.year.lower()
        ):
            meta_substring.append(entry)

    return (key_prefix + key_substring + meta_substring)[:limit]


def build_pandoc_command(
    input_path: str | Path,
    output_path: str | Path,
    fmt: str,
) -> list[str]:
    """Build a safeguarded Pandoc export command for `pdf`, `docx`, or `html`.

    Raises:
        ValueError: If `fmt` is not one of `pdf`, `docx`, or `html`.
        PandocNotFoundError: If `pandoc` is not found on PATH.
    """
    normalized_fmt = fmt.strip().lower()
    if normalized_fmt not in SUPPORTED_PANDOC_FORMATS:
        supported = ", ".join(sorted(SUPPORTED_PANDOC_FORMATS))
        raise ValueError(
            f"Unsupported Pandoc export format {fmt!r}. Expected one of: {supported}."
        )

    pandoc_bin = shutil.which("pandoc")
    if not pandoc_bin:
        raise PandocNotFoundError(
            "pandoc executable not found in PATH. Install pandoc "
            "(e.g., 'sudo apt install pandoc' or 'brew install pandoc') to export documents."
        )

    cmd = [pandoc_bin, str(input_path), "-o", str(output_path)]
    if normalized_fmt == "html":
        cmd.append("--standalone")
    return cmd


def normalize_doi(raw: str) -> str:
    """Strip common DOI URL prefixes and whitespace."""
    s = (raw or "").strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if s.lower().startswith(prefix):
            s = s[len(prefix):].strip()
    return s


def fetch_bibtex_by_doi(doi: str, timeout: float = 10.0) -> str:
    """Fetch a formatted BibTeX entry for a DOI from doi.org."""
    import urllib.request

    clean = normalize_doi(doi)
    if not clean or "/" not in clean:
        raise ValueError(f"Invalid DOI: {doi!r}")
    req = urllib.request.Request(
        f"https://doi.org/{clean}",
        headers={"Accept": "application/x-bibtex; charset=utf-8", "User-Agent": "Agemacs/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace").strip()


def build_typst_command(typ_path: str, pdf_path: str) -> list[str]:
    """Build the typst CLI compilation command."""
    return ["typst", "compile", str(typ_path), str(pdf_path)]
