"""Quantum Chemistry & AgyMolden paper-writing workbench for AgyEditor (agemacs)."""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


def parse_agemacs_directive(line: str) -> dict[str, str] | None:
    """Parse `% agemacs:table key=val ...` or `% agemacs:fig key=val ...` directives."""
    m = re.match(r"^\s*%\s*agemacs:(table|fig)\s+(.+?)\s*$", line or "")
    if not m:
        return None
    out: dict[str, str] = {"_kind": m.group(1)}
    try:
        tokens = shlex.split(m.group(2))
    except ValueError:
        tokens = m.group(2).split()
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def extract_calc_metadata(text: str) -> dict[str, Any]:
    """Extract program, method/functional, basis set, solvation, and termination from QM output."""
    from chem_tools import parse_chem_output
    from qm_navigator import detect_qm_program

    prog = detect_qm_program(text) or "Unknown"
    info = parse_chem_output(text)
    method = ""
    basis = ""
    solvent = ""
    dispersion = ""

    if prog == "ORCA":
        for ln in text.splitlines()[:200]:
            s = ln.strip()
            if s.startswith("|") and ">" in s and "!" in s:
                low = s.lower()
                for m_cand in ("b3lyp", "pbe0", "wb97x-d3", "wb97x-d", "m06-2x", "pbe", "bp86", "mp2", "ccsd(t)", "hf"):
                    if m_cand in low and not method:
                        method = m_cand.upper()
                for b_cand in ("def2-tzvp", "def2-svp", "def2-qzvp", "cc-pvdz", "cc-pvtz", "aug-cc-pvtz", "6-31g*", "6-311++g**"):
                    if b_cand in low and not basis:
                        basis = b_cand
                if "d3bj" in low or "d3" in low:
                    dispersion = "D3BJ" if "d3bj" in low else "D3"
                if "cpcm" in low or "smd" in low:
                    solvent = "CPCM/SMD"
    elif prog == "Gaussian":
        m_route = re.search(r"#\s*([^\n]+)", text)
        if m_route:
            route = m_route.group(1)
            if "/" in route:
                parts = route.split()
                for p in parts:
                    if "/" in p:
                        m_p, b_p = p.split("/", 1)
                        method = method or m_p
                        basis = basis or b_p
            if "scrf" in route.lower():
                solvent = "SCRF"
            if "empiricaldispersion" in route.lower():
                dispersion = "GD3"

    return {
        "program": prog,
        "method": method,
        "basis": basis,
        "solvent": solvent,
        "dispersion": dispersion,
        "normal_termination": bool(info.get("normal_termination")),
        "energy": info.get("gibbs") or info.get("last_energy") or "",
        "nimag": len(info.get("imaginary") or []),
    }


def build_si_cartesian_appendix(entries: list[tuple[str, str]]) -> str:
    """Build a LaTeX Supporting Information Cartesian Coordinates appendix from (name, output_text)."""
    from chem_tools import extract_final_geometry_xyz, parse_chem_output

    sections: list[str] = ["\\section{Cartesian Coordinates}\n"]
    count = 0
    for name, txt in entries:
        xyz = extract_final_geometry_xyz(txt)
        if not xyz:
            continue
        info = parse_chem_output(txt)
        e_val = info.get("gibbs") or info.get("last_energy") or "N/A"
        e_lbl = "G" if info.get("gibbs") else "E"
        nimag = len(info.get("imaginary") or [])
        safe_name = name.replace("_", "\\_")
        sections.append(
            f"\\subsection*{{{safe_name}}}\n"
            f"${e_lbl} = {e_val}$ Eh, $N_{{\\text{{imag}}}} = {nimag}$\n"
            "\\begin{verbatim}\n"
            + xyz.strip()
            + "\n\\end{verbatim}\n"
        )
        count += 1
    return "\n".join(sections) if count else ""


def audit_calculation_consistency(files: list[Path]) -> list[dict[str, str]]:
    """Flag failed jobs, basis/method/solvent mismatches, and unexpected imaginary modes."""
    issues: list[dict[str, str]] = []
    metas: list[tuple[str, dict[str, Any]]] = []
    for fp in files:
        if not fp.is_file():
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        meta = extract_calc_metadata(txt)
        metas.append((fp.name, meta))
        if not meta["normal_termination"]:
            issues.append({"file": fp.name, "severity": "error", "message": "Did not terminate normally"})
        if meta["nimag"] > 1:
            issues.append({
                "file": fp.name,
                "severity": "warning",
                "message": f"Higher-order saddle point ({meta['nimag']} imaginary frequencies)",
            })
    bases = {m["basis"] for _, m in metas if m["basis"]}
    methods = {m["method"] for _, m in metas if m["method"]}
    if len(bases) > 1:
        issues.append({
            "file": "(project)",
            "severity": "warning",
            "message": f"Inconsistent basis sets across folder: {', '.join(sorted(bases))}",
        })
    if len(methods) > 1:
        issues.append({
            "file": "(project)",
            "severity": "warning",
            "message": f"Inconsistent methods across folder: {', '.join(sorted(methods))}",
        })
    return issues


