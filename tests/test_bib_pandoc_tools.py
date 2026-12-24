"""Unit tests for bib_pandoc_tools."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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


class TestBibPandocTools(unittest.TestCase):
    def test_parse_bib_text_extracts_article_and_book(self) -> None:
        entries = parse_bib_text(SAMPLE_BIB)
        self.assertEqual(len(entries), 2)
        self.assertEqual(
            entries[0],
            BibEntry(
                entry_type="article",
                key="einstein1905",
                title="On the Electrodynamics of {Moving} Bodies",
                author="Albert Einstein",
                year="1905",
            ),
        )
        self.assertEqual(
            entries[1],
            BibEntry(
                entry_type="book",
                key="knuth1984texbook",
                title="The TeXbook",
                author="Donald E. Knuth",
                year="1984",
            ),
        )

    def test_parse_bib_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bib_path = Path(td) / "refs.bib"
            bib_path.write_text(SAMPLE_BIB, encoding="utf-8")
            entries = parse_bib_file(bib_path)
            self.assertEqual([e.key for e in entries], ["einstein1905", "knuth1984texbook"])

    def test_lookup_citations_prefix_and_substring(self) -> None:
        entries = parse_bib_text(SAMPLE_BIB)
        self.assertEqual([e.key for e in lookup_citations(entries, "ein")], ["einstein1905"])
        self.assertEqual([e.key for e in lookup_citations(entries, "1984")], ["knuth1984texbook"])
        self.assertEqual([e.key for e in lookup_citations(entries, "TeXbook")], ["knuth1984texbook"])
        self.assertEqual(
            [e.key for e in lookup_citations(entries, "")],
            ["einstein1905", "knuth1984texbook"],
        )

    def test_build_pandoc_command_supported_formats(self) -> None:
        with patch("bib_pandoc_tools.shutil.which", return_value="/usr/bin/pandoc"):
            for fmt in ("pdf", "docx", "html", "PDF"):
                with self.subTest(fmt=fmt):
                    cmd = build_pandoc_command("notes.md", f"notes.{fmt.lower()}", fmt)
                    self.assertEqual(cmd[0], "/usr/bin/pandoc")
                    self.assertEqual(cmd[1:4], ["notes.md", "-o", f"notes.{fmt.lower()}"])
                    if fmt.lower() == "html":
                        self.assertIn("--standalone", cmd)

    def test_build_pandoc_command_missing_pandoc(self) -> None:
        with patch("bib_pandoc_tools.shutil.which", return_value=None):
            with self.assertRaisesRegex(PandocNotFoundError, "pandoc executable not found"):
                build_pandoc_command("notes.md", "notes.pdf", "pdf")

    def test_build_pandoc_command_unsupported_format(self) -> None:
        with patch("bib_pandoc_tools.shutil.which", return_value="/usr/bin/pandoc"):
            with self.assertRaisesRegex(ValueError, "Unsupported Pandoc export format"):
                build_pandoc_command("notes.md", "notes.rtf", "rtf")


if __name__ == "__main__":
    unittest.main()
