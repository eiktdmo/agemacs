"""Tests for synctex_helper."""

from synctex_helper import extract_equation_at_offset, parse_synctex_view_output


def test_extract_inline_equation():
    text = "Here is $E = mc^2$ in text."
    assert extract_equation_at_offset(text, 10) == "$E = mc^2$"
    assert extract_equation_at_offset(text, 0) is None


def test_extract_display_dollar_equation():
    text = "Before\n$$\n\\int_0^1 x^2 dx\n$$\nAfter"
    idx = text.index("int_0")
    assert extract_equation_at_offset(text, idx) == "$$\n\\int_0^1 x^2 dx\n$$"


def test_extract_display_bracket_equation():
    text = "Text \\[a^2 + b^2 = c^2\\] end."
    idx = text.index("b^2")
    assert extract_equation_at_offset(text, idx) == "\\[a^2 + b^2 = c^2\\]"


def test_extract_escaped_dollar_ignored():
    text = "Price is \\$5 and $x+1$."
    assert extract_equation_at_offset(text, 10) is None
    assert extract_equation_at_offset(text, 19) == "$x+1$"


def test_extract_out_of_bounds():
    assert extract_equation_at_offset("", 0) is None
    assert extract_equation_at_offset("$x$", -1) is None
    assert extract_equation_at_offset("$x$", 10) is None


def test_parse_synctex_view_output_valid():
    output = (
        "SyncTeX result begin\n"
        "Output:/tmp/doc.pdf\n"
        "Input:/tmp/doc.tex\n"
        "Line:42\n"
        "Column:1\n"
        "SyncTeX result end\n"
    )
    assert parse_synctex_view_output(output) == ("/tmp/doc.tex", 42)


def test_parse_synctex_view_output_missing_or_invalid():
    assert parse_synctex_view_output("") is None
    assert parse_synctex_view_output("Input:/tmp/doc.tex\n") is None
    assert parse_synctex_view_output("Input:/tmp/doc.tex\nLine:abc\n") is None
