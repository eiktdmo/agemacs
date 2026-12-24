"""Quantum Chemistry Output Navigator sidebar for AgyEditor (agemacs).

Supports ORCA, Gaussian, openLOWDIN (APMO), PySCF (including newBRORSEN),
with:
- Auto-detected engine, job type (SP / Opt / OptTS / IRC / Scan / + Freq), and stationary-point verdict
- Optimization / TS Steps explorer (Step #, Energy, dE kcal/mol, Convergence ratio, Step Geom/Conv/3D)
- Exploration-ended marker and separated Final Results summary (E_elec, ZPE, H, G, lowest/imag freqs)
- 1-click Quick-Jump pills, filterable section list, and sibling companion file chips
- Direct 3D Open in AgyMolden (full output or selected step geometry), Summary Table, and Extract Final XYZ
"""

from __future__ import annotations

import re
from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)


_ATOMIC_NUM_MAP = {
    1: "H", 2: "He", 3: "Li", 4: "Be", 5: "B", 6: "C", 7: "N", 8: "O", 9: "F", 10: "Ne",
    11: "Na", 12: "Mg", 13: "Al", 14: "Si", 15: "P", 16: "S", 17: "Cl", 18: "Ar",
    19: "K", 20: "Ca", 21: "Sc", 22: "Ti", 23: "V", 24: "Cr", 25: "Mn", 26: "Fe",
    27: "Co", 28: "Ni", 29: "Cu", 30: "Zn", 31: "Ga", 32: "Ge", 33: "As", 34: "Se",
    35: "Br", 36: "Kr", 37: "Rb", 38: "Sr", 39: "Y", 40: "Zr", 41: "Nb", 42: "Mo",
    43: "Tc", 44: "Ru", 45: "Rh", 46: "Pd", 47: "Ag", 48: "Cd", 49: "In", 50: "Sn",
    51: "Sb", 52: "Te", 53: "I", 54: "Xe", 55: "Cs", 56: "Ba", 57: "La", 58: "Ce",
    59: "Pr", 60: "Nd", 61: "Pm", 62: "Sm", 63: "Eu", 64: "Gd", 65: "Tb", 66: "Dy",
    67: "Ho", 68: "Er", 69: "Tm", 70: "Yb", 71: "Lu", 72: "Hf", 73: "Ta", 74: "W",
    75: "Re", 76: "Os", 77: "Ir", 78: "Pt", 79: "Au", 80: "Hg", 81: "Tl", 82: "Pb",
    83: "Bi",
}

_EH_TO_KCAL = 627.5094740631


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

    if "PSI4: AN OPEN-SOURCE" in up or re.search(r"\bPSI4\b", head, re.IGNORECASE):
        return "Psi4"

    if "WELCOME TO Q-CHEM" in up or "Q-CHEM, VERSION" in up:
        return "Q-Chem"

    return None


def _extract_frontier_and_dipole(text: str) -> dict:
    """Extract Dipole (Debye) and HOMO/LUMO/Gap (eV) from ORCA, Gaussian, or PySCF output."""
    res: dict[str, float | None] = {
        "dipole_debye": None,
        "homo_ev": None,
        "lumo_ev": None,
        "gap_ev": None,
    }
    m_dip = re.findall(r"Magnitude\s*\(Debye\)\s*:\s*([0-9]+\.[0-9]+)", text, re.IGNORECASE)
    if m_dip:
        try:
            res["dipole_debye"] = float(m_dip[-1])
        except ValueError:
            pass
    else:
        m_g_dip = re.findall(r"Dipole moment\s*\([^)]*Debye\):[\s\S]{0,160}?Tot=\s*([0-9]+\.[0-9]+)", text, re.IGNORECASE)
        if m_g_dip:
            try:
                res["dipole_debye"] = float(m_g_dip[-1])
            except ValueError:
                pass
        else:
            m_py_dip = re.findall(
                r"Dipole moment\(X,\s*Y,\s*Z,\s*Debye\):\s*([+-]?\d+\.\d+),\s*([+-]?\d+\.\d+),\s*([+-]?\d+\.\d+)",
                text,
            )
            if m_py_dip:
                try:
                    dx, dy, dz = (float(x) for x in m_py_dip[-1])
                    res["dipole_debye"] = (dx * dx + dy * dy + dz * dz) ** 0.5
                except ValueError:
                    pass

    m_hl = re.findall(r"HOMO[^\n=]*=\s*([+-]?\d+\.\d+)[^\n]*?LUMO[^\n=]*=\s*([+-]?\d+\.\d+)", text)
    if m_hl:
        try:
            h_val, l_val = float(m_hl[-1][0]), float(m_hl[-1][1])
            scale = 27.211386245988 if abs(h_val) < 3.5 else 1.0
            res["homo_ev"] = h_val * scale
            res["lumo_ev"] = l_val * scale
        except ValueError:
            pass
    else:
        # ORCA ORBITAL ENERGIES table (use last block)
        orb_idx = text.rfind("ORBITAL ENERGIES")
        if orb_idx != -1:
            block = text[orb_idx : orb_idx + 12000]
            last_occ: float | None = None
            first_virt: float | None = None
            for ln in block.splitlines():
                m_row = re.match(r"^\s*\d+\s+([0-9.]+)\s+([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)", ln)
                if m_row:
                    occ = float(m_row.group(1))
                    e_ev = float(m_row.group(3))
                    if occ > 0.0:
                        last_occ = e_ev
                    elif first_virt is None:
                        first_virt = e_ev
                        break
            if last_occ is not None and first_virt is not None:
                res["homo_ev"] = last_occ
                res["lumo_ev"] = first_virt
        else:
            # Gaussian Alpha occ. / virt. eigenvalues (in Hartree)
            occ_m = re.findall(r"Alpha\s+occ\.\s+eigenvalues\s+--\s+([-\d.\s]+)", text)
            virt_m = re.findall(r"Alpha\s+virt\.\s+eigenvalues\s+--\s+([-\d.\s]+)", text)
            if occ_m and virt_m:
                try:
                    occ_vals = [float(x) for x in occ_m[-1].split()]
                    virt_vals = [float(x) for x in virt_m[-1].split()]
                    if occ_vals and virt_vals:
                        res["homo_ev"] = occ_vals[-1] * 27.211386245988
                        res["lumo_ev"] = virt_vals[0] * 27.211386245988
                except ValueError:
                    pass

    if res["homo_ev"] is not None and res["lumo_ev"] is not None:
        res["gap_ev"] = res["lumo_ev"] - res["homo_ev"]
    return res


def extract_lcao_map(text: str) -> tuple[int | None, dict[tuple[str, int], int]]:
    """Locate the last LCAO (MO coefficients) block and map (spin, mo_index) -> 1-based line."""
    lines = text.splitlines()
    hdr_rx = re.compile(
        r"^(?:MOLECULAR\s+ORBITALS|(?:Alpha\s+|Beta\s+)?Molecular\s+Orbital\s+Coefficients:|EIGENVECTORS)\s*$",
        re.IGNORECASE,
    )
    stop_rx = re.compile(
        r"^(?:MULLIKEN|LOEWDIN|Density\s+Matrix|Condensed\s+to\s+atoms|Population\s+analysis|"
        r"VIBRATIONAL|THERMOCHEMISTRY|ORCA\s+TERMINATED|Normal\s+termination|Electronic\s+spatial)",
        re.IGNORECASE,
    )
    header_line: int | None = None
    for idx in range(len(lines), 0, -1):
        if hdr_rx.match(lines[idx - 1].strip()):
            header_line = idx
            break
    if header_line is None:
        return None, {}

    lcao_map: dict[tuple[str, int], int] = {}
    spin = ""
    for line_no in range(header_line, len(lines) + 1):
        s = lines[line_no - 1].strip()
        if not s:
            continue
        if line_no > header_line and stop_rx.match(s):
            break
        up = s.upper()
        if "SPIN UP" in up or "ALPHA MOLECULAR ORBITAL COEFFICIENTS" in up:
            spin = "α"
            continue
        if "SPIN DOWN" in up or "BETA MOLECULAR ORBITAL COEFFICIENTS" in up:
            spin = "β"
            continue
        # MO column header line: 1..10 whitespace-separated integers (e.g. "0  1  2  3  4  5")
        toks = s.split()
        if 1 <= len(toks) <= 10 and all(t.isdigit() for t in toks):
            for t in toks:
                mo_i = int(t)
                lcao_map.setdefault((spin, mo_i), line_no)
                lcao_map.setdefault(("", mo_i), line_no)
    return header_line, lcao_map


