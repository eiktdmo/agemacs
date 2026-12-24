"""Computational chemistry & AgyMolden integration tools for AgyEditor."""

import json
import math
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from PyQt6.QtCore import QProcess, QProcessEnvironment, QSettings, QTimer
from PyQt6.QtGui import QAction, QTextCursor
from PyQt6.QtNetwork import QLocalSocket
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

_ELEMENTS = {
    1: "H",
    2: "He",
    3: "Li",
    4: "Be",
    5: "B",
    6: "C",
    7: "N",
    8: "O",
    9: "F",
    10: "Ne",
    11: "Na",
    12: "Mg",
    13: "Al",
    14: "Si",
    15: "P",
    16: "S",
    17: "Cl",
    18: "Ar",
    19: "K",
    20: "Ca",
    21: "Sc",
    22: "Ti",
    23: "V",
    24: "Cr",
    25: "Mn",
    26: "Fe",
    27: "Co",
    28: "Ni",
    29: "Cu",
    30: "Zn",
    31: "Ga",
    32: "Ge",
    33: "As",
    34: "Se",
    35: "Br",
    36: "Kr",
    37: "Rb",
    38: "Sr",
    39: "Y",
    40: "Zr",
    41: "Nb",
    42: "Mo",
    43: "Tc",
    44: "Ru",
    45: "Rh",
    46: "Pd",
    47: "Ag",
    48: "Cd",
    49: "In",
    50: "Sn",
    51: "Sb",
    52: "Te",
    53: "I",
    54: "Xe",
    55: "Cs",
    56: "Ba",
    57: "La",
    58: "Ce",
    59: "Pr",
    60: "Nd",
    61: "Pm",
    62: "Sm",
    63: "Eu",
    64: "Gd",
    65: "Tb",
    66: "Dy",
    67: "Ho",
    68: "Er",
    69: "Tm",
    70: "Yb",
    71: "Lu",
    72: "Hf",
    73: "Ta",
    74: "W",
    75: "Re",
    76: "Os",
    77: "Ir",
    78: "Pt",
    79: "Au",
    80: "Hg",
    81: "Tl",
    82: "Pb",
    83: "Bi",
    84: "Po",
    85: "At",
    86: "Rn",
}
_ELEMENT_SYMBOLS = {sym.lower() for sym in _ELEMENTS.values()}

# Conversion factors relative to 1 Hartree (Eh)
_EH_FACTORS = {
    "Eh": 1.0,
    "kcal/mol": 627.5094740631,
    "kJ/mol": 2625.4996394799,
    "eV": 27.211386245988,
    "cm-1": 219474.63136320,
}


def convert_energy_units(value: float, unit: str) -> dict[str, float]:
    """Convert an energy value between Eh, kcal/mol, kJ/mol, eV, and cm-1."""
    if unit not in _EH_FACTORS:
        raise ValueError(f"Unsupported unit: {unit}")
    eh = value / _EH_FACTORS[unit]
    return {u: eh * factor for u, factor in _EH_FACTORS.items()}


def lint_chem_input(
    text: str, ext: str = "", base_dir: Path | None = None
) -> list[tuple[int, str]]:
    """Return list of (1-based line, message) diagnostics for ORCA or Gaussian input files."""
    issues: list[tuple[int, str]] = []
    lines = text.splitlines()
    ext = ext.lower()
    is_hpc = ext in (".sh", ".slurm", ".pbs") or "#SBATCH" in text or "#PBS" in text
    is_orca = (not is_hpc) and (
        ext == ".inp"
        or any(ln.lstrip().startswith("!") for ln in lines[:20])
        or "* xyz" in text.lower()
    )
    is_gaus = (not is_hpc) and (
        ext in (".gjf", ".com")
        or (not is_orca and any(ln.lstrip().startswith("#") for ln in lines[:20]))
    )

    if is_orca:
        if not any(ln.lstrip().startswith("!") for ln in lines):
            issues.append((1, "ORCA input is missing a keyword line starting with '!'"))
        in_xyz = False
        xyz_start_line = 0
        for idx, raw in enumerate(lines, start=1):
            st = raw.strip()
            if not st or st.startswith("#"):
                continue
            low = st.lower()
            if not in_xyz and re.match(r"^\*\s*xyzfile\b", low):
                parts = st.split()
                if len(parts) < 5:
                    issues.append(
                        (
                            idx,
                            "ORCA '* xyzfile' expects: * xyzfile <charge> <mult> <file.xyz>",
                        )
                    )
                else:
                    try:
                        int(parts[2])
                        mult = int(parts[3])
                        if mult < 1:
                            issues.append(
                                (idx, f"Multiplicity must be >= 1 (got {mult})")
                            )
                    except ValueError:
                        issues.append((idx, "Charge and multiplicity must be integers"))
                    if base_dir is not None and not (base_dir / parts[4]).exists():
                        issues.append(
                            (
                                idx,
                                f"Referenced xyzfile '{parts[4]}' not found in {base_dir.name}/",
                            )
                        )
            elif not in_xyz and re.match(r"^\*\s*xyz\b", low):
                in_xyz = True
                xyz_start_line = idx
                parts = st.split()
                if len(parts) < 4:
                    issues.append((idx, "ORCA '* xyz' expects: * xyz <charge> <mult>"))
                else:
                    try:
                        int(parts[2])
                        mult = int(parts[3])
                        if mult < 1:
                            issues.append(
                                (idx, f"Multiplicity must be >= 1 (got {mult})")
                            )
                    except ValueError:
                        issues.append((idx, "Charge and multiplicity must be integers"))
            elif in_xyz:
                if st == "*":
                    in_xyz = False
                else:
                    parts = st.split()
                    if len(parts) < 4:
                        issues.append(
                            (idx, "Coordinate line must have: <Element> <X> <Y> <Z>")
                        )
                    else:
                        sym = re.sub(r"[^A-Za-z]", "", parts[0]).lower()
                        if sym not in _ELEMENT_SYMBOLS:
                            issues.append((idx, f"Unknown element symbol '{parts[0]}'"))
                        for coord in parts[1:4]:
                            try:
                                float(coord)
                            except ValueError:
                                issues.append((idx, f"Invalid coordinate '{coord}'"))
                                break
        if in_xyz:
            issues.append(
                (xyz_start_line, "Unclosed '* xyz' block (missing closing '*')")
            )

    elif is_gaus:
        if not text.endswith("\n\n") and not (lines and lines[-1].strip() == ""):
            issues.append(
                (
                    max(1, len(lines)),
                    "Gaussian input must end with a trailing blank line",
                )
            )
        route_idx = next(
            (i for i, l in enumerate(lines, start=1) if l.lstrip().startswith("#")),
            None,
        )
        if route_idx is None:
            issues.append(
                (1, "Gaussian input is missing a route section starting with '#'")
            )
        else:
            # Find charge/mult line after two blank-separated sections (route -> title -> charge/mult)
            blanks = [
                i
                for i, l in enumerate(lines, start=1)
                if i > route_idx and l.strip() == ""
            ]
            if len(blanks) >= 2:
                cm_line = blanks[1] + 1
                if cm_line <= len(lines):
                    cm_parts = lines[cm_line - 1].split()
                    if len(cm_parts) != 2:
                        issues.append(
                            (cm_line, "Expected '<charge> <multiplicity>' line")
                        )
                    else:
                        try:
                            int(cm_parts[0])
                            mult = int(cm_parts[1])
                            if mult < 1:
                                issues.append(
                                    (cm_line, f"Multiplicity must be >= 1 (got {mult})")
                                )
                        except ValueError:
                            issues.append(
                                (cm_line, "Charge and multiplicity must be integers")
                            )
                    for idx in range(cm_line + 1, len(lines) + 1):
                        st = lines[idx - 1].strip()
                        if not st:
                            break
                        parts = st.split()
                        if len(parts) < 4:
                            issues.append(
                                (
                                    idx,
                                    "Coordinate line must have: <Element> <X> <Y> <Z>",
                                )
                            )
                        else:
                            sym = re.sub(r"[^A-Za-z]", "", parts[0]).lower()
                            if sym not in _ELEMENT_SYMBOLS:
                                issues.append(
                                    (idx, f"Unknown element symbol '{parts[0]}'")
                                )
                            for coord in parts[1:4]:
                                try:
                                    float(coord)
                                except ValueError:
                                    issues.append(
                                        (idx, f"Invalid coordinate '{coord}'")
                                    )
                                    break
    elif ext in (".sh", ".slurm", ".pbs") or "#SBATCH" in text or "#PBS" in text:
        cpus = None
        if "#SBATCH" in text:
            m_cpu = re.search(r"#SBATCH\s+--cpus-per-task=(\d+)", text)
            if m_cpu:
                cpus = int(m_cpu.group(1))
            if "--mem" not in text:
                issues.append((1, "SLURM script is missing '#SBATCH --mem=...'"))
        for idx, raw in enumerate(lines, start=1):
            m_inp = re.search(r"(?:orca|g16|g09)\s+([^\s>]+)", raw)
            if m_inp and base_dir is not None:
                inp_p = base_dir / m_inp.group(1)
                if not inp_p.exists():
                    issues.append(
                        (idx, f"Referenced job input '{m_inp.group(1)}' not found")
                    )
                elif cpus is not None:
                    inp_txt = inp_p.read_text(encoding="utf-8", errors="ignore")
                    m_np = re.search(
                        r"(?:nprocs\s+|%nprocshared=)(\d+)", inp_txt, re.IGNORECASE
                    )
                    if m_np and int(m_np.group(1)) != cpus:
                        issues.append(
                            (
                                idx,
                                f"CPU mismatch: script requests {cpus} CPUs, '{inp_p.name}' requests {m_np.group(1)}",
                            )
                        )
    return issues