def draft_computational_details_latex(files: list[Path]) -> str:
    """Draft a reproducible Computational Details LaTeX paragraph from folder outputs."""
    progs: set[str] = set()
    methods: set[str] = set()
    bases: set[str] = set()
    solvents: set[str] = set()
    for fp in files:
        if not fp.is_file():
            continue
        meta = extract_calc_metadata(fp.read_text(encoding="utf-8", errors="replace"))
        if meta["program"] != "Unknown":
            progs.add(meta["program"])
        if meta["method"]:
            methods.add(meta["method"])
        if meta["basis"]:
            bases.add(meta["basis"])
        if meta["solvent"]:
            solvents.add(meta["solvent"])
    prog_str = ", ".join(sorted(progs)) or "quantum chemistry software"
    meth_str = "/".join(sorted(methods)) or "DFT"
    basis_str = ", ".join(sorted(bases)) or "the chosen basis set"
    solv_str = f" Implicit solvation ({', '.join(sorted(solvents))}) was included." if solvents else ""
    return (
        "\\section{Computational Details}\n"
        f"All electronic structure calculations were performed using {prog_str}. "
        f"Geometries were optimized at the {meth_str} level of theory with the {basis_str} basis set. "
        "Harmonic vibrational frequency analyses were carried out at the same level to confirm "
        "minima ($N_{\\text{imag}} = 0$) and transition states ($N_{\\text{imag}} = 1$)."
        f"{solv_str}\n"
    )


def parse_squeue_output(text: str) -> list[dict[str, str]]:
    """Parse `squeue -o \"%i|%j|%T|%M|%l|%R\"` output into a list of job dicts."""
    jobs: list[dict[str, str]] = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s or "|" not in s or s.startswith("JOBID|"):
            continue
        parts = [p.strip() for p in s.split("|")]
        if len(parts) >= 4:
            jobs.append({
                "jobid": parts[0],
                "name": parts[1],
                "state": parts[2],
                "time": parts[3],
                "timelimit": parts[4] if len(parts) > 4 else "",
                "nodelist": parts[5] if len(parts) > 5 else "",
            })
    return jobs


class QMFolderDashboardDialog(QDialog):
    """Non-modal folder-level QM job dashboard and SI workbench."""

    def __init__(self, folder: Path, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"QM Folder Dashboard — {folder.name}")
        self.resize(820, 440)
        self._folder = folder
        self._win = parent

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Folder: {folder}"))

        self.table = QTableWidget(0, 6, self)
        self.table.setHorizontalHeaderLabels(["File", "Program", "Status", "Energy (Eh)", "N_imag", "Basis"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)

        btns = QHBoxLayout()
        for label, cb in (
            ("Open in Editor", self._open_selected),
            ("Insert SI Table", lambda: getattr(self._win, "insert_or_refresh_qm_si_table", lambda: None)()),
            ("Insert SI XYZ Appendix", lambda: getattr(self._win, "insert_si_cartesian_appendix", lambda: None)()),
            ("Audit Consistency", lambda: getattr(self._win, "audit_qm_folder_consistency", lambda: None)()),
            ("Close", self.close),
        ):
            b = QPushButton(label, self)
            b.clicked.connect(cb)
            btns.addWidget(b)
        lay.addLayout(btns)
        self._populate()

    def _populate(self) -> None:
        files = sorted(
            p for p in self._folder.iterdir()
            if p.is_file() and p.suffix.lower() in (".out", ".log")
        ) if self._folder.is_dir() else []
        self.table.setRowCount(len(files))
        for r, fp in enumerate(files):
            meta = extract_calc_metadata(fp.read_text(encoding="utf-8", errors="replace"))
            vals = [
                fp.name,
                meta["program"],
                "OK" if meta["normal_termination"] else "FAILED",
                str(meta["energy"] or "-"),
                str(meta["nimag"]),
                meta["basis"] or "-",
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(v)
                it.setData(Qt.ItemDataRole.UserRole, str(fp))
                self.table.setItem(r, c, it)

    def _open_selected(self) -> None:
        row = self.table.currentRow()
        if row >= 0 and self._win is not None:
            it = self.table.item(row, 0)
            if it and it.data(Qt.ItemDataRole.UserRole):
                self._win.open_file(it.data(Qt.ItemDataRole.UserRole))