def extract_orbitals(text: str) -> list[dict]:
    """Extract the last MO energy table (ORCA or Gaussian) with exact 1-based line numbers and HOMO/LUMO tags."""
    lines = text.splitlines()
    orbs: list[dict] = []

    # 1. ORCA ORBITAL ENERGIES (use last occurrence)
    orca_starts = [i for i, ln in enumerate(lines, start=1) if "ORBITAL ENERGIES" in ln]
    if orca_starts:
        start = orca_starts[-1]
        spin = ""
        for line_no in range(start + 1, len(lines) + 1):
            s = lines[line_no - 1].strip()
            if not s:
                if orbs:
                    # Blank line may separate SPIN UP / SPIN DOWN
                    continue
                continue
            up = s.upper()
            if "SPIN UP" in up:
                spin = "α"
                continue
            if "SPIN DOWN" in up:
                spin = "β"
                continue
            m_row = re.match(r"^\s*(\d+)\s+([0-9.]+)\s+([+-]?\d+\.\d+)\s+([+-]?\d+\.\d+)", s)
            if m_row:
                orbs.append({
                    "index": int(m_row.group(1)),
                    "spin": spin,
                    "occ": float(m_row.group(2)),
                    "e_eh": float(m_row.group(3)),
                    "e_ev": float(m_row.group(4)),
                    "tag": "",
                    "line": line_no,
                })
            elif orbs and (s.startswith("---") or "NO." in up or "OCC" in up):
                continue
            elif orbs:
                break
    else:
        # 2. Gaussian Alpha/Beta occ./virt. eigenvalues (last population block)
        pop_starts = [i for i, ln in enumerate(lines, start=1) if "Alpha  occ. eigenvalues --" in ln]
        if pop_starts:
            # Find start of the last contiguous block
            blk_start = pop_starts[-1]
            for i in range(len(pop_starts) - 2, -1, -1):
                if pop_starts[i + 1] - pop_starts[i] <= 4:
                    blk_start = pop_starts[i]
                else:
                    break
            idx_a = 0
            idx_b = 0
            for line_no in range(blk_start, len(lines) + 1):
                s = lines[line_no - 1].strip()
                m_g = re.match(r"^(Alpha|Beta)\s+(occ|virt)\.\s+eigenvalues\s+--\s+([-\d.\s]+)$", s)
                if not m_g:
                    if orbs:
                        break
                    continue
                sp = "α" if m_g.group(1) == "Alpha" else "β"
                is_occ = m_g.group(2) == "occ"
                for tok in m_g.group(3).split():
                    try:
                        eh = float(tok)
                    except ValueError:
                        continue
                    if sp == "α":
                        idx_a += 1
                        mo_idx = idx_a
                    else:
                        idx_b += 1
                        mo_idx = idx_b
                    orbs.append({
                        "index": mo_idx,
                        "spin": sp,
                        "occ": 1.0 if is_occ else 0.0,
                        "e_eh": eh,
                        "e_ev": eh * 27.211386245988,
                        "tag": "",
                        "line": line_no,
                    })

    # Tag HOMO & LUMO per spin channel and attach LCAO block line
    _lcao_hdr, lcao_map = extract_lcao_map(text)
    for o in orbs:
        o["lcao_line"] = lcao_map.get((o["spin"], o["index"])) or lcao_map.get(("", o["index"])) or _lcao_hdr

    for sp in ({o["spin"] for o in orbs} or {""}):
        chan = [o for o in orbs if o["spin"] == sp]
        occ_list = [o for o in chan if o["occ"] > 0.0]
        virt_list = [o for o in chan if o["occ"] <= 0.0]
        if occ_list:
            occ_list[-1]["tag"] = "HOMO"
        if virt_list:
            virt_list[0]["tag"] = "LUMO"
    return orbs


def extract_vibrations(text: str) -> list[dict]:
    """Extract vibrational modes (frequency in cm-1, optional IR intensity, line) from the last frequency block."""
    lines = text.splitlines()
    vibs: list[dict] = []

    # 1. ORCA VIBRATIONAL FREQUENCIES + IR SPECTRUM
    orca_starts = [i for i, ln in enumerate(lines, start=1) if re.match(r"^\s*VIBRATIONAL\s+FREQUENCIES\b", ln, re.IGNORECASE)]
    if orca_starts:
        ir_map: dict[int, float] = {}
        ir_starts = [i for i, ln in enumerate(lines, start=1) if re.match(r"^\s*IR\s+SPECTRUM\b", ln, re.IGNORECASE)]
        if ir_starts:
            for ln in lines[ir_starts[-1] :]:
                st = ln.strip()
                m_ir = re.match(r"^(\d+):\s+[-\d.]+\s+[-\d.eE+]+\s+([-\d.]+)", st)
                if m_ir:
                    try:
                        ir_map[int(m_ir.group(1))] = float(m_ir.group(2))
                    except ValueError:
                        pass
                elif ir_map and not st:
                    break
        for line_no in range(orca_starts[-1] + 1, len(lines) + 1):
            st = lines[line_no - 1].strip()
            m_f = re.match(r"^(\d+):\s+([-\d.]+)\s+cm\*\*-1", st)
            if m_f:
                mode = int(m_f.group(1))
                freq = float(m_f.group(2))
                if abs(freq) <= 1e-3:
                    continue
                vibs.append({
                    "mode": mode,
                    "freq": freq,
                    "ir": ir_map.get(mode),
                    "is_imag": freq < -1.0,
                    "line": line_no,
                })
            elif vibs and ("NORMAL MODES" in st.upper() or "IR SPECTRUM" in st.upper() or "THERMOCHEMISTRY" in st.upper()):
                break
        return vibs

    # 2. Gaussian Harmonic frequencies
    g_starts = [i for i, ln in enumerate(lines, start=1) if "Harmonic frequencies" in ln]
    start_ln = g_starts[-1] if g_starts else 1
    pending: list[dict] = []
    mode_counter = 0
    for line_no in range(start_ln, len(lines) + 1):
        st = lines[line_no - 1].strip()
        if st.startswith("Frequencies --"):
            pending = []
            for tok in st.split()[2:]:
                try:
                    fv = float(tok)
                except ValueError:
                    continue
                mode_counter += 1
                entry = {"mode": mode_counter, "freq": fv, "ir": None, "is_imag": fv < -1.0, "line": line_no}
                vibs.append(entry)
                pending.append(entry)
        elif st.startswith("IR Inten    --") and pending:
            vals = st.split()[3:]
            for entry, tok in zip(pending, vals):
                try:
                    entry["ir"] = float(tok)
                except ValueError:
                    pass
            pending = []
        elif vibs and ("Thermochemistry" in st or "Normal termination" in st):
            break
    if vibs:
        return vibs

    # 3. PySCF / newBRORSEN Freq [cm^-1]
    for line_no, raw in enumerate(lines, start=1):
        st = raw.strip()
        if st.startswith("Freq [cm^-1]"):
            for tok in st.split()[2:]:
                try:
                    fv = float(tok)
                except ValueError:
                    continue
                mode_counter += 1
                vibs.append({"mode": mode_counter, "freq": fv, "ir": None, "is_imag": fv < -1.0, "line": line_no})
    return vibs


