"""LaTeX, Beamer, SyncTeX, Equation & Figure Preview mixin for MainWindow."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QInputDialog,
    QLabel,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from pdf_pane import _PdfPageLabel, has_pdf_backend


def detect_bib_tool(target: Path, log_text: str = "", aux_dir: Path | None = None) -> str | None:
    """Return 'biber', 'bibtex', or None based on .bcf / .aux files."""
    base_dir = aux_dir if aux_dir is not None else target.parent
    bcf_path = base_dir / f"{target.stem}.bcf"
    if bcf_path.is_file() and find_tex_executable("biber"):
        bbl_path = base_dir / f"{target.stem}.bbl"
        if not bbl_path.exists():
            return "biber"
        try:
            bbl_mtime = bbl_path.stat().st_mtime
            if bcf_path.stat().st_mtime > bbl_mtime:
                return "biber"
            for bib_file in target.parent.glob("*.bib"):
                if bib_file.stat().st_mtime > bbl_mtime:
                    return "biber"
        except OSError:
            return "biber"
        if any(
            tok in log_text
            for tok in (
                "Please (re)run Biber",
                "Citation `",
                "Citation '",
                "There were undefined citations",
            )
        ):
            return "biber"
        return None
    if _needs_bibtex(target, log_text, aux_dir=aux_dir):
        return "bibtex"
    return None


def needs_latex_rerun(log_text: str) -> bool:
    """Return True if LaTeX output indicates another pass is needed for refs/TOC/labels."""
    if not log_text:
        return False
    markers = (
        "Rerun to get cross-references right",
        "Rerun to get citations correct",
        "Label(s) may have changed",
        "Rerun to get outlines right",
        "Table widths have changed. Rerun LaTeX",
        "There were undefined references",
    )
    return any(m in log_text for m in markers)


def parse_tex_log_diagnostics(log_text: str, base_dir: Path | None = None) -> dict:
    """Parse -file-line-error, classic '! ... / l.<N>' errors, and warning counts from a TeX log."""
    from latex_project import parse_tex_log_full

    diags = parse_tex_log_full(log_text, base_dir=base_dir)
    errors: list[dict] = []
    seen: dict[tuple[str, str | None, int | None], int] = {}
    warnings: list[str] = []
    for d in diags:
        if d.severity == "error":
            fpath = d.file or None
            key = (d.message, fpath, d.line)
            if key in seen:
                errors[seen[key]]["count"] += 1
            else:
                seen[key] = len(errors)
                lbl = f"{Path(fpath).name}:{d.line}: {d.message}" if (fpath and d.line) else d.message
                errors.append({"text": lbl, "file": fpath, "line": d.line, "count": 1})
        else:
            warnings.append(d.message)
    return {"errors": errors, "warning_count": len(warnings), "warnings": warnings}


def _needs_bibtex(target: Path, output: str = "", aux_dir: Path | None = None) -> bool:
    """Return True when the .tex target needs a bibtex pass to resolve citations."""
    base_dir = aux_dir if aux_dir is not None else target.parent
    aux_path = base_dir / f"{target.stem}.aux"
    if not aux_path.exists():
        return False
    try:
        aux_text = aux_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if "\\bibdata{" not in aux_text:
        return False
    if "\\citation{" not in aux_text and "\\abx@aux@cite" not in aux_text:
        return False
    bbl_path = base_dir / f"{target.stem}.bbl"
    if not bbl_path.exists():
        return True
    try:
        bbl_mtime = bbl_path.stat().st_mtime
    except OSError:
        return True
    for m in re.finditer(r"\\bibdata\{([^}]+)\}", aux_text):
        for name in m.group(1).split(","):
            name = name.strip()
            if not name:
                continue
            bib_file = target.parent / (
                name if name.endswith(".bib") else f"{name}.bib"
            )
            if bib_file.exists():
                try:
                    if bib_file.stat().st_mtime > bbl_mtime:
                        return True
                except OSError:
                    pass
    if any(
        tok in output
        for tok in (
            "Citation `",
            "There were undefined citations",
            "Please (re)run BibTeX",
        )
    ):
        return True
    return False


def find_tex_executable(engine: str = "pdflatex") -> str | None:
    """Locate a LaTeX engine in PATH or common TinyTeX / TeX Live / MiKTeX / MacTeX directories."""
    from qm_runner import get_user_search_path

    try:
        found = shutil.which(engine, path=get_user_search_path())
    except TypeError:
        found = None
    found = found or shutil.which(engine)
    if found:
        return found
    patterns: list[str] = []
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        localapp = os.environ.get("LOCALAPPDATA", "")
        if appdata:
            patterns.extend(
                [
                    os.path.join(appdata, "TinyTeX", "bin", "windows", f"{engine}.exe"),
                    os.path.join(appdata, "TinyTeX", "bin", "win32", f"{engine}.exe"),
                ]
            )
        if localapp:
            patterns.append(
                os.path.join(
                    localapp,
                    "Programs",
                    "MiKTeX",
                    "miktex",
                    "bin",
                    "x64",
                    f"{engine}.exe",
                )
            )
        patterns.extend(
            [
                f"C:/Program Files/MiKTeX/miktex/bin/x64/{engine}.exe",
                f"C:/texlive/*/bin/windows/{engine}.exe",
                f"C:/texlive/*/bin/win32/{engine}.exe",
            ]
        )
    elif sys.platform == "darwin":
        patterns.extend(
            [
                os.path.expanduser(f"~/Library/TinyTeX/bin/*/{engine}"),
                f"/Library/TeX/texbin/{engine}",
                f"/usr/local/texlive/*/bin/*/{engine}",
                f"/opt/homebrew/bin/{engine}",
            ]
        )
    else:
        patterns.extend(
            [
                os.path.expanduser(f"~/.TinyTeX/bin/*/{engine}"),
                f"/usr/local/texlive/*/bin/*/{engine}",
            ]
        )
    for pat in patterns:
        for match in sorted(glob.glob(pat), reverse=True):
            if os.path.isfile(match):
                return match
    return None


def _win_no_window_kwargs() -> dict:
    if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def get_latex_install_command(platform_name: str | None = None) -> tuple[str, str, str]:
    """Return (os_label, alt_hint, one_click_command) for installing TinyTeX/LaTeX."""
    plat = platform_name or sys.platform
    if plat == "win32":
        cmd = (
            'powershell -NoProfile -ExecutionPolicy Bypass -Command "'
            "$f = Join-Path $env:TEMP 'install-tinytex.bat'; "
            "Invoke-WebRequest -Uri 'https://yihui.org/tinytex/install-bin-windows.bat' -OutFile $f; "
            '& $f"'
        )
        return ("Windows", "winget install MiKTeX.MiKTeX", cmd)
    if plat == "darwin":
        cmd = 'curl -sL "https://yihui.org/tinytex/install-bin-unix.sh" | sh'
        return ("macOS", "brew install --cask basictex", cmd)
    cmd = (
        '(curl -sL "https://yihui.org/tinytex/install-bin-unix.sh" || '
        'wget -qO- "https://yihui.org/tinytex/install-bin-unix.sh") | sh'
    )
    return (
        "Linux / WSL",
        "sudo apt update && sudo apt install -y texlive-latex-base texlive-latex-extra",
        cmd,
    )


def _escape_latex_cell(cell: str) -> str:
    """Escape common unescaped LaTeX special characters in a table cell."""
    for ch in ("&", "%", "#", "_"):
        cell = re.sub(rf"(?<!\\){re.escape(ch)}", rf"\\{ch}", cell)
    return cell


def count_latex_words(text: str) -> int:
    """Count prose words in a LaTeX document, ignoring preamble, comments, and command names."""
    body = text
    m_beg = re.search(r"\\begin\{document\}", body)
    if m_beg:
        body = body[m_beg.end() :]
    m_end = re.search(r"\\end\{document\}", body)
    if m_end:
        body = body[: m_end.start()]
    # Strip unescaped % comments
    body = re.sub(r"(?<!\\)%[^\n]*", " ", body)
    # Strip environments that are purely non-prose (math/code)
    body = re.sub(
        r"\\begin\{(?:equation\*?|align\*?|gather\*?|multline\*?|verbatim|lstlisting|minted)\}[\s\S]*?\\end\{(?:equation\*?|align\*?|gather\*?|multline\*?|verbatim|lstlisting|minted)\}",
        " ",
        body,
    )
    # Strip inline/display math
    body = re.sub(
        r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|(?<!\$)\$(?!\$)[^$\n]+?(?<!\$)\$(?!\$)",
        " ",
        body,
    )
    # Strip non-prose commands with their arguments (\cite, \ref, \label, \includegraphics, \begin, \end)
    body = re.sub(
        r"\\(?:cite[a-z]*|ref|eqref|pageref|label|includegraphics|begin|end|usepackage|documentclass|bibliography|bibliographystyle|input|include)\*?(?:\[[^\]]*\])?\{[^}]*\}",
        " ",
        body,
    )
    # Strip remaining command names while keeping their braced text (e.g., \textbf{hello} -> hello)
    body = re.sub(r"\\[a-zA-Z@]+\*?(?:\[[^\]]*\])?", " ", body)
    body = re.sub(r"[{}\[\]~]", " ", body)
    return len(re.findall(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)*", body))


def parse_doi_or_arxiv(raw: str) -> tuple[str, str]:
    """Return ('arxiv', clean_id) or ('doi', clean_doi) from a raw DOI, arXiv ID, or URL."""
    s = (raw or "").strip()
    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "http://dx.doi.org/",
        "https://dx.doi.org/",
        "doi:",
    ):
        if s.lower().startswith(prefix):
            s = s[len(prefix) :].strip()
            break
    for prefix in (
        "https://arxiv.org/abs/",
        "http://arxiv.org/abs/",
        "https://arxiv.org/pdf/",
        "http://arxiv.org/pdf/",
        "arxiv:",
    ):
        if s.lower().startswith(prefix):
            s = s[len(prefix) :].strip()
            if s.lower().endswith(".pdf"):
                s = s[:-4]
            break
    if re.match(r"^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$", s):
        return ("arxiv", s)
    return ("doi", s)


def build_arxiv_bibtex(atom_xml: str, arxiv_id: str) -> str:
    """Convert an arXiv Atom API XML response into a clean BibTeX @article entry."""
    import xml.etree.ElementTree as ET

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(atom_xml)
    entry = root.find("atom:entry", ns)
    if entry is None:
        raise ValueError(f"No arXiv entry found for {arxiv_id}")
    title_el = entry.find("atom:title", ns)
    title = (
        " ".join((title_el.text or "").split()) if title_el is not None else arxiv_id
    )
    pub_el = entry.find("atom:published", ns)
    year = (pub_el.text or "")[:4] if pub_el is not None and pub_el.text else "2024"
    authors: list[str] = []
    for a in entry.findall("atom:author", ns):
        name_el = a.find("atom:name", ns)
        if name_el is not None and name_el.text:
            authors.append(" ".join(name_el.text.split()))
    first_surname = (
        re.sub(r"[^a-zA-Z0-9]", "", authors[0].split()[-1]).lower()
        if authors
        else "arxiv"
    )
    key = f"{first_surname}{year}arxiv"
    author_str = " and ".join(authors) if authors else "Unknown"
    return (
        f"@article{{{key},\n"
        f"  title={{{title}}},\n"
        f"  author={{{author_str}}},\n"
        f"  year={{{year}}},\n"
        f"  eprint={{{arxiv_id}}},\n"
        f"  archivePrefix={{arXiv}}\n"
        f"}}"
    )


def extract_bibtex_key(bib_entry: str) -> str:
    """Return the citation key from a BibTeX entry, or '' if not found."""
    m = re.search(r"@\w+\s*\{\s*([^,\s]+)\s*,", bib_entry or "")
    return m.group(1) if m else ""


def lookup_bib_entry_summary(tex_dir: Path, key: str) -> str | None:
    """Look up *key* in *.bib files under *tex_dir* (or its parent) and return a short summary."""
    if not key or not tex_dir or not tex_dir.exists():
        return None
    bib_files = sorted(tex_dir.glob("*.bib"))
    if not bib_files and tex_dir.parent.exists():
        bib_files = sorted(tex_dir.parent.glob("*.bib"))
    key_pat = re.compile(r"@\w+\s*\{\s*" + re.escape(key) + r"\s*,", re.IGNORECASE)
    for bf in bib_files:
        try:
            text = bf.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        m = key_pat.search(text)
        if not m:
            continue
        chunk = text[m.start() : m.start() + 2500]

        def _field(fname: str) -> str:
            fm = re.search(
                rf"\b{fname}\s*=\s*(?:\{{([^{{}}]*(?:\{{[^{{}}]*\}}[^{{}}]*)*)\}}|\"([^\"]*)\"|(\d+))",
                chunk,
                re.IGNORECASE,
            )
            if not fm:
                return ""
            val = fm.group(1) or fm.group(2) or fm.group(3) or ""
            return " ".join(val.replace("{", "").replace("}", "").split())

        author = _field("author")
        title = _field("title")
        year = _field("year")
        parts = [p for p in (author, f"({year})" if year else "") if p]
        header = " ".join(parts)
        if title and header:
            return f"{header}\n{title}"
        return title or header or f"@{key} (in {bf.name})"
    return None


def csv_to_latex_table(raw: str, use_booktabs: bool = True) -> str | None:
    """Convert CSV, TSV, or whitespace-delimited text into a LaTeX table."""
    import csv as _csv
    import io as _io

    lines = [ln for ln in raw.replace("\u2029", "\n").splitlines() if ln.strip()]
    if not lines:
        return None
    if any("\t" in ln for ln in lines):
        rows = [[c.strip() for c in ln.split("\t")] for ln in lines]
    elif any("," in ln for ln in lines):
        rows = [
            [c.strip() for c in r] for r in _csv.reader(_io.StringIO("\n".join(lines)))
        ]
    else:
        rows = [ln.split() for ln in lines]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return None
    cols = max(len(r) for r in rows)
    padded = [r + [""] * (cols - len(r)) for r in rows]
    escaped = [[_escape_latex_cell(c) for c in r] for r in padded]
    col_spec = "l" + "c" * (cols - 1) if cols > 1 else "c"
    formatted = ["        " + " & ".join(r) + r" \\" for r in escaped]
    if use_booktabs:
        top, mid, bot = "        \\toprule", "        \\midrule", "        \\bottomrule"
    else:
        top = mid = bot = "        \\hline"
    if len(formatted) > 1:
        body = "\n".join([top, formatted[0], mid, *formatted[1:], bot])
    else:
        body = "\n".join([top, formatted[0], bot])
    return (
        "\\begin{table}[htbp]\n    \\centering\n"
        f"    \\begin{{tabular}}{{{col_spec}}}\n"
        f"{body}\n    \\end{{tabular}}\n"
        "    \\caption{}\n    \\label{tab:}\n\\end{table}\n"
    )


class TexToolsMixin:
    """Provides LaTeX compilation, SyncTeX, outline, equation/figure preview, and ref checking."""

    def _effective_tex_engine(self) -> str:
        from latex_project import parse_tex_magic_comments

        magic = parse_tex_magic_comments(self.editor.toPlainText())
        m_eng = (magic.get("program") or magic.get("ts-program") or "").lower()
        if m_eng in ("pdflatex", "xelatex", "lualatex"):
            return m_eng
        cur = getattr(self, "current_file", None)
        if cur:
            from project_config import load_project_config

            _, cfg = load_project_config(cur)
            eng = cfg.get("tex_engine")
            if eng in ("pdflatex", "xelatex", "lualatex"):
                return str(eng)
        return getattr(self, "_tex_engine", "pdflatex")

    def _resolve_tex_root(self) -> Path | None:
        if not self.current_file or not self.current_file.parent.exists():
            return None
        for line in self.editor.toPlainText().splitlines()[:10]:
            m = re.match(r"%\s*!TEX\s+root\s*=\s*(.+)", line.strip(), re.IGNORECASE)
            if m:
                root_p = (self.current_file.parent / m.group(1).strip()).resolve()
                if root_p.exists():
                    return root_p
        from project_config import load_project_config

        proj_root, cfg = load_project_config(self.current_file)
        if proj_root and cfg.get("tex_main_file"):
            main_p = (proj_root / str(cfg["tex_main_file"])).resolve()
            if main_p.exists():
                return main_p
        return self.current_file

    def _extract_current_tex_region(self) -> tuple[str, str]:
        """Return (label, latex_body) for pinned markers, selection, or current section/frame."""
        text = self.editor.toPlainText()
        # 1. Pinned markers: % agemacs:start ... % agemacs:end
        m_pin = re.search(
            r"%\s*agemacs:start\b(.*?)%\s*agemacs:end\b",
            text,
            re.DOTALL | re.IGNORECASE,
        )
        if m_pin and m_pin.group(1).strip():
            return "pinned region", m_pin.group(1).strip()

        # 2. Active selection
        sel = self.editor.textCursor().selectedText().replace("\u2029", "\n").strip()
        if sel:
            return "selected region", sel

        # 3. Current Beamer frame or LaTeX section around cursor
        doc_start = text.find("\\begin{document}")
        body_start = doc_start + len("\\begin{document}") if doc_start != -1 else 0
        doc_end = text.rfind("\\end{document}")
        body_end = doc_end if doc_end != -1 else len(text)
        pos = max(body_start, min(self.editor.textCursor().position(), body_end))

        f_start = text.rfind("\\begin{frame}", body_start, pos + 13)
        f_end = text.find("\\end{frame}", pos, body_end)
        if f_start != -1 and f_end != -1:
            return "current slide", text[f_start : f_end + len("\\end{frame}")].strip()

        sec_pat = re.compile(
            r"\\(?:section|subsection|chapter)\*?(?:\[[^\]]*\])?\{[^}]*\}"
        )
        starts = [m.start() for m in sec_pat.finditer(text, body_start, body_end)]
        if starts:
            sec_s = body_start
            sec_e = body_end
            for idx, s in enumerate(starts):
                if s <= pos:
                    sec_s = s
                    sec_e = starts[idx + 1] if idx + 1 < len(starts) else body_end
                else:
                    if sec_s == body_start:
                        sec_e = s
                    break
            chunk = text[sec_s:sec_e].strip()
            if chunk:
                return "current section", chunk

        return "document body", text[body_start:body_end].strip()

    def _compile_tex_snippet(self, snippet: str, label: str) -> None:
        """Compile a LaTeX snippet in a temp dir using the active document's preamble (never auto-pushes)."""
        if not snippet:
            self.statusBar().showMessage(f"Nothing to compile in {label}", 2500)
            return
        if getattr(self, "_slide_worker", None) and self._slide_worker.isRunning():
            return
        engine = self._effective_tex_engine()
        engine_bin = find_tex_executable(engine)
        if not engine_bin:
            self._prompt_install_latex(engine)
            return
        text = self.editor.toPlainText()
        doc_idx = text.find("\\begin{document}")
        preamble = (
            text[:doc_idx]
            if doc_idx != -1
            else "\\documentclass{article}\n\\usepackage{amsmath,amssymb,graphicx}\n"
        )
        from latex_project import build_latexmk_command, parse_tex_magic_comments
        from project_config import load_project_config
        from qm_runner import build_clean_subprocess_env

        magic = parse_tex_magic_comments(self.editor.toPlainText())
        proj_cfg = load_project_config(self.current_file)[1] if self.current_file else {}
        shell_escape = (magic.get("shell-escape", "").lower() in ("1", "true", "yes")) or bool(
            proj_cfg.get("tex_shell_escape", False)
        )
        use_latexmk = bool(proj_cfg.get("tex_use_latexmk", False))

        env = build_clean_subprocess_env(engine_bin)
        if self.current_file:
            env["TEXINPUTS"] = (
                f"{self.current_file.parent}{os.pathsep}{env.get('TEXINPUTS', '')}"
            )
        self.statusBar().showMessage(f"Compiling {label}...", 2500)
        tmpdir = tempfile.mkdtemp()
        tex_p = Path(tmpdir) / "slide.tex"
        tex_p.write_text(
            f"{preamble}\n\\begin{{document}}\n{snippet}\n\\end{{document}}\n",
            encoding="utf-8",
        )

        class _RegionWorker(QThread):
            done = pyqtSignal(int, str)

            def run(self_w) -> None:
                try:
                    cmd = [
                        engine_bin,
                        "-interaction=nonstopmode",
                        *(["-shell-escape"] if shell_escape else []),
                        "slide.tex",
                    ]
                    res = subprocess.run(
                        cmd,
                        cwd=tmpdir,
                        env=env,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=60,
                        **_win_no_window_kwargs(),
                    )
                    self_w.done.emit(res.returncode, res.stdout + "\n" + res.stderr)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self_w.done.emit(1, str(exc))

        self._slide_worker = _RegionWorker(self)
        self._slide_worker.finished.connect(self._slide_worker.deleteLater)
        self._slide_worker.done.connect(
            lambda rc, out: self._on_slide_compile_done(tmpdir, rc, out)
        )
        self._slide_worker.start()

    def tex_compile_current_region(self) -> None:
        """Compile pinned region, active selection, or current LaTeX section."""
        label, snippet = self._extract_current_tex_region()
        self._compile_tex_snippet(snippet, label)

    def tex_compile_selection(self) -> None:
        """Compile only the currently selected LaTeX region using the document's preamble."""
        sel = self.editor.textCursor().selectedText().replace("\u2029", "\n").strip()
        if not sel:
            self.statusBar().showMessage(
                "Select a LaTeX region first to compile it", 3000
            )
            return
        self._compile_tex_snippet(sel, "selected region")

    def tex_compile_current_slide(self) -> None:
        text = self.editor.toPlainText()
        pos = self.editor.textCursor().position()
        start = text.rfind("\\begin{frame}", 0, pos + 13)
        end = text.find("\\end{frame}", pos)
        if start == -1 or end == -1:
            self.statusBar().showMessage(
                "Place cursor inside a \\begin{frame}...\\end{frame}", 3000
            )
            return
        engine = self._effective_tex_engine()
        engine_bin = find_tex_executable(engine)
        if not engine_bin:
            self._prompt_install_latex(engine)
            return
        frame_src = text[start : end + len("\\end{frame}")]
        doc_idx = text.find("\\begin{document}")
        preamble = text[:doc_idx] if doc_idx != -1 else "\\documentclass{beamer}\n"
        from latex_project import build_latexmk_command, parse_tex_magic_comments
        from project_config import load_project_config
        from qm_runner import build_clean_subprocess_env

        magic = parse_tex_magic_comments(self.editor.toPlainText())
        proj_cfg = load_project_config(self.current_file)[1] if self.current_file else {}
        shell_escape = (magic.get("shell-escape", "").lower() in ("1", "true", "yes")) or bool(
            proj_cfg.get("tex_shell_escape", False)
        )
        use_latexmk = bool(proj_cfg.get("tex_use_latexmk", False))

        env = build_clean_subprocess_env(engine_bin)
        if self.current_file:
            env["TEXINPUTS"] = (
                f"{self.current_file.parent}{os.pathsep}{env.get('TEXINPUTS', '')}"
            )
        self.statusBar().showMessage("Compiling current slide...", 2000)
        tmpdir = tempfile.mkdtemp()
        tex_p = Path(tmpdir) / "slide.tex"
        tex_p.write_text(
            f"{preamble}\n\\begin{{document}}\n{frame_src}\n\\end{{document}}\n",
            encoding="utf-8",
        )

        class _SlideWorker(QThread):
            done = pyqtSignal(int, str)

            def run(self_w) -> None:
                try:
                    res = subprocess.run(
                        [engine_bin, "-interaction=nonstopmode", "slide.tex"],
                        cwd=tmpdir,
                        env=env,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=60,
                        **_win_no_window_kwargs(),
                    )
                    self_w.done.emit(res.returncode, res.stdout + "\n" + res.stderr)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self_w.done.emit(1, str(exc))

        self._slide_worker = _SlideWorker(self)
        self._slide_worker.finished.connect(self._slide_worker.deleteLater)
        self._slide_worker.done.connect(
            lambda rc, out: self._on_slide_compile_done(tmpdir, rc, out)
        )
        self._slide_worker.start()

    def _on_slide_compile_done(self, tmpdir: str, returncode: int, output: str) -> None:
        pdf_p = Path(tmpdir) / "slide.pdf"
        if returncode != 0 or not pdf_p.exists():
            self._populate_tex_errors(output)
            shutil.rmtree(tmpdir, ignore_errors=True)
            self.statusBar().showMessage(
                "Slide compile failed (see errors below)", 4000
            )
            return
        self.tex_log_list.hide()
        if has_pdf_backend():
            self._show_pdf_in_pane(pdf_p, cleanup_source_dir=tmpdir)
        else:
            shutil.rmtree(tmpdir, ignore_errors=True)
        self.statusBar().showMessage("Compiled current slide", 2500)

    def set_tex_engine(self, engine: str) -> None:
        if engine not in ("pdflatex", "xelatex", "lualatex"):
            return
        self._tex_engine = engine
        for eng, act in getattr(self, "_tex_engine_actions", {}).items():
            act.setChecked(eng == engine)
        self.statusBar().showMessage(f"TeX engine: {engine}", 2000)

    def _prompt_install_latex(self, engine: str) -> None:
        os_label, alt_hint, install_cmd = get_latex_install_command()
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle("LaTeX Not Found — 1-Click Install")
        box.setText(f"'{engine}' was not found on this {os_label} system.")
        box.setInformativeText(
            "Would you like to install TinyTeX (a lightweight ~150 MB TeX distribution, no admin/sudo required, "
            "auto-installs packages on demand) in one click?\n\n"
            f"Alternative ({os_label}): {alt_hint}"
        )
        btn_install = box.addButton(
            "Install LaTeX (1-Click TinyTeX)", QMessageBox.ButtonRole.AcceptRole
        )
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is btn_install:
            self._run_latex_one_click_install(install_cmd)

    def _run_latex_one_click_install(self, install_cmd: str) -> None:
        if sys.platform == "win32":
            subprocess.Popen(["cmd", "/k", install_cmd])
        elif hasattr(self, "open_terminal_pane"):
            self.open_terminal_pane()
            term = getattr(self, "terminal_pane", None)
            if term is not None and hasattr(term, "send_command"):
                term.send_command(
                    f"{install_cmd} && echo '=== LaTeX installed! Press Ctrl+Enter in your .tex file ==='"
                )
            elif hasattr(self, "_on_minibuffer_run"):
                self._on_minibuffer_run(install_cmd)
        self.statusBar().showMessage(
            "Installing LaTeX (TinyTeX)... Press Ctrl+Enter in your .tex file once finished.",
            8000,
        )

    def tex_compile_and_view(self, _from_auto: bool = False) -> None:
        target = self._resolve_tex_root()
        if target is None and not _from_auto:
            txt = self.editor.toPlainText()
            if (
                self.collab.is_connected()
                or "\\documentclass" in txt
                or "\\begin{document}" in txt
            ):
                if self.save_file_as():
                    target = self._resolve_tex_root()
        if not target or (
            target.suffix.lower() not in (".tex", ".ltx", ".dtx")
            and "\\documentclass" not in self.editor.toPlainText()
        ):
            self.statusBar().showMessage("Open or save a .tex file first", 2500)
            return
        if not _from_auto and not self.save_file():
            return
        if getattr(self, "_tex_worker", None) and self._tex_worker.isRunning():
            self.statusBar().showMessage("Already compiling...", 2000)
            return
        cwd = str(target.parent)
        engine = self._effective_tex_engine()
        engine_bin = find_tex_executable(engine)
        if not engine_bin:
            if _from_auto:
                self.statusBar().showMessage(
                    f"'{engine}' not found (press Ctrl+Enter to install LaTeX)", 4000
                )
            else:
                self._prompt_install_latex(engine)
            return
        from latex_project import build_latexmk_command, parse_tex_magic_comments
        from project_config import load_project_config
        from qm_runner import build_clean_subprocess_env

        magic = parse_tex_magic_comments(self.editor.toPlainText())
        _, proj_cfg = load_project_config(target)
        shell_escape = (magic.get("shell-escape", "").lower() in ("1", "true", "yes")) or bool(
            proj_cfg.get("tex_shell_escape", False)
        )
        use_latexmk = bool(proj_cfg.get("tex_use_latexmk", False))

        use_bdir = bool(
            hasattr(self, "_tex_use_build_dir") and self._tex_use_build_dir()
        )
        bdir = target.parent / ".build"
        if use_bdir:
            bdir.mkdir(exist_ok=True)
        out_args = ["-output-directory=.build"] if use_bdir else []
        aux_check_dir = bdir if use_bdir else target.parent
        bib_cwd = str(bdir) if use_bdir else cwd
        bib_target = target.stem

        env = build_clean_subprocess_env(engine_bin)
        if use_bdir:
            env["BIBINPUTS"] = (
                str(target.parent) + os.pathsep + env.get("BIBINPUTS", "")
            )
            env["BSTINPUTS"] = (
                str(target.parent) + os.pathsep + env.get("BSTINPUTS", "")
            )
        self.statusBar().showMessage(f"Compiling {target.name} ({engine})...", 0)
        if hasattr(self, "emacs_modeline"):
            self.emacs_modeline.setText(f"-UUU:----F1  {target.name}   [Compiling...]")

        class _Worker(QThread):
            done = pyqtSignal(int, str)

            def run(self_w) -> None:
                try:
                    tex_cmd = [
                        engine_bin,
                        "-synctex=1",
                        "-file-line-error",
                        "-interaction=nonstopmode",
                        *(["-shell-escape"] if shell_escape else []),
                        *out_args,
                        target.name,
                    ]
                    used_latexmk = False
                    if use_latexmk:
                        lmk_cmd = build_latexmk_command(
                            engine, target, use_build_dir=use_bdir, shell_escape=shell_escape
                        )
                        if lmk_cmd:
                            tex_cmd = lmk_cmd
                            used_latexmk = True
                    res = subprocess.run(
                        tex_cmd,
                        cwd=cwd,
                        env=env,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=60,
                        **_win_no_window_kwargs(),
                    )
                    out = res.stdout + "\n" + res.stderr
                    aux_file = aux_check_dir / f"{target.stem}.aux"
                    # Auto-recover once if a corrupted/truncated .aux file broke compilation
                    if res.returncode != 0 and (
                        "File ended while scanning use of \\@writefile" in out
                        or (
                            "Text line contains an invalid character" in out
                            and aux_file.exists()
                        )
                    ):
                        try:
                            aux_file.unlink(missing_ok=True)
                        except OSError:
                            pass
                        res = subprocess.run(
                            tex_cmd,
                            cwd=cwd,
                            env=env,
                            capture_output=True,
                            text=True,
                            errors="replace",
                            timeout=60,
                            **_win_no_window_kwargs(),
                        )
                        out = res.stdout + "\n" + res.stderr
                    bib_tool = (
                        detect_bib_tool(target, out, aux_dir=aux_check_dir)
                        if (res.returncode == 0 and not _from_auto and not used_latexmk)
                        else None
                    )
                    if bib_tool:
                        if bib_tool == "biber":
                            biber_bin = find_tex_executable("biber") or "biber"
                            bib_cmd = [biber_bin, *(["--input-directory", str(target.parent)] if use_bdir else []), target.stem]
                        else:
                            bibtex_bin = find_tex_executable("bibtex") or "bibtex"
                            bib_cmd = [bibtex_bin, bib_target]
                        for cmd, cmd_cwd in (
                            (bib_cmd, bib_cwd),
                            (tex_cmd, cwd),
                            (tex_cmd, cwd),
                        ):
                            res = subprocess.run(
                                cmd,
                                cwd=cmd_cwd,
                                env=env,
                                capture_output=True,
                                text=True,
                                errors="replace",
                                timeout=60,
                                **_win_no_window_kwargs(),
                            )
                            out = res.stdout + "\n" + res.stderr
                            if res.returncode != 0:
                                break
                    max_reruns = 0 if used_latexmk else (1 if _from_auto else 2)
                    for _ in range(max_reruns):
                        if res.returncode != 0 or not needs_latex_rerun(out):
                            break
                        res = subprocess.run(
                            tex_cmd,
                            cwd=cwd,
                            env=env,
                            capture_output=True,
                            text=True,
                            errors="replace",
                            timeout=60,
                            **_win_no_window_kwargs(),
                        )
                        out = res.stdout + "\n" + res.stderr
                    if res.returncode == 0 and use_bdir:
                        for sfx in (".pdf", ".synctex.gz"):
                            built = bdir / f"{target.stem}{sfx}"
                            if built.exists():
                                shutil.copy2(built, target.with_suffix(sfx))
                    self_w.done.emit(res.returncode, out)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self_w.done.emit(1, str(exc))

        self._tex_worker = _Worker(self)
        self._tex_worker.finished.connect(self._tex_worker.deleteLater)
        self._tex_worker.done.connect(
            lambda rc, out: self._on_tex_compile_done(
                target, rc, out, _from_auto=_from_auto
            )
        )
        self._tex_worker.start()

    def _on_tex_compile_done(
        self, target: Path, returncode: int, output: str, _from_auto: bool = False
    ) -> None:
        if returncode != 0:
            self._populate_tex_errors(output, base_dir=target.parent)
            self.statusBar().showMessage(
                "pdflatex failed (click an error below to jump)", 4000
            )
            return
        warnings = [
            ln.strip()
            for ln in output.splitlines()
            if any(
                tok in ln
                for tok in (
                    "Overfull \\hbox",
                    "Underfull \\hbox",
                    "Citation `",
                    "Reference `",
                    "undefined",
                )
            )
        ]
        if warnings:
            self.tex_log_list.clear()
            for w in warnings[:30]:
                self.tex_log_list.addItem(QListWidgetItem(w))
            if getattr(self, "_show_compile_log", False):
                self.tex_log_list.show()
            else:
                self.tex_log_list.hide()
                self.statusBar().showMessage(
                    f"{len(warnings)} LaTeX warning(s); see View > Toggle Compilation Log",
                    4000,
                )
        else:
            self.tex_log_list.hide()
        pdf_path = target.with_suffix(".pdf")
        if pdf_path.exists():
            if has_pdf_backend():
                self._show_pdf_in_pane(pdf_path)
            elif sys.platform.startswith("linux"):
                subprocess.Popen(["xdg-open", str(pdf_path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(pdf_path)])
            elif os.name == "nt":
                os.startfile(str(pdf_path))
        self.statusBar().showMessage(f"Compiled {pdf_path.name}", 3000)
        self._save_compile_snapshot()
        if not _from_auto and hasattr(self, "_maybe_auto_push_after_compile"):
            self._maybe_auto_push_after_compile()

    def tex_full_build(self) -> None:
        if (
            not self.current_file
            or self.current_file.suffix.lower() != ".tex"
            or not self.save_file()
        ):
            return
        if getattr(self, "_tex_worker", None) and self._tex_worker.isRunning():
            self.statusBar().showMessage("Already compiling...", 2000)
            return
        target = self._resolve_tex_root() or self.current_file
        cwd = str(target.parent)
        stem = target.stem
        engine = self._effective_tex_engine()
        engine_bin = find_tex_executable(engine)
        if not engine_bin:
            self._prompt_install_latex(engine)
            return
        from latex_project import build_latexmk_command, parse_tex_magic_comments
        from project_config import load_project_config
        from qm_runner import build_clean_subprocess_env

        magic = parse_tex_magic_comments(self.editor.toPlainText())
        _, proj_cfg = load_project_config(target)
        shell_escape = (magic.get("shell-escape", "").lower() in ("1", "true", "yes")) or bool(
            proj_cfg.get("tex_shell_escape", False)
        )
        use_latexmk = bool(proj_cfg.get("tex_use_latexmk", False))

        use_bdir = bool(
            hasattr(self, "_tex_use_build_dir") and self._tex_use_build_dir()
        )
        bdir = target.parent / ".build"
        if use_bdir:
            bdir.mkdir(exist_ok=True)
        out_args = ["-output-directory=.build"] if use_bdir else []
        bib_cwd = str(bdir) if use_bdir else cwd
        bib_target = stem

        env = build_clean_subprocess_env(engine_bin)
        if use_bdir:
            env["BIBINPUTS"] = (
                str(target.parent) + os.pathsep + env.get("BIBINPUTS", "")
            )
            env["BSTINPUTS"] = (
                str(target.parent) + os.pathsep + env.get("BSTINPUTS", "")
            )
        bibtex_bin = find_tex_executable("bibtex") or "bibtex"
        biber_bin = find_tex_executable("biber")
        self.statusBar().showMessage(
            f"Full build ({engine} + bib): {target.name}...", 0
        )

        class _FullBuildWorker(QThread):
            done = pyqtSignal(int, str)

            def run(self_w) -> None:
                full_out = ""
                tex_cmd = [
                    engine_bin,
                    "-synctex=1",
                    "-file-line-error",
                    "-interaction=nonstopmode",
                    *out_args,
                    target.name,
                ]
                try:
                    res = subprocess.run(
                        tex_cmd,
                        cwd=cwd,
                        env=env,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=60,
                        **_win_no_window_kwargs(),
                    )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    self_w.done.emit(1, str(exc))
                    return
                full_out = res.stdout + "\n" + res.stderr
                if res.returncode != 0:
                    self_w.done.emit(res.returncode, full_out)
                    return

                bcf_path = (bdir if use_bdir else target.parent) / f"{stem}.bcf"
                bib_cmd = (
                    [biber_bin, bib_target]
                    if (bcf_path.is_file() and biber_bin)
                    else [bibtex_bin, bib_target]
                )
                for cmd, cmd_cwd in (
                    (bib_cmd, bib_cwd),
                    (tex_cmd, cwd),
                    (tex_cmd, cwd),
                ):
                    try:
                        res = subprocess.run(
                            cmd,
                            cwd=cmd_cwd,
                            env=env,
                            capture_output=True,
                            text=True,
                            errors="replace",
                            timeout=60,
                            **_win_no_window_kwargs(),
                        )
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        self_w.done.emit(1, str(exc))
                        return
                    full_out = res.stdout + "\n" + res.stderr
                    if res.returncode != 0:
                        if cmd[0] == engine_bin:
                            self_w.done.emit(res.returncode, full_out)
                            return
                        aux_path = (bdir if use_bdir else target.parent) / f"{stem}.aux"
                        try:
                            aux_txt = aux_path.read_text(encoding="utf-8", errors="replace") if aux_path.is_file() else ""
                        except OSError:
                            aux_txt = ""
                        if "\\bibdata" in aux_txt:
                            self_w.done.emit(res.returncode, full_out)
                            return
                if use_bdir:
                    for sfx in (".pdf", ".synctex.gz"):
                        built = bdir / f"{stem}{sfx}"
                        if built.exists():
                            shutil.copy2(built, target.with_suffix(sfx))
                self_w.done.emit(0, full_out)

        self._tex_worker = _FullBuildWorker(self)
        self._tex_worker.finished.connect(self._tex_worker.deleteLater)
        self._tex_worker.done.connect(
            lambda rc, out: self._on_full_build_done(target, rc, out)
        )
        self._tex_worker.start()

    def _on_full_build_done(self, target: Path, returncode: int, output: str) -> None:
        if returncode != 0:
            self._populate_tex_errors(output, base_dir=target.parent)
            self.statusBar().showMessage(
                "Full build failed (click an error below)", 4000
            )
            return
        self.tex_log_list.hide()
        pdf_path = target.with_suffix(".pdf")
        if pdf_path.exists() and has_pdf_backend():
            self._show_pdf_in_pane(pdf_path)
        self.statusBar().showMessage(f"Full build complete: {pdf_path.name}", 3000)
        if hasattr(self, "_maybe_auto_push_after_compile"):
            self._maybe_auto_push_after_compile()

    def _populate_tex_errors(self, log_text: str, base_dir: Path | None = None) -> None:
        self.tex_log_list.clear()
        parsed = parse_tex_log_diagnostics(log_text, base_dir=base_dir)
        entries = parsed["errors"]
        if not entries:
            lines = log_text.splitlines()
            tail = next(
                (ln.strip() for ln in reversed(lines) if ln.strip()),
                "LaTeX compile error (check .log file)",
            )
            entries = [{"text": tail, "file": None, "line": None, "count": 1}]
        header = QListWidgetItem(
            f"❌ LaTeX compile failed ({len(entries)} distinct error(s)) — click an item to jump"
        )
        header.setFlags(header.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self.tex_log_list.addItem(header)
        for err in entries[:80]:
            suffix = f"  (×{err['count']})" if err.get("count", 1) > 1 else ""
            item = QListWidgetItem(err["text"] + suffix)
            if err.get("file") and err.get("line"):
                item.setData(Qt.ItemDataRole.UserRole, (err["file"], err["line"]))
            else:
                item.setData(Qt.ItemDataRole.UserRole, err.get("line"))
            self.tex_log_list.addItem(item)
        self.tex_log_list.scrollToTop()
        self.tex_log_list.show()

    def _on_tex_error_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            fpath, line_num = data
            if fpath and (not self.current_file or Path(fpath) != self.current_file):
                if self._confirm_discard():
                    self.open_file(fpath, line=line_num)
                    return
            self.editor.goto_line(line_num)
            self.editor.setFocus()
        elif isinstance(data, int):
            self.editor.goto_line(data)
            self.editor.setFocus()

    def tex_list_comments(self) -> None:
        self.tex_log_list.clear()
        for idx, line in enumerate(self.editor.toPlainText().splitlines(), start=1):
            if re.search(r"%\s*(?:TODO|FIXME|@comment)", line, re.IGNORECASE):
                item = QListWidgetItem(f"Line {idx}: {line.strip()}")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.tex_log_list.addItem(item)
        if self.tex_log_list.count():
            self.tex_log_list.show()
        else:
            self.statusBar().showMessage("No TODO / @comment notes found", 2500)

    def tex_fetch_doi(self) -> None:
        raw, ok = QInputDialog.getText(
            self,
            "Fetch BibTeX",
            "Enter DOI (e.g. 10.1021/...) or arXiv ID (e.g. 2301.12345):",
        )
        if not ok or not raw.strip():
            return
        import urllib.request

        kind, val = parse_doi_or_arxiv(raw)
        try:
            if kind == "arxiv":
                url = f"https://export.arxiv.org/api/query?id_list={val}"
                req = urllib.request.Request(url, headers={"User-Agent": "agemacs/1.0"})
                with urllib.request.urlopen(req, timeout=8) as resp:
                    xml_text = resp.read().decode("utf-8", errors="replace")
                bib = build_arxiv_bibtex(xml_text, val)
            else:
                url = f"https://doi.org/{val}"
                req = urllib.request.Request(
                    url, headers={"Accept": "application/x-bibtex"}
                )
                with urllib.request.urlopen(req, timeout=8) as resp:
                    bib = resp.read().decode("utf-8", errors="replace").strip()

            key = extract_bibtex_key(bib)
            cur = getattr(self, "current_file", None)
            if cur and cur.suffix.lower() in (".tex", ".ltx") and key:
                bib_files = sorted(cur.parent.glob("*.bib"))
                m_bib = re.search(
                    r"\\(?:bibliography|addbibresource)\{([^}]+)\}",
                    self.editor.toPlainText(),
                )
                if m_bib:
                    first_name = m_bib.group(1).split(",")[0].strip()
                    if not first_name.endswith(".bib"):
                        first_name += ".bib"
                    cand = cur.parent / first_name
                    if cand.exists():
                        bib_files = [cand]
                if bib_files:
                    target_bib = bib_files[0]
                    existing = target_bib.read_text(encoding="utf-8", errors="replace")
                    if not re.search(r"@\w+\s*\{\s*" + re.escape(key) + r"\s*,", existing):
                        sep = (
                            "\n\n" if existing and not existing.endswith("\n\n") else ""
                        )
                        target_bib.write_text(
                            existing + sep + bib + "\n", encoding="utf-8"
                        )
                    self.editor.textCursor().insertText(f"\\cite{{{key}}}")
                    self.statusBar().showMessage(
                        f"Added {key} to {target_bib.name} and inserted \\cite{{{key}}}",
                        3500,
                    )
                    return

            self.editor.textCursor().insertText(bib + "\n\n")
            self.statusBar().showMessage(f"Inserted BibTeX from {kind.upper()}", 2500)
        except Exception as exc:
            self.statusBar().showMessage(f"BibTeX fetch failed: {exc}", 4000)

    def toggle_tex_outline(self, checked: bool) -> None:
        self.outline_list.setVisible(checked)
        if checked:
            self._refresh_outline()

    def _refresh_outline(self) -> None:
        self.outline_list.clear()
        text = self.editor.toPlainText()
        if (
            self.current_file
            and self.current_file.suffix.lower() == ".tex"
            and re.search(r"\\(?:input|include|subfile)\{", text)
        ):
            from latex_project import build_tex_project_graph

            root = self._resolve_tex_root() or self.current_file
            graph = build_tex_project_graph(root)
            if len(graph["files"]) > 1:
                for fp, idx, kind, title in graph["outline"]:
                    indent = "  " * {"section": 0, "subsection": 1, "subsubsection": 2, "label": 1}.get(kind, 0)
                    item = QListWidgetItem(f"{indent}{kind}: {title} ({fp.name}:L{idx})")
                    item.setData(Qt.ItemDataRole.UserRole, (str(fp), idx))
                    self.outline_list.addItem(item)
                return
        for idx, line in enumerate(text.splitlines(), start=1):
            m = re.search(
                r"\\(section|subsection|subsubsection|label)\*?\{([^}]*)\}", line
            )
            if m:
                kind, title = m.group(1), m.group(2)
                indent = (
                    "  "
                    * {"section": 0, "subsection": 1, "subsubsection": 2, "label": 1}[
                        kind
                    ]
                )
                item = QListWidgetItem(f"{indent}{kind}: {title} (L{idx})")
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.outline_list.addItem(item)
        if self.outline_list.count() == 0:
            from chem_tools import find_chem_outline_items

            for idx, label in find_chem_outline_items(text):
                item = QListWidgetItem(label)
                item.setData(Qt.ItemDataRole.UserRole, idx)
                self.outline_list.addItem(item)

    def _on_outline_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            fp_str, ln = data
            if self.current_file is None or str(self.current_file.resolve()) != str(Path(fp_str).resolve()):
                self.open_file(fp_str, line=int(ln))
            else:
                self.editor.goto_line(int(ln))
            self.editor.setFocus()
        elif isinstance(data, int):
            self.editor.goto_line(data)
            self.editor.setFocus()

    def _on_cursor_moved_for_sync(self) -> None:
        if self._sync_guard or not getattr(self, "_auto_sync_nav", True):
            return
        line = self.editor.textCursor().blockNumber()
        if line == getattr(self, "_last_synced_line", None):
            return  # moving within the same line: nothing new to show
        self._last_synced_line = line
        if (
            self.pdf_preview.isVisible()
            and self.current_file
            and self.current_file.suffix.lower() == ".tex"
        ):
            if not self._src_to_pdf_timer.isActive():
                self._src_to_pdf_timer.start(80)
        elif hasattr(self, "md_preview") and not self.md_preview.isHidden():
            if (
                hasattr(self, "_src_to_md_timer")
                and not self._src_to_md_timer.isActive()
            ):
                self._src_to_md_timer.start(80)

    def _auto_sync_source_to_pdf(self) -> None:
        if self._sync_guard or not self.pdf_preview.isVisible():
            return
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex" or not find_tex_executable("synctex"):
            return
        pdf_path = target.with_suffix(".pdf")
        if not pdf_path.exists():
            return
        self._sync_guard = True
        try:
            self.tex_synctex_jump()
        finally:
            QTimer.singleShot(100, lambda: setattr(self, "_sync_guard", False))

    def _auto_sync_pdf_to_source(self) -> None:
        if (
            self._sync_guard
            or not self.pdf_preview.isVisible()
            or not getattr(self, "_auto_sync_nav", True)
        ):
            return
        target = self._resolve_tex_root()
        synctex_bin = find_tex_executable("synctex")
        if not target or target.suffix.lower() != ".tex" or not synctex_bin:
            return
        pdf_path = target.with_suffix(".pdf")
        if not pdf_path.exists() or self.pdf_layout.count() <= 1:
            return
        vp_center_y = (
            self.pdf_preview.verticalScrollBar().value()
            + self.pdf_preview.viewport().height() // 2
        )
        best_page = 1
        for i in range(1, self.pdf_layout.count()):
            w = self.pdf_layout.itemAt(i).widget()
            if w and w.y() <= vp_center_y <= w.y() + w.height():
                best_page = i
                break
            if w and w.y() <= vp_center_y:
                best_page = i
        lbl = self.pdf_layout.itemAt(best_page).widget()
        if not isinstance(lbl, _PdfPageLabel):
            return
        x_pt = 0.5 * lbl.orig_w * 72.0 / self._pdf_dpi
        y_pt = 0.5 * lbl.orig_h * 72.0 / self._pdf_dpi
        try:
            res = subprocess.run(
                [
                    synctex_bin,
                    "edit",
                    "-o",
                    f"{best_page}:{x_pt:.1f}:{y_pt:.1f}:{pdf_path}",
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=10,
                **_win_no_window_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return
        m_line = re.search(r"Line:(\d+)", res.stdout)
        if m_line:
            self._sync_guard = True
            try:
                self.editor.goto_line(int(m_line.group(1)), flash=False)
                self._last_synced_line = self.editor.textCursor().blockNumber()
            finally:
                QTimer.singleShot(100, lambda: setattr(self, "_sync_guard", False))

    def tex_synctex_jump(
        self, line: int | None = None, col: int = 1, flash: bool = True
    ) -> None:
        target = self._resolve_tex_root()
        if not target or target.suffix.lower() != ".tex":
            return
        pdf_path = target.with_suffix(".pdf")
        synctex_bin = find_tex_executable("synctex")
        if not pdf_path.exists() or not synctex_bin:
            self.statusBar().showMessage("Compile with SyncTeX first", 2500)
            return
        if line is None:
            line = self.editor.textCursor().blockNumber() + 1
        try:
            res = subprocess.run(
                [
                    synctex_bin,
                    "view",
                    "-i",
                    f"{line}:{col}:{self.current_file.resolve()}",
                    "-o",
                    str(pdf_path),
                ],
                capture_output=True,
                text=True,
                errors="replace",
                timeout=10,
                **_win_no_window_kwargs(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return
        m = re.search(r"Page:(\d+)", res.stdout)
        if m and self.pdf_layout.count() > 1:
            page_idx = max(1, min(int(m.group(1)), self.pdf_layout.count() - 1))
            w = self.pdf_layout.itemAt(page_idx).widget()
            if w:
                y_offset = 0
                x_offset = 0
                y_ratio = 0.5
                m_y = re.search(r"y:([\d.]+)", res.stdout)
                m_x = re.search(r"x:([\d.]+)", res.stdout)
                if isinstance(w, _PdfPageLabel) and w.orig_h > 0 and w.orig_w > 0:
                    render_dpi = float(
                        getattr(self.pdf_preview, "dpi", None) or self._pdf_dpi or 200
                    )
                    if m_y:
                        page_h_pt = w.orig_h * 72.0 / render_dpi
                        y_ratio = max(0.0, min(1.0, float(m_y.group(1)) / page_h_pt))
                        y_offset = int(y_ratio * w.height())
                    if m_x:
                        page_w_pt = w.orig_w * 72.0 / render_dpi
                        x_ratio = max(0.0, min(1.0, float(m_x.group(1)) / page_w_pt))
                        x_offset = int(x_ratio * w.width())
                vbar = self.pdf_preview.verticalScrollBar()
                target_y = w.y() + y_offset - self.pdf_preview.viewport().height() // 3
                vbar.setValue(max(vbar.minimum(), min(vbar.maximum(), target_y)))
                hbar = self.pdf_preview.horizontalScrollBar()
                if hbar.maximum() > 0 and m_x:
                    target_x = (
                        w.x() + x_offset - self.pdf_preview.viewport().width() // 2
                    )
                    hbar.setValue(max(hbar.minimum(), min(hbar.maximum(), target_x)))
                if flash and hasattr(self.pdf_preview, "flash_position"):
                    self.pdf_preview.flash_position(
                        page_idx,
                        y_ratio if m_y else 0.5,
                        rect=self._synctex_line_rect(res.stdout, page_idx, w),
                    )
                self.statusBar().showMessage(f"SyncTeX -> Page {page_idx}", 2000)

    def _synctex_line_rect(
        self, out: str, page_idx: int, w
    ) -> tuple[float, float, float, float] | None:
        """Union of the SyncTeX boxes (h, v=baseline, W, H) on page_idx, as page fractions:
        exactly the PDF lines produced by the source line, in their own column."""
        if not isinstance(w, _PdfPageLabel) or w.orig_h <= 0 or w.orig_w <= 0:
            return None
        render_dpi = float(
            getattr(self.pdf_preview, "dpi", None) or self._pdf_dpi or 200
        )
        pw, ph = w.orig_w * 72.0 / render_dpi, w.orig_h * 72.0 / render_dpi
        boxes = []
        for rec in out.split("Output:")[1:]:
            vals = dict(re.findall(r"^(Page|h|v|W|H):([-\d.]+)", rec, re.M))
            try:
                if int(float(vals["Page"])) != page_idx:
                    continue
                h, v, bw, bh = (float(vals[k]) for k in ("h", "v", "W", "H"))
            except (KeyError, ValueError):
                continue
            if bw <= 0 or bh <= 0:
                continue
            boxes.append(
                (h, v - bh, h + bw, v + 0.3 * bh)
            )  # 0.3 H below the baseline: descenders
        if not boxes:
            return None
        x0 = min(b[0] for b in boxes)
        y0 = min(b[1] for b in boxes)
        x1 = max(b[2] for b in boxes)
        y1 = max(b[3] for b in boxes)
        if (
            y1 - y0
        ) > 0.25 * ph:  # a whole float/paragraph box: not a useful line highlight
            return None
        clamp = lambda t: max(0.0, min(1.0, t))
        return (clamp(x0 / pw), clamp(y0 / ph), clamp(x1 / pw), clamp(y1 / ph))

    def _synctex_reverse_lookup(
        self, page_num: int, xr: float, yr: float
    ) -> tuple[Path | None, int | None, Path | None]:
        target = self._resolve_tex_root()
        pdf_path = getattr(self, "_current_pdf_path", None) or (
            target.with_suffix(".pdf") if target else None
        )
        if pdf_path is None or not pdf_path.exists():
            return None, None, None
        synctex_bin = find_tex_executable("synctex")
        if synctex_bin:
            item = self.pdf_layout.itemAt(page_num)
            lbl = item.widget() if item else None
            if isinstance(lbl, _PdfPageLabel):
                x_pt = xr * lbl.orig_w * 72.0 / self._pdf_dpi
                y_pt = yr * lbl.orig_h * 72.0 / self._pdf_dpi
                try:
                    res = subprocess.run(
                        [
                            synctex_bin,
                            "edit",
                            "-o",
                            f"{page_num}:{x_pt:.1f}:{y_pt:.1f}:{pdf_path}",
                        ],
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=10,
                        **_win_no_window_kwargs(),
                    )
                except (OSError, subprocess.TimeoutExpired):
                    res = None
                m_input = re.search(r"Input:(.+)", res.stdout) if res else None
                m_line = re.search(r"Line:(\d+)", res.stdout) if res else None
                if m_line:
                    line_num = max(1, int(m_line.group(1)))
                    input_path = Path(m_input.group(1).strip()) if m_input else target
                    return input_path, line_num, pdf_path
        return None, None, pdf_path

    def _on_pdf_clicked(self, page_num: int, xr: float, yr: float) -> None:
        input_path, line_num, _pdf_path = self._synctex_reverse_lookup(page_num, xr, yr)
        if line_num is None:
            return
        self._sync_guard = True
        try:
            if (
                input_path is not None
                and input_path.exists()
                and (
                    not self.current_file
                    or input_path.resolve() != self.current_file.resolve()
                )
            ):
                self.open_file(str(input_path), line=line_num)
            else:
                self.editor.goto_line(line_num)
            self.statusBar().showMessage(f"SyncTeX -> Line {line_num}", 2000)
        finally:
            QTimer.singleShot(120, lambda: setattr(self, "_sync_guard", False))

    def _on_pdf_double_clicked(self, page_num: int, xr: float, yr: float) -> None:
        input_path, line_num, pdf_path = self._synctex_reverse_lookup(page_num, xr, yr)
        if line_num is not None:
            self._ensure_source_pane_for_visual_jump(input_path, line_num=line_num)
            self.statusBar().showMessage(f"SyncTeX -> Line {line_num}", 2000)
            return
        if pdf_path is not None:
            fallback_tex = pdf_path.with_suffix(".tex")
            if fallback_tex.exists():
                self._ensure_source_pane_for_visual_jump(fallback_tex)
                self.statusBar().showMessage(f"Opened {fallback_tex.name}", 2000)
                return
        self.statusBar().showMessage("SyncTeX: no matching source line", 2000)

    def tex_selection_to_table(self) -> None:
        c = self.editor.textCursor()
        raw = c.selectedText()
        if not raw.strip():
            self.statusBar().showMessage("Select table rows first", 2000)
            return
        latex = csv_to_latex_table(raw, use_booktabs=True)
        if not latex:
            return
        c.insertText(latex)

    def tex_paste_as_table(self) -> None:
        """Paste clipboard CSV/TSV/whitespace data as a formatted LaTeX table."""
        from PyQt6.QtWidgets import QApplication

        cb = QApplication.clipboard()
        raw = cb.text() if cb else ""
        latex = csv_to_latex_table(raw, use_booktabs=True)
        if not latex:
            self.statusBar().showMessage("Clipboard has no tabular data", 2500)
            return
        self.editor.textCursor().insertText(latex)

    def tex_spellcheck(self) -> None:
        checker = shutil.which("hunspell") or shutil.which("aspell")
        if not checker:
            self.statusBar().showMessage(
                "Install hunspell or aspell for spellcheck", 3000
            )
            return
        text = re.sub(r"%[^\n]*", "", self.editor.toPlainText())
        text = re.sub(r"\$[^$]*\$", " ", text)
        text = re.sub(r"\\[a-zA-Z@]+\*?(\[[^\]]*\])?(\{[^}]*\})?", " ", text)
        args = [checker, "-l"] if "hunspell" in checker else [checker, "list"]
        try:
            res = subprocess.run(
                args,
                input=text,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=15,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            self.statusBar().showMessage(f"Spellcheck failed: {exc}", 3000)
            return
        words = sorted(set(w for w in res.stdout.splitlines() if w.strip()))
        if not words:
            self.statusBar().showMessage("Spellcheck: no typos found", 3000)
        else:
            self.statusBar().showMessage(
                "Misspelled: "
                + ", ".join(words[:15])
                + (" ..." if len(words) > 15 else ""),
                6000,
            )

    def _save_compile_snapshot(self) -> None:
        if not self.current_file or not self.current_file.parent.exists():
            return
        hist_dir = self.current_file.parent / ".agemacs_history"
        if hist_dir.is_file():
            hist_dir = self.current_file.parent / ".agemacs_snapshots"
        hist_dir.mkdir(exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        snap = hist_dir / f"{self.current_file.name}.{stamp}.bak"
        snap.write_text(self.editor.toPlainText(), encoding="utf-8")
        snaps = sorted(hist_dir.glob(f"{self.current_file.name}.*.bak"))
        for old in snaps[:-20]:
            old.unlink(missing_ok=True)

    def tex_check_refs_cites(self) -> None:
        text = self.editor.toPlainText()
        labels = set(re.findall(r"\\label\{([^}]+)\}", text))
        refs = set(re.findall(r"\\ref\{([^}]+)\}", text))
        missing_refs = sorted(refs - labels)

        bib_keys: set[str] = set()
        if self.current_file:
            for bib in self.current_file.parent.glob("*.bib"):
                bib_keys.update(
                    re.findall(
                        r"@\w+\{([^,\s]+)",
                        bib.read_text(encoding="utf-8", errors="ignore"),
                    )
                )
        cites = {
            k.strip()
            for grp in re.findall(r"\\cite\{([^}]+)\}", text)
            for k in grp.split(",")
        }
        missing_cites = sorted(cites - bib_keys) if bib_keys else []

        if not missing_refs and not missing_cites:
            self.statusBar().showMessage("All \\ref and \\cite keys are valid!", 3500)
        else:
            msg = []
            if missing_refs:
                msg.append("Missing \\ref: " + ", ".join(missing_refs))
            if missing_cites:
                msg.append("Missing \\cite: " + ", ".join(missing_cites))
            self.statusBar().showMessage(" | ".join(msg), 6000)

    def tex_preview_equation(self) -> None:
        c = self.editor.textCursor()
        snippet = (
            c.selectedText().replace("\u2029", "\n").strip() or c.block().text().strip()
        )
        if not snippet:
            return
        fig_m = re.search(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", snippet)
        if fig_m:
            self.tex_preview_figures(only_path=fig_m.group(1).strip())
            return
        if (
            "\n" not in snippet
            and not snippet.startswith("$")
            and "\\" in snippet
            and "\\begin{" not in snippet
        ):
            snippet = f"${snippet}$"
        full_text = self.editor.toPlainText()
        doc_idx = full_text.find("\\begin{document}")
        if doc_idx != -1:
            preamble = full_text[:doc_idx]
            if "\\usepackage" in preamble and "preview" not in preamble:
                preamble += "\n\\usepackage[active,tightpage]{preview}\n"
        else:
            preamble = (
                "\\documentclass[12pt]{article}\n"
                "\\usepackage{amsmath,amssymb,xcolor,colortbl}\n"
                "\\usepackage[version=4]{mhchem}\n"
                "\\usepackage[active,tightpage]{preview}\n"
            )
        env = os.environ.copy()
        if self.current_file:
            env["TEXINPUTS"] = (
                f"{self.current_file.parent}{os.pathsep}{env.get('TEXINPUTS', '')}"
            )
        with tempfile.TemporaryDirectory() as tmpdir:
            tex_p = Path(tmpdir) / "eq.tex"
            tex_p.write_text(
                f"{preamble}\n\\begin{{document}}\n\\begin{{preview}}\n{snippet}\n\\end{{preview}}\n\\end{{document}}\n",
                encoding="utf-8",
            )
            try:
                subprocess.run(
                    ["pdflatex", "-interaction=nonstopmode", "eq.tex"],
                    cwd=tmpdir,
                    env=env,
                    capture_output=True,
                    timeout=20,
                )
                if not (Path(tmpdir) / "eq.pdf").exists() and doc_idx != -1:
                    tex_p.write_text(
                        "\\documentclass[12pt]{article}\n\\usepackage{amsmath,amssymb,xcolor,colortbl}\n"
                        "\\usepackage[version=4]{mhchem}\n\\usepackage[active,tightpage]{preview}\n"
                        f"\\begin{{document}}\n\\begin{{preview}}\n{snippet}\n\\end{{preview}}\n\\end{{document}}\n",
                        encoding="utf-8",
                    )
                    subprocess.run(
                        ["pdflatex", "-interaction=nonstopmode", "eq.tex"],
                        cwd=tmpdir,
                        env=env,
                        capture_output=True,
                        timeout=20,
                    )
                if not (Path(tmpdir) / "eq.pdf").exists() or not shutil.which(
                    "pdftoppm"
                ):
                    self.statusBar().showMessage(
                        "Could not render equation snippet", 3000
                    )
                    return
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "220", "eq.pdf", "eq"],
                    cwd=tmpdir,
                    check=False,
                    timeout=20,
                )
            except (OSError, subprocess.TimeoutExpired):
                self.statusBar().showMessage(
                    "Equation render timed out or failed", 3000
                )
                return
            imgs = sorted(Path(tmpdir).glob("eq*.png"))
            if imgs:
                dlg = QDialog(self)
                dlg.setWindowTitle("Equation Preview")
                lay = QVBoxLayout(dlg)
                lbl = QLabel()
                lbl.setPixmap(QPixmap(str(imgs[0])))
                lay.addWidget(lbl)
                dlg.exec()

    def tex_view_all_equations(self) -> None:
        text = self.editor.toPlainText()
        pattern = re.compile(
            r"(\\begin\{(?:equation|align)\*?\}.*?\\end\{(?:equation|align)\*?\}|\$\$[^$]+\$\$|\$[^$\n]+\$)",
            re.DOTALL,
        )
        matches: list[tuple[int, str]] = []
        for m in pattern.finditer(text):
            line_num = text[: m.start()].count("\n") + 1
            matches.append((line_num, m.group(1).strip()))
        if not matches:
            self.statusBar().showMessage("No equations found in document", 2500)
            return

        body = "\n".join(
            f"\\begin{{preview}}\n{eq}\n\\end{{preview}}" for _, eq in matches
        )
        preamble_lines = [
            ln
            for ln in text.splitlines()
            if ln.strip().startswith(
                (
                    "\\usepackage",
                    "\\newcommand",
                    "\\renewcommand",
                    "\\DeclareMathOperator",
                )
            )
            and "geometry" not in ln
            and "hyperref" not in ln
        ]
        extra_pre = "\n".join(preamble_lines)
        with tempfile.TemporaryDirectory() as tmpdir:
            tex_p = Path(tmpdir) / "all_eq.tex"
            tex_p.write_text(
                "\\documentclass[12pt]{article}\n"
                "\\usepackage{amsmath,amssymb}\n\\usepackage[version=4]{mhchem}\n"
                "\\usepackage[active,tightpage]{preview}\n"
                f"{extra_pre}\n"
                f"\\begin{{document}}\n{body}\n\\end{{document}}\n",
                encoding="utf-8",
            )
            cmd = ["pdflatex", "-interaction=nonstopmode", "all_eq.tex"]
            try:
                subprocess.run(cmd, cwd=tmpdir, capture_output=True, timeout=30)
                if not (Path(tmpdir) / "all_eq.pdf").exists() and extra_pre:
                    tex_p.write_text(
                        "\\documentclass[12pt]{article}\n"
                        "\\usepackage{amsmath,amssymb}\n\\usepackage[version=4]{mhchem}\n"
                        "\\usepackage[active,tightpage]{preview}\n"
                        f"\\begin{{document}}\n{body}\n\\end{{document}}\n",
                        encoding="utf-8",
                    )
                    subprocess.run(cmd, cwd=tmpdir, capture_output=True, timeout=30)
                if not (Path(tmpdir) / "all_eq.pdf").exists() or not shutil.which(
                    "pdftoppm"
                ):
                    self.statusBar().showMessage("Could not render equations", 3000)
                    return
                subprocess.run(
                    ["pdftoppm", "-png", "-r", "180", "all_eq.pdf", "eq"],
                    cwd=tmpdir,
                    check=False,
                    timeout=30,
                )
            except (OSError, subprocess.TimeoutExpired):
                self.statusBar().showMessage(
                    "Equations render timed out or failed", 3000
                )
                return
            imgs = sorted(Path(tmpdir).glob("eq*.png"))
            if not imgs:
                return
            dlg = QDialog(self)
            dlg.setWindowTitle(f"All Equations ({len(imgs)})")
            dlg.resize(650, 500)
            scroll = QScrollArea(dlg)
            scroll.setWidgetResizable(True)
            container = QWidget()
            lay = QVBoxLayout(container)
            for (line_num, _), img_p in zip(matches, imgs):
                btn = QPushButton(f"Line {line_num} (click to jump)")
                btn.setFlat(True)
                btn.clicked.connect(
                    lambda _c=False, ln=line_num, d=dlg: (
                        self.editor.goto_line(ln),
                        d.accept(),
                    )
                )
                lbl = QLabel()
                lbl.setPixmap(QPixmap(str(img_p)))
                lay.addWidget(btn)
                lay.addWidget(lbl)
            scroll.setWidget(container)
            outer = QVBoxLayout(dlg)
            outer.addWidget(scroll)
            dlg.exec()

    def tex_preview_figures(self, only_path: str | None = None) -> None:
        text = self.editor.toPlainText()
        base_dir = self.current_file.parent if self.current_file else Path.cwd()
        matches: list[tuple[int, str]] = []
        if only_path:
            matches = [(self.editor.textCursor().blockNumber() + 1, only_path)]
        else:
            for m in re.finditer(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", text):
                line_num = text[: m.start()].count("\n") + 1
                matches.append((line_num, m.group(1).strip()))
        if not matches:
            self.statusBar().showMessage("No \\includegraphics found", 2500)
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Figures ({len(matches)})")
        dlg.resize(650, 520)
        scroll = QScrollArea(dlg)
        scroll.setWidgetResizable(True)
        container = QWidget()
        lay = QVBoxLayout(container)

        search_dirs = [base_dir]
        clean_text = re.sub(r"%[^\n]*", "", text)
        gp = re.search(
            r"\\graphicspath\s*\{((?:[^{}]|\{[^}]*\})*)\}", clean_text, re.DOTALL
        )
        if gp:
            for d in re.findall(r"\{([^}]+)\}", gp.group(1)):
                d_exp = os.path.expanduser(d.strip())
                p_dir = (
                    Path(d_exp)
                    if os.path.isabs(d_exp)
                    else (base_dir / d_exp).resolve()
                )
                if p_dir not in search_dirs:
                    search_dirs.append(p_dir)

        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, (line_num, raw_path) in enumerate(matches):
                img_path = base_dir / raw_path
                if not img_path.exists():
                    found = None
                    for sdir in search_dirs:
                        for cand in (
                            raw_path,
                            *(
                                raw_path + ext
                                for ext in (".png", ".jpg", ".jpeg", ".pdf")
                            ),
                        ):
                            p = sdir / cand
                            if p.exists():
                                found = p
                                break
                        if found:
                            break
                    if not found:
                        stem = Path(raw_path).name
                        for root in (base_dir, base_dir.parent):
                            for cand_p in root.rglob(f"{stem}*"):
                                if cand_p.is_file() and cand_p.suffix.lower() in (
                                    ".png",
                                    ".jpg",
                                    ".jpeg",
                                    ".pdf",
                                    "",
                                ):
                                    found = cand_p
                                    break
                            if found:
                                break
                    if found:
                        img_path = found
                btn = QPushButton(f"Line {line_num}: {raw_path} (click to jump)")
                btn.setFlat(True)
                btn.clicked.connect(
                    lambda _c=False, ln=line_num, d=dlg: (
                        self.editor.goto_line(ln),
                        d.accept(),
                    )
                )
                lay.addWidget(btn)
                lbl = QLabel()
                if not img_path.exists():
                    lbl.setText(f"  [Missing file: {img_path}]")
                elif img_path.suffix.lower() == ".pdf" and shutil.which("pdftoppm"):
                    out_p = Path(tmpdir) / f"fig_{idx}"
                    try:
                        subprocess.run(
                            [
                                "pdftoppm",
                                "-png",
                                "-singlefile",
                                "-r",
                                "120",
                                str(img_path),
                                str(out_p),
                            ],
                            check=False,
                            timeout=15,
                        )
                    except (OSError, subprocess.TimeoutExpired):
                        pass
                    png_p = out_p.with_suffix(".png")
                    if png_p.exists():
                        lbl.setPixmap(
                            QPixmap(str(png_p)).scaledToWidth(
                                560, Qt.TransformationMode.SmoothTransformation
                            )
                        )
                else:
                    pm = QPixmap(str(img_path))
                    if not pm.isNull():
                        lbl.setPixmap(
                            pm.scaledToWidth(
                                min(560, pm.width()),
                                Qt.TransformationMode.SmoothTransformation,
                            )
                        )
                    else:
                        lbl.setText(f"  [Cannot preview: {img_path.name}]")
                lay.addWidget(lbl)

        scroll.setWidget(container)
        outer = QVBoxLayout(dlg)
        outer.addWidget(scroll)
        dlg.exec()

    def tex_word_count(self) -> None:
        wc = count_latex_words(self.editor.toPlainText())
        self.statusBar().showMessage(f"TeX Prose Word Count: {wc} words", 4000)

    def tex_view_or_compile_pdf(self) -> None:
        target = self._resolve_tex_root()
        if target is not None:
            pdf_path = target.with_suffix(".pdf")
            if pdf_path.exists() and has_pdf_backend():
                self._show_pdf_in_pane(pdf_path)
                return
        self.tex_compile_and_view()

    def tex_clean_aux(self) -> None:
        if not self.current_file or not self.current_file.parent.exists():
            return
        exts = (".aux", ".log", ".out", ".toc", ".bbl", ".blg", ".fls", ".fdb_latexmk")
        removed = 0
        dirs = [self.current_file.parent]
        bdir = self.current_file.parent / ".build"
        if bdir.is_dir():
            dirs.append(bdir)
        for d in dirs:
            for ext in exts:
                p = d / f"{self.current_file.stem}{ext}"
                if p.exists():
                    p.unlink()
                    removed += 1
        self.statusBar().showMessage(f"Cleaned {removed} aux file(s)", 2500)


def extract_bib_keys(folder: str | Path) -> list[str]:
    """Extract BibTeX citation keys from .bib files in folder (F3)."""
    import re as _re
    keys: list[str] = []
    seen: set[str] = set()
    pat = _re.compile(r"@\w+\s*\{\s*([^,\s]+)\s*,")
    for bib in Path(folder).glob("*.bib"):
        try:
            text = bib.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in pat.finditer(text):
            k = m.group(1)
            if k not in seen:
                seen.add(k)
                keys.append(k)
    return keys


def extract_tex_labels(folder: str | Path) -> list[str]:
    """Extract \\label{...} keys from .tex files in folder (F3)."""
    import re as _re
    labels: list[str] = []
    seen: set[str] = set()
    pat = _re.compile(r"\\label\{([^}]+)\}")
    for tex in Path(folder).glob("*.tex"):
        try:
            text = tex.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in pat.finditer(text):
            lbl = m.group(1).strip()
            if lbl and lbl not in seen:
                seen.add(lbl)
                labels.append(lbl)
    return labels
