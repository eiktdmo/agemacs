"""Quantum Chemistry Output Navigator sidebar for AgyEditor (agemacs).

Supports openLOWDIN (APMO), ORCA, PySCF (including newBRORSEN), and Gaussian
output/log files with:
- Auto-detected engine, termination status, final energy, and imaginary frequency count
- 1-click Quick-Jump pills (Final E, E-Parts, E-Corr, MOs, Vibs, TD-DFT, NMR, Thermo, Charges, Errors)
- Filterable section list with instant cursor jump
- Sibling companion file chips (.inp, .gjf, .lowdin, .xyz, _property.txt, .engrad, .molden)
- Direct 3D Open in AgyMolden, Summary Table, and Extract Final XYZ actions
"""

from __future__ import annotations

import re
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


def detect_qm_program(text: str, ext: str = "") -> str | None:
    """Identify whether text is from ORCA, Gaussian, openLOWDIN, newBRORSEN, or PySCF."""
    ext_l = (ext or "").lower()
    head = text[:8000]
    up = text.upper()

    # Check ORCA first so ORCA's "LOEWDIN POPULATION ANALYSIS" never triggers openLOWDIN.
    if (
        "O   R   C   A" in head
        or "ORCA TERMINATED" in up
        or "FINAL SINGLE POINT ENERGY" in up
        or "CARTESIAN COORDINATES (ANGSTROEM)" in up
    ):
        return "ORCA"

    if (
        "ENTERING GAUSSIAN SYSTEM" in up
        or "NORMAL TERMINATION OF GAUSSIAN" in up
        or "SCF DONE:" in up
        or "STANDARD ORIENTATION:" in up
    ):
        return "Gaussian"

    if (
        ext_l == ".lowdin"
        or "OPENLOWDIN" in up
        or "END OF LOWDIN" in up
        or "SYSTEM_DESCRIPTION" in up
        or ("APMO" in up and ("LOWDIN" in up or "PARTICLE" in up or "SPECIES" in up))
        or re.search(r"\bLOWDIN\b", head, re.IGNORECASE)
    ):
        return "openLOWDIN"

    is_pyscf_like = (
        "PYSCF" in up
        or "CONVERGED SCF ENERGY" in up
        or "FREQ [CM^-1]" in up
        or "MO ENERGIES" in up
    )
    if (
        "NEWBRORSEN" in up
        or "BRORSEN" in up
        or "[CHELPG]" in up
        or "E(EPC)" in up
        or (("NEO-" in up or "POSITRON" in up) and is_pyscf_like)
    ):
        return "newBRORSEN"

    if is_pyscf_like:
        return "PySCF"

    return None