_DOCTOR_RULES = (
    (
        r"(?:SCF NOT CONVERGED|SCF convergence was not achieved|Convergence failure in the SCF)",
        "SCF Convergence Failure",
        "fatal",
        "SCF failed to converge",
        "Use second-order SCF (AutoTRAH / SOSCF), increase MaxIter, or add level shifting.",
        ["! AutoTRAH", "! SlowConv", "%scf MaxIter 250 Shift 0.2 end"],
    ),
    (
        r"(?:GEOMETRY OPTIMIZATION CYCLE LIMIT EXCEEDED|Maximum number of steps reached|Optimization stopped)",
        "Geometry Optimization Stalled",
        "warning",
        "Optimization hit step limit before converging",
        "Restart from the last geometry with more MaxCycles or a tighter trust radius.",
        ["%geom MaxIter 200 end", "%geom Trust 0.1 end"],
    ),
    (
        r"(?:\*\*\* OPTIMIZATION FAILED \*\*\*|Linear angle in internal coordinates|Internal coordinate error)",
        "Internal Coordinate Singularity",
        "fatal",
        "Internal coordinate singularity (near-180° angle)",
        "Switch optimization coordinates to Cartesian.",
        ["! COPT", "%geom Coordsys Cartesian end"],
    ),
    (
        r"(?:Basis set linear dependency|Smallest eigenvalue of overlap matrix)",
        "Basis Set Linear Dependency",
        "fatal",
        "Near linear dependency in overlap matrix",
        "Drop overly diffuse functions or tighten TolLinDep.",
        ["%scf TolLinDep 1e-6 end"],
    ),
    (
        r"(?:OUT OF MEMORY|Insufficient memory|Allocation failed|bad_alloc)",
        "Memory Exhaustion",
        "fatal",
        "Process ran out of RAM",
        "Adjust %maxcore, reduce %pal nprocs, or enable RIJCOSX.",
        ["%maxcore 4000", "! RIJCOSX"],
    ),
    (
        r"(?:Disk quota exceeded|No space left on device|Write error on file)",
        "Disk Scratch Full",
        "fatal",
        "Scratch disk storage exhausted",
        "Enable direct SCF integrals or free scratch disk space.",
        ["! Direct", "%scf SCFMode Direct end"],
    ),
    (
        r"(?:Charge and multiplicity are not compatible|Incompatible charge and multiplicity)",
        "Spin Multiplicity Mismatch",
        "fatal",
        "Charge and spin multiplicity are incompatible",
        "Check electron count vs. multiplicity (even electrons -> 1/3; odd -> 2/4).",
        ["* xyz 0 1", "* xyz 0 2"],
    ),
    (
        r"(?:Convergence failure in DIIS|Newton-Raphson step failed)",
        "DIIS Extrapolation Failure",
        "fatal",
        "DIIS / Newton-Raphson step failed",
        "Enable AutoTRAH or damp/shift orbital iterations.",
        ["! AutoTRAH", "%scf Shift 0.3 end"],
    ),
)


def diagnose_qm_output(text: str, imaginary_count: int = 0) -> list[dict]:
    """Scan QM output for common failures/warnings and return AgyMolden QC Doctor remedies."""
    diags: list[dict] = []
    seen: set[str] = set()
    lines = text.splitlines()
    for pat, r_type, severity, headline, remedy, keywords in _DOCTOR_RULES:
        rx = re.compile(pat, re.IGNORECASE)
        for idx, ln in enumerate(lines, start=1):
            if rx.search(ln):
                if r_type not in seen:
                    seen.add(r_type)
                    diags.append({
                        "type": r_type,
                        "severity": severity,
                        "headline": headline,
                        "remedy": remedy,
                        "keywords": list(keywords),
                        "line": idx,
                    })
                break
    if imaginary_count >= 2:
        diags.append({
            "type": "Higher-Order Saddle Point",
            "severity": "warning",
            "headline": f"Found {imaginary_count} imaginary frequencies (not a true TS/minimum)",
            "remedy": "Distort along the extra imaginary mode in AgyMolden (SmartSlide) and re-optimize.",
            "keywords": ["! OptTS CalcHess"],
            "line": None,
        })
    return diags


def patch_input_with_fix(inp_path: Path, fix_lines: list[str]) -> tuple[bool, str]:
    """Append missing QC Doctor fix lines to *inp_path* before the coordinate block (or at end)."""
    if not inp_path.is_file():
        return False, f"Input file not found: {inp_path}"
    text = inp_path.read_text(encoding="utf-8", errors="replace")
    existing = {ln.strip() for ln in text.splitlines()}
    to_add = [ln.strip() for ln in fix_lines if ln.strip() and ln.strip() not in existing]
    if not to_add:
        return False, "Fix lines already present in input file"
    lines = text.splitlines()
    ins_idx = len(lines)
    for idx, ln in enumerate(lines):
        if ln.strip().startswith("*"):
            ins_idx = idx
            break
    new_lines = lines[:ins_idx] + to_add + lines[ins_idx:]
    inp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    return True, f"Patched {inp_path.name} with {len(to_add)} line(s)"


def _detect_job_type(text: str, n_steps: int, has_freq: bool) -> str:
    """Infer QM calculation type (SP, Opt, OptTS, IRC, Scan, + Freq)."""
    low = text[:16000].lower()
    up = text.upper()
    if (
        re.search(r"\b(?:optts|qst2|qst3)\b", low)
        or re.search(r"\bopt\s*=\s*\(?ts\b", low)
        or "ts optimization" in low
        or "transition state optimization" in low
        or "saddle point" in low
    ):
        base = "OptTS"
    elif "irc calculation" in low or "irc=" in low or re.search(r"^\s*#.*\birc\b", low, re.MULTILINE):
        base = "IRC"
    elif "relaxed surface scan" in low or "modredundant" in low:
        base = "Scan"
    elif n_steps > 0 or "GEOMETRY OPTIMIZATION" in up or "OPTIMIZATION STEP" in up:
        base = "Opt"
    elif has_freq:
        return "Freq"
    else:
        return "SP"
    if has_freq and base in ("Opt", "OptTS", "Scan"):
        return f"{base} + Freq"
    return base


def extract_geometry_at_line(text: str, geom_line: int) -> str | None:
    """Extract Cartesian coordinates starting at 1-based geom_line into an XYZ string."""
    if geom_line < 1:
        return None
    lines = text.splitlines()
    if geom_line > len(lines):
        return None
    header = lines[geom_line - 1]
    atoms: list[tuple[str, float, float, float]] = []

    if "CARTESIAN COORDINATES (ANGSTROEM)" in header or "ATOMIC COORDINATES" in header.upper():
        for ln in lines[geom_line + 1 :]:
            st = ln.strip()
            if not st or st.startswith("---"):
                if atoms or not st:
                    break
                continue
            parts = st.split()
            if len(parts) >= 4:
                try:
                    atoms.append((parts[0], float(parts[1]), float(parts[2]), float(parts[3])))
                except ValueError:
                    break
            elif atoms:
                break
    elif "Standard orientation:" in header or "Input orientation:" in header:
        for ln in lines[geom_line + 4 :]:
            st = ln.strip()
            if not st or st.startswith("---"):
                if atoms:
                    break
                continue
            parts = st.split()
            if len(parts) >= 6:
                try:
                    znum = int(parts[1])
                    el = _ATOMIC_NUM_MAP.get(znum, f"X{znum}")
                    atoms.append((el, float(parts[3]), float(parts[4]), float(parts[5])))
                except ValueError:
                    break
            elif atoms:
                break

    if not atoms:
        return None
    body = "\n".join(f"{el:<3s} {x:12.6f} {y:12.6f} {z:12.6f}" for el, x, y, z in atoms)
    return f"{len(atoms)}\nGeometry at line {geom_line}\n{body}\n"