def extract_final_geometry_xyz(text: str) -> str | None:
    """Extract the last Cartesian geometry from an ORCA or Gaussian output into XYZ format."""
    lines = text.splitlines()

    # 1. Try ORCA: CARTESIAN COORDINATES (ANGSTROEM)
    orca_idx = [
        i for i, ln in enumerate(lines) if "CARTESIAN COORDINATES (ANGSTROEM)" in ln
    ]
    if orca_idx:
        start = orca_idx[-1] + 2
        atoms: list[tuple[str, float, float, float]] = []
        for ln in lines[start:]:
            st = ln.strip()
            if not st or st.startswith("---"):
                break
            parts = st.split()
            if len(parts) >= 4:
                try:
                    atoms.append(
                        (parts[0], float(parts[1]), float(parts[2]), float(parts[3]))
                    )
                except ValueError:
                    break
        if atoms:
            body = "\n".join(
                f"{el:<3s} {x:12.6f} {y:12.6f} {z:12.6f}" for el, x, y, z in atoms
            )
            return f"{len(atoms)}\nExtracted final ORCA geometry\n{body}\n"

    # 2. Try Gaussian: Standard orientation / Input orientation
    gaus_idx = [
        i
        for i, ln in enumerate(lines)
        if "Standard orientation:" in ln or "Input orientation:" in ln
    ]
    if gaus_idx:
        start = gaus_idx[-1] + 5
        atoms = []
        for ln in lines[start:]:
            st = ln.strip()
            if not st or st.startswith("---"):
                break
            parts = st.split()
            if len(parts) >= 6:
                try:
                    znum = int(parts[1])
                    el = _ELEMENTS.get(znum, f"X{znum}")
                    atoms.append(
                        (el, float(parts[3]), float(parts[4]), float(parts[5]))
                    )
                except ValueError:
                    break
        if atoms:
            body = "\n".join(
                f"{el:<3s} {x:12.6f} {y:12.6f} {z:12.6f}" for el, x, y, z in atoms
            )
            return f"{len(atoms)}\nExtracted final Gaussian geometry\n{body}\n"

    return None


def parse_chem_output(text: str) -> dict:
    """Parse SCF energies, thermochemistry, frequencies, and status from ORCA/Gaussian output."""
    energies = re.findall(
        r"(?:FINAL SINGLE POINT ENERGY|SCF Done:[^\n]*?=)\s*([-\d.]+)", text
    )
    zpe_m = re.findall(
        r"(?:Zero point energy|Zero-point correction)\s*(?:\.\.\.|=)\s*([-\d.]+)", text
    )
    h_m = re.findall(
        r"(?:Total Enthalpy|Sum of electronic and thermal Enthalpies=)\s*(?:\.\.\.|=)?\s*([-\d.]+)",
        text,
    )
    g_m = re.findall(
        r"(?:Final Gibbs free energy|Sum of electronic and thermal Free Energies=)\s*(?:\.\.\.|=)?\s*([-\d.]+)",
        text,
    )

    gaus_freqs = [
        float(f)
        for grp in re.findall(r"Frequencies\s+--\s+([-\d.\s]+)", text)
        for f in grp.split()
        if re.match(r"^-?\d+(\.\d+)?$", f)
    ]
    orca_freqs = [
        float(f)
        for f in re.findall(r"^\s*\d+:\s+([-\d.]+)\s+cm\*\*-1", text, re.MULTILINE)
    ]
    freqs = gaus_freqs or [f for f in orca_freqs if abs(f) > 1e-3]
    imag = [f for f in freqs if f < 0]

    orca_ok = (
        "THE OPTIMIZATION HAS CONVERGED" in text or "ORCA TERMINATED NORMALLY" in text
    )
    gaus_ok = "Normal termination" in text
    last_e = energies[-1] if energies else None
    zpe = zpe_m[-1] if zpe_m else None
    h_val = h_m[-1] if h_m else None
    g_val = g_m[-1] if g_m else None

    rows = [
        ("SCF Steps", str(len(energies))),
        ("Final E_elec (Eh)", last_e or "N/A"),
        ("ZPE (Eh)", zpe or "N/A"),
        ("Enthalpy H (Eh)", h_val or "N/A"),
        ("Gibbs Free Energy G (Eh)", g_val or "N/A"),
        ("Frequencies (Imaginary)", f"{len(freqs)} ({len(imag)})" if freqs else "N/A"),
        ("Termination", "Normal" if (orca_ok or gaus_ok) else "In progress / Error"),
    ]
    latex_tbl = (
        "\\begin{table}[h]\n\\centering\n\\begin{tabular}{lr}\n\\hline\n"
        "Property & Value \\\\\n\\hline\n"
        + "\n".join(f"{k} & {v} \\\\".replace("_", "\\_") for k, v in rows)
        + "\n\\hline\n\\end{tabular}\n\\end{table}\n"
    )
    md_tbl = (
        "| Property | Value |\n| :--- | ---: |\n"
        + "\n".join(f"| {k} | {v} |" for k, v in rows)
        + "\n"
    )
    return {
        "energies": energies,
        "last_energy": last_e,
        "zpe": zpe,
        "enthalpy": h_val,
        "gibbs": g_val,
        "freqs": freqs,
        "imaginary": imag,
        "normal_termination": orca_ok or gaus_ok,
        "rows": rows,
        "latex_table": latex_tbl,
        "markdown_table": md_tbl,
    }


def compute_molecular_formula(text: str, ext: str = "") -> tuple[int, str] | None:
    """Compute (atom_count, Hill-order molecular formula) from XYZ, PDB, ORCA, or Gaussian text."""
    counts: dict[str, int] = {}
    ext = ext.lower()
    lines = text.splitlines()
    if ext in (".pdb", ".ent") or any(
        ln.startswith(("ATOM  ", "HETATM")) for ln in lines[:40]
    ):
        for ln in lines:
            if ln.startswith(("ATOM  ", "HETATM")):
                elem = ln[76:78].strip() if len(ln) >= 78 else ""
                if not elem:
                    parts = ln.split()
                    elem = (
                        re.sub(r"[^A-Za-z]", "", parts[2])[:2] if len(parts) > 2 else ""
                    )
                sym = elem.capitalize()
                if sym.lower() in _ELEMENT_SYMBOLS:
                    counts[sym] = counts.get(sym, 0) + 1
    else:
        for ln in lines:
            parts = ln.split()
            if len(parts) >= 4:
                sym = re.sub(r"[^A-Za-z]", "", parts[0]).capitalize()
                if sym.lower() in _ELEMENT_SYMBOLS:
                    try:
                        float(parts[1])
                        float(parts[2])
                        float(parts[3])
                        counts[sym] = counts.get(sym, 0) + 1
                    except ValueError:
                        pass
    if not counts:
        return None
    total = sum(counts.values())
    order: list[str] = []
    if "C" in counts:
        order.append("C")
        if "H" in counts:
            order.append("H")
    for el in sorted(k for k in counts if k not in order):
        order.append(el)
    formula = "".join(f"{el}{counts[el] if counts[el] > 1 else ''}" for el in order)
    return total, formula


def build_relative_energy_table(
    entries: list[tuple[str, str]], temp_k: float = 298.15
) -> dict:
    """Compute relative energies (kcal/mol, kJ/mol) and Boltzmann weights for (name, output_text) pairs."""
    parsed = []
    for name, txt in entries:
        info = parse_chem_output(txt)
        e_str = info["gibbs"] or info["last_energy"]
        if e_str is None:
            continue
        nimag = len(info.get("imaginary") or [])
        parsed.append((name, float(e_str), info["gibbs"] is not None, nimag))
    if not parsed:
        return {"rows": [], "nimag": [], "latex_table": "", "markdown_table": ""}
    e_min = min(e for _, e, _, _ in parsed)
    rt_kcal = 0.00198720425864083 * temp_k
    weights = [
        math.exp(-((e - e_min) * _EH_FACTORS["kcal/mol"]) / rt_kcal)
        for _, e, _, _ in parsed
    ]
    w_sum = sum(weights) or 1.0
    rows = []
    nimags = []
    for (name, e, is_g, nimag), w in zip(parsed, weights):
        de_kcal = (e - e_min) * _EH_FACTORS["kcal/mol"]
        de_kj = (e - e_min) * _EH_FACTORS["kJ/mol"]
        pop = 100.0 * w / w_sum
        rows.append(
            (
                name,
                f"{e:.6f}",
                f"{de_kcal:.2f}",
                f"{de_kj:.2f}",
                f"{pop:.1f}%",
                "G" if is_g else "E_elec",
            )
        )
        nimags.append(nimag)
    latex_tbl = (
        "\\begin{table}[h]\n\\centering\n\\begin{tabular}{lrrrrl}\n\\hline\n"
        "Species & E (Eh) & $\\Delta E$ (kcal/mol) & $\\Delta E$ (kJ/mol) & Pop. & Type \\\\\n\\hline\n"
        + "\n".join(
            f"{n} & {e} & {dk} & {dj} & {p} & {t} \\\\".replace("_", "\\_").replace("%", "\\%")
            for n, e, dk, dj, p, t in rows
        )
        + "\n\\hline\n\\end{tabular}\n\\end{table}\n"
    )
    md_tbl = (
        "| Species | E (Eh) | dE (kcal/mol) | dE (kJ/mol) | Pop. | Type |\n| :--- | ---: | ---: | ---: | ---: | :---: |\n"
        + "\n".join(
            f"| {n} | {e} | {dk} | {dj} | {p} | {t} |" for n, e, dk, dj, p, t in rows
        )
        + "\n"
    )
    return {"rows": rows, "nimag": nimags, "latex_table": latex_tbl, "markdown_table": md_tbl}


