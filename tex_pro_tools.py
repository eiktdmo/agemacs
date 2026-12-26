r"""Pro LaTeX productivity tools for AgyEditor (agemacs).

Keeps Overleaf/TeXstudio-inspired workflows modular:
- Isolated .build/ output directory helper
- One-click journal & document templates (ACS, APS, RSC, IEEE, arXiv, Beamer, SI)
- Named version snapshots & latexdiff / unified_diff compare
- Document outline / structure tree extraction & jump dialog
- Inline math extraction for hover tooltips
- Track changes (\added{} / \deleted{}) accept/reject helpers
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QToolTip,
    QVBoxLayout,
)

TEX_TEMPLATES: dict[str, str] = {
    "ACS (achemso)": (
        "\\documentclass[journal=jctcce,manuscript=article]{achemso}\n"
        "\\usepackage[utf8]{inputenc}\n"
        "\\usepackage{amsmath,amssymb,booktabs}\n\n"
        "\\title{Title of Manuscript}\n"
        "\\author{Author Name}\n"
        "\\affiliation{Department, University}\n"
        "\\email{author@example.edu}\n\n"
        "\\begin{document}\n"
        "\\begin{abstract}\nAbstract text.\n\\end{abstract}\n\n"
        "\\section{Introduction}\n\n"
        "\\section{Computational Details}\n\n"
        "\\section{Results and Discussion}\n\n"
        "\\bibliography{references}\n"
        "\\end{document}\n"
    ),
    "APS (revtex4-2)": (
        "\\documentclass[aps,prl,twocolumn,superscriptaddress]{revtex4-2}\n"
        "\\usepackage{amsmath,amssymb,graphicx,booktabs}\n\n"
        "\\begin{document}\n"
        "\\title{Title}\n"
        "\\author{Author Name}\n"
        "\\affiliation{Institution}\n"
        "\\begin{abstract}\nAbstract text.\n\\end{abstract}\n"
        "\\maketitle\n\n"
        "\\section{Introduction}\n\n"
        "\\bibliography{references}\n"
        "\\end{document}\n"
    ),
    "RSC (Article)": (
        "\\documentclass[twoside,twocolumn,9pt]{article}\n"
        "\\usepackage[utf8]{inputenc}\n"
        "\\usepackage{amsmath,amssymb,graphicx,booktabs}\n"
        "\\usepackage[super,sort&compress,comma]{natbib}\n\n"
        "\\title{RSC Manuscript Title}\n"
        "\\author{Author Name}\n"
        "\\date{}\n\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\begin{abstract}\nAbstract text.\n\\end{abstract}\n\n"
        "\\section{Introduction}\n\n"
        "\\bibliographystyle{rsc}\n"
        "\\bibliography{references}\n"
        "\\end{document}\n"
    ),
    "IEEE (Conference)": (
        "\\documentclass[conference]{IEEEtran}\n"
        "\\usepackage{amsmath,amssymb,graphicx,booktabs}\n\n"
        "\\begin{document}\n"
        "\\title{Conference Paper Title}\n"
        "\\author{\\IEEEauthorblockN{Author Name}\\IEEEauthorblockA{Institution}}\n"
        "\\maketitle\n\n"
        "\\begin{abstract}\nAbstract text.\n\\end{abstract}\n\n"
        "\\section{Introduction}\n\n"
        "\\bibliographystyle{IEEEtran}\n"
        "\\bibliography{references}\n"
        "\\end{document}\n"
    ),
    "arXiv Preprint": (
        "\\documentclass[11pt]{article}\n"
        "\\usepackage[margin=1in]{geometry}\n"
        "\\usepackage{amsmath,amssymb,graphicx,booktabs,hyperref}\n\n"
        "\\title{Preprint Title}\n"
        "\\author{Author Name}\n"
        "\\date{\\today}\n\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\begin{abstract}\nAbstract text.\n\\end{abstract}\n\n"
        "\\section{Introduction}\n\n"
        "\\bibliographystyle{unsrt}\n"
        "\\bibliography{references}\n"
        "\\end{document}\n"
    ),
    "Beamer Presentation": (
        "\\documentclass{beamer}\n"
        "\\usetheme{Madrid}\n"
        "\\usepackage{amsmath,amssymb,booktabs}\n\n"
        "\\title{Presentation Title}\n"
        "\\author{Author Name}\n"
        "\\date{\\today}\n\n"
        "\\begin{document}\n"
        "\\frame{\\titlepage}\n\n"
        "\\begin{frame}{Outline}\n\\tableofcontents\n\\end{frame}\n\n"
        "\\section{Introduction}\n"
        "\\begin{frame}{Key Idea}\n\\begin{itemize}\n  \\item Point 1\n\\end{itemize}\n\\end{frame}\n"
        "\\end{document}\n"
    ),
    "Supporting Information": (
        "\\documentclass[11pt]{article}\n"
        "\\usepackage[margin=1in]{geometry}\n"
        "\\usepackage{amsmath,amssymb,graphicx,booktabs}\n"
        "\\renewcommand{\\thefigure}{S\\arabic{figure}}\n"
        "\\renewcommand{\\thetable}{S\\arabic{table}}\n\n"
        "\\title{Supporting Information}\n"
        "\\author{Author Name}\n"
        "\\date{}\n\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        "\\section*{Computational Details}\n\n"
        "\\section*{Cartesian Coordinates}\n\n"
        "\\end{document}\n"
    ),
}


def extract_tex_outline(text: str) -> list[dict]:
    """Return ordered outline entries (sections, labels, TODOs) with 1-based line numbers."""
    entries: list[dict] = []
    sec_re = re.compile(
        r"\\(part|chapter|section|subsection|subsubsection)\*?\{([^}]+)\}"
    )
    lbl_re = re.compile(r"\\label\{([^}]+)\}")
    todo_re = re.compile(r"%\s*(TODO|FIXME)\b[:\s]*(.*)", re.IGNORECASE)
    levels = {
        "part": 0,
        "chapter": 0,
        "section": 1,
        "subsection": 2,
        "subsubsection": 3,
    }
    for lineno, line in enumerate(text.splitlines(), 1):
        m_sec = sec_re.search(line)
        if m_sec:
            kind = m_sec.group(1)
            entries.append(
                {
                    "kind": kind,
                    "level": levels[kind],
                    "title": m_sec.group(2).strip(),
                    "line": lineno,
                }
            )
            continue
        m_lbl = lbl_re.search(line)
        if m_lbl:
            entries.append(
                {
                    "kind": "label",
                    "level": 4,
                    "title": f"label: {m_lbl.group(1).strip()}",
                    "line": lineno,
                }
            )
        m_todo = todo_re.search(line)
        if m_todo:
            msg = m_todo.group(2).strip() or m_todo.group(1).upper()
            entries.append(
                {"kind": "todo", "level": 4, "title": f"TODO: {msg}", "line": lineno}
            )
    return entries


def extract_math_at_pos(text: str, pos: int) -> str | None:
    """Return the LaTeX math expression ($...$, $$...$$, or equation) surrounding pos, or None."""
    if not text or pos < 0 or pos > len(text):
        return None
    for pat in (
        r"\$\$[\s\S]+?\$\$",
        r"\\begin\{(?:equation|align|gather)\*?\}[\s\S]+?\\end\{(?:equation|align|gather)\*?\}",
        r"(?<!\\)\$[^$\n]+?(?<!\\)\$",
    ):
        for m in re.finditer(pat, text):
            if m.start() <= pos <= m.end():
                return m.group(0).strip()
    return None


def _scan_balanced_braces(text: str, open_idx: int) -> int:
    """Return index of matching '}' for '{' at open_idx, or -1 if unbalanced."""
    depth = 0
    i = open_idx
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


from dataclasses import dataclass


@dataclass(frozen=True)
class TrackChange:
    kind: str  # "added" | "deleted" | "replaced"
    start: int
    end: int
    new_text: str
    old_text: str
    options: str = ""


def find_track_changes(text: str) -> list[TrackChange]:
    """Find \\added[opt]{...}, \\deleted[opt]{...}, and \\replaced[opt]{new}{old} outside % comments."""
    pat = re.compile(r"\\(added|deleted|replaced)(?:\[([^\]]*)\])?\{")
    out: list[TrackChange] = []
    pos = 0
    while pos < len(text):
        m = pat.search(text, pos)
        if not m:
            break
        line_start = text.rfind("\n", 0, m.start()) + 1
        if "%" in text[line_start : m.start()]:
            pos = m.end()
            continue
        cmd = m.group(1)
        opts = m.group(2) or ""
        close1 = _scan_balanced_braces(text, m.end() - 1)
        if close1 == -1:
            pos = m.end()
            continue
        arg1 = text[m.end() : close1]
        end_idx = close1 + 1
        if cmd == "replaced":
            if end_idx >= len(text) or text[end_idx] != "{":
                pos = end_idx
                continue
            close2 = _scan_balanced_braces(text, end_idx)
            if close2 == -1:
                pos = end_idx
                continue
            arg2 = text[end_idx + 1 : close2]
            end_idx = close2 + 1
            out.append(TrackChange("replaced", m.start(), end_idx, arg1, arg2, opts))
        elif cmd == "added":
            out.append(TrackChange("added", m.start(), end_idx, arg1, "", opts))
        else:
            out.append(TrackChange("deleted", m.start(), end_idx, "", arg1, opts))
        pos = end_idx
    return out


def apply_track_changes(text: str, accept: bool = True) -> str:
    """Accept or reject \\added[...]{...}, \\deleted[...]{...}, and \\replaced[...]{new}{old}."""
    changes = find_track_changes(text)
    if not changes:
        return text
    out: list[str] = []
    last = 0
    for ch in changes:
        out.append(text[last : ch.start])
        if ch.kind == "added":
            out.append(ch.new_text if accept else "")
        elif ch.kind == "deleted":
            out.append("" if accept else ch.old_text)
        else:
            out.append(ch.new_text if accept else ch.old_text)
        last = ch.end
    out.append(text[last:])
    return "".join(out)


def diff_tex_texts(
    old_text: str,
    new_text: str,
    old_label: str = "snapshot",
    new_label: str = "current",
) -> str:
    """Return a unified diff between two LaTeX strings."""
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=old_label,
            tofile=new_label,
        )
    )


def save_clipboard_image_snippet(
    image,
    current_file: Path | None,
    is_tex: bool,
    stamp: str | None = None,
) -> tuple[Path, str]:
    """Save *image* as PNG under figures/ (or assets/ in Obsidian) and return (dest_path, snippet)."""
    from datetime import datetime

    base = current_file.parent if current_file else Path.cwd()
    in_obsidian = any((p / ".obsidian").is_dir() for p in (base, *base.parents))
    subdir = "assets" if (not is_tex and in_obsidian) else "figures"
    out_dir = base / subdir
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = out_dir / f"img_{ts}.png"
    idx = 2
    while dest.exists():
        dest = out_dir / f"img_{ts}_{idx}.png"
        idx += 1
    image.save(str(dest), "PNG")
    stem = dest.stem
    if is_tex:
        snippet = (
            "\\begin{figure}[htbp]\n"
            "  \\centering\n"
            f"  \\includegraphics[width=0.8\\linewidth]{{{subdir}/{dest.name}}}\n"
            "  \\caption{}\n"
            f"  \\label{{fig:{stem}}}\n"
            "\\end{figure}\n"
        )
    else:
        snippet = f"![{stem}]({subdir}/{dest.name})"
    return dest, snippet


def import_dropped_figure(
    src_path: Path | str,
    current_file: Path | None,
    doc_text: str = "",
) -> tuple[Path, str, str]:
    """Copy/convert a dropped figure into the project and return `(dest_path, snippet, notice)`."""
    import shutil

    ext = current_file.suffix.lower() if current_file is not None else ""
    if ext in (".md", ".markdown"):
        kind = "md"
    elif ext == ".rst":
        kind = "rst"
    elif ext in (".html", ".htm"):
        kind = "html"
    else:
        kind = "tex"

    base_dir = (
        current_file.parent.resolve()
        if current_file is not None
        else Path.cwd().resolve()
    )
    src = Path(src_path).resolve()
    src_ext = src.suffix.lower()

    try:
        src.relative_to(base_dir)
        inside = True
    except ValueError:
        inside = False

    latex_convert_exts = {".webp", ".bmp", ".tif", ".tiff", ".gif"}
    has_svg_pkg = bool(
        re.search(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*\bsvg\b", doc_text)
    )
    needs_png_convert = (kind == "tex") and (
        src_ext in latex_convert_exts or (src_ext == ".svg" and not has_svg_pkg)
    )

    if inside and not needs_png_convert:
        dest = src
    else:
        in_obsidian = any(
            (p / ".obsidian").is_dir() for p in (base_dir, *base_dir.parents)
        )
        subdir = "assets" if (kind == "md" and in_obsidian) else "figures"
        out_dir = base_dir / subdir
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_stem = re.sub(r"[^A-Za-z0-9._-]", "_", src.stem).strip("_") or "figure"
        out_ext = ".png" if needs_png_convert else src_ext

        def _unique_dest(extension: str) -> Path:
            cand = out_dir / f"{safe_stem}{extension}"
            idx = 2
            while cand.exists() and cand.resolve() != src:
                cand = out_dir / f"{safe_stem}_{idx}{extension}"
                idx += 1
            return cand

        dest = _unique_dest(out_ext)
        if needs_png_convert:
            from PyQt6.QtGui import QImage

            qimg = QImage(str(src))
            if not qimg.isNull():
                qimg.save(str(dest), "PNG")
            else:
                dest = _unique_dest(src_ext)
                shutil.copy2(src, dest)
        else:
            shutil.copy2(src, dest)

    rel = dest.resolve().relative_to(base_dir).as_posix()
    clean_label = re.sub(r"[^A-Za-z0-9_-]", "_", dest.stem)
    caption = dest.stem.replace("_", " ")

    if kind == "md":
        snippet = f"![{caption}]({rel})\n"
        notice = f"Inserted figure: {rel}"
    elif kind == "html":
        snippet = f'<img src="{rel}" alt="{caption}">\n'
        notice = f"Inserted figure: {rel}"
    elif kind == "rst":
        snippet = f".. figure:: {rel}\n   :alt: {caption}\n\n   {caption}\n"
        notice = f"Inserted figure: {rel}"
    else:
        cmd = "\\includesvg" if dest.suffix.lower() == ".svg" else "\\includegraphics"
        snippet = (
            "\\begin{figure}[htbp]\n"
            "    \\centering\n"
            f"    {cmd}[width=0.8\\linewidth]{{{rel}}}\n"
            f"    \\caption{{{caption}}}\n"
            f"    \\label{{fig:{clean_label}}}\n"
            "\\end{figure}\n"
        )
        if (
            cmd == "\\includegraphics"
            and "\\documentclass" in doc_text
            and "graphicx" not in doc_text
        ):
            notice = f"Inserted {rel} (tip: add \\usepackage{{graphicx}} to preamble)"
        elif cmd == "\\includesvg" and not has_svg_pkg:
            notice = f"Inserted {rel} (tip: add \\usepackage{{svg}} to preamble)"
        else:
            notice = f"Inserted figure: {rel}"
    return dest, snippet, notice


class TexProMixin:
    """Mixin providing Overleaf/TeXstudio-grade LaTeX productivity tools."""

    def tex_review_track_changes(self) -> None:
        """Open a non-modal dialog to step through and accept/reject tracked changes one by one."""
        from PyQt6.QtGui import QTextCursor

        dlg = QDialog(self)
        dlg.setWindowTitle("Review Tracked Changes")
        dlg.resize(520, 340)
        lay = QVBoxLayout(dlg)
        lst = QListWidget(dlg)
        lay.addWidget(lst, 1)

        def _refresh() -> None:
            lst.clear()
            for idx, ch in enumerate(find_track_changes(self.editor.toPlainText()), start=1):
                preview = (ch.new_text or ch.old_text).replace("\n", " ")[:60]
                it = QListWidgetItem(f"{idx}. [{ch.kind}] {preview}")
                it.setData(Qt.ItemDataRole.UserRole, ch)
                lst.addItem(it)
            if lst.count() > 0:
                lst.setCurrentRow(0)

        def _jump() -> None:
            it = lst.currentItem()
            ch = it.data(Qt.ItemDataRole.UserRole) if it else None
            if ch is None:
                return
            c = self.editor.textCursor()
            c.setPosition(ch.start)
            c.setPosition(ch.end, QTextCursor.MoveMode.KeepAnchor)
            self.editor.setTextCursor(c)

        def _apply_one(accept: bool) -> None:
            it = lst.currentItem()
            ch = it.data(Qt.ItemDataRole.UserRole) if it else None
            if ch is None:
                return
            repl = (
                ch.new_text if (ch.kind == "added" and accept)
                else ch.old_text if (ch.kind == "deleted" and not accept)
                else (ch.new_text if accept else ch.old_text) if ch.kind == "replaced"
                else ""
            )
            c = self.editor.textCursor()
            c.setPosition(ch.start)
            c.setPosition(ch.end, QTextCursor.MoveMode.KeepAnchor)
            c.beginEditBlock()
            c.insertText(repl)
            c.endEditBlock()
            _refresh()

        lst.currentItemChanged.connect(lambda *_: _jump())
        row = QHBoxLayout()
        for lbl, cb in (
            ("Prev", lambda: lst.setCurrentRow(max(0, lst.currentRow() - 1))),
            ("Next", lambda: lst.setCurrentRow(min(lst.count() - 1, lst.currentRow() + 1))),
            ("Accept Change", lambda: _apply_one(True)),
            ("Reject Change", lambda: _apply_one(False)),
            ("Close", dlg.close),
        ):
            b = QPushButton(lbl, dlg)
            b.clicked.connect(cb)
            row.addWidget(b)
        lay.addLayout(row)
        _refresh()
        self._tc_review_dlg = dlg
        dlg.show()

    def _tex_use_build_dir(self) -> bool:
        cur = getattr(self, "current_file", None)
        if cur:
            from project_config import load_project_config

            _, cfg = load_project_config(cur)
            if "tex_use_build_dir" in cfg:
                return bool(cfg["tex_use_build_dir"])
        return bool(
            QSettings("AgyEditor", "agemacs").value(
                "tex/use_build_dir", False, type=bool
            )
        )

    def toggle_tex_build_dir(self, checked: bool | None = None) -> None:
        settings = QSettings("AgyEditor", "agemacs")
        new_val = (not self._tex_use_build_dir()) if checked is None else bool(checked)
        settings.setValue("tex/use_build_dir", new_val)
        state = "enabled (.build/)" if new_val else "disabled (same folder)"
        self.statusBar().showMessage(f"Isolated LaTeX build directory {state}", 3000)

    def tex_new_from_template(self) -> None:
        names = list(TEX_TEMPLATES.keys())
        choice, ok = QInputDialog.getItem(
            self, "New LaTeX from Template", "Choose template:", names, 0, False
        )
        if not ok or not choice:
            return
        self.new_tab()
        self.editor.setPlainText(TEX_TEMPLATES[choice])
        self.statusBar().showMessage(
            f"Created new document from {choice} template", 3000
        )

    def _snapshot_dir_for(self, path: Path) -> Path:
        return path.parent / ".agemacs_snapshots" / path.stem

    def save_tex_snapshot(self) -> None:
        if not self.current_file:
            self.statusBar().showMessage(
                "Save the file first before creating a snapshot", 3000
            )
            return
        label, ok = QInputDialog.getText(
            self, "Save Version Snapshot", "Snapshot label (e.g. submitted-jctc):"
        )
        if not ok:
            return
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", label.strip()).strip("-") or "snapshot"
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        snap_dir = self._snapshot_dir_for(self.current_file)
        snap_dir.mkdir(parents=True, exist_ok=True)
        snap_path = snap_dir / f"{ts}_{slug}{self.current_file.suffix}"
        snap_path.write_text(self.editor.toPlainText(), encoding="utf-8")
        manifest_path = snap_dir / "manifest.json"
        import json
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else []
            if not isinstance(manifest, list):
                manifest = []
        except (OSError, json.JSONDecodeError):
            manifest = []
        author = self._collab_user() if hasattr(self, "_collab_user") else os.environ.get("USER", "user")
        manifest.append({
            "file": snap_path.name,
            "label": slug,
            "author": author,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        })
        try:
            manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        except OSError:
            pass
        self.statusBar().showMessage(f"Saved snapshot: {snap_path.name}", 3500)

    def compare_tex_snapshot(self) -> None:
        if not self.current_file:
            self.statusBar().showMessage("Open a saved .tex file first", 3000)
            return
        snap_dir = self._snapshot_dir_for(self.current_file)
        snaps = (
            sorted(snap_dir.glob(f"*{self.current_file.suffix}"), reverse=True)
            if snap_dir.exists()
            else []
        )
        if not snaps:
            self.statusBar().showMessage("No snapshots found for this file", 3000)
            return
        choice, ok = QInputDialog.getItem(
            self,
            "Compare with Snapshot",
            "Select snapshot:",
            [s.name for s in snaps],
            0,
            False,
        )
        if not ok or not choice:
            return
        snap_path = snap_dir / choice
        cur_text = self.editor.toPlainText()
        if shutil.which("latexdiff") and self.current_file.suffix.lower() == ".tex":
            diff_tex = self.current_file.with_name(f"{self.current_file.stem}_diff.tex")
            tmp_cur = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", suffix=".tex", encoding="utf-8", delete=False
                ) as tf:
                    tf.write(cur_text)
                    tmp_cur = Path(tf.name)
                res = subprocess.run(
                    ["latexdiff", str(snap_path), str(tmp_cur)],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=30,
                )
                if res.returncode == 0 and res.stdout.strip():
                    diff_tex.write_text(res.stdout, encoding="utf-8")
                    self.open_file(str(diff_tex))
                    self.statusBar().showMessage(
                        f"Generated latexdiff: {diff_tex.name}", 4000
                    )
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
            finally:
                if tmp_cur is not None:
                    tmp_cur.unlink(missing_ok=True)
        diff_str = diff_tex_texts(
            snap_path.read_text(encoding="utf-8", errors="replace"),
            cur_text,
            choice,
            self.current_file.name,
        )
        self.new_tab()
        self.editor.setPlainText(diff_str or "(No differences)")
        tip = (
            ""
            if shutil.which("latexdiff")
            else " (Tip: install texlive-extra-utils for latexdiff PDF markup)"
        )
        self.statusBar().showMessage(f"Unified diff vs {choice}{tip}", 4500)

    def compile_latexdiff_pdf(self) -> None:
        """Run latexdiff against a saved snapshot and compile the redlined PDF into the viewer."""
        if not self.current_file or self.current_file.suffix.lower() != ".tex":
            self.statusBar().showMessage("Open a saved .tex file first", 3000)
            return
        if not shutil.which("latexdiff"):
            self.statusBar().showMessage("latexdiff not found — install with: sudo apt install latexdiff", 4500)
            return
        snap_dir = self._snapshot_dir_for(self.current_file)
        snaps = sorted(snap_dir.glob("*.tex"), reverse=True) if snap_dir.exists() else []
        if not snaps:
            self.statusBar().showMessage("No snapshots found for this file", 3000)
            return
        choice, ok = QInputDialog.getItem(
            self, "Compile latexdiff PDF", "Compare current buffer against snapshot:", [s.name for s in snaps], 0, False
        )
        if not ok or not choice:
            return
        if getattr(self, "_tex_worker", None) and self._tex_worker.isRunning():
            self.statusBar().showMessage("A LaTeX build is already running", 2500)
            return
        snap_path = snap_dir / choice
        cur_text = self.editor.toPlainText()
        bdir = self.current_file.parent / ".build"
        bdir.mkdir(exist_ok=True)
        diff_tex = bdir / f"{self.current_file.stem}_diff.tex"
        tmp_cur = bdir / f"{self.current_file.stem}_cur_tmp.tex"
        tmp_cur.write_text(cur_text, encoding="utf-8")
        engine = self._effective_tex_engine() if hasattr(self, "_effective_tex_engine") else "pdflatex"
        from tex_tools import find_tex_executable
        engine_bin = find_tex_executable(engine)
        if not engine_bin:
            tmp_cur.unlink(missing_ok=True)
            self.statusBar().showMessage(f"'{engine}' not found", 3500)
            return
        from PyQt6.QtCore import QThread, pyqtSignal
        from qm_runner import build_clean_subprocess_env
        env = build_clean_subprocess_env(engine_bin)
        env["TEXINPUTS"] = str(self.current_file.parent) + os.pathsep + env.get("TEXINPUTS", "")
        cwd = str(bdir)
        self.statusBar().showMessage(f"Running latexdiff & compiling PDF ({engine})...", 0)

        class _DiffWorker(QThread):
            done = pyqtSignal(int, str)
            def run(self_w) -> None:
                try:
                    res = subprocess.run(
                        ["latexdiff", str(snap_path), str(tmp_cur)],
                        capture_output=True, text=True, errors="replace", timeout=30,
                    )
                    if res.returncode != 0 or not res.stdout.strip():
                        self_w.done.emit(2, "latexdiff failed to generate diff .tex")
                        return
                    diff_tex.write_text(res.stdout, encoding="utf-8")
                    r = subprocess.run(
                        [engine_bin, "-interaction=nonstopmode", diff_tex.name],
                        cwd=cwd, env=env, capture_output=True, text=True, errors="replace", timeout=60,
                    )
                    self_w.done.emit(r.returncode, r.stdout + "\n" + r.stderr)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self_w.done.emit(1, str(exc))
                finally:
                    tmp_cur.unlink(missing_ok=True)

        def _on_diff_done(rc: int, out: str) -> None:
            pdf_p = diff_tex.with_suffix(".pdf")
            if rc == 0 and pdf_p.is_file() and hasattr(self, "_show_pdf_in_pane"):
                self._show_pdf_in_pane(pdf_p)
                self.statusBar().showMessage(f"Compiled redlined PDF: {pdf_p.name}", 3500)
            elif rc == 2:
                self.statusBar().showMessage(out or "latexdiff failed to generate diff .tex", 3500)
            else:
                self.statusBar().showMessage("latexdiff PDF compilation failed", 4000)

        self._tex_worker = _DiffWorker(self)
        self._tex_worker.done.connect(_on_diff_done)
        self._tex_worker.finished.connect(self._tex_worker.deleteLater)
        self._tex_worker.start()

    def tex_show_outline(self) -> None:
        entries = extract_tex_outline(self.editor.toPlainText())
        if not entries:
            self.statusBar().showMessage("No sections, labels, or TODOs found", 2500)
            return
        prev = getattr(self, "_outline_dialog", None)
        if prev is not None:
            prev.close()
        dlg = QDialog(self)
        dlg.setWindowTitle("Document Outline")
        dlg.setModal(False)
        dlg.resize(420, 380)
        lay = QVBoxLayout(dlg)
        filt = QLineEdit(dlg)
        filt.setPlaceholderText("Filter sections, labels, TODOs...")
        lst = QListWidget(dlg)
        lay.addWidget(filt)
        lay.addWidget(lst)
        btn_row = QHBoxLayout()
        btn_jump = QPushButton("Jump to Selected", dlg)
        btn_close = QPushButton("Close", dlg)
        btn_row.addStretch()
        btn_row.addWidget(btn_jump)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        def _populate(q: str = "") -> None:
            lst.clear()
            ql = q.strip().lower()
            for e in entries:
                if ql and ql not in e["title"].lower():
                    continue
                indent = "  " * min(e["level"], 4)
                item = QListWidgetItem(f"{indent}{e['title']}  (L{e['line']})")
                item.setData(Qt.ItemDataRole.UserRole, e["line"])
                lst.addItem(item)
            if lst.count() > 0:
                lst.setCurrentRow(0)

        def _jump(item: QListWidgetItem | None = None) -> None:
            target_item = item or lst.currentItem()
            if target_item is None:
                return
            line = int(target_item.data(Qt.ItemDataRole.UserRole))
            if hasattr(self, "editor") and hasattr(self.editor, "goto_line"):
                self.editor.goto_line(line)
                self.editor.setFocus()

        filt.textChanged.connect(_populate)
        lst.itemClicked.connect(_jump)
        lst.itemActivated.connect(lambda it: (_jump(it), dlg.close()))
        btn_jump.clicked.connect(lambda: _jump(lst.currentItem()))
        btn_close.clicked.connect(dlg.close)
        _populate()
        self._outline_dialog = dlg
        dlg.show()

    def tex_math_hover_tooltip(self) -> None:
        c = self.editor.textCursor()
        text = self.editor.toPlainText()
        pos = c.position()
        cur = getattr(self, "current_file", None)
        if cur is not None:
            line_text = c.block().text()
            col = c.positionInBlock()
            for m in re.finditer(
                r"\\(?:cite[pt]?|parencite|textcite|autocite|footcite|fullcite)\*?(?:\[[^\]]*\])*\{([^}]+)\}",
                line_text,
            ):
                if m.start() <= col <= m.end():
                    from tex_tools import lookup_bib_entry_summary

                    first_key = m.group(1).split(",")[0].strip()
                    summary = lookup_bib_entry_summary(cur.parent, first_key)
                    if summary:
                        rect = self.editor.cursorRect(c)
                        QToolTip.showText(
                            self.editor.mapToGlobal(rect.bottomRight()),
                            summary,
                            self.editor,
                        )
                        return
        expr = extract_math_at_pos(text, pos)
        if not expr:
            self.statusBar().showMessage(
                "Place cursor inside $...$, equation, or \\cite{...}", 2000
            )
            return
        rect = self.editor.cursorRect(c)
        html_preview = _render_math_tooltip_html(expr)
        QToolTip.showText(
            self.editor.mapToGlobal(rect.bottomRight()), html_preview, self.editor
        )

    def tex_track_insert(self) -> None:
        c = self.editor.textCursor()
        sel = c.selectedText().replace("\u2029", "\n")
        c.insertText(f"\\added{{{sel}}}")

    def tex_track_delete(self) -> None:
        c = self.editor.textCursor()
        sel = c.selectedText().replace("\u2029", "\n")
        if not sel:
            self.statusBar().showMessage("Select text to mark as \\deleted{...}", 2000)
            return
        c.insertText(f"\\deleted{{{sel}}}")

    def paste_clipboard_image(self) -> bool:
        """Save clipboard image to figures/ (or assets/ in Obsidian) and insert LaTeX/Markdown."""
        from PyQt6.QtWidgets import QApplication

        img = QApplication.clipboard().image()
        if img.isNull():
            self.statusBar().showMessage("Clipboard does not contain an image", 2500)
            return False
        cur = getattr(self, "current_file", None)
        is_tex = bool(cur and cur.suffix.lower() in (".tex", ".ltx")) or getattr(
            self.editor, "_is_tex", False
        )
        dest, snippet = save_clipboard_image_snippet(img, cur, is_tex)
        self.editor.textCursor().insertText(snippet)
        rel = f"{dest.parent.name}/{dest.name}"
        self.statusBar().showMessage(f"Saved image to {rel} and inserted snippet", 3500)
        return True

    def _apply_track_changes_undoable(self, accept: bool) -> None:
        new_text = apply_track_changes(self.editor.toPlainText(), accept=accept)
        c = self.editor.textCursor()
        c.beginEditBlock()
        c.select(c.SelectionType.Document)
        c.insertText(new_text)
        c.endEditBlock()

    def tex_accept_all_changes(self) -> None:
        self._apply_track_changes_undoable(accept=True)
        self.statusBar().showMessage("Accepted all \\added / \\deleted changes", 2500)

    def tex_reject_all_changes(self) -> None:
        self._apply_track_changes_undoable(accept=False)
        self.statusBar().showMessage("Rejected all \\added / \\deleted changes", 2500)


_MATH_TOOLTIP_CACHE: dict[str, str] = {}


def _render_math_tooltip_html(expr: str) -> str:
    """Render LaTeX math expression to an inline base64 PNG <img> tooltip via matplotlib.mathtext."""
    import base64
    import html
    import io

    key = expr.strip()
    if key in _MATH_TOOLTIP_CACHE:
        return _MATH_TOOLTIP_CACHE[key]
    clean = key.strip().strip("$").strip()
    try:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure

        fig = Figure(figsize=(0.1, 0.1), dpi=130)
        fig.patch.set_alpha(0.0)
        canvas = FigureCanvasAgg(fig)
        t = fig.text(0.0, 0.0, f"${clean}$", fontsize=13, color="#111827")
        canvas.draw()
        bbox = t.get_window_extent(renderer=canvas.get_renderer())
        w_in = max(0.3, (bbox.width + 12) / 130.0)
        h_in = max(0.25, (bbox.height + 10) / 130.0)
        fig.set_size_inches(w_in, h_in)
        t.set_position((6.0 / (w_in * 130.0), 5.0 / (h_in * 130.0)))
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=130, facecolor="white", edgecolor="none")
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        res = f'<img src="data:image/png;base64,{b64}"/>'
    except Exception:
        res = f"<code>{html.escape(key)}</code>"
    if len(_MATH_TOOLTIP_CACHE) > 64:
        _MATH_TOOLTIP_CACHE.clear()
    _MATH_TOOLTIP_CACHE[key] = res
    return res
