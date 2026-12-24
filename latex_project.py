"""Multi-file LaTeX project graph, magic comments, 79-col log parser, and latexmk builder."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TexDiagnostic:
    severity: str  # "error" | "warning" | "badbox"
    file: str
    line: int | None
    message: str


def unwrap_tex_log(log_text: str) -> str:
    """Join TeX's 79-column hard-wrapped lines back into logical lines."""
    raw_lines = log_text.splitlines()
    out: list[str] = []
    for ln in raw_lines:
        if out and len(out[-1]) == 79 and not ln.startswith(("!", "l.", "LaTeX ", "Package ", "Overfull ", "Underfull ")):
            out[-1] = out[-1] + ln
        else:
            out.append(ln)
    return "\n".join(out)


def parse_tex_log_full(log_text: str, base_dir: Path | None = None) -> list[TexDiagnostic]:
    """Parse unwrapped TeX logs into structured error, warning, and badbox diagnostics."""
    unwrapped = unwrap_tex_log(log_text)
    lines = unwrapped.splitlines()
    diags: list[TexDiagnostic] = []
    fle_re = re.compile(r"^(.+?\.(?:tex|sty|cls|bib|bbl|ltx)):(\d+):\s*(.+)$")
    line_re = re.compile(r"^l\.(\d+)\b(.*)$")
    warn_line_re = re.compile(r"on input line (\d+)")
    box_line_re = re.compile(r"at lines? (\d+)(?:--\d+)?")

    def _resolve(fp: str) -> str:
        p = Path(fp.strip())
        if base_dir is not None and not p.is_absolute():
            return str((base_dir / p).resolve())
        return str(p)

    i = 0
    while i < len(lines):
        s = lines[i].strip()
        m_fle = fle_re.match(s)
        if m_fle:
            diags.append(
                TexDiagnostic(
                    severity="error",
                    file=_resolve(m_fle.group(1)),
                    line=int(m_fle.group(2)),
                    message=m_fle.group(3).strip(),
                )
            )
            i += 1
            continue
        if s.startswith("! "):
            msg = s[2:].strip()
            line_num: int | None = None
            for j in range(i + 1, min(i + 6, len(lines))):
                m_l = line_re.match(lines[j].strip())
                if m_l:
                    line_num = int(m_l.group(1))
                    i = j
                    break
            diags.append(TexDiagnostic(severity="error", file="", line=line_num, message=msg))
            i += 1
            continue
        if s.startswith("LaTeX Warning:") or (s.startswith("Package ") and "Warning:" in s):
            m_w = warn_line_re.search(s)
            diags.append(
                TexDiagnostic(
                    severity="warning",
                    file="",
                    line=int(m_w.group(1)) if m_w else None,
                    message=s,
                )
            )
        elif s.startswith(("Overfull \\hbox", "Underfull \\hbox", "Overfull \\vbox", "Underfull \\vbox")):
            m_b = box_line_re.search(s)
            diags.append(
                TexDiagnostic(
                    severity="badbox",
                    file="",
                    line=int(m_b.group(1)) if m_b else None,
                    message=s,
                )
            )
        i += 1
    return diags


def parse_tex_magic_comments(text: str) -> dict[str, str]:
    """Parse `% !TEX <key> = <val>` magic comments from the top 25 lines of a .tex file."""
    out: dict[str, str] = {}
    for ln in (text or "").splitlines()[:25]:
        m = re.match(r"^\s*%\s*!TEX\s+([A-Za-z0-9_-]+)\s*=\s*(.+?)\s*$", ln, re.IGNORECASE)
        if m:
            out[m.group(1).lower()] = m.group(2).strip()
    return out


def build_tex_project_graph(root_tex: Path) -> dict:
    """Walk \\input / \\include / \\subfile recursively (cycle-safe) and collect project metadata."""
    root = Path(root_tex).resolve()
    visited: set[Path] = set()
    files: list[Path] = []
    outline: list[tuple[Path, int, str, str]] = []
    labels: set[str] = set()
    refs: list[tuple[Path, int, str]] = []
    word_count = 0

    inc_re = re.compile(r"\\(?:input|include|subfile)\{([^}]+)\}")
    sec_re = re.compile(r"\\(section|subsection|subsubsection|label)\*?\{([^}]*)\}")
    ref_re = re.compile(r"\\(?:[Cc]?ref|eqref|pageref|autoref)\*?\{([^}]+)\}")

    def _walk(fp: Path) -> None:
        nonlocal word_count
        res = fp.resolve()
        if res in visited or not res.is_file():
            return
        visited.add(res)
        files.append(res)
        txt = res.read_text(encoding="utf-8", errors="replace")
        # Rough prose word count (strip comments & commands)
        prose = re.sub(r"%[^\n]*", " ", txt)
        prose = re.sub(r"\\[a-zA-Z@]+(?:\[[^\]]*\])?", " ", prose)
        word_count += len(re.findall(r"\b[A-Za-z0-9'-]+\b", prose))
        for idx, line in enumerate(txt.splitlines(), start=1):
            m_sec = sec_re.search(line)
            if m_sec:
                kind, title = m_sec.group(1), m_sec.group(2)
                outline.append((res, idx, kind, title))
                if kind == "label":
                    labels.add(title.strip())
            for m_ref in ref_re.finditer(line):
                refs.append((res, idx, m_ref.group(1).strip()))
            for m_inc in inc_re.finditer(line):
                rel = m_inc.group(1).strip()
                if not rel.endswith(".tex"):
                    rel += ".tex"
                _walk(res.parent / rel)

    _walk(root)
    return {
        "root": root,
        "files": files,
        "outline": outline,
        "labels": labels,
        "refs": refs,
        "word_count": word_count,
    }


def build_latexmk_command(
    engine: str,
    target: Path,
    *,
    use_build_dir: bool = False,
    shell_escape: bool = False,
) -> list[str] | None:
    """Build a latexmk command for pdflatex/xelatex/lualatex if latexmk is installed."""
    lmk = shutil.which("latexmk")
    if not lmk:
        return None
    eng_flag = {
        "pdflatex": "-pdf",
        "xelatex": "-xelatex",
        "lualatex": "-lualatex",
    }.get(engine, "-pdf")
    cmd = [lmk, eng_flag, "-synctex=1", "-file-line-error", "-interaction=nonstopmode"]
    if shell_escape:
        cmd.append("-shell-escape")
    if use_build_dir:
        cmd.append("-outdir=.build")
    cmd.append(target.name)
    return cmd