def index_qm_output(text: str, ext: str = "") -> dict:
    """Scan a QM output/log in a single pass and return steps, final results, verdict, and section index."""
    program = detect_qm_program(text, ext)
    lines = text.splitlines()
    quick_jumps: dict[str, int | None] = {
        k: None
        for k in (
            "final_e", "e_parts", "ecorr", "mos", "lcao", "vibs",
            "tddft", "nmr", "thermo", "charges", "errors",
        )
    }
    sections: list[tuple[int, str, str]] = []
    steps: list[dict] = []
    cur_step: dict | None = None
    final_energy: str | None = None
    imaginary_count = 0
    imag_freqs: list[float] = []
    all_freqs: list[float] = []
    n_cycles = 0
    status = "In Progress"
    exploration_ended = False
    convergence_line: int | None = None
    last_geom_line: int | None = None
    zpe: str | None = None
    enthalpy: str | None = None
    gibbs: str | None = None
    in_conv_block = False
    last_mo_line = -100
    last_tddft_line = -100

    for line_no, raw in enumerate(lines, start=1):
        s = raw.strip()
        if not s:
            in_conv_block = False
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
            step_num = int(m_cyc.group(1))
            cur_step = {
                "step": step_num,
                "line": line_no,
                "energy": None,
                "delta_e_kcal": None,
                "geom_line": None,
                "conv_line": None,
                "conv_passed": 0,
                "conv_total": 0,
            }
            steps.append(cur_step)
            in_conv_block = False
            sections.append((line_no, f"Step {step_num}", "cycle"))
            continue

        # 1b. Cartesian geometry blocks
        if (
            "CARTESIAN COORDINATES (ANGSTROEM)" in s
            or "Standard orientation:" in s
            or "Input orientation:" in s
            or s.upper().startswith("ATOMIC COORDINATES")
        ):
            last_geom_line = line_no
            if cur_step is not None:
                cur_step["geom_line"] = line_no
            continue

        # 1c. Geometry convergence tables (ORCA & Gaussian)
        if "geometry convergence" in sl or ("Item" in s and "Value" in s and "Threshold" in s and "Converged?" in s):
            in_conv_block = True
            if cur_step is not None and cur_step["conv_line"] is None:
                cur_step["conv_line"] = line_no
            continue
        if in_conv_block and cur_step is not None:
            m_cv = re.search(
                r"(?:Energy change|RMS gradient|MAX gradient|RMS step|MAX step|"
                r"Maximum Force|RMS\s+Force|Maximum Displacement|RMS\s+Displacement)\s+.*\b(YES|NO)\b",
                s,
                re.IGNORECASE,
            )
            if m_cv:
                cur_step["conv_total"] += 1
                if m_cv.group(1).upper() == "YES":
                    cur_step["conv_passed"] += 1
                continue
            if s.startswith("---"):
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
            if cur_step is not None:
                try:
                    cur_step["energy"] = float(val)
                except ValueError:
                    pass
            if is_final or len(sections) < 40:
                sections.append((line_no, f"E = {val}", "final_e"))
            if is_final or final_energy is None:
                final_energy = val
                quick_jumps["final_e"] = line_no
            continue

        # 6. Vibrational Frequencies & Imaginary Modes
        if "***imaginary mode***" in sl:
            imaginary_count += 1
            m_im = re.search(r"^\s*\d+:\s+([-\d.]+)\s+cm\*\*-1", s)
            if m_im:
                try:
                    fval = float(m_im.group(1))
                    imag_freqs.append(fval)
                    all_freqs.append(fval)
                except ValueError:
                    pass
            sections.append((line_no, f"IMAGINARY: {s[:36]}", "imag"))
            if quick_jumps["vibs"] is None:
                quick_jumps["vibs"] = line_no
            continue
        m_ofreq = re.match(r"^\d+:\s+([-\d.]+)\s+cm\*\*-1", s)
        if m_ofreq:
            try:
                fval = float(m_ofreq.group(1))
                if abs(fval) > 1e-3:
                    all_freqs.append(fval)
            except ValueError:
                pass
            continue
        if s.startswith("Frequencies --"):
            vals = [float(x) for x in s.split()[2:] if re.match(r"^-?\d+(\.\d+)?$", x)]
            all_freqs.extend(vals)
            neg = [v for v in vals if v < 0]
            if neg:
                imaginary_count += len(neg)
                imag_freqs.extend(neg)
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
                        fv = float(tok)
                        all_freqs.append(fv)
                        if fv < -1.0:
                            imaginary_count += 1
                            imag_freqs.append(fv)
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
        m_zpe = re.search(r"(?:Zero point energy|Zero-point correction)\s*(?:\.\.\.|=)\s*([-\d.]+)", s)
        if m_zpe:
            zpe = m_zpe.group(1)
        m_h = re.search(r"(?:Total Enthalpy|Sum of electronic and thermal Enthalpies=)\s*(?:\.\.\.|=)?\s*([-\d.]+)", s)
        if m_h:
            enthalpy = m_h.group(1)
        m_g = re.search(r"(?:Final Gibbs free energy|Sum of electronic and thermal Free Energies=)\s*(?:\.\.\.|=)?\s*([-\d.]+)", s)
        if m_g:
            gibbs = m_g.group(1)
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
        if (
            "the optimization has converged" in sl
            or "optimization completed" in sl
            or "geometry optimization converged" in sl
            or "stationary point found" in sl
        ):
            status = "Converged"
            exploration_ended = True
            convergence_line = line_no
            sections.append((line_no, "Optimization Converged", "ok"))
            continue
        if "orca terminated normally" in sl or "normal termination" in sl or "end of lowdin" in sl:
            if status != "Error":
                status = "Normal" if status == "In Progress" else status
            exploration_ended = True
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

    # Compute per-step dE (kcal/mol)
    prev_e: float | None = None
    for st in steps:
        e_val = st["energy"]
        if e_val is not None and prev_e is not None:
            st["delta_e_kcal"] = (e_val - prev_e) * _EH_TO_KCAL
        if e_val is not None:
            prev_e = e_val

    has_freq = quick_jumps["vibs"] is not None or bool(all_freqs) or imaginary_count > 0
    job_type = _detect_job_type(text, len(steps), has_freq)
    lowest_freqs = sorted(all_freqs)[:3] if all_freqs else []

    if status == "Error":
        verdict = "Error / Failed"
    elif not exploration_ended:
        verdict = "In Progress" if not steps else f"Exploring (Step {steps[-1]['step']})"
    elif has_freq:
        if imaginary_count == 0:
            verdict = "Minimum (0 imag)"
        elif imaginary_count == 1:
            im0 = f"{imag_freqs[0]:.1f}" if imag_freqs else "?"
            verdict = f"Transition State (1 imag: {im0} cm-1)"
        else:
            im0 = f"{imag_freqs[0]:.1f}" if imag_freqs else "?"
            verdict = f"Saddle ({imaginary_count} imag: {im0} cm-1)"
    elif convergence_line is not None:
        verdict = "Converged (no Freq)"
    else:
        verdict = "Normal Termination"

    frontier = _extract_frontier_and_dipole(text)
    diagnoses = diagnose_qm_output(text, imaginary_count=imaginary_count)
    orbitals = extract_orbitals(text)
    vibrations = extract_vibrations(text)
    lcao_hdr, _lcao_map = extract_lcao_map(text)
    if lcao_hdr is not None:
        quick_jumps["lcao"] = lcao_hdr
        sections.append((lcao_hdr, "LCAO (MO Coefficients)", "mos"))
        sections.sort(key=lambda it: it[0])

    final_results = {
        "energy": final_energy,
        "energy_line": quick_jumps["final_e"],
        "zpe": zpe,
        "enthalpy": enthalpy,
        "gibbs": gibbs,
        "dipole_debye": frontier["dipole_debye"],
        "homo_ev": frontier["homo_ev"],
        "lumo_ev": frontier["lumo_ev"],
        "gap_ev": frontier["gap_ev"],
        "geom_line": last_geom_line,
        "lcao_line": lcao_hdr,
        "converged_line": convergence_line,
        "freq_line": quick_jumps["vibs"],
        "thermo_line": quick_jumps["thermo"],
        "imag_freqs": imag_freqs,
        "lowest_freqs": lowest_freqs,
    }

    return {
        "program": program,
        "status": status,
        "job_type": job_type,
        "exploration_ended": exploration_ended,
        "convergence_line": convergence_line,
        "verdict": verdict,
        "steps": steps,
        "final_results": final_results,
        "diagnoses": diagnoses,
        "orbitals": orbitals,
        "vibrations": vibrations,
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
    """Left sidebar for smart exploration & analysis of QM outputs (ORCA, Gaussian, openLOWDIN, PySCF/newBRORSEN)."""

    jump_requested = pyqtSignal(int)
    open_sibling_requested = pyqtSignal(str)
    open_agymolden_requested = pyqtSignal()
    open_step_xyz_requested = pyqtSignal(str)
    focus_agymolden_requested = pyqtSignal(dict)
    summary_requested = pyqtSignal()
    extract_xyz_requested = pyqtSignal()

    _QUICK_BUTTONS = (
        ("final_e", "Final E", "Jump to Final Total Energy"),
        ("e_parts", "E-Parts", "Jump to Energy Components"),
        ("ecorr", "E-Corr", "Jump to MP2 / CCSD(T) Correlation Energy"),
        ("mos", "MOs", "Jump to Molecular / Nuclear Orbitals"),
        ("lcao", "LCAO", "Jump to Molecular Orbital Coefficients (LCAO)"),
        ("vibs", "Vibs", "Jump to Vibrational Frequencies / IR"),
        ("tddft", "TD-DFT", "Jump to Excited States"),
        ("nmr", "NMR", "Jump to NMR Chemical Shieldings"),
        ("thermo", "Thermo", "Jump to Thermochemistry (ZPE / H / G)"),
        ("charges", "Charges", "Jump to Atomic Charges / Dipole"),
        ("errors", "Errors", "Jump to Errors / Failures"),
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumWidth(240)
        self.setMaximumWidth(340)
        self._quick_targets: dict[str, int | None] = {}
        self._all_sections: list[tuple[int, str, str]] = []
        self._steps: list[dict] = []
        self._orbitals: list[dict] = []
        self._vibrations: list[dict] = []
        self._final_results: dict = {}
        self._last_text: str = ""
        self._is_light = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(5)

        self.header_label = QLabel("QM Output Navigator")
        self.header_label.setWordWrap(True)
        lay.addWidget(self.header_label)

        self.verdict_label = QLabel("")
        self.verdict_label.setWordWrap(True)
        self.verdict_label.hide()
        lay.addWidget(self.verdict_label)

        self.metrics_label = QLabel("")
        self.metrics_label.setWordWrap(True)
        lay.addWidget(self.metrics_label)

        act_row = QHBoxLayout()
        act_row.setSpacing(3)
        self.btn_final_geom = QPushButton("Final Geom", self)
        self.btn_final_geom.setToolTip("Jump to Final Cartesian Geometry")
        self.btn_final_geom.setEnabled(False)
        self.btn_final_geom.clicked.connect(self._on_final_geom_clicked)
        self.btn_3d = QPushButton("3D", self)
        self.btn_3d.setToolTip("Load calculation in AgyMolden")
        self.btn_3d.clicked.connect(self.open_agymolden_requested.emit)
        self.btn_summary = QPushButton("Summary", self)
        self.btn_summary.setToolTip("Output Summary & LaTeX Table")
        self.btn_summary.clicked.connect(self.summary_requested.emit)
        self.btn_xyz = QPushButton("XYZ", self)
        self.btn_xyz.setToolTip("Extract Final Geometry (.xyz)")
        self.btn_xyz.clicked.connect(self.extract_xyz_requested.emit)
        for b in (self.btn_final_geom, self.btn_summary, self.btn_xyz):
            act_row.addWidget(b)
        self.btn_3d.hide()
        lay.addLayout(act_row)

        self.btn_load_calc = QPushButton("Load Calculation in AgyMolden", self)
        self.btn_load_calc.setToolTip("Load full calculation (.out/.log, trajectory, vibrations, orbitals) in AgyMolden")
        self.btn_load_calc.clicked.connect(self.open_agymolden_requested.emit)
        lay.addWidget(self.btn_load_calc)

        self.tabs = QTabWidget(self)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        lay.addWidget(self.tabs, 1)

        # Tab 0: Optimization / TS Steps
        steps_tab = QWidget(self)
        self._steps_tab = steps_tab
        s_lay = QVBoxLayout(steps_tab)
        s_lay.setContentsMargins(2, 4, 2, 2)
        s_lay.setSpacing(4)

        self.opt_status_btn = QPushButton("No optimization steps detected", steps_tab)
        self.opt_status_btn.setEnabled(False)
        self.opt_status_btn.clicked.connect(self._on_opt_status_clicked)
        s_lay.addWidget(self.opt_status_btn)

        self.steps_table = QTableWidget(0, 4, steps_tab)
        self.steps_table.setHorizontalHeaderLabels(["#", "E (Eh)", "dE", "Conv"])
        self.steps_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.steps_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.steps_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.steps_table.verticalHeader().setVisible(False)
        self.steps_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.steps_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.steps_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.steps_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.steps_table.cellClicked.connect(self._on_step_row_clicked)
        self.steps_table.currentCellChanged.connect(lambda r, _c, _pr, _pc: self._update_step_buttons(r))
        s_lay.addWidget(self.steps_table, 1)

        step_btn_row = QHBoxLayout()
        step_btn_row.setSpacing(3)
        self.btn_step_geom = QPushButton("Step Geom", steps_tab)
        self.btn_step_geom.setToolTip("Jump to selected step's Cartesian coordinates")
        self.btn_step_geom.setEnabled(False)
        self.btn_step_geom.clicked.connect(self._on_step_geom_clicked)
        self.btn_step_conv = QPushButton("Step Conv", steps_tab)
        self.btn_step_conv.setToolTip("Jump to selected step's convergence table")
        self.btn_step_conv.setEnabled(False)
        self.btn_step_conv.clicked.connect(self._on_step_conv_clicked)
        self.btn_step_3d = QPushButton("Step 3D", steps_tab)
        self.btn_step_3d.setToolTip("Open selected step's geometry in AgyMolden")
        self.btn_step_3d.setEnabled(False)
        self.btn_step_3d.clicked.connect(self._on_step_3d_clicked)
        for b in (self.btn_step_geom, self.btn_step_conv, self.btn_step_3d):
            step_btn_row.addWidget(b)
        s_lay.addLayout(step_btn_row)

        self.tabs.addTab(steps_tab, "Steps")

        # Tab 1: Molecular Orbitals (MOs)
        mo_tab = QWidget(self)
        self._mo_tab = mo_tab
        mo_lay = QVBoxLayout(mo_tab)
        mo_lay.setContentsMargins(2, 4, 2, 2)
        mo_lay.setSpacing(4)
        self.mo_table = QTableWidget(0, 4, mo_tab)
        self.mo_table.setHorizontalHeaderLabels(["MO", "Occ", "E (Eh)", "E (eV)"])
        self.mo_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.mo_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.mo_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.mo_table.verticalHeader().setVisible(False)
        self.mo_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.mo_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.mo_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.mo_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.mo_table.cellClicked.connect(self._on_mo_row_clicked)
        self.mo_table.cellDoubleClicked.connect(lambda r, _c: self.focus_agymolden_requested.emit({"mo": r}))
        self.mo_table.currentCellChanged.connect(lambda r, _c, _pr, _pc: self._update_mo_buttons(r))
        mo_lay.addWidget(self.mo_table, 1)

        mo_btn_row = QHBoxLayout()
        mo_btn_row.setSpacing(3)
        self.btn_mo_lcao = QPushButton("Jump to LCAO", mo_tab)
        self.btn_mo_lcao.setEnabled(False)
        self.btn_mo_lcao.clicked.connect(self._on_mo_lcao_clicked)
        self.btn_mo_energy = QPushButton("MO Energy", mo_tab)
        self.btn_mo_energy.setEnabled(False)
        self.btn_mo_energy.clicked.connect(self._on_mo_energy_clicked)
        mo_btn_row.addWidget(self.btn_mo_lcao)
        mo_btn_row.addWidget(self.btn_mo_energy)
        mo_lay.addLayout(mo_btn_row)

        self.tabs.addTab(mo_tab, "MOs")

        # Tab 2: Vibrational Modes (Vibs)
        vib_tab = QWidget(self)
        self._vib_tab = vib_tab
        vib_lay = QVBoxLayout(vib_tab)
        vib_lay.setContentsMargins(2, 4, 2, 2)
        vib_lay.setSpacing(4)
        self.vib_table = QTableWidget(0, 3, vib_tab)
        self.vib_table.setHorizontalHeaderLabels(["Mode", "cm-1", "IR"])
        self.vib_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.vib_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.vib_table.cellDoubleClicked.connect(lambda r, _c: self.focus_agymolden_requested.emit({"mode": r}))
        self.vib_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.vib_table.verticalHeader().setVisible(False)
        self.vib_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.vib_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.vib_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.vib_table.cellClicked.connect(self._on_vib_row_clicked)
        vib_lay.addWidget(self.vib_table, 1)
        self.tabs.addTab(vib_tab, "Vibs")

        # Tab 3: Quick Jumps, Job Files & Full Section Index
        sec_tab = QWidget(self)
        self._sec_tab = sec_tab
        sec_lay = QVBoxLayout(sec_tab)
        sec_lay.setContentsMargins(2, 4, 2, 2)
        sec_lay.setSpacing(5)

        grid = QGridLayout()
        grid.setSpacing(3)
        self._jump_buttons: dict[str, QPushButton] = {}
        for idx, (key, label, tip) in enumerate(self._QUICK_BUTTONS):
            btn = QPushButton(label, sec_tab)
            btn.setEnabled(False)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _c=False, k=key: self._on_quick_jump(k))
            self._jump_buttons[key] = btn
            grid.addWidget(btn, idx // 2, idx % 2)
        sec_lay.addLayout(grid)

        self.sibling_label = QLabel("Job Files:", sec_tab)
        self.sibling_label.hide()
        sec_lay.addWidget(self.sibling_label)

        self._sibling_widget = QWidget(sec_tab)
        self._sibling_layout = QHBoxLayout(self._sibling_widget)
        self._sibling_layout.setContentsMargins(0, 0, 0, 0)
        self._sibling_layout.setSpacing(3)
        self._sibling_widget.hide()
        sec_lay.addWidget(self._sibling_widget)

        self.filter_input = QLineEdit(sec_tab)
        self.filter_input.setPlaceholderText("Filter sections (e.g. Step, E, MO, ERROR)...")
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self.filter_sections)
        sec_lay.addWidget(self.filter_input)

        self.section_list = QListWidget(sec_tab)
        self.section_list.itemClicked.connect(self._on_item_clicked)
        sec_lay.addWidget(self.section_list, 1)

        self.tabs.addTab(sec_tab, "Sections")

        # Tab 4: QC Doctor (Diagnoses & Remedies)
        doc_tab = QWidget(self)
        self._doc_tab = doc_tab
        doc_lay = QVBoxLayout(doc_tab)
        doc_lay.setContentsMargins(2, 4, 2, 2)
        doc_lay.setSpacing(4)
        self.doctor_list = QListWidget(doc_tab)
        self.doctor_list.setWordWrap(True)
        self.doctor_list.itemClicked.connect(self._on_item_clicked)
        doc_lay.addWidget(self.doctor_list, 1)
        self.btn_apply_doctor_fix = QPushButton("Apply Selected Fix to Input", doc_tab)
        self.btn_apply_doctor_fix.setEnabled(False)
        self.btn_apply_doctor_fix.clicked.connect(self._on_apply_doctor_fix)
        doc_lay.addWidget(self.btn_apply_doctor_fix)
        self.tabs.addTab(doc_tab, "Doctor")

        self._verdict_kind = "neutral"
        self.apply_theme(None, light=False)

    def _on_apply_doctor_fix(self) -> None:
        it = self.doctor_list.currentItem()
        d = it.data(Qt.ItemDataRole.UserRole + 1) if it else None
        if not isinstance(d, dict) or not d.get("keywords"):
            for i in range(self.doctor_list.count()):
                cand = self.doctor_list.item(i).data(Qt.ItemDataRole.UserRole + 1)
                if isinstance(cand, dict) and cand.get("keywords"):
                    d = cand
                    break
        if not isinstance(d, dict) or not d.get("keywords"):
            return
        fp = getattr(self, "_file_path", None)
        if fp is None:
            return
        inp_path = None
        for ext in (".inp", ".gjf", ".com"):
            cand_p = Path(fp).with_suffix(ext)
            if cand_p.is_file():
                inp_path = cand_p
                break
        if inp_path is None:
            return
        patch_input_with_fix(inp_path, list(d["keywords"]))

    def load_text(self, text: str, file_path: Path | None = None) -> dict:
        self._last_text = text
        ext = file_path.suffix if file_path else ""
        info = index_qm_output(text, ext=ext)
        prog = info["program"] or "QM Log"
        jtype = info.get("job_type", "SP")
        status = info["status"]
        self.header_label.setText(f"<b>{prog}</b>  ·  {jtype}  ·  {status}")

        verdict = info.get("verdict", status)
        if status == "Error":
            self._verdict_kind = "err"
        elif info.get("exploration_ended"):
            self._verdict_kind = "warn" if "Saddle" in verdict else "ok"
        else:
            self._verdict_kind = "warn"
        self.verdict_label.setText(verdict)
        self.verdict_label.show()
        self._style_verdict_label()

        fr = info.get("final_results", {})
        self._final_results = fr
        metric_lines: list[str] = []
        row1: list[str] = []
        if fr.get("energy"):
            row1.append(f"E = {fr['energy']} Eh")
        if info["n_cycles"]:
            row1.append(f"{info['n_cycles']} step(s)")
        if row1:
            metric_lines.append(" | ".join(row1))
        thermo_parts: list[str] = []
        if fr.get("zpe"):
            thermo_parts.append(f"ZPE {fr['zpe']}")
        if fr.get("gibbs"):
            thermo_parts.append(f"G {fr['gibbs']}")
        elif fr.get("enthalpy"):
            thermo_parts.append(f"H {fr['enthalpy']}")
        if thermo_parts:
            metric_lines.append(" | ".join(thermo_parts) + " Eh")
        if fr.get("lowest_freqs"):
            f_str = ", ".join(f"{v:.1f}" for v in fr["lowest_freqs"][:3])
            metric_lines.append(f"Lowest freqs: {f_str} cm-1")
        orbit_parts: list[str] = []
        if fr.get("gap_ev") is not None:
            orbit_parts.append(f"Gap {fr['gap_ev']:.2f} eV")
        if fr.get("dipole_debye") is not None:
            orbit_parts.append(f"Dipole {fr['dipole_debye']:.2f} D")
        if orbit_parts:
            metric_lines.append(" | ".join(orbit_parts))
        self.metrics_label.setText("\n".join(metric_lines) if metric_lines else "No energy/cycles indexed yet")
        if fr.get("homo_ev") is not None and fr.get("lumo_ev") is not None:
            self.metrics_label.setToolTip(f"HOMO: {fr['homo_ev']:.2f} eV | LUMO: {fr['lumo_ev']:.2f} eV")
        else:
            self.metrics_label.setToolTip("")

        geom_ln = fr.get("geom_line")
        self.btn_final_geom.setEnabled(geom_ln is not None)
        self.btn_final_geom.setToolTip(
            f"Jump to Final Geometry (Line {geom_ln})" if geom_ln else "Final geometry not found"
        )

        # Populate Steps table
        self._steps = info.get("steps", [])
        self._populate_steps_table(info)

        self._quick_targets = info["quick_jumps"]
        for key, _lbl, base_tip in self._QUICK_BUTTONS:
            btn = self._jump_buttons[key]
            ln = self._quick_targets.get(key)
            btn.setEnabled(ln is not None)
            btn.setToolTip(f"{base_tip} (Line {ln})" if ln is not None else f"{base_tip} (Not found)")

        self._all_sections = info["sections"]
        self._file_path = Path(file_path) if file_path else None
        self.filter_sections(self.filter_input.text())
        self._refresh_siblings(file_path)

        self.tabs.setTabText(self.tabs.indexOf(self._steps_tab), f"Steps ({len(self._steps)})")

        # Populate MOs & Vibs tables
        self._orbitals = info.get("orbitals", [])
        self._populate_mo_table()
        self.tabs.setTabText(
            self.tabs.indexOf(self._mo_tab),
            f"MOs ({len(self._orbitals)})" if self._orbitals else "MOs",
        )

        self._vibrations = info.get("vibrations", [])
        self._populate_vib_table()
        self.tabs.setTabText(
            self.tabs.indexOf(self._vib_tab),
            f"Vibs ({len(self._vibrations)})" if self._vibrations else "Vibs",
        )

        # Populate QC Doctor tab
        diags = info.get("diagnoses", [])
        self.doctor_list.clear()
        doc_idx = self.tabs.indexOf(self._doc_tab)
        if diags:
            self.tabs.setTabText(doc_idx, f"Doctor ({len(diags)})")
            for d in diags:
                kw = ", ".join(d.get("keywords", []))
                loc = f" (L{d['line']})" if d.get("line") else ""
                txt = f"[{d['severity'].upper()}] {d['headline']}{loc}\nFix: {d['remedy']}"
                if kw:
                    txt += f"\nTry: {kw}"
                it = QListWidgetItem(txt)
                if d.get("line"):
                    it.setData(Qt.ItemDataRole.UserRole, d["line"])
                it.setData(Qt.ItemDataRole.UserRole + 1, d)
                self.doctor_list.addItem(it)
            self.btn_apply_doctor_fix.setEnabled(any(d.get("keywords") for d in diags))
        else:
            self.tabs.setTabText(doc_idx, "Doctor ✓")
            self.doctor_list.addItem(QListWidgetItem("No SCF, geometry, memory, or saddle issues detected."))
            self.btn_apply_doctor_fix.setEnabled(False)

        if self._steps:
            self.tabs.setCurrentWidget(self._steps_tab)
        elif diags and status == "Error":
            self.tabs.setCurrentWidget(self._doc_tab)
        elif self._vibrations:
            self.tabs.setCurrentWidget(self._vib_tab)
        elif self._orbitals:
            self.tabs.setCurrentWidget(self._mo_tab)
        else:
            self.tabs.setCurrentWidget(self._sec_tab)
        return info

    def _populate_steps_table(self, info: dict) -> None:
        steps = self._steps
        self.steps_table.setRowCount(0)
        conv_line = info.get("convergence_line")
        if not steps:
            self.opt_status_btn.setText("Single-point / no opt steps")
            self.opt_status_btn.setEnabled(False)
            self._update_step_buttons(-1)
            return

        if info.get("exploration_ended") and conv_line is not None:
            self.opt_status_btn.setText(f"Exploration ended (Converged L{conv_line})")
            self.opt_status_btn.setEnabled(True)
        elif info.get("exploration_ended"):
            self.opt_status_btn.setText(f"Exploration ended ({info['status']})")
            self.opt_status_btn.setEnabled(False)
        else:
            self.opt_status_btn.setText(f"Exploring... ({len(steps)} step(s) so far)")
            self.opt_status_btn.setEnabled(False)

        energies = [s["energy"] for s in steps if s["energy"] is not None]
        min_e = min(energies) if energies else None
        best_tint = QColor("#dcfce7" if self._is_light else "#1b3b2b")

        self.steps_table.setRowCount(len(steps))
        for r, st in enumerate(steps):
            it_num = QTableWidgetItem(str(st["step"]))
            it_num.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            e_txt = f"{st['energy']:.5f}" if st["energy"] is not None else "—"
            it_e = QTableWidgetItem(e_txt)
            it_e.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            de = st.get("delta_e_kcal")
            de_txt = f"{de:+.2f}" if de is not None else "—"
            it_de = QTableWidgetItem(de_txt)
            it_de.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ct = st.get("conv_total", 0)
            cp = st.get("conv_passed", 0)
            cv_txt = f"{cp}/{ct}" if ct > 0 else "—"
            it_cv = QTableWidgetItem(cv_txt)
            it_cv.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

            is_best = min_e is not None and st["energy"] == min_e and len(energies) > 1
            for it in (it_num, it_e, it_de, it_cv):
                if is_best:
                    it.setBackground(QBrush(best_tint))
            self.steps_table.setItem(r, 0, it_num)
            self.steps_table.setItem(r, 1, it_e)
            self.steps_table.setItem(r, 2, it_de)
            self.steps_table.setItem(r, 3, it_cv)

        self.steps_table.selectRow(len(steps) - 1)
        self._update_step_buttons(len(steps) - 1)

    def _update_step_buttons(self, row: int) -> None:
        if 0 <= row < len(self._steps):
            st = self._steps[row]
            self.btn_step_geom.setEnabled(st.get("geom_line") is not None)
            self.btn_step_geom.setToolTip(
                "Jump to selected step's Cartesian coordinates"
                if st.get("geom_line") is not None
                else "No Cartesian geometry recorded for this step"
            )
            self.btn_step_conv.setEnabled(st.get("conv_line") is not None)
            self.btn_step_conv.setToolTip(
                "Jump to selected step's convergence table"
                if st.get("conv_line") is not None
                else "No convergence table recorded for this step"
            )
            self.btn_step_3d.setEnabled(st.get("geom_line") is not None)
            self.btn_step_3d.setToolTip(
                "Open selected step's geometry in AgyMolden"
                if st.get("geom_line") is not None
                else "No Cartesian geometry recorded for this step"
            )
        else:
            self.btn_step_geom.setEnabled(False)
            self.btn_step_geom.setToolTip("Select an optimization step first")
            self.btn_step_conv.setEnabled(False)
            self.btn_step_conv.setToolTip("Select an optimization step first")
            self.btn_step_3d.setEnabled(False)
            self.btn_step_3d.setToolTip("Select an optimization step first")

    def _populate_mo_table(self) -> None:
        orbs = self._orbitals
        self.mo_table.setRowCount(0)
        if not orbs:
            return
        self.mo_table.setRowCount(len(orbs))
        homo_tint = QColor("#dbeafe" if self._is_light else "#1e3a5f")
        lumo_tint = QColor("#fef3c7" if self._is_light else "#3b2b10")
        homo_row = -1
        for r, o in enumerate(orbs):
            tag = o.get("tag", "")
            sp = o.get("spin", "")
            lbl = f"{o['index']}{sp}"
            if tag == "HOMO":
                lbl += " (H)"
                homo_row = r
            elif tag == "LUMO":
                lbl += " (L)"
            it_mo = QTableWidgetItem(lbl)
            it_mo.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            it_occ = QTableWidgetItem(f"{o['occ']:.2f}")
            it_occ.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it_eh = QTableWidgetItem(f"{o['e_eh']:.4f}")
            it_eh.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            it_ev = QTableWidgetItem(f"{o['e_ev']:.2f}")
            it_ev.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tint = homo_tint if tag == "HOMO" else (lumo_tint if tag == "LUMO" else None)
            for it in (it_mo, it_occ, it_eh, it_ev):
                if tag:
                    it.setToolTip(tag)
                if tint is not None:
                    it.setBackground(QBrush(tint))
            self.mo_table.setItem(r, 0, it_mo)
            self.mo_table.setItem(r, 1, it_occ)
            self.mo_table.setItem(r, 2, it_eh)
            self.mo_table.setItem(r, 3, it_ev)
        if homo_row >= 0:
            self.mo_table.selectRow(homo_row)
            self.mo_table.scrollToItem(self.mo_table.item(homo_row, 0), QAbstractItemView.ScrollHint.PositionAtCenter)
            self._update_mo_buttons(homo_row)
        else:
            self._update_mo_buttons(0 if orbs else -1)

    def _update_mo_buttons(self, row: int) -> None:
        lcao_hdr = self._final_results.get("lcao_line") if hasattr(self, "_final_results") else None
        if 0 <= row < len(self._orbitals):
            orb = self._orbitals[row]
            lcao_ln = orb.get("lcao_line") or lcao_hdr
            self.btn_mo_energy.setEnabled(True)
            self.btn_mo_energy.setToolTip(f"Jump to MO {orb['index']} energy line")
            self.btn_mo_lcao.setEnabled(lcao_ln is not None)
            self.btn_mo_lcao.setToolTip(
                f"Jump to MO {orb['index']} LCAO coefficients (Line {lcao_ln})"
                if lcao_ln
                else "No LCAO coefficients in output (use ! PrintMOs in ORCA or pop=full in Gaussian)"
            )
        else:
            self.btn_mo_energy.setEnabled(False)
            self.btn_mo_energy.setToolTip("Select a molecular orbital first")
            self.btn_mo_lcao.setEnabled(lcao_hdr is not None)
            self.btn_mo_lcao.setToolTip(
                f"Jump to LCAO coefficients (Line {lcao_hdr})"
                if lcao_hdr
                else "No LCAO coefficients in output (use ! PrintMOs in ORCA or pop=full in Gaussian)"
            )

    def _on_mo_lcao_clicked(self) -> None:
        r = self.mo_table.currentRow()
        lcao_hdr = self._final_results.get("lcao_line") if hasattr(self, "_final_results") else None
        ln = (self._orbitals[r].get("lcao_line") if 0 <= r < len(self._orbitals) else None) or lcao_hdr
        if ln:
            self.jump_requested.emit(ln)

    def _on_mo_energy_clicked(self) -> None:
        r = self.mo_table.currentRow()
        if 0 <= r < len(self._orbitals):
            self.jump_requested.emit(self._orbitals[r]["line"])

    def _populate_vib_table(self) -> None:
        vibs = self._vibrations
        self.vib_table.setRowCount(0)
        if not vibs:
            return
        self.vib_table.setRowCount(len(vibs))
        imag_bg = QColor("#fee2e2" if self._is_light else "#3f1518")
        imag_fg = QColor("#b91c1c" if self._is_light else "#fca5a5")
        for r, v in enumerate(vibs):
            it_m = QTableWidgetItem(str(v["mode"]))
            it_m.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            f_txt = f"{v['freq']:.2f}" + (" *" if v["is_imag"] else "")
            it_f = QTableWidgetItem(f_txt)
            it_f.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ir_txt = f"{v['ir']:.1f}" if v.get("ir") is not None else "—"
            it_ir = QTableWidgetItem(ir_txt)
            it_ir.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for it in (it_m, it_f, it_ir):
                if v["is_imag"]:
                    it.setBackground(QBrush(imag_bg))
                    it.setForeground(QBrush(imag_fg))
                    it.setToolTip("Imaginary mode")
            self.vib_table.setItem(r, 0, it_m)
            self.vib_table.setItem(r, 1, it_f)
            self.vib_table.setItem(r, 2, it_ir)

    def _on_mo_row_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._orbitals):
            self.jump_requested.emit(self._orbitals[row]["line"])

    def _on_vib_row_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._vibrations):
            self.jump_requested.emit(self._vibrations[row]["line"])

    def _on_step_row_clicked(self, row: int, _col: int) -> None:
        self._update_step_buttons(row)
        if 0 <= row < len(self._steps):
            self.jump_requested.emit(self._steps[row]["line"])

    def _on_step_geom_clicked(self) -> None:
        r = self.steps_table.currentRow()
        if 0 <= r < len(self._steps) and self._steps[r].get("geom_line"):
            self.jump_requested.emit(self._steps[r]["geom_line"])

    def _on_step_conv_clicked(self) -> None:
        r = self.steps_table.currentRow()
        if 0 <= r < len(self._steps) and self._steps[r].get("conv_line"):
            self.jump_requested.emit(self._steps[r]["conv_line"])

    def _on_step_3d_clicked(self) -> None:
        r = self.steps_table.currentRow()
        if 0 <= r < len(self._steps) and self._steps[r].get("geom_line"):
            xyz = extract_geometry_at_line(self._last_text, self._steps[r]["geom_line"])
            if xyz:
                self.open_step_xyz_requested.emit(xyz)

    def _on_final_geom_clicked(self) -> None:
        ln = self._final_results.get("geom_line")
        if ln:
            self.jump_requested.emit(ln)

    def _on_opt_status_clicked(self) -> None:
        ln = self._final_results.get("converged_line")
        if ln:
            self.jump_requested.emit(ln)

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

    def _style_verdict_label(self) -> None:
        kind = getattr(self, "_verdict_kind", "neutral")
        if self._is_light:
            styles = {
                "ok": "background:#dcfce7; color:#166534; border:1px solid #86efac;",
                "warn": "background:#fef3c7; color:#92400e; border:1px solid #fcd34d;",
                "err": "background:#fee2e2; color:#991b1b; border:1px solid #fca5a5;",
            }
        else:
            styles = {
                "ok": "background:#143524; color:#6ee7b7; border:1px solid #10b981;",
                "warn": "background:#3b2b10; color:#fcd34d; border:1px solid #d97706;",
                "err": "background:#3f1518; color:#fca5a5; border:1px solid #ef4444;",
            }
        base = styles.get(kind, "background:transparent;")
        small_px = max(10, int(round(11 * getattr(self, "_ui_scale", 1.0))))
        self.verdict_label.setStyleSheet(
            f"QLabel {{ {base} border-radius: 4px; padding: 3px 6px; font-size: {small_px}px; font-weight: bold; }}"
        )

    def apply_theme(self, theme: dict | None = None, light: bool = False, ui_scale: float = 1.0) -> None:
        self._is_light = light
        self._ui_scale = max(0.8, min(2.0, float(ui_scale)))
        self.setMaximumWidth(max(340, int(round(340 * self._ui_scale))))
        for btn in self.findChildren(QPushButton):
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
        small_px = max(10, int(round(11 * self._ui_scale)))
        hdr_px = max(9, int(round(10 * self._ui_scale)))
        pad_v = max(3, int(round(3 * self._ui_scale)))
        pad_h = max(5, int(round(6 * self._ui_scale)))
        if light:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                "#ffffff", "#1f2328", "#f6f8fa", "#57606a", "#ffffff", "#afb8c1", "#0969da",
            )
            item_sel_bg, item_sel_fg = "#ddf4ff", "#0a3069"
            dis_bg, dis_fg, dis_border = "#eef1f4", "#57606a", "#d0d7de"
        elif theme is not None:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                theme["bg"], theme["fg"], theme["gutter_bg"], theme["gutter_fg"],
                theme["line_hl"], theme["sel_bg"], theme["gutter_active"],
            )
            item_sel_bg, item_sel_fg = sel, fg
            dis_bg, dis_fg, dis_border = g_bg, g_fg, l_hl
        else:
            bg, fg, g_bg, g_fg, l_hl, sel, acc = (
                "#1e1e2e", "#cdd6f4", "#181825", "#6c7086", "#2a2b3d", "#45475a", "#f5c2e7",
            )
            item_sel_bg, item_sel_fg = sel, fg
            dis_bg, dis_fg, dis_border = g_bg, g_fg, l_hl
        self.setStyleSheet(
            f"QWidget {{ background-color: {g_bg}; color: {fg}; }}"
            f"QLabel {{ color: {fg}; background: transparent; font-size: {small_px}px; }}"
            f"QLineEdit {{ background-color: {bg}; color: {fg}; border: 1px solid {sel}; border-radius: 3px; padding: {pad_v}px {pad_h}px; font-size: {small_px}px; }}"
            f"QListWidget, QTableWidget {{ background-color: {bg}; color: {fg}; border: 1px solid {l_hl}; font-size: {small_px}px; gridline-color: {dis_border}; }}"
            f"QListWidget::item:selected, QTableWidget::item:selected {{ background-color: {item_sel_bg}; color: {item_sel_fg}; }}"
            f"QHeaderView::section {{ background-color: {g_bg}; color: {fg}; border: 1px solid {dis_border}; padding: 2px 4px; font-size: {hdr_px}px; }}"
            f"QTabWidget::pane {{ border: 1px solid {dis_border}; }}"
            f"QTabBar::tab {{ background-color: {g_bg}; color: {g_fg}; padding: {pad_v}px {pad_h + 2}px; border: 1px solid {dis_border}; font-size: {small_px}px; }}"
            f"QTabBar::tab:selected {{ background-color: {bg}; color: {fg}; font-weight: bold; }}"
            f"QPushButton {{ background-color: {l_hl}; color: {fg}; border: 1px solid {sel}; border-radius: 3px; padding: {pad_v}px {pad_h}px; font-size: {small_px}px; }}"
            f"QPushButton:hover {{ background-color: {sel}; color: {fg}; border-color: {acc}; }}"
            f"QPushButton:disabled {{ color: {dis_fg}; background-color: {dis_bg}; border-color: {dis_border}; }}"
        )
        self._style_verdict_label()
        if self._all_sections:
            self.filter_sections(self.filter_input.text())
