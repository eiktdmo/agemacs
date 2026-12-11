"""Unit tests for bib_pandoc_tools."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bib_pandoc_tools import (
    BibEntry,
    PandocNotFoundError,
    build_pandoc_command,
    lookup_citations,
    parse_bib_file,
    parse_bib_text,
)


SAMPLE_BIB = """
@article{einstein1905,
  author = {Albert Einstein},
  title = {On the Electrodynamics of {Moving} Bodies},
  journal = {Annalen der Physik},
  year = {1905},
}

@book{knuth1984texbook,
  author = "Donald E. Knuth",
  title = "The TeXbook",
  publisher = "Addison-Wesley",
  year = 1984,
}
"""


def test_parse_bib_text_extracts_article_and_book():
    entries = parse_bib_text(SAMPLE_BIB)
    assert len(entries) == 2

    assert entries[0] == BibEntry(
        entry_type="article",
        key="einstein1905",
        title="On the Electrodynamics of {Moving} Bodies",
        author="Albert Einstein",
        year="1905",
    )
    assert entries[1] == BibEntry(
        entry_type="book",
        key="knuth1984texbook",
        title="The TeXbook",
        author="Donald E. Knuth",
        year="1984",
    )


def test_parse_bib_file(tmp_path):
    bib_path = tmp_path / "refs.bib"
    bib_path.write_text(SAMPLE_BIB, encoding="utf-8")

    entries = parse_bib_file(bib_path)
    assert [e.key for e in entries] == ["einstein1905", "knuth1984texbook"]


def test_lookup_citations_prefix_and_substring():
    entries = parse_bib_text(SAMPLE_BIB)

    assert [e.key for e in lookup_citations(entries, "ein")] == ["einstein1905"]
    assert [e.key for e in lookup_citations(entries, "1984")] == ["knuth1984texbook"]
    assert [e.key for e in lookup_citations(entries, "TeXbook")] == ["knuth1984texbook"]
    assert [e.key for e in lookup_citations(entries, "")] == [
        "einstein1905",
        "knuth1984texbook",
    ]


@pytest.mark.parametrize("fmt", ["pdf", "docx", "html", "PDF"])
def test_build_pandoc_command_supported_formats(monkeypatch, fmt):
    monkeypatch.setattr("bib_pandoc_tools.shutil.which", lambda name: "/usr/bin/pandoc")

    cmd = build_pandoc_command("notes.md", f"notes.{fmt.lower()}", fmt)
    assert cmd[0] == "/usr/bin/pandoc"
    assert cmd[1:4] == ["notes.md", "-o", f"notes.{fmt.lower()}"]
    if fmt.lower() == "html":
        assert "--standalone" in cmd


def test_build_pandoc_command_missing_pandoc(monkeypatch):
    monkeypatch.setattr("bib_pandoc_tools.shutil.which", lambda name: None)

    with pytest.raises(PandocNotFoundError, match="pandoc executable not found"):
        build_pandoc_command("notes.md", "notes.pdf", "pdf")


def test_build_pandoc_command_unsupported_format(monkeypatch):
    monkeypatch.setattr("bib_pandoc_tools.shutil.which", lambda name: "/usr/bin/pandoc")

    with pytest.raises(ValueError, match="Unsupported Pandoc export format"):
        build_pandoc_command("notes.md", "notes.rtf", "rtf")