def index_qm_output(text: str, ext: str = "") -> dict:
    """Scan a QM output/log in a single pass and return summary metadata + section index."""
    program = detect_qm_program(text, ext)
    lines = text.splitlines()
    quick_jumps: dict[str, int | None] = {
        k: None
        for k in (
            "final_e", "e_parts", "ecorr", "mos", "vibs",
            "tddft", "nmr", "thermo", "charges", "errors",
        )
    }
    sections: list[tuple[int, str, str]] = []
    final_energy: str | None = None
    imaginary_count = 0
    n_cycles = 0
    status = "In Progress"
    last_mo_line = -100
    last_tddft_line = -100

    for line_no, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s:
            continue
        sl = s.lower()

        # 1. Optimization / Stage / IRC cycles
        m_cyc = re.search(
            r"(?:GEOMETRY\s+OPTIMIZATION\s+CYCLE|Geometry\s+optimization\s+cycle|"
            r"^Step\s+number|^Cycle\s+|^===\s*Stage\s+|^Stage\s+)\s*(\d+)",
            s,
            re.IGNORECASE,
        )
        if m_cyc and len(s) < 90 and not re.search(r"(?:RMS|MAX|tolerance)", s, re.IGNORECASE):
            n_cycles += 1
            sections.append((line_no, f"Step {m_cyc.group(1)}", "cycle"))
            continue

        # 2. Energy components / decomposition
        if (
            re.search(r"^(?:TOTAL\s+SCF\s+ENERGY|SCF\s+ENERGY\s+COMPONENTS|ENERGY\s+COMPONENTS|Energy\s+Decomposition)\b", s, re.IGNORECASE)
            or re.search(r"(?:nuclear\s+repulsion\s+energy\s*[=:]|^\s*KE\s*=\s*[+-]?\d|COUPLING\s+ENERGY|E\(EPC\))", s, re.IGNORECASE)
        ):
            sections.append((line_no, "Energy Components", "e_parts"))
            quick_jumps["e_parts"] = line_no
            continue

        # 3. Post-HF Correlation Energy
        m_corr = re.search(
            r"(?:RI-?MP2\s+CORRELATION\s+ENERGY|MP2\s+CORRELATION\s+ENERGY|Final\s+correlation\s+energy|"
            r"(?:DLPNO-)?CCSD(?:\(T\))?\s+correlation\s+energy|Triples\s+Correction\s*\(T\)|"
            r"E\(CORR\)|DE\(Corr\)|EUMP2|E\(MP2\)|E\(CCSD\))\s*[:=]?\s*([+-]?\d+\.\d+(?:[EeDd][+-]?\d+)?)",
            s,
            re.IGNORECASE,
        )
        if m_corr:
            sections.append((line_no, f"Corr E = {m_corr.group(1)}", "ecorr"))
            quick_jumps["ecorr"] = line_no
            continue

        # 4. Molecular / Nuclear Orbitals
        if (
            re.search(
                r"^(?:ORBITAL\s+ENERGIES|MO\s+ENERGIES|Orbital\s+Energies|EIGENVALUES|"
                r"SPECIES:\s*\S+|Population\s+analysis\s+using\s+the\s+SCF\s+Density)",
                s,
                re.IGNORECASE,
            )
            or (re.search(r"Alpha\s+occ\.\s+eigenvalues", s, re.IGNORECASE) and line_no - last_mo_line > 25)
        ):
            last_mo_line = line_no
            lbl = s[:36] if s.upper().startswith("SPECIES:") else "Orbitals (MO)"
            sections.append((line_no, lbl, "mos"))
            quick_jumps["mos"] = line_no
            continue

        # 5. Final / Total Energy
        m_e = re.search(
            r"(?:FINAL\s+SINGLE\s+POINT\s+ENERGY|MP2\s+TOTAL\s+ENERGY|FINAL\s+CCSD(?:\(T\))?\s+ENERGY|"
            r"converged\s+SCF\s+energy|TOTAL\s+ENERGY|Total\s+Energy|SCF\s+Done:\s*E\([^)]+\)\s*=|"
            r"E\(TOTAL\)|E\(NEO\)|E\(HF\)|E\(DFT\)|E\(CCSD(?:\(T\))?\))\s*[:=]?\s*([+-]?\d+\.\d+)",
            s,
            re.IGNORECASE,
        )
        if m_e:
            val = m_e.group(1)
            is_final = any(k in s.upper() for k in ("FINAL", "SCF DONE", "MP2 TOTAL", "TOTAL ENERGY", "CONVERGED SCF ENERGY", "E(TOTAL)", "E(NEO)"))
            if is_final or len(sections) < 40:
                sections.append((line_no, f"E = {val}", "final_e"))
            if is_final or final_energy is None:
                final_energy = val
                quick_jumps["final_e"] = line_no
            continue

        # 6. Vibrational Frequencies & Imaginary Modes
        if "***imaginary mode***" in sl:
            imaginary_count += 1
            sections.append((line_no, f"IMAGINARY: {s[:36]}", "imag"))
            if quick_jumps["vibs"] is None:
                quick_jumps["vibs"] = line_no
            continue
        if s.startswith("Frequencies --"):
            vals = [float(x) for x in s.split()[2:] if re.match(r"^-?\d+(\.\d+)?$", x)]
            neg = [v for v in vals if v < 0]
            if neg:
                imaginary_count += len(neg)
                sections.append((line_no, f"IMAGINARY: {neg[0]:.1f} cm-1", "imag"))
            if quick_jumps["vibs"] is None:
                quick_jumps["vibs"] = line_no
            continue
        if re.search(r"^(?:VIBRATIONAL\s+FREQUENCIES|Harmonic\s+frequencies|NORMAL\s+MODES|IR\s+SPECTRUM|Freq\s+\[cm\^-1\]|Frequencies\s+\(cm-1\):)", s, re.IGNORECASE):
            lbl = "IR Spectrum" if s.upper().startswith("IR") else "Frequencies"
            sections.append((line_no, lbl, "vibs"))
            if quick_jumps["vibs"] is None:
                quick_jumps["vibs"] = line_no
            if s.startswith("Freq [cm^-1]"):
                for tok in s.split()[2:]:
                    try:
                        if float(tok) < -1.0:
                            imaginary_count += 1
                    except ValueError:
                        pass
            continue

        # 7. TD-DFT / Excited States
        if (
            re.search(r"^(?:ABSORPTION\s+SPECTRUM|TD-DFT\s+EXCITED\s+STATES|TDDFT\s+EXCITED\s+STATES)", s, re.IGNORECASE)
            or (re.match(r"^Excited\s+State\s+\d+\s*:", s, re.IGNORECASE) and line_no - last_tddft_line > 25)
        ):
            last_tddft_line = line_no
            sections.append((line_no, "Excited States (TD-DFT)", "tddft"))
            if quick_jumps["tddft"] is None:
                quick_jumps["tddft"] = line_no
            continue

        # 8. NMR Shieldings
        if re.search(r"(?:CHEMICAL\s+SHIELDING\s+SUMMARY|SCF\s+GIAO\s+Magnetic\s+shielding\s+tensor)", s, re.IGNORECASE):
            sections.append((line_no, "NMR Shieldings", "nmr"))
            quick_jumps["nmr"] = line_no
            continue

        # 9. Thermochemistry
        if re.search(r"(?:THERMOCHEMISTRY\s+AT|Final\s+Gibbs\s+free\s+energy|Sum\s+of\s+electronic\s+and\s+thermal\s+Free\s+Energies=)", s, re.IGNORECASE):
            sections.append((line_no, "Thermochemistry (ZPE/H/G)", "thermo"))
            quick_jumps["thermo"] = line_no
            continue

        # 10. Charges & Dipole
        if re.search(r"(?:MULLIKEN\s+ATOMIC\s+CHARGES|LOEWDIN\s+ATOMIC\s+CHARGES|\[CHELPG\]|Mulliken\s+charges:|DIPOLE\s+MOMENT|Dipole\s+moment\s*\()", s, re.IGNORECASE):
            lbl = "Dipole Moment" if "dipole" in sl else "Atomic Charges"
            sections.append((line_no, lbl, "charges"))
            if quick_jumps["charges"] is None:
                quick_jumps["charges"] = line_no
            continue

        # 11. Convergence & Termination
        if "the optimization has converged" in sl or "optimization completed" in sl or "geometry optimization converged" in sl:
            status = "Converged"
            sections.append((line_no, "Optimization Converged", "ok"))
            continue
        if "orca terminated normally" in sl or "normal termination" in sl or "end of lowdin" in sl:
            if status != "Error":
                status = "Normal" if status == "In Progress" else status
            sections.append((line_no, "Normal Termination", "ok"))
            continue
        if "scf converged" in sl and len(s) < 70:
            sections.append((line_no, "SCF Converged", "ok"))
            continue

        # 12. Errors & Convergence Failures
        if any(benign in sl for benign in ("startup error", "diis error", "||err||", "tolerr", "grad/error", "cause some error")):
            continue
        if re.search(r"\b(?:error\s+termination|aborting\s+the\s+run|scf\s+not\s+converged|failed\s+to\s+converge|fatal\s+error)\b", sl) and len(s) < 100:
            status = "Error"
            sections.append((line_no, f"ERROR: {s[:38]}", "errors"))
            if quick_jumps["errors"] is None:
                quick_jumps["errors"] = line_no

    return {
        "program": program,
        "status": status,
        "final_energy": final_energy,
        "imaginary_count": imaginary_count,
        "n_cycles": n_cycles,
        "quick_jumps": quick_jumps,
        "sections": sections,
    }


