#!/usr/bin/env python3
"""Check (and optionally install) dependencies for AgyEditor (agemacs)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys


def check_environment() -> list[tuple[str, bool, str]]:
    """Return list of (name, ok, detail) for GUI environment & optional tools."""
    checks: list[tuple[str, bool, str]] = [
        (f"Python {sys.version.split()[0]}", True, "runtime"),
    ]
    for mod, purpose in (
        ("PyQt6", "GUI framework"),
        ("PyQt6.QtWebSockets", "Cloud WebSocket collaboration (sudo apt install python3-pyqt6.qtwebsockets)"),
        ("pyte", "Embedded VT100 terminal"),
        ("pypdfium2", "In-app PDF rendering"),
    ):
        try:
            __import__(mod)
            checks.append((mod, True, purpose))
        except ImportError:
            checks.append((mod, False, f"{purpose} (pip install {mod})"))

    for tool, purpose in (
        ("pdflatex", "LaTeX compilation"),
        ("pdftoppm", "In-app PDF & equation preview fallback"),
        ("synctex", "Source <-> PDF jump"),
        ("typst", "Typst live watch & PDF preview"),
        ("tinymist", "Typst LSP (diagnostics/hover/completion)"),
        ("rg", "Ripgrep fast project-wide search"),
        ("texlab", "LaTeX LSP server"),
        ("ruff", "Python LSP server (ruff server)"),
        ("rust-analyzer", "Rust LSP server"),
        ("git", "Git gutter line diff indicators"),
    ):
        found = shutil.which(tool)
        checks.append((tool, bool(found), found or f"optional: {purpose}"))

    spell = shutil.which("hunspell") or shutil.which("aspell")
    checks.append(("spellcheck", bool(spell), spell or "optional: hunspell / aspell"))
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description="Check agemacs dependencies")
    parser.add_argument(
        "--fix",
        action="store_true",
        help="Automatically install missing Python packages (PyQt6, pyte, pypdfium2)",
    )
    args = parser.parse_args()

    print(f"[OK] Python {sys.version.split()[0]}")

    py_deps = [
        ("PyQt6", "PyQt6>=6.4", "GUI framework"),
        ("pyte", "pyte>=0.8", "Embedded VT100 terminal"),
        ("pypdfium2", "pypdfium2>=4.0", "In-app PDF rendering (no Poppler required)"),
    ]
    if sys.platform == "win32":
        try:
            __import__("winpty")
            print("[OK] pywinpty installed (Native Windows cmd.exe terminal for F12)")
        except ImportError:
            if args.fix:
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--only-binary=:all:", "pywinpty"],
                    check=False,
                )
            else:
                print("[OPTIONAL MISSING] pywinpty (F12 uses basic cmd.exe pipes instead of full ConPTY)")
    missing_pkgs: list[str] = []
    for mod, spec, purpose in py_deps:
        try:
            __import__(mod)
            print(f"[OK] {mod} installed ({purpose})")
        except ImportError:
            missing_pkgs.append(spec)
            if not args.fix:
                print(f"[MISSING] {mod} ({purpose}) -> run: python3 doctor.py --fix")
    if args.fix and missing_pkgs:
        print(f"[FIX] Installing {' '.join(missing_pkgs)}...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", *missing_pkgs])

    for tool, purpose in (
        ("pdflatex", "LaTeX compilation"),
        ("pdftoppm", "In-app PDF & equation preview fallback"),
        ("synctex", "Source <-> PDF jump"),
        ("typst", "Typst live watch & PDF preview"),
        ("tinymist", "Typst LSP server"),
        ("rg", "Ripgrep fast project search"),
        ("texlab", "LaTeX LSP server"),
        ("ruff", "Python LSP server"),
        ("rust-analyzer", "Rust LSP server"),
        ("git", "Git gutter diff indicators"),
    ):
        if shutil.which(tool):
            print(f"[OK] {tool} ({purpose})")
        else:
            print(f"[OPTIONAL MISSING] {tool} ({purpose})")

    spell = shutil.which("hunspell") or shutil.which("aspell")
    if spell:
        print(f"[OK] {spell} (Spellcheck)")
    else:
        print("[OPTIONAL MISSING] hunspell / aspell (Spellcheck)")

    try:
        from chem_tools import find_agymolden_command
        cmd = find_agymolden_command()
    except Exception:
        cmd = [shutil.which("agymolden")] if shutil.which("agymolden") else None
    if cmd:
        print(f"[OK] agymolden companion found ({' '.join(cmd)})")
    else:
        print("[OPTIONAL MISSING] agymolden (Chem -> Open in AgyMolden; set AGYMOLDEN_DIR or add to PATH)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
