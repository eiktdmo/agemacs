"""Unit tests for wiki_typst_tools."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from wiki_typst_tools import (
    build_quarto_command,
    build_typst_command,
    parse_wiki_links,
)


def test_parse_wiki_links_extracts_plain_and_aliased_links() -> None:
    text = "See [[Note One]] and [[Folder/Note Two|Custom Alias]] for details."
    assert parse_wiki_links(text) == [
        {"target": "Note One", "alias": "Note One", "raw": "[[Note One]]"},
        {
            "target": "Folder/Note Two",
            "alias": "Custom Alias",
            "raw": "[[Folder/Note Two|Custom Alias]]",
        },
    ]


def test_parse_wiki_links_handles_empty_and_malformed_safely() -> None:
    assert parse_wiki_links("") == []
    assert parse_wiki_links("No links [[unclosed or [[   ]] or [[|only_alias]]") == []


def test_build_typst_command_success_and_missing_binary() -> None:
    with patch("wiki_typst_tools.shutil.which", return_value="/usr/bin/typst"):
        cmd = build_typst_command("doc.typ", "doc.pdf")
        assert cmd == ["/usr/bin/typst", "compile", "doc.typ", "doc.pdf"]

    with patch("wiki_typst_tools.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="typst"):
            build_typst_command("doc.typ", "doc.pdf")


def test_build_quarto_command_success_and_missing_binary() -> None:
    with patch("wiki_typst_tools.shutil.which", return_value="/usr/bin/quarto"):
        cmd = build_quarto_command("report.qmd", "report.pdf", "pdf")
        assert cmd == [
            "/usr/bin/quarto",
            "render",
            "report.qmd",
            "--to",
            "pdf",
            "--output",
            "report.pdf",
        ]

    with patch("wiki_typst_tools.shutil.which", return_value=None):
        with pytest.raises(RuntimeError, match="quarto"):
            build_quarto_command("report.qmd", "report.html", "html")