def build_qm_si_table_block(
    entries: list[tuple[str, str]],
    source_spec: str,
    temp_k: float = 298.15,
) -> str:
    """Build a booktabs LaTeX SI table wrapped in % agemacs:table-start..end markers."""
    rel = build_relative_energy_table(entries, temp_k=temp_k)
    rows = rel.get("rows") or []
    nimags = rel.get("nimag") or [0] * len(rows)
    if not rows:
        return ""
    body_lines = []
    for (name, e_eh, de_kcal, de_kj, pop, etype), nimag in zip(rows, nimags):
        safe_name = name.replace("_", "\\_")
        safe_pop = pop.replace("%", "\\%")
        safe_etype = etype.replace("_", "\\_")
        body_lines.append(
            f"{safe_name} & {e_eh} & {de_kcal} & {de_kj} & {safe_pop} & {nimag} & {safe_etype} \\\\"
        )
    table = (
        f"% agemacs:table-start source={source_spec}\n"
        "\\begin{table}[htbp]\n\\centering\n"
        "\\caption{Computed energies and Boltzmann populations.}\n"
        "\\begin{tabular}{lrrrrrl}\n\\toprule\n"
        "Species & $E$ (Eh) & $\\Delta E$ (kcal/mol) & $\\Delta E$ (kJ/mol) & Pop. & $N_{\\text{imag}}$ & Type \\\\\n"
        "\\midrule\n"
        + "\n".join(body_lines)
        + "\n\\bottomrule\n\\end{tabular}\n\\end{table}\n"
        f"% agemacs:table-end\n"
    )
    return table


def upsert_marked_tex_table(
    tex_text: str, source_spec: str, table_block: str
) -> tuple[str, bool]:
    """Replace an existing % agemacs:table-start source=<source_spec> ... % agemacs:table-end block."""
    pat = re.compile(
        r"^% agemacs:table-start\s+source="
        + re.escape(source_spec)
        + r"\s*\n.*?^% agemacs:table-end\s*\n?",
        re.MULTILINE | re.DOTALL,
    )
    if not pat.search(tex_text):
        return tex_text, False
    return pat.sub(lambda _m: table_block, tex_text, count=1), True


def _terminate_process_tree(proc: QProcess | None) -> None:
    """Terminate a QProcess and all of its child processes (MPI/Gaussian links)."""
    if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
        return
    pid = int(proc.processId() or 0)
    if os.name != "nt" and pid > 0:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass
        if not proc.waitForFinished(400):
            try:
                os.killpg(pid, signal.SIGKILL)
            except OSError:
                pass
            proc.kill()
            proc.waitForFinished(500)
        return
    if os.name == "nt" and pid > 0:
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                capture_output=True,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    proc.kill()


def split_xyz_frames(text: str) -> list[str]:
    """Split a multi-frame XYZ trajectory into a list of single-frame XYZ strings."""
    lines = text.splitlines()
    frames: list[str] = []
    i = 0
    while i < len(lines):
        st = lines[i].strip()
        if not st:
            i += 1
            continue
        if st.isdigit():
            n = int(st)
            end = i + 2 + n
            if end <= len(lines):
                frames.append("\n".join(lines[i:end]) + "\n")
                i = end
                continue
        break
    return frames


def toggle_ghost_atoms_text(text: str) -> str:
    """Toggle '-Bq' ghost-atom marker on selected coordinate lines."""
    out: list[str] = []
    for ln in text.splitlines():
        parts = ln.split()
        if len(parts) >= 4:
            sym = parts[0]
            if sym.endswith("-Bq"):
                parts[0] = sym[:-3]
                out.append("  ".join(parts))
                continue
            elif re.sub(r"[^A-Za-z]", "", sym).lower() in _ELEMENT_SYMBOLS:
                parts[0] = sym + "-Bq"
                out.append("  ".join(parts))
                continue
        out.append(ln)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def find_chem_outline_items(text: str) -> list[tuple[int, str]]:
    """Return (1-based line, label) navigation items for ORCA/Gaussian input and output files."""
    items: list[tuple[int, str]] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        st = line.strip()
        if not st:
            continue
        if (
            "FINAL SINGLE POINT ENERGY" in st
            or "SCF Done:" in st
            or "converged SCF energy" in st
            or "TOTAL ENERGY" in st
        ):
            items.append((idx, f"E: {st[:48]} (L{idx})"))
        elif (
            "THE OPTIMIZATION HAS CONVERGED" in st
            or "Normal termination" in st
            or "ORCA TERMINATED NORMALLY" in st
            or "END OF LOWDIN" in st.upper()
        ):
            items.append((idx, f"OK: {st[:44]} (L{idx})"))
        elif "Error termination" in st or "ABORTING THE RUN" in st:
            items.append((idx, f"ERR: {st[:44]} (L{idx})"))
        elif "VIBRATIONAL FREQUENCIES" in st or "Harmonic frequencies" in st:
            items.append((idx, f"FREQ: {st[:42]} (L{idx})"))
        elif "***imaginary mode***" in st or (
            st.startswith("Frequencies --")
            and any(
                float(x) < 0 for x in st.split()[2:] if re.match(r"^-?\d+(\.\d+)?$", x)
            )
        ):
            items.append((idx, f"IMAG: {st[:42]} (L{idx})"))
        elif re.match(r"^(![^\n]+|%\w+|\*\s*xyz(?:file)?\b)", st):
            items.append((idx, f"INP: {st[:44]} (L{idx})"))
    return items


def _find_agymolden_appimage(search_dirs: list[Path]) -> str | None:
    """Search candidate directories for an AgyMolden AppImage (newest mtime first)."""
    if os.name == "nt":
        return None
    matches: list[tuple[float, str]] = []
    seen: set[Path] = set()
    for d in search_dirs:
        if not d or not d.is_dir():
            continue
        try:
            rd = d.resolve()
        except OSError:
            rd = d
        if rd in seen:
            continue
        seen.add(rd)
        try:
            for appimg in rd.glob("AgyMolden*.AppImage"):
                if appimg.is_file():
                    try:
                        mt = appimg.stat().st_mtime
                    except OSError:
                        mt = 0.0
                    matches.append((mt, str(appimg)))
        except OSError:
            continue
    if not matches:
        return None
    matches.sort(reverse=True)
    return matches[0][1]


def _resolve_agymolden_in_dir(d: Path) -> list[str] | None:
    if not d.is_dir():
        return None
    exe_cands = [
        d / "agymolden_env" / "Scripts" / "agymolden.exe",
        d / "agymolden_env" / "bin" / "agymolden",
        d / ".venv" / "Scripts" / "agymolden.exe",
        d / ".venv" / "bin" / "agymolden",
        d / "agymolden.exe",
        d / "AgyMolden.exe",
        d / "agymolden",
    ]
    for cand in exe_cands:
        if cand.is_file():
            return [str(cand)]
    if os.name != "nt":
        for appimg in sorted(d.glob("AgyMolden*.AppImage"), reverse=True):
            if appimg.is_file():
                return [str(appimg)]
    run_py = d / "run.py"
    if run_py.is_file():
        for venv_sub in (
            Path("agymolden_env/Scripts/python.exe"),
            Path("agymolden_env/bin/python"),
            Path(".venv/Scripts/python.exe"),
            Path(".venv/bin/python"),
        ):
            vpy = d / venv_sub
            if vpy.is_file():
                return [str(vpy), str(run_py)]
        from qm_runner import detect_python_executable

        py_info = detect_python_executable(script_dir=d)
        if py_info.found:
            return [py_info.resolved_path, str(run_py)]
    return None


def find_agymolden_command(extra_dirs: list[Path] | None = None) -> list[str] | None:
    """Locate an executable command to launch AgyMolden across Windows, macOS, Linux, and One-Click Bundles."""
    saved_route = str(
        QSettings("AgyMolden", "QMExecutableRoutes").value("route_agymolden", "") or ""
    ).strip()
    if saved_route:
        sp = Path(os.path.expanduser(saved_route))
        if sp.is_file():
            if sp.suffix.lower() == ".py":
                from qm_runner import detect_python_executable

                py_info = detect_python_executable(script_dir=sp.parent)
                if py_info.found:
                    return [py_info.resolved_path, str(sp)]
            else:
                return [str(sp)]

    for env_key in ("AGYMOLDEN_BIN", "AGYMOLDEN_EXE"):
        val = os.environ.get(env_key, "").strip()
        if val and Path(val).is_file():
            return [val]

    from qm_runner import _which_in_user_path

    for bin_name in (
        ("agymolden.exe", "AgyMolden.exe", "agymolden")
        if os.name == "nt"
        else ("agymolden",)
    ):
        exe = _which_in_user_path(bin_name)
        if exe:
            return [exe]

    here = Path(__file__).resolve().parent
    home = Path.home()
    prefix_p = Path(sys.prefix)
    roots: list[Path] = []
    if os.environ.get("AGYMOLDEN_DIR"):
        roots.append(Path(os.environ["AGYMOLDEN_DIR"]))
    if extra_dirs:
        roots.extend(extra_dirs)
    roots.extend(
        [
            prefix_p.parent,
            prefix_p.parent.parent,
            here.parent,
            here.parent.parent,
            home / "Programs",
            home / "Downloads",
            home / "Desktop",
            home / "Documents",
            home,
            Path("/opt"),
        ]
    )
    if os.name == "nt":
        roots.extend([home / "OneDrive" / "Desktop", Path("C:/"), Path("D:/")])

    seen: set[Path] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            r_norm = root.resolve()
        except OSError:
            r_norm = root
        if r_norm in seen:
            continue
        seen.add(r_norm)
        direct = _resolve_agymolden_in_dir(root)
        if direct:
            return direct
        try:
            for child in root.iterdir():
                if child.is_dir() and child.name.lower().startswith(
                    ("agymolden", "newagy")
                ):
                    found = _resolve_agymolden_in_dir(child)
                    if found:
                        return found
        except OSError:
            continue

    appimg = _find_agymolden_appimage(
        [r for r in roots if isinstance(r, Path)]
        + [home / "Applications", Path("/opt")]
    )
    if appimg:
        return [appimg]

    if os.name == "nt":
        for desk in (home / "Desktop", home / "OneDrive" / "Desktop"):
            bat = desk / "AgyMolden.bat"
            if bat.is_file():
                return [str(bat)]
    elif sys.platform == "darwin":
        cmd_file = home / "Desktop" / "AgyMolden.command"
        if cmd_file.is_file():
            return [str(cmd_file)]
    return None


