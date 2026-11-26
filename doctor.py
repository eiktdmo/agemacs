#!/usr/bin/env python3
"""Check (and optionally install) dependencies for AgyEditor (agemacs)."""

import argparse
import shutil
import subprocess
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="Check AgyEditor dependencies")
    parser.add_argument("--fix", action="store_true", help="Automatically install missing Python packages (PyQt6, pyte, pypdfium2)")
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
                subprocess.run([sys.executable, "-m", "pip", "install", "--only-binary=:all:", "pywinpty"], check=False)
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
