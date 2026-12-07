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
import re
import shutil
import subprocess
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
    sec_re = re.compile(r"\\(part|chapter|section|subsection|subsubsection)\*?\{([^}]+)\}")
    lbl_re = re.compile(r"\\label\{([^}]+)\}")
    todo_re = re.compile(r"%\s*(TODO|FIXME)\b[:\s]*(.*)", re.IGNORECASE)
    levels = {"part": 0, "chapter": 0, "section": 1, "subsection": 2, "subsubsection": 3}
    for lineno, line in enumerate(text.splitlines(), 1):
        m_sec = sec_re.search(line)
        if m_sec:
            kind = m_sec.group(1)
            entries.append({"kind": kind, "level": levels[kind], "title": m_sec.group(2).strip(), "line": lineno})
            continue
        m_lbl = lbl_re.search(line)
        if m_lbl:
            entries.append({"kind": "label", "level": 4, "title": f"label: {m_lbl.group(1).strip()}", "line": lineno})
        m_todo = todo_re.search(line)
        if m_todo:
            msg = m_todo.group(2).strip() or m_todo.group(1).upper()
            entries.append({"kind": "todo", "level": 4, "title": f"TODO: {msg}", "line": lineno})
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


def apply_track_changes(text: str, accept: bool = True) -> str:
    """Accept or reject all \\added{...} and \\deleted{...} markers in LaTeX text."""
    if accept:
        text = re.sub(r"\\added\{([^}]*)\}", r"\1", text)
        text = re.sub(r"\\deleted\{[^}]*\}", "", text)
    else:
        text = re.sub(r"\\added\{[^}]*\}", "", text)
        text = re.sub(r"\\deleted\{([^}]*)\}", r"\1", text)
    return text


def diff_tex_texts(old_text: str, new_text: str, old_label: str = "snapshot", new_label: str = "current") -> str:
    """Return a unified diff between two LaTeX strings."""
    return "".join(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=old_label,
            tofile=new_label,
        )
    )


class TexProMixin:
    """Mixin providing Overleaf/TeXstudio-grade LaTeX productivity tools."""

    def _tex_use_build_dir(self) -> bool:
        return bool(QSettings("AgyEditor", "agemacs").value("tex/use_build_dir", False, type=bool))

    def toggle_tex_build_dir(self, checked: bool | None = None) -> None:
        settings = QSettings("AgyEditor", "agemacs")
        new_val = (not self._tex_use_build_dir()) if checked is None else bool(checked)
        settings.setValue("tex/use_build_dir", new_val)
        state = "enabled (.build/)" if new_val else "disabled (same folder)"
        self.statusBar().showMessage(f"Isolated LaTeX build directory {state}", 3000)

    def tex_new_from_template(self) -> None:
        names = list(TEX_TEMPLATES.keys())
        choice, ok = QInputDialog.getItem(self, "New LaTeX from Template", "Choose template:", names, 0, False)
        if not ok or not choice:
            return
        self.new_tab()
        self.editor.setPlainText(TEX_TEMPLATES[choice])
        self.statusBar().showMessage(f"Created new document from {choice} template", 3000)

    def _snapshot_dir_for(self, path: Path) -> Path:
        return path.parent / ".agemacs_snapshots" / path.stem

    def save_tex_snapshot(self) -> None:
        if not self.current_file:
            self.statusBar().showMessage("Save the file first before creating a snapshot", 3000)
            return
        label, ok = QInputDialog.getText(self, "Save Version Snapshot", "Snapshot label (e.g. submitted-jctc):")
        if not ok:
            return
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", label.strip()).strip("-") or "snapshot"
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        snap_dir = self._snapshot_dir_for(self.current_file)
        snap_dir.mkdir(parents=True, exist_ok=True)
        snap_path = snap_dir / f"{ts}_{slug}{self.current_file.suffix}"
        snap_path.write_text(self.editor.toPlainText(), encoding="utf-8")
        self.statusBar().showMessage(f"Saved snapshot: {snap_path.name}", 3500)

    def compare_tex_snapshot(self) -> None:
        if not self.current_file:
            self.statusBar().showMessage("Open a saved .tex file first", 3000)
            return
        snap_dir = self._snapshot_dir_for(self.current_file)
        snaps = sorted(snap_dir.glob(f"*{self.current_file.suffix}"), reverse=True) if snap_dir.exists() else []
        if not snaps:
            self.statusBar().showMessage("No snapshots found for this file", 3000)
            return
        choice, ok = QInputDialog.getItem(
            self, "Compare with Snapshot", "Select snapshot:", [s.name for s in snaps], 0, False
        )
        if not ok or not choice:
            return
        snap_path = snap_dir / choice
        cur_text = self.editor.toPlainText()
        if shutil.which("latexdiff") and self.current_file.suffix.lower() == ".tex":
            diff_tex = self.current_file.with_name(f"{self.current_file.stem}_diff.tex")
            try:
                res = subprocess.run(
                    ["latexdiff", str(snap_path), str(self.current_file)],
                    capture_output=True, text=True, errors="replace", timeout=30,
                )
                if res.returncode == 0 and res.stdout.strip():
                    diff_tex.write_text(res.stdout, encoding="utf-8")
                    self.open_file(str(diff_tex))
                    self.statusBar().showMessage(f"Generated latexdiff: {diff_tex.name}", 4000)
                    return
            except (OSError, subprocess.TimeoutExpired):
                pass
        diff_str = diff_tex_texts(snap_path.read_text(encoding="utf-8", errors="replace"), cur_text, choice, self.current_file.name)
        self.new_tab()
        self.editor.setPlainText(diff_str or "(No differences)")
        tip = "" if shutil.which("latexdiff") else " (Tip: install texlive-extra-utils for latexdiff PDF markup)"
        self.statusBar().showMessage(f"Unified diff vs {choice}{tip}", 4500)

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
        expr = extract_math_at_pos(self.editor.toPlainText(), c.position())
        if not expr:
            self.statusBar().showMessage("Place cursor inside $...$ or equation", 2000)
            return
        rect = self.editor.cursorRect(c)
        QToolTip.showText(self.editor.mapToGlobal(rect.bottomRight()), expr, self.editor)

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

    def tex_accept_all_changes(self) -> None:
        self.editor.setPlainText(apply_track_changes(self.editor.toPlainText(), accept=True))
        self.statusBar().showMessage("Accepted all \\added / \\deleted changes", 2500)

    def tex_reject_all_changes(self) -> None:
        self.editor.setPlainText(apply_track_changes(self.editor.toPlainText(), accept=False))
        self.statusBar().showMessage("Rejected all \\added / \\deleted changes", 2500)