ORCA_OPT_FREQ = """! B3LYP def2-SVP D3BJ Opt Freq
%pal nprocs 4 end
* xyz 0 1
C   0.000000   0.000000   0.000000
*
"""

ORCA_SP = """! wB97X-D3 def2-TZVP TightSCF
%pal nprocs 4 end
* xyzfile 0 1 geom.xyz
"""

GAUSSIAN_OPT = """%nprocshared=4
%mem=4GB
#p B3LYP/6-31G(d,p) Opt Freq EmpiricalDispersion=GD3BJ

Title

0 1
C   0.000000   0.000000   0.000000

"""

ORCA_TDDFT = """! CAM-B3LYP def2-TZVP CPCM(water)
%pal nprocs 4 end
%tddft
  nroots 10
  tda false
end
* xyz 0 1
C   0.000000   0.000000   0.000000
*
"""

ORCA_TS = """! B3LYP def2-SVP D3BJ OptTS Freq
%pal nprocs 4 end
%geom
  Calc_Hess true
  NumHess false
end
* xyz 0 1
C   0.000000   0.000000   0.000000
*
"""

XTB_OPT = """# Run with: xtb geom.xyz --opt --gfn 2 --alpb water
$chrg 0
$uhf 0
"""

LATEX_MHCHEM = r"""\begin{equation}
  \ce{A + B ->[$\Delta G^\ddagger$] C}
\end{equation}
"""

SLURM_ORCA_JOB = """#!/bin/bash
#SBATCH --job-name=orca_job
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=24:00:00
#SBATCH --output=%x_%j.log

module load orca
$(which orca) input.inp > input.out
"""

SLURM_GAUSSIAN_JOB = """#!/bin/bash
#SBATCH --job-name=g16_job
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=24:00:00
#SBATCH --output=%x_%j.log

module load gaussian
g16 < input.gjf > input.log
"""


