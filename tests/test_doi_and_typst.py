import unittest

from bib_pandoc_tools import build_typst_command, normalize_doi
from theme_manager import build_theme_qss


class TestDoiAndTheme(unittest.TestCase):
    def test_normalize_doi(self):
        self.assertEqual(normalize_doi("https://doi.org/10.1021/jacs.1c00001"), "10.1021/jacs.1c00001")
        self.assertEqual(normalize_doi("doi:10.1000/xyz123 "), "10.1000/xyz123")

    def test_build_typst_command(self):
        self.assertEqual(
            build_typst_command("paper.typ", "paper.pdf"),
            ["typst", "compile", "paper.typ", "paper.pdf"],
        )

    def test_system_theme_qss_is_empty_string(self):
        qss = build_theme_qss("system", {}, ui_scale=1.0)
        self.assertIsInstance(qss, str)
        self.assertEqual(qss, "")


if __name__ == "__main__":
    unittest.main()