def find_sibling_qm_files(file_path: Path | None) -> list[Path]:
    """Find related QM input/output/property/structure files in the same folder."""
    if file_path is None or not file_path.parent.is_dir():
        return []
    name = file_path.name
    stem = file_path.stem
    for suffix in ("_property.txt", "_trj.xyz", ".molden.input", ".e-.molden", ".E-.molden"):
        if name.endswith(suffix):
            stem = name[: -len(suffix)]
            break
    candidates: list[Path] = []
    exts = (
        ".inp", ".gjf", ".com", ".lowdin", ".py",
        ".xyz", ".out", ".log", ".engrad", ".opt", ".molden", ".fchk",
    )
    for ext in exts:
        p = file_path.parent / f"{stem}{ext}"
        if p.is_file() and p != file_path and p not in candidates:
            candidates.append(p)
    for extra in (f"{stem}_property.txt", f"{stem}_trj.xyz", f"{stem}.molden.input"):
        p = file_path.parent / extra
        if p.is_file() and p != file_path and p not in candidates:
            candidates.append(p)
    return candidates[:8]


class QMNavigatorPane(QWidget):
    """Left sidebar for rapid navigation of QM outputs (openLOWDIN, ORCA, PySCF/newBRORSEN, Gaussian)."""

    jump_requested = pyqtSignal(int)
    open_sibling_requested = pyqtSignal(str)
    open_agymolden_requested = pyqtSignal()
    summary_requested = pyqtSignal()
    extract_xyz_requested = pyqtSignal()

    _QUICK_BUTTONS = (
        ("final_e", "Final E", "Jump to Final Total Energy"),
        ("e_parts", "E-Parts", "Jump to Energy Components"),
        ("ecorr", "E-Corr", "Jump to MP2 / CCSD(T) Correlation Energy"),
        ("mos", "MOs", "Jump to Molecular / Nuclear Orbitals"),
        ("vibs", "Vibs", "Jump to Vibrational Frequencies / IR"),
        ("tddft", "TD-DFT", "Jump to Excited States"),
        ("nmr", "NMR", "Jump to NMR Chemical Shieldings"),
        ("thermo", "Thermo", "Jump to Thermochemistry (ZPE / H / G)"),
        ("charges", "Charges", "Jump to Atomic Charges / Dipole"),
        ("errors", "Errors", "Jump to Errors / Failures"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(210)
        self.setMaximumWidth(290)
        self._quick_targets: dict[str, int | None] = {}
        self._all_sections: list[tuple[int, str, str]] = []
        self._is_light = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(6)

        self.header_label = QLabel("QM Output Navigator")
        self.header_label.setWordWrap(True)
        lay.addWidget(self.header_label)

        self.metrics_label = QLabel("")
        self.metrics_label.setWordWrap(True)
        lay.addWidget(self.metrics_label)

        grid = QGridLayout()
        grid.setSpacing(3)
        self._jump_buttons: dict[str, QPushButton] = {}
        for idx, (key, label, tip) in enumerate(self._QUICK_BUTTONS):
            btn = QPushButton(label, self)
            btn.setEnabled(False)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, k=key: self._on_quick_jump(k))
            self._jump_buttons[key] = btn
            grid.addWidget(btn, idx // 2, idx % 2)
        lay.addLayout(grid)

        act_row = QHBoxLayout()
        act_row.setSpacing(4)
        self.btn_3d = QPushButton("3D Molden", self)
        self.btn_3d.setToolTip("Open in AgyMolden")
        self.btn_3d.clicked.connect(self.open_agymolden_requested.emit)
        self.btn_summary = QPushButton("Summary", self)
        self.btn_summary.setToolTip("Output Summary & LaTeX Table")
        self.btn_summary.clicked.connect(self.summary_requested.emit)
        self.btn_xyz = QPushButton("XYZ", self)
        self.btn_xyz.setToolTip("Extract Final Geometry (.xyz)")
        self.btn_xyz.clicked.connect(self.extract_xyz_requested.emit)
        for b in (self.btn_3d, self.btn_summary, self.btn_xyz):
            act_row.addWidget(b)
        lay.addLayout(act_row)

        self.sibling_label = QLabel("Job Files:")
        self.sibling_label.hide()
        lay.addWidget(self.sibling_label)

        self._sibling_widget = QWidget(self)
        self._sibling_layout = QHBoxLayout(self._sibling_widget)
        self._sibling_layout.setContentsMargins(0, 0, 0, 0)
        self._sibling_layout.setSpacing(3)
        self._sibling_widget.hide()
        lay.addWidget(self._sibling_widget)

        self.filter_input = QLineEdit(self)
        self.filter_input.setPlaceholderText("Filter sections (e.g. Step, E, MO, ERROR)...")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self.filter_sections)
        lay.addWidget(self.filter_input)

        self.section_list = QListWidget(self)
        self.section_list.itemClicked.connect(self._on_item_clicked)
        lay.addWidget(self.section_list, 1)

        self.apply_theme(None, light=False)

    def load_text(self, text: str, file_path: Path | None = None) -> dict:
        ext = file_path.suffix if file_path else ""
        info = index_qm_output(text, ext=ext)
        prog = info["program"] or "QM Log"
        status = info["status"]
        self.header_label.setText(f"<b>{prog}</b>  ·  {status}")

        parts: list[str] = []
        if info["final_energy"]:
            parts.append(f"E = {info['final_energy']} Eh")
        if info["n_cycles"]:
            parts.append(f"{info['n_cycles']} step(s)")
        if info["imaginary_count"]:
            parts.append(f"{info['imaginary_count']} imag")
        self.metrics_label.setText(" | ".join(parts) if parts else "No energy/cycles indexed yet")

        self._quick_targets = info["quick_jumps"]
        for key, _lbl, base_tip in self._QUICK_BUTTONS:
            btn = self._jump_buttons[key]
            ln = self._quick_targets.get(key)
            btn.setEnabled(ln is not None)
            btn.setToolTip(f"{base_tip} (Line {ln})" if ln is not None else f"{base_tip} (Not found)")

        self._all_sections = info["sections"]
        self.filter_sections(self.filter_input.text())
        self._refresh_siblings(file_path)
        return info

    def _refresh_siblings(self, file_path: Path | None) -> None:
        while self._sibling_layout.count():
            item = self._sibling_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        sibs = find_sibling_qm_files(file_path)
        if not sibs:
            self.sibling_label.hide()
            self._sibling_widget.hide()
            return
        self.sibling_label.show()
        self._sibling_widget.show()
        for p in sibs[:4]:
            tag = p.suffix or p.name
            if p.name.endswith("_property.txt"):
                tag = "_prop"
            elif p.name.endswith("_trj.xyz"):
                tag = "_trj"
            btn = QPushButton(tag, self)
            btn.setToolTip(f"Open {p.name}")
            btn.clicked.connect(lambda _c=False, fp=str(p): self.open_sibling_requested.emit(fp))
            self._sibling_layout.addWidget(btn)
        self._sibling_layout.addStretch(1)

    def filter_sections(self, query: str) -> None:
        q = query.strip().lower()
        self.section_list.clear()
        err_color = QColor("#cf222e" if self._is_light else "#ff7b72")
        ok_color = QColor("#116329" if self._is_light else "#3fb950")
        for line_no, label, cat in self._all_sections:
            text = f"{label} (L{line_no})"
            if q and q not in text.lower():
                continue
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, line_no)
            if cat in ("errors", "imag"):
                item.setForeground(err_color)
            elif cat == "ok":
                item.setForeground(ok_color)
            self.section_list.addItem(item)

    def _on_quick_jump(self, key: str) -> None:
        ln = self._quick_targets.get(key)
        if ln is not None:
            self.jump_requested.emit(ln)

    def _on_item_clicked(self, item: QListWidgetItem) -> None:
        ln = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(ln, int):
            self.jump_requested.emit(ln)

    def apply_theme(self, theme: dict | None = None, light: bool = False) -> None:
        self._is_light = light
        if theme is not None:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                theme["bg"], theme["fg"], theme["gutter_bg"], theme["gutter_fg"],
                theme["line_hl"], theme["sel_bg"], theme["gutter_active"],
            )
        elif light:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                "#ffffff", "#1f2328", "#f6f8fa", "#57606a", "#eef1f4", "#ddf4ff", "#0969da",
            )
        else:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                "#1e1e2e", "#cdd6f4", "#181825", "#6c7086", "#2a2b3d", "#45475a", "#f5c2e7",
            )
        self.setStyleSheet(
            f"QWidget {{ background-color: {g_bg}; color: {fg}; }}"
            f"QLabel {{ color: {fg}; background: transparent; font-size: 11px; }}"
            f"QLineEdit {{ background-color: {bg}; color: {fg}; border: 1px solid {sel}; border-radius: 3px; padding: 3px 5px; font-size: 11px; }}"
            f"QListWidget {{ background-color: {bg}; color: {fg}; border: 1px solid {l_hl}; font-size: 11px; }}"
            f"QListWidget::item:selected {{ background-color: {sel}; color: {fg}; }}"
            f"QPushButton {{ background-color: {l_hl}; color: {fg}; border: 1px solid {sel}; border-radius: 3px; padding: 2px 5px; font-size: 11px; }}"
            f"QPushButton:hover {{ background-color: {sel}; border-color: {acc}; }}"
            f"QPushButton:disabled {{ color: {g_fg}; background-color: {g_bg}; border-color: {l_hl}; }}"
        )
        if self._all_sections:
            self.filter_sections(self.filter_input.text())