class ChemToolsMixin:
    """Mixin providing Chem menu, AgyMolden launcher, templates, and XYZ formatting."""

    def _setup_chem_menu(self, menu_bar) -> None:
        chem_menu = menu_bar.addMenu("&Chem")

        act_run_qm = QAction("&Run QM Input (Ctrl+Enter)", self)
        act_run_qm.triggered.connect(lambda _c=False: self.run_qm_input())
        chem_menu.addAction(act_run_qm)

        act_stop_qm = QAction("Stop Running QM &Job", self)
        act_stop_qm.triggered.connect(self.stop_qm_job)
        chem_menu.addAction(act_stop_qm)

        act_cfg_qm = QAction("Configure QM &Engines...", self)
        act_cfg_qm.triggered.connect(self.configure_qm_engines)
        chem_menu.addAction(act_cfg_qm)

        chem_menu.addSeparator()

        act_calc_molden = QAction("&Load Calculation in AgyMolden", self)
        act_calc_molden.triggered.connect(
            lambda _c=False: self.open_calculation_in_agymolden()
        )
        chem_menu.addAction(act_calc_molden)

        act_molden = QAction("Open in &AgyMolden", self)
        act_molden.triggered.connect(self.open_in_agymolden)
        chem_menu.addAction(act_molden)

        act_send_molden = QAction("&Send Selection to AgyMolden", self)
        act_send_molden.triggered.connect(self.send_selection_to_agymolden)
        chem_menu.addAction(act_send_molden)

        self.act_agymol_fig = QAction("Export 300-DPI &Figure from AgyMolden", self)
        self.act_agymol_fig.triggered.connect(self.export_figure_from_agymolden)
        chem_menu.addAction(self.act_agymol_fig)

        self.act_qm_si_tbl = QAction("Insert / Refresh QM SI LaTe&X Table", self)
        self.act_qm_si_tbl.triggered.connect(self.insert_or_refresh_qm_si_table)
        chem_menu.addAction(self.act_qm_si_tbl)

        act_qm_dash = QAction("QM Folder &Dashboard && SI Workbench...", self)
        act_qm_dash.triggered.connect(self.open_qm_folder_dashboard)
        chem_menu.addAction(act_qm_dash)

        act_si_xyz = QAction("Insert SI &Cartesian Coordinates Appendix", self)
        act_si_xyz.triggered.connect(self.insert_si_cartesian_appendix)
        chem_menu.addAction(act_si_xyz)

        act_qm_audit = QAction("Audit Calculation &Consistency", self)
        act_qm_audit.triggered.connect(self.audit_qm_folder_consistency)
        chem_menu.addAction(act_qm_audit)

        self.act_live_agymol = QAction("Toggle &Live Geometry Link with AgyMolden", self)
        self.act_live_agymol.setCheckable(True)
        self.act_live_agymol.toggled.connect(lambda on: setattr(self, "_live_agymol_link", bool(on)))
        chem_menu.addAction(self.act_live_agymol)

        act_hl_atom = QAction("Highlight Current &Atom in AgyMolden", self)
        act_hl_atom.triggered.connect(self.highlight_atom_in_agymolden)
        chem_menu.addAction(act_hl_atom)

        self.act_qm_nav = QAction("Toggle &QM Output Navigator", self)
        self.act_qm_nav.setCheckable(True)
        self.act_qm_nav.triggered.connect(self.toggle_qm_navigator)
        chem_menu.addAction(self.act_qm_nav)

        act_summary = QAction("Output &Summary && LaTeX Table...", self)
        act_summary.triggered.connect(self.chem_output_summary)
        chem_menu.addAction(act_summary)

        act_extract = QAction("&Extract Final Geometry (.xyz)", self)
        act_extract.triggered.connect(self.chem_extract_geometry)
        chem_menu.addAction(act_extract)

        act_lint = QAction("&Check Input File (ORCA / Gaussian)", self)
        act_lint.triggered.connect(self.chem_lint_input)
        chem_menu.addAction(act_lint)

        act_units = QAction("Energy &Unit Converter...", self)
        act_units.triggered.connect(self.chem_convert_units)
        chem_menu.addAction(act_units)

        act_fmt_xyz = QAction("&Format XYZ Columns", self)
        act_fmt_xyz.triggered.connect(self.format_xyz_columns)
        chem_menu.addAction(act_fmt_xyz)

        act_formula = QAction("Molecular &Formula && Atom Count", self)
        act_formula.triggered.connect(self.chem_molecular_formula)
        chem_menu.addAction(act_formula)

        act_rel_e = QAction("&Relative Energies && Boltzmann Table...", self)
        act_rel_e.triggered.connect(self.chem_relative_energies)
        chem_menu.addAction(act_rel_e)

        act_traj = QAction("Extract &Last Frame from XYZ Trajectory", self)
        act_traj.triggered.connect(self.chem_extract_last_xyz_frame)
        chem_menu.addAction(act_traj)

        act_ghost = QAction("Toggle &Ghost Atoms (-Bq) on Selection", self)
        act_ghost.triggered.connect(self.chem_toggle_ghost_atoms)
        chem_menu.addAction(act_ghost)

        chem_menu.addSeparator()
        tmpl_menu = chem_menu.addMenu("Insert &Input Template")
        for label, tmpl in (
            ("ORCA Opt + Freq", ORCA_OPT_FREQ),
            ("ORCA Single Point (xyzfile)", ORCA_SP),
            ("ORCA TD-DFT (CPCM)", ORCA_TDDFT),
            ("ORCA Transition State (OptTS + Freq)", ORCA_TS),
            ("Gaussian Opt + Freq", GAUSSIAN_OPT),
            ("xTB Opt + Freq", XTB_OPT),
            ("SLURM ORCA Job Script", SLURM_ORCA_JOB),
            ("SLURM Gaussian Job Script", SLURM_GAUSSIAN_JOB),
            ("LaTeX Reaction (mhchem)", LATEX_MHCHEM),
        ):
            act_t = QAction(label, self)
            act_t.triggered.connect(
                lambda _c=False, t=tmpl: self.editor.textCursor().insertText(t)
            )
            tmpl_menu.addAction(act_t)

    def _launch_or_send_agymolden(
        self,
        file_path: Path,
        prompt_if_missing: bool = True,
        _server_name: str = "agymolden_companion_ipc",
    ) -> bool:
        """Send file_path to a running AgyMolden via IPC, or launch AgyMolden as a fallback."""
        abs_file = str(file_path.resolve())
        from companion_bridge import ipc_server_name

        candidates = (
            [ipc_server_name(_server_name), _server_name]
            if _server_name == "agymolden_companion_ipc"
            else [_server_name]
        )
        payload = json.dumps({"action": "open", "file": abs_file}).encode("utf-8")
        for cand in candidates:
            sock = QLocalSocket(self)
            sock.connectToServer(cand)
            if sock.waitForConnected(800):
                sock.write(payload)
                sock.flush()
                sock.waitForBytesWritten(800)
                sock.disconnectFromServer()
                if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                    sock.waitForDisconnected(150)
                sock.deleteLater()
                return True
            sock.deleteLater()

        cmd = find_agymolden_command()
        if not cmd and prompt_if_missing:
            ans = QMessageBox.question(
                self,
                "Locate AgyMolden",
                "AgyMolden was not found automatically.\n\nWould you like to browse to AgyMolden (agymolden.exe, agymolden, or run.py)?",
            )
            if ans == QMessageBox.StandardButton.Yes:
                filt = (
                    "Executables (*.exe *.bat *.py);;All Files (*)"
                    if os.name == "nt"
                    else "All Files (*)"
                )
                chosen, _ = QFileDialog.getOpenFileName(
                    self, "Select AgyMolden Executable", str(Path.home()), filt
                )
                if chosen:
                    QSettings("AgyMolden", "QMExecutableRoutes").setValue(
                        "route_agymolden", chosen
                    )
                    cmd = find_agymolden_command()

        if cmd:
            from qm_runner import build_clean_subprocess_env

            cwd = (
                str(Path(cmd[-1]).parent)
                if cmd[-1].endswith("run.py")
                else str(Path(cmd[0]).parent)
            )
            env = build_clean_subprocess_env(cmd[0])
            for var in (
                "QT_QPA_PLATFORM",
                "PYOPENGL_PLATFORM",
                "QT_SCALE_FACTOR",
                "QT_SCREEN_SCALE_FACTORS",
                "QT_AUTO_SCREEN_SCALE_FACTOR",
            ):
                env.pop(var, None)
            launch_cmd = (
                (["cmd", "/c", cmd[0]] + cmd[1:])
                if (os.name == "nt" and cmd[0].lower().endswith(".bat"))
                else cmd
            )
            popen_kwargs: dict[str, object] = {
                "cwd": cwd,
                "env": env,
                "stdin": subprocess.DEVNULL,
                "stdout": subprocess.DEVNULL,
                "stderr": subprocess.DEVNULL,
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True
            try:
                subprocess.Popen(launch_cmd + [abs_file], **popen_kwargs)
                return True
            except OSError as exc:
                self.statusBar().showMessage(f"Failed to launch AgyMolden: {exc}", 3500)
                return False

        self.statusBar().showMessage(
            "AgyMolden not found (set AGYMOLDEN_DIR or add agymolden to PATH)", 3500
        )
        return False

    def _resolve_agymolden_calc_file(self) -> Path | None:
        """Resolve the full calculation output (.out/.log/.molden/.fchk) for the active input or output."""
        qm_nav = getattr(self, "qm_nav", None)
        if qm_nav is not None and not qm_nav.isHidden():
            nav_fp = getattr(qm_nav, "_file_path", None)
            if isinstance(nav_fp, Path) and nav_fp.is_file():
                if nav_fp.suffix.lower() in (
                    ".out",
                    ".log",
                    ".molden",
                    ".fchk",
                ) or nav_fp.name.lower().endswith(".molden.input"):
                    return nav_fp
        fp = self.current_file
        if fp is not None and fp.is_file():
            suf = fp.suffix.lower()
            if suf in (".out", ".log", ".molden", ".fchk") or fp.name.lower().endswith(".molden.input"):
                return fp
            if suf not in (".tex", ".ltx", ".md", ".markdown", ".typ"):
                for ext in (".out", ".log", ".molden", ".fchk"):
                    cand = fp.with_suffix(ext)
                    if cand.is_file():
                        return cand
                cand_mi = fp.parent / f"{fp.stem}.molden.input"
                if cand_mi.is_file():
                    return cand_mi
        last_out = getattr(self, "_last_qm_output_file", None)
        if isinstance(last_out, Path) and last_out.is_file():
            return last_out
        if fp is not None and fp.suffix.lower() in (".tex", ".ltx", ".md", ".markdown", ".typ"):
            return None
        return fp

    def open_calculation_in_agymolden(self) -> bool:
        """Load the full QM calculation output (trajectory, frequencies, orbitals) in AgyMolden."""
        target = self._resolve_agymolden_calc_file()
        if target is None or not target.is_file():
            self.statusBar().showMessage(
                "No calculation output found yet — run a QM job (Ctrl+Enter) or open a .out/.log file",
                3500,
            )
            return False
        if self._launch_or_send_agymolden(target):
            self.statusBar().showMessage(
                f"Loaded calculation {target.name} in AgyMolden", 3000
            )
            return True
        return False

    def open_in_agymolden(self) -> None:
        if not self.current_file:
            raw = self.editor.toPlainText().strip()
            if not raw:
                self.statusBar().showMessage(
                    "Save or open a structure/output file first", 2500
                )
                return
            tmp = Path(tempfile.gettempdir()) / "agemacs_unsaved.xyz"
            tmp.write_text(raw + "\n", encoding="utf-8")
            if self._launch_or_send_agymolden(tmp):
                self.statusBar().showMessage("Opened unsaved buffer in AgyMolden", 2500)
            return
        if self.editor.document().isModified():
            self.save_file()
        if self._launch_or_send_agymolden(self.current_file):
            self.statusBar().showMessage(
                f"Opened {self.current_file.name} in AgyMolden", 2500
            )

    def send_selection_to_agymolden(self) -> None:
        raw = self.editor.textCursor().selectedText().replace("\u2029", "\n").strip()
        if not raw:
            self.open_in_agymolden()
            return
        lines = raw.splitlines()
        if not lines[0].strip().isdigit():
            raw = f"{len(lines)}\nSelected from AgyEditor\n{raw}\n"
        tmp = Path(tempfile.gettempdir()) / "agemacs_selection.xyz"
        tmp.write_text(raw, encoding="utf-8")
        if self._launch_or_send_agymolden(tmp):
            self.statusBar().showMessage("Sent selection to AgyMolden", 2500)

    def chem_output_summary(self) -> None:
        info = parse_chem_output(self.editor.toPlainText())
        short = [
            f"SCF: {len(info['energies'])}"
            + (f" ({info['last_energy']} Eh)" if info["last_energy"] else ""),
            f"Normal term: {'Yes' if info['normal_termination'] else 'No'}",
        ]
        if info["freqs"]:
            short.append(f"Freqs: {len(info['freqs'])} ({len(info['imaginary'])} imag)")
        self.statusBar().showMessage(" | ".join(short), 6000)

        dlg = QDialog(self)
        dlg.setWindowTitle("Computational Chemistry Output Summary")
        dlg.resize(520, 340)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText("\n".join(f"{k:<26s}: {v}" for k, v in info["rows"]))
        lay.addWidget(txt)

        row = QHBoxLayout()
        btn_tex = QPushButton("Copy as LaTeX Table")
        btn_md = QPushButton("Copy as Markdown Table")
        btn_close = QPushButton("Close")
        btn_tex.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(info["latex_table"]),
                self.statusBar().showMessage("Copied LaTeX table", 2000),
            )
        )
        btn_md.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(info["markdown_table"]),
                self.statusBar().showMessage("Copied Markdown table", 2000),
            )
        )
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_tex)
        row.addWidget(btn_md)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)
        from theme_manager import fit_dialog_to_screen

        fit_dialog_to_screen(dlg, 520, 340)
        dlg.exec()

    def chem_extract_geometry(self) -> None:
        xyz = extract_final_geometry_xyz(self.editor.toPlainText())
        if not xyz:
            self.statusBar().showMessage(
                "No ORCA or Gaussian Cartesian geometry found in buffer", 3000
            )
            return
        self.new_tab()
        self.editor.setPlainText(xyz)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(".xyz")
        self.statusBar().showMessage("Extracted final geometry into new .xyz tab", 3000)

    def chem_lint_input(self) -> None:
        ext = self.current_file.suffix if self.current_file else ""
        base_dir = self.current_file.parent if self.current_file else None
        issues = lint_chem_input(self.editor.toPlainText(), ext=ext, base_dir=base_dir)
        if not issues:
            QMessageBox.information(
                self, "Input Check", "No ORCA / Gaussian input issues found!"
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Input Check ({len(issues)} issue(s))")
        dlg.resize(540, 260)
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        for ln, msg in issues:
            it = QListWidgetItem(f"Line {ln}: {msg}")
            it.setData(256, ln)
            lst.addItem(it)
        lst.itemDoubleClicked.connect(
            lambda it: (self.editor.goto_line(it.data(256)), dlg.accept())
        )
        lay.addWidget(lst)
        btn = QPushButton("Jump to Selected Line")
        btn.clicked.connect(
            lambda: (
                self.editor.goto_line(lst.currentItem().data(256))
                if lst.currentItem()
                else None,
                dlg.accept(),
            )
        )
        lay.addWidget(btn)
        from theme_manager import fit_dialog_to_screen

        fit_dialog_to_screen(dlg, 540, 260)
        dlg.exec()

    def chem_convert_units(self) -> None:
        sel = self.editor.textCursor().selectedText().strip()
        init_val = sel if re.match(r"^-?\d+(\.\d+)?([eE][+-]?\d+)?$", sel) else "1.0"
        dlg = QDialog(self)
        dlg.setWindowTitle("Energy Unit Converter")
        dlg.resize(380, 240)
        lay = QVBoxLayout(dlg)
        top = QHBoxLayout()
        inp = QLineEdit(init_val)
        combo = QComboBox()
        combo.addItems(list(_EH_FACTORS.keys()))
        top.addWidget(QLabel("Value:"))
        top.addWidget(inp, 1)
        top.addWidget(combo)
        lay.addLayout(top)
        out = QTextEdit()
        out.setReadOnly(True)
        lay.addWidget(out)

        def _recalc() -> None:
            try:
                val = float(inp.text().strip())
                res = convert_energy_units(val, combo.currentText())
                out.setPlainText(
                    "\n".join(f"{u:<10s}: {v:.8f}" for u, v in res.items())
                )
            except ValueError:
                out.setPlainText("Enter a valid numeric value.")

        inp.textChanged.connect(lambda _t: _recalc())
        combo.currentTextChanged.connect(lambda _t: _recalc())
        _recalc()
        dlg.exec()

    def format_xyz_columns(self) -> None:
        lines = self.editor.toPlainText().splitlines()
        out: list[str] = []
        for idx, line in enumerate(lines):
            parts = line.split()
            if idx >= 2 and len(parts) >= 4:
                try:
                    x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                    rest = ("  " + " ".join(parts[4:])) if len(parts) > 4 else ""
                    out.append(f"{parts[0]:<3s} {x:12.6f} {y:12.6f} {z:12.6f}{rest}")
                    continue
                except ValueError:
                    pass
            out.append(line)
        self.editor.setPlainText("\n".join(out) + ("\n" if lines else ""))
        self.statusBar().showMessage("Formatted XYZ columns", 2000)

    def chem_molecular_formula(self) -> None:
        ext = self.current_file.suffix if self.current_file else ""
        res = compute_molecular_formula(self.editor.toPlainText(), ext=ext)
        if not res:
            self.statusBar().showMessage(
                "No atomic coordinates found in current buffer", 2500
            )
            return
        total, formula = res
        self.statusBar().showMessage(f"Formula: {formula}  ({total} atoms)", 6000)

    def chem_relative_energies(self) -> None:
        from PyQt6.QtWidgets import QFileDialog

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Select ORCA / Gaussian Output Files",
            str(self.current_file.parent if self.current_file else Path.cwd()),
            "Chem Outputs (*.out *.log);;All Files (*)",
        )
        if not paths:
            return
        entries = []
        for p in paths:
            try:
                entries.append(
                    (Path(p).stem, Path(p).read_text(encoding="utf-8", errors="ignore"))
                )
            except OSError:
                pass
        res = build_relative_energy_table(entries)
        if not res["rows"]:
            self.statusBar().showMessage(
                "No energies found in selected output files", 3000
            )
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Relative Energies & Boltzmann Weights (298.15 K)")
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(res["markdown_table"])
        lay.addWidget(txt)
        row = QHBoxLayout()
        btn_tex = QPushButton("Copy as LaTeX Table")
        btn_md = QPushButton("Copy as Markdown Table")
        btn_close = QPushButton("Close")
        btn_tex.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(res["latex_table"]),
                self.statusBar().showMessage("Copied LaTeX table", 2000),
            )
        )
        btn_md.clicked.connect(
            lambda: (
                QApplication.clipboard().setText(res["markdown_table"]),
                self.statusBar().showMessage("Copied Markdown table", 2000),
            )
        )
        btn_close.clicked.connect(dlg.accept)
        row.addWidget(btn_tex)
        row.addWidget(btn_md)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)
        from theme_manager import fit_dialog_to_screen

        fit_dialog_to_screen(dlg, 620, 340)
        dlg.exec()

    def chem_extract_last_xyz_frame(self) -> None:
        frames = split_xyz_frames(self.editor.toPlainText())
        if len(frames) < 2:
            self.statusBar().showMessage(
                "Buffer does not contain a multi-frame XYZ trajectory", 2500
            )
            return
        self.new_tab()
        self.editor.setPlainText(frames[-1])
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_extension(".xyz")
        self.statusBar().showMessage(
            f"Extracted frame {len(frames)} of {len(frames)} into new tab", 3000
        )

    def chem_toggle_ghost_atoms(self) -> None:
        c = self.editor.textCursor()
        if not c.hasSelection():
            self.statusBar().showMessage("Select coordinate lines first", 2500)
            return
        raw = c.selectedText().replace("\u2029", "\n")
        c.insertText(toggle_ghost_atoms_text(raw))
        self.statusBar().showMessage("Toggled ghost-atom (-Bq) markers", 2000)

    def configure_qm_engines(self) -> None:
        from qm_runner import QMEnginesDialog

        dlg = QMEnginesDialog(self)
        dlg.exec()

    def send_agymolden_ipc(
        self, payload: dict, _server_name: str = "agymolden_companion_ipc"
    ) -> bool:
        """Send a JSON IPC payload to a running AgyMolden instance."""
        if not isinstance(payload, dict):
            return False
        from companion_bridge import ipc_server_name

        candidates = (
            [ipc_server_name(_server_name), _server_name]
            if _server_name == "agymolden_companion_ipc"
            else [_server_name]
        )
        data = json.dumps(payload).encode("utf-8")
        for cand in candidates:
            sock = QLocalSocket(self)
            sock.connectToServer(cand)
            if sock.waitForConnected(800):
                sock.write(data)
                sock.flush()
                sock.waitForBytesWritten(800)
                sock.disconnectFromServer()
                if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
                    sock.waitForDisconnected(150)
                sock.deleteLater()
                return True
            sock.deleteLater()
        return False

    def focus_in_agymolden(self, payload: dict) -> bool:
        """Focus a specific step, MO, or vibrational mode in AgyMolden (or launch it)."""
        data = dict(payload or {})
        calc = data.get("file") or self._resolve_agymolden_calc_file()
        if calc:
            data["file"] = str(Path(calc).resolve())
        if self.send_agymolden_ipc({"action": "focus", **data}):
            return True
        if calc and Path(calc).is_file():
            return self._launch_or_send_agymolden(Path(calc))
        self.statusBar().showMessage("Open a QM calculation file first", 2500)
        return False

    def export_figure_from_agymolden(self) -> bool:
        """Ask AgyMolden to render a 300-DPI PNG and insert it as a LaTeX figure."""
        cur = getattr(self, "current_file", None)
        base_dir = cur.parent if cur is not None else Path.cwd()
        is_manuscript = cur is not None and cur.suffix.lower() in (
            ".tex", ".ltx", ".md", ".markdown", ".typ"
        )
        calc = None if is_manuscript else self._resolve_agymolden_calc_file()
        stem = calc.stem if calc is not None else (cur.stem if cur is not None else "molecule")
        out_png = base_dir / "figures" / f"{stem}_3d.png"
        payload = {
            "action": "export_figure",
            "out_path": str(out_png),
            "file": str(calc.resolve()) if calc is not None else "",
            "dpi": 300,
            "bg_mode": "white",
            "reply_to_agemacs": True,
            "caption": stem.replace("_", " "),
        }
        if self.send_agymolden_ipc(payload):
            self.statusBar().showMessage(f"Requested 300-DPI figure export -> {out_png.name}", 3500)
            return True
        self.statusBar().showMessage("AgyMolden is not running — open it first to export a 3D figure", 3500)
        return False

    def insert_or_refresh_qm_si_table(self) -> bool:
        """Insert or refresh a % agemacs:table-start..end QM SI table in the current document."""
        cur = getattr(self, "current_file", None)
        base_dir = cur.parent if cur is not None else Path.cwd()
        calc_files = sorted(
            p for p in base_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".out", ".log")
        ) if base_dir.is_dir() else []
        if not calc_files:
            chosen, _ = QFileDialog.getOpenFileNames(
                self, "Select QM Output Files", str(base_dir), "QM Outputs (*.out *.log);;All Files (*)"
            )
            calc_files = [Path(c) for c in chosen if Path(c).is_file()]
        if not calc_files:
            self.statusBar().showMessage("No .out/.log files found in folder", 3000)
            return False
        entries = [(p.stem, p.read_text(encoding="utf-8", errors="replace")) for p in calc_files]
        source_spec = f"{base_dir.name}/*.out"
        block = build_qm_si_table_block(entries, source_spec=source_spec)
        if not block:
            self.statusBar().showMessage("No energies found in selected QM outputs", 3000)
            return False
        ed = self.editor
        c = ed.textCursor()
        c.beginEditBlock()
        c.insertText(block)
        c.endEditBlock()
        return True

    def open_qm_folder_dashboard(self) -> None:
        from qm_workbench import QMFolderDashboardDialog

        cur = getattr(self, "current_file", None)
        folder = cur.parent if cur is not None else Path.cwd()
        dlg = QMFolderDashboardDialog(folder, self)
        self._qm_dashboard_dlg = dlg
        dlg.show()

    def insert_si_cartesian_appendix(self) -> bool:
        from qm_workbench import build_si_cartesian_appendix

        cur = getattr(self, "current_file", None)
        base_dir = cur.parent if cur is not None else Path.cwd()
        calc_files = sorted(
            p for p in base_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".out", ".log")
        ) if base_dir.is_dir() else []
        if not calc_files:
            self.statusBar().showMessage("No .out/.log files found in folder", 3000)
            return False
        entries = [(p.stem, p.read_text(encoding="utf-8", errors="replace")) for p in calc_files]
        appendix = build_si_cartesian_appendix(entries)
        if not appendix:
            self.statusBar().showMessage("No geometries found in QM outputs", 3000)
            return False
        c = self.editor.textCursor()
        c.beginEditBlock()
        c.insertText(appendix)
        c.endEditBlock()
        self.statusBar().showMessage(f"Inserted SI Cartesian appendix ({len(calc_files)} files)", 3500)
        return True

    def audit_qm_folder_consistency(self) -> list[dict]:
        from qm_workbench import audit_calculation_consistency

        cur = getattr(self, "current_file", None)
        base_dir = cur.parent if cur is not None else Path.cwd()
        calc_files = sorted(
            p for p in base_dir.iterdir()
            if p.is_file() and p.suffix.lower() in (".out", ".log")
        ) if base_dir.is_dir() else []
        issues = audit_calculation_consistency(calc_files)
        if not issues:
            QMessageBox.information(self, "QM Consistency Audit", "All calculations are consistent and terminated normally!")
        else:
            msg = "\n".join(f"[{it['severity'].upper()}] {it['file']}: {it['message']}" for it in issues[:25])
            QMessageBox.warning(self, f"QM Consistency Audit ({len(issues)} issue(s))", msg)
        return issues

    def highlight_atom_in_agymolden(self) -> bool:
        """Detect 0-based atom index on the cursor line and highlight it in AgyMolden."""
        cur_line = self.editor.textCursor().blockNumber()
        lines = self.editor.toPlainText().splitlines()
        atom_idx = -1
        seen = 0
        atom_re = re.compile(r"^\s*[A-Za-z]{1,2}(?:-[A-Za-z]+)?\s+[-+]?\d")
        for i, ln in enumerate(lines):
            if atom_re.match(ln):
                if i == cur_line:
                    atom_idx = seen
                    break
                seen += 1
        if atom_idx < 0:
            self.statusBar().showMessage("Place cursor on an atom coordinate line first", 2500)
            return False
        cur = getattr(self, "current_file", None)
        ok = self.send_agymolden_ipc({
            "action": "highlight_atom",
            "index": atom_idx,
            "file": str(cur.resolve()) if cur is not None else "",
        })
        if ok:
            self.statusBar().showMessage(f"Highlighted atom #{atom_idx + 1} in AgyMolden", 2500)
        return ok
        new_text, replaced = upsert_marked_tex_table(ed.toPlainText(), source_spec, block)
        c = ed.textCursor()
        c.beginEditBlock()
        if replaced:
            c.select(c.SelectionType.Document)
            c.insertText(new_text)
        else:
            c.insertText(block)
        c.endEditBlock()
        self.statusBar().showMessage(
            ("Refreshed" if replaced else "Inserted") + f" QM SI table ({len(entries)} file(s))",
            3500,
        )
        return True

    def stop_qm_job(self) -> None:
        proc = getattr(self, "_qm_process", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            _terminate_process_tree(proc)
            if hasattr(self, "_set_run_button_running"):
                self._set_run_button_running(False)
            self.statusBar().showMessage("Stopped running QM job", 3000)
        else:
            self.statusBar().showMessage("No QM job is currently running", 2000)

    def _start_streaming_process(
        self,
        exe: str,
        args: list[str],
        work_dir: str,
        out_ed,
        label: str,
        clean_env: dict[str, str],
        on_chunk=None,
        on_finished=None,
        stdin_file: str | None = None,
    ) -> QProcess | None:
        """Launch an async QProcess with clean env, merged output streaming, and Run/Stop button sync."""
        qproc = QProcess(self)
        qproc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        qproc.setWorkingDirectory(work_dir)
        qenv = QProcessEnvironment()
        for k, v in clean_env.items():
            qenv.insert(k, v)
        qproc.setProcessEnvironment(qenv)
        if stdin_file:
            qproc.setStandardInputFile(stdin_file)
        self._qm_process = qproc
        if hasattr(self, "_set_run_button_running"):
            self._set_run_button_running(True)

        def _append_chunk(chunk: str) -> None:
            if not chunk:
                return
            sb = out_ed.verticalScrollBar()
            at_bottom = sb.value() >= max(0, sb.maximum() - 24)
            c = out_ed.textCursor()
            c.movePosition(QTextCursor.MoveOperation.End)
            c.insertText(chunk)
            if at_bottom:
                sb.setValue(sb.maximum())

        def _on_ready_read() -> None:
            raw = bytes(qproc.readAllStandardOutput()).decode("utf-8", errors="replace")
            if not raw:
                return
            if on_chunk is not None:
                on_chunk(raw, _append_chunk)
            else:
                _append_chunk(raw)

        def _on_error(err) -> None:
            _append_chunk(f"\n# Process error ({err}): {qproc.errorString()}\n")
            self.statusBar().showMessage(
                f"{label} process error: {qproc.errorString()}", 5000
            )

        def _handle_finished(exit_code: int, exit_status) -> None:
            _on_ready_read()
            if self._qm_process is qproc:
                self._qm_process = None
            if hasattr(self, "_set_run_button_running"):
                self._set_run_button_running(False)
            if on_finished is not None:
                on_finished(exit_code, exit_status, _append_chunk)

        qproc.readyReadStandardOutput.connect(_on_ready_read)
        qproc.errorOccurred.connect(_on_error)
        qproc.finished.connect(_handle_finished)
        if os.name != "nt":
            shim = "import os,sys\ntry: os.setsid()\nexcept OSError: pass\nos.execvp(sys.argv[1], sys.argv[1:])"
            qproc.start(sys.executable, ["-c", shim, exe, *args])
        else:
            qproc.start(exe, args)
        if not qproc.waitForStarted(3000):
            _append_chunk(
                f"\n# Failed to start {label}: {exe}\n# {qproc.errorString()}\n"
            )
            if self._qm_process is qproc:
                self._qm_process = None
            if hasattr(self, "_set_run_button_running"):
                self._set_run_button_running(False)
            self.statusBar().showMessage(
                f"Failed to start {label}: {exe} ({qproc.errorString()})", 5000
            )
            return None
        return qproc

    def run_qm_input(
        self, forced_code: str | None = None, _force_single_core: bool = False
    ) -> bool:
        """Detect QM program from current input, run it asynchronously, and stream output to right pane."""
        from qm_runner import (
            QM_CODE_DISPLAY,
            _which_in_user_path,
            build_clean_subprocess_env,
            build_qm_command,
            cleanup_orca_stale_files,
            detect_qm_executable,
            detect_qm_input_code,
            has_working_mpi,
            is_mpi_failure_output,
            orca_requested_nprocs,
            rewrite_orca_input_single_core,
        )

        proc = getattr(self, "_qm_process", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            self.statusBar().showMessage(
                "A QM job is already running (use Chem -> Stop Running QM Job)", 3500
            )
            return False

        code_key = forced_code or detect_qm_input_code(
            self.editor.toPlainText(), self.current_file
        )
        if not code_key:
            self.statusBar().showMessage(
                "Could not detect a QM input format in current buffer", 3000
            )
            return False

        if not self.save_file() or self.current_file is None:
            return False

        info = detect_qm_executable(code_key, allow_deep_search=True)
        if not info.found:
            ans = QMessageBox.question(
                self,
                f"{info.display_name} Executable Not Found",
                f"{info.message}\n\nOpen 'Configure QM Engines' to set its path now?",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.configure_qm_engines()
                info = detect_qm_executable(code_key, allow_deep_search=True)
            if not info.found:
                return False

        orig_input_file = self.current_file
        run_input_file = orig_input_file
        run_single_core = False
        req_nprocs = 1
        serial_inp: Path | None = None

        if code_key == "orca":
            cleanup_orca_stale_files(orig_input_file)
            try:
                inp_text = orig_input_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                inp_text = self.editor.toPlainText()
            req_nprocs = orca_requested_nprocs(inp_text)
            run_single_core = _force_single_core or (
                req_nprocs > 1 and not has_working_mpi()
            )
            if run_single_core:
                serial_inp = (
                    orig_input_file.parent / f"{orig_input_file.stem}__serial.inp"
                )
                serial_inp.write_text(
                    rewrite_orca_input_single_core(inp_text), encoding="utf-8"
                )
                run_input_file = serial_inp

        exe, args, output_file, use_stdin, extra_env, file_output_mode = (
            build_qm_command(
                code_key,
                run_input_file,
            )
        )
        if run_single_core and serial_inp is not None:
            output_file = orig_input_file.with_suffix(".out")
        disp = QM_CODE_DISPLAY.get(code_key, code_key.upper())
        self._last_qm_output_file = output_file
        out_ed = self._get_or_create_right_pane(
            output_file=output_file,
            title=f"{output_file.name} [Running]",
        )
        header_note = (
            f"# Note: MPI unavailable or failed — automatically running ORCA on 1 core (serial mode)\n"
            if run_single_core
            else ""
        )
        out_ed.setPlainText(
            f"# Running {disp}: {exe} {' '.join(args)}\n{header_note}# Output -> {output_file.name}\n\n"
        )
        out_ed.document().setModified(False)

        out_fh = None
        if not file_output_mode:
            try:
                out_fh = open(output_file, "w", encoding="utf-8", errors="replace")
            except OSError as exc:
                if serial_inp is not None and serial_inp.is_file():
                    serial_inp.unlink(missing_ok=True)
                self.statusBar().showMessage(
                    f"Cannot write {output_file.name}: {exc}", 4000
                )
                return False

        clean_env = build_clean_subprocess_env(exe, extra_env)
        self._qm_out_fh = out_fh
        self._qm_tail_pos = 0
        self._qm_tail_timer = None

        def _on_chunk(raw: str, append_fn) -> None:
            if self._qm_out_fh is not None:
                try:
                    self._qm_out_fh.write(raw)
                    self._qm_out_fh.flush()
                except OSError:
                    pass
            if not file_output_mode:
                append_fn(raw)

        def _tail_output_file() -> None:
            if not output_file.is_file():
                return
            try:
                with open(output_file, "r", encoding="utf-8", errors="replace") as fh:
                    fh.seek(self._qm_tail_pos)
                    chunk = fh.read()
                    self._qm_tail_pos = fh.tell()
                if chunk:
                    sb = out_ed.verticalScrollBar()
                    at_bottom = sb.value() >= max(0, sb.maximum() - 24)
                    c = out_ed.textCursor()
                    c.movePosition(QTextCursor.MoveOperation.End)
                    c.insertText(chunk)
                    if at_bottom:
                        sb.setValue(sb.maximum())
            except OSError:
                pass

        if file_output_mode:
            tail_timer = QTimer(self)
            tail_timer.setInterval(500)
            tail_timer.timeout.connect(_tail_output_file)
            tail_timer.start()
            self._qm_tail_timer = tail_timer

        def _on_qm_finished(exit_code: int, _exit_status, append_chunk) -> None:
            if self._qm_tail_timer is not None:
                self._qm_tail_timer.stop()
                self._qm_tail_timer = None
            if self._qm_out_fh is not None:
                try:
                    self._qm_out_fh.flush()
                    self._qm_out_fh.close()
                except OSError:
                    pass
                self._qm_out_fh = None
            if file_output_mode:
                _tail_output_file()
            if serial_inp is not None:
                serial_stem = serial_inp.with_suffix("")
                orig_stem = orig_input_file.with_suffix("")
                for art_ext in (
                    ".gbw",
                    ".xyz",
                    ".opt",
                    ".molden",
                    ".molden.input",
                    ".hess",
                    ".property.txt",
                ):
                    src_art = Path(f"{serial_stem}{art_ext}")
                    if src_art.is_file():
                        try:
                            shutil.move(
                                str(src_art), str(Path(f"{orig_stem}{art_ext}"))
                            )
                        except OSError:
                            pass
                serial_inp.unlink(missing_ok=True)
            if (
                exit_code != 0
                and code_key == "orca"
                and req_nprocs > 1
                and not run_single_core
                and is_mpi_failure_output(out_ed.toPlainText())
            ):
                append_chunk(
                    "\n# Parallel MPI failed — automatically retrying ORCA on 1 core (serial mode)...\n"
                )
                self.statusBar().showMessage(
                    "ORCA MPI failed; retrying on 1 core...", 4000
                )
                QTimer.singleShot(
                    50,
                    lambda: self.run_qm_input(
                        forced_code="orca", _force_single_core=True
                    ),
                )
                return
            if exit_code == 0 and code_key == "orca":
                stem_path = orig_input_file.with_suffix("")
                gbw_file = Path(f"{stem_path}.gbw")
                orca_dir = os.path.dirname(exe) if os.path.isfile(exe) else ""
                mkl_name = "orca_2mkl.exe" if os.name == "nt" else "orca_2mkl"
                orca_2mkl = os.path.join(orca_dir, mkl_name) if orca_dir else None
                if not (orca_2mkl and os.path.isfile(orca_2mkl)):
                    orca_2mkl = _which_in_user_path(mkl_name)
                if gbw_file.is_file() and orca_2mkl and os.path.isfile(orca_2mkl):
                    try:
                        subprocess.run(
                            [orca_2mkl, stem_path.name, "-molden"],
                            cwd=str(orig_input_file.parent),
                            env=clean_env,
                            capture_output=True,
                            timeout=30,
                        )
                        molden_inp = Path(f"{stem_path}.molden.input")
                        molden_std = Path(f"{stem_path}.molden")
                        if molden_inp.is_file():
                            shutil.copy2(molden_inp, molden_std)
                    except (subprocess.SubprocessError, OSError):
                        pass
            elif exit_code == 0 and code_key == "gaussian":
                stem_path = orig_input_file.with_suffix("")
                for chk_cand in (
                    Path(f"{stem_path}.chk"),
                    orig_input_file.parent / "checkpoint.chk",
                ):
                    if chk_cand.is_file():
                        g_dir = os.path.dirname(exe) if os.path.isfile(exe) else ""
                        fchk_name = "formchk.exe" if os.name == "nt" else "formchk"
                        formchk_bin = os.path.join(g_dir, fchk_name) if g_dir else None
                        if not (formchk_bin and os.path.isfile(formchk_bin)):
                            formchk_bin = _which_in_user_path(fchk_name)
                        if formchk_bin and os.path.isfile(formchk_bin):
                            try:
                                subprocess.run(
                                    [
                                        formchk_bin,
                                        chk_cand.name,
                                        f"{stem_path.name}.fchk",
                                    ],
                                    cwd=str(orig_input_file.parent),
                                    env=clean_env,
                                    capture_output=True,
                                    timeout=30,
                                )
                            except (subprocess.SubprocessError, OSError):
                                pass
                        break
            out_ed._file_path = output_file
            out_ed.document().setModified(False)
            right_pane = self._pane_for_editor(out_ed)
            if right_pane is not None:
                right_pane.update_header()
            if (
                hasattr(self, "qm_nav")
                and not self.qm_nav.isHidden()
                and output_file.is_file()
            ):
                self.qm_nav.load_text(out_ed.toPlainText(), output_file)
            self.statusBar().showMessage(
                f"{disp} finished (exit {exit_code}) -> {output_file.name}", 5000
            )

        if (
            self._start_streaming_process(
                exe,
                args,
                str(orig_input_file.parent),
                out_ed,
                disp,
                clean_env,
                on_chunk=_on_chunk,
                on_finished=_on_qm_finished,
                stdin_file=str(orig_input_file) if use_stdin else None,
            )
            is None
        ):
            if self._qm_out_fh is not None:
                self._qm_out_fh.close()
                self._qm_out_fh = None
            if self._qm_tail_timer is not None:
                self._qm_tail_timer.stop()
                self._qm_tail_timer = None
            if serial_inp is not None:
                serial_inp.unlink(missing_ok=True)
            return False

        self.statusBar().showMessage(f"Running {disp} -> {output_file.name}...", 4000)
        self.editor.setFocus()
        return True

    def run_python_script(self) -> bool:
        """Run current .py file asynchronously in an AppImage/OS-safe Python env, streaming to right pane."""
        from qm_runner import (
            build_clean_subprocess_env,
            detect_python_executable,
            extract_python_cell,
        )

        proc = getattr(self, "_qm_process", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            self.statusBar().showMessage(
                "A job is already running (use Chem -> Stop Running QM Job)", 3500
            )
            return False

        if not self.save_file() or self.current_file is None:
            return False

        script_path = self.current_file
        info = detect_python_executable(script_dir=script_path.parent)
        if not info.found:
            ans = QMessageBox.question(
                self,
                "Python Interpreter Not Found",
                f"{info.message}\n\nOpen 'Configure QM Engines' to set Python's path now?",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self.configure_qm_engines()
                info = detect_python_executable(script_dir=script_path.parent)
            if not info.found:
                return False

        resolved_str = info.resolved_path.strip()
        if os.path.isfile(resolved_str):
            exe = resolved_str
            extra_args: list[str] = []
        else:
            tokens = (
                shlex.split(resolved_str, posix=(os.name != "nt"))
                if resolved_str
                else []
            )
            exe = tokens[0] if tokens else resolved_str
            extra_args = tokens[1:]
        cell = extract_python_cell(
            self.editor.toPlainText(), self.editor.textCursor().blockNumber() + 1
        )
        if cell is not None and cell[0].strip():
            cell_code, c_start, c_end = cell
            args = extra_args + ["-u", "-c", cell_code]
            header_line = f"# Running Python cell (lines {c_start}-{c_end}): {script_path.name}\n\n"
        else:
            args = extra_args + ["-u", str(script_path)]
            header_line = f"# Running Python: {exe} {' '.join(args)}\n\n"
        clean_env = build_clean_subprocess_env(exe)
        out_ed = self._get_or_create_right_pane(
            title=f"{script_path.name} [Running]",
            scratch_key=f"py_run:{script_path.resolve()}",
        )
        out_ed.setPlainText(header_line)
        out_ed.document().setModified(False)

        def _on_py_finished(exit_code: int, _exit_status, _append_chunk) -> None:
            out_ed.document().setModified(False)
            right_pane = self._pane_for_editor(out_ed)
            if right_pane is not None:
                right_pane.title_label.setText(f"{script_path.name} [Exit {exit_code}]")
            self.statusBar().showMessage(
                f"Python finished (exit {exit_code}): {script_path.name}", 5000
            )

        if (
            self._start_streaming_process(
                exe,
                args,
                str(script_path.parent),
                out_ed,
                "Python",
                clean_env,
                on_finished=_on_py_finished,
            )
            is None
        ):
            return False

        self.statusBar().showMessage(f"Running {script_path.name}...", 4000)
        self.editor.setFocus()
        return True

    def run_python_cell_and_advance(self) -> bool:
        """Run the current `# %%` Python cell and move the cursor to the next cell."""
        from qm_runner import next_python_cell_line

        ok = self.run_python_script()
        nxt = next_python_cell_line(
            self.editor.toPlainText(), self.editor.textCursor().blockNumber() + 1
        )
        if nxt is not None:
            self.editor.goto_line(nxt + 1)
        return ok

    def insert_python_cell_marker(self) -> None:
        """Insert a `# %%` Python cell marker at the cursor."""
        c = self.editor.textCursor()
        c.insertText("# %%\n")
        self.editor.setTextCursor(c)

    def run_script_document(self) -> bool:
        """Run a shell/batch/PowerShell/Node/Ruby/Perl/compiled script asynchronously in right pane."""
        from qm_runner import build_clean_subprocess_env, build_script_command

        proc = getattr(self, "_qm_process", None)
        if proc is not None and proc.state() != QProcess.ProcessState.NotRunning:
            self.statusBar().showMessage(
                "A job is already running (use Chem -> Stop Running QM Job)", 3500
            )
            return False

        if not self.save_file() or self.current_file is None:
            return False

        script_path = self.current_file
        exe, args, label, error_msg = build_script_command(
            script_path, self.editor.toPlainText()
        )
        if exe is None:
            self.statusBar().showMessage(
                error_msg or f"Cannot run {script_path.name}", 5000
            )
            return False

        out_ed = self._get_or_create_right_pane(
            title=f"{script_path.name} [Running]",
            scratch_key=f"script_run:{script_path.resolve()}",
        )
        out_ed.setPlainText(f"# Running {label}: {exe} {' '.join(args)}\n\n")
        out_ed.document().setModified(False)

        clean_env = build_clean_subprocess_env(exe)

        def _on_script_finished(exit_code: int, _exit_status, _append_chunk) -> None:
            out_ed.document().setModified(False)
            right_pane = self._pane_for_editor(out_ed)
            if right_pane is not None:
                right_pane.title_label.setText(f"{script_path.name} [Exit {exit_code}]")
            self.statusBar().showMessage(
                f"{label} finished (exit {exit_code}): {script_path.name}", 5000
            )

        if (
            self._start_streaming_process(
                exe,
                args,
                str(script_path.parent),
                out_ed,
                label,
                clean_env,
                on_finished=_on_script_finished,
            )
            is None
        ):
            return False

        self.statusBar().showMessage(f"Running {script_path.name} ({label})...", 4000)
        self.editor.setFocus()
        return True
