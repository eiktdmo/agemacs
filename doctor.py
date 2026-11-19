#!/usr/bin/env python3
"""Check (and optionally install) dependencies for AgyEditor (agemacs)."""

import argparse
import shutil
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Check AgyEditor dependencies")
    parser.add_argument("--fix", action="store_true", help="Automatically install missing Python packages (PyQt6)")
    args = parser.parse_args()

    print(f"[OK] Python {sys.version.split()[0]}")

    try:
        import PyQt6  # noqa: F401
        print("[OK] PyQt6 installed")
    except ImportError:
        if args.fix:
            print("[FIX] Installing PyQt6...")
            subprocess.check_call([sys.executable, "-m", "pip", "install", "PyQt6>=6.4"])
        else:
            print("[MISSING] PyQt6 -> run: python3 doctor.py --fix")

    for tool, purpose in (
        ("pdflatex", "LaTeX compilation"),
        ("pdftoppm", "In-app PDF & equation preview"),
        ("synctex", "Source <-> PDF jump"),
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
