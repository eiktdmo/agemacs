"""Quantum Chemistry input format detection, AgyMolden-compatible executable discovery, and command builder."""

from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtGui import QBrush, QColor
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


QM_CODE_DISPLAY: dict[str, str] = {
    "orca": "ORCA",
    "gaussian": "Gaussian",
    "openlowdin": "openLOWDIN",
    "qchem": "Q-Chem",
    "psi4": "Psi4",
    "xtb": "xTB",
    "pyscf": "PySCF",
    "gamess": "GAMESS",
    "nwchem": "NWChem",
    "molpro": "Molpro",
}

_NON_QM_INPUT_EXTS = {
    ".tex", ".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json",
    ".log", ".out", ".pdf", ".sh", ".slurm", ".pbs", ".xyz", ".pdb",
    ".molden", ".fchk", ".bib", ".cls", ".sty", ".rst", ".yaml", ".yml",
}


class QMExecutableInfo(NamedTuple):
    code_key: str
    display_name: str
    binary_name: str
    found: bool
    resolved_path: str
    version_str: str
    message: str


def _normalize_code_key(code_key: str) -> str:
    k = (code_key or "").strip().lower()
    if "orca" in k:
        return "orca"
    if "gaussian" in k or "g16" in k or "g09" in k or "g03" in k:
        return "gaussian"
    if "pyscf" in k:
        return "pyscf"
    if "openlowdin" in k or "lowdin" in k or "apmo" in k:
        return "openlowdin"
    if "xtb" in k:
        return "xtb"
    if "qchem" in k or "q-chem" in k:
        return "qchem"
    if "psi4" in k:
        return "psi4"
    if "gamess" in k or "gms" in k:
        return "gamess"
    if "nwchem" in k:
        return "nwchem"
    if "molpro" in k:
        return "molpro"
    return k


def detect_qm_input_code(text: str, file_path: Path | None = None) -> str | None:
    """Identify the QM program for an input buffer, or None if not a QM input."""
    ext = file_path.suffix.lower() if file_path is not None else ""
    if ext in _NON_QM_INPUT_EXTS:
        return None
    if ext == ".py":
        if re.search(r"^\s*(?:import|from)\s+pyscf\b", text, re.MULTILINE):
            return "pyscf"
        return None

    low = text.lower()
    up = text.upper()
    lines = text.splitlines()

    if ext == ".lowdin" or (
        ("SYSTEM_DESCRIPTION" in up or ("GEOMETRY" in up and "END GEOMETRY" in up))
        and ("TASKS" in up or "CONTROL" in up or "EXTENDED_BASIS" in up)
    ):
        return "openlowdin"

    if ext in (".gjf", ".com"):
        if "***," in text or "geometry={" in low:
            return "molpro"
        return "gaussian"

    if ext == ".qcin" or ("$molecule" in low and "$rem" in low):
        return "qchem"

    if ext == ".gms" or ("$contrl" in low or ("$basis" in low and "$data" in low)):
        return "gamess"

    if ext in (".nw", ".nwi") or (
        re.search(r"^\s*geometry\b", low, re.MULTILINE)
        and re.search(r"^\s*basis\b", low, re.MULTILINE)
        and re.search(r"^\s*task\s+", low, re.MULTILINE)
    ):
        return "nwchem"

    if ext == ".mol" or (
        ("geometry={" in low or "***," in text)
        and ("basis=" in low or "{hf" in low or "{df-hf" in low or "{ccsd" in low)
    ):
        return "molpro"

    if (
        re.search(r"^\s*molecule\s+\w*\s*\{", low, re.MULTILINE)
        and re.search(r"(?:energy|optimize|frequency|gradient|properties)\s*\(|^\s*set\s+", low, re.MULTILINE)
    ):
        return "psi4"

    # ORCA: ! keyword line, * xyz / * xyzfile / * int, or %pal/%maxcore/%scf/%tddft/%geom
    has_orca_bang = any(re.match(r"^\s*!\s*[A-Za-z0-9_]", ln) for ln in lines[:40])
    has_orca_xyz = bool(re.search(r"^\s*\*\s*(?:xyz|xyzfile|int|gzmt)\b", low, re.MULTILINE))
    has_orca_block = bool(re.search(r"^\s*%(?:pal|maxcore|scf|tddft|geom|basis|mp2|mdci|cpcm)\b", low, re.MULTILINE))
    if has_orca_bang or has_orca_xyz or has_orca_block:
        return "orca"

    # Gaussian by content: # route line + (%mem/%nprocshared/%chk or blank-separated charge/mult)
    has_gaus_route = any(re.match(r"^\s*#[pntPNT]?(?:\s+[A-Za-z0-9_/()=-]+)", ln) for ln in lines[:30])
    has_gaus_link0 = bool(re.search(r"^\s*%(?:nprocshared|mem|chk|rwf)\b", low, re.MULTILINE))
    if has_gaus_route and (has_gaus_link0 or "\n\n" in text):
        return "gaussian"

    if ext == ".xcontrol" or "$chrg" in low or "$uhf" in low or "# run with: xtb" in low:
        return "xtb"

    return None


def _get_qm_settings() -> QSettings:
    """Shared QSettings store compatible with AgyMolden (QMExecutableRoutes)."""
    return QSettings("AgyMolden", "QMExecutableRoutes")


def get_qm_route(code_key: str) -> str:
    key = _normalize_code_key(code_key)
    return str(_get_qm_settings().value(f"route_{key}", "") or "")


def save_qm_route(code_key: str, route: str) -> None:
    key = _normalize_code_key(code_key)
    _get_qm_settings().setValue(f"route_{key}", route.strip())


def _glob_candidates(*patterns: str) -> list[str]:
    out: list[str] = []
    for pat in patterns:
        out.extend(sorted(glob.glob(os.path.expanduser(pat)), reverse=True))
    return out


def _dedupe_paths(paths: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for p in paths:
        if not p:
            continue
        norm = os.path.normpath(os.path.expanduser(p))
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
    return out


def _env_var_candidates(var_names: tuple[str, ...], bin_names: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for var in var_names:
        val = os.environ.get(var, "").strip()
        if not val:
            continue
        expanded = os.path.expanduser(val)
        if os.path.isfile(expanded):
            out.append(expanded)
        elif os.path.isdir(expanded):
            for b in bin_names:
                out.append(os.path.join(expanded, b))
                out.append(os.path.join(expanded, "bin", b))
    return out


def _target_binary_names(key: str) -> tuple[str, ...]:
    if key == "orca":
        return ("orca.exe", "orca") if os.name == "nt" else ("orca",)
    if key == "gaussian":
        return ("g16.exe", "g09.exe", "g03.exe") if os.name == "nt" else ("g16", "g09", "g03")
    if key == "pyscf":
        return ("python.exe", "python3", "python") if os.name == "nt" else ("python3", "python")
    if key == "openlowdin":
        return ("openlowdin", "lowdin")
    if key == "xtb":
        return ("xtb.exe", "xtb") if os.name == "nt" else ("xtb",)
    if key == "qchem":
        return ("qchem",)
    if key == "psi4":
        return ("psi4",)
    if key == "gamess":
        return ("rungms", "gamess")
    if key == "nwchem":
        return ("nwchem",)
    if key == "molpro":
        return ("molpro",)
    return (key,)


def _check_binary(path: str) -> bool:
    if not (path and os.path.isfile(path)):
        return False
    if os.name == "nt":
        ext = os.path.splitext(path)[1].lower()
        if ext in (".exe", ".bat", ".cmd", ""):
            return True
    return bool(os.access(path, os.X_OK))


def _check_python_pyscf(python_path: str) -> tuple[bool, str]:
    if not _check_binary(python_path):
        return False, ""
    try:
        proc = subprocess.run(
            [python_path, "-c", "import pyscf; print(getattr(pyscf, '__version__', 'available'))"],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if proc.returncode == 0:
            return True, f"PySCF v{proc.stdout.strip()}"
    except Exception:
        pass
    return False, ""


def _probe_paths(key: str) -> list[str]:
    key = _normalize_code_key(key)
    bin_names = _target_binary_names(key)
    if key == "orca":
        env_c = _env_var_candidates(("ORCA_BIN", "ORCA_HOME", "ORCA_DIR", "EBROOTORCA"), bin_names)
        globs = _glob_candidates(
            "~/orca*/orca", "~/orca*/bin/orca",
            "~/Programs/orca*/orca", "~/Programs/orca*/bin/orca",
            "~/programs/orca*/orca", "~/programs/orca*/bin/orca",
            "~/Software/orca*/orca", "~/software/orca*/orca",
            "~/.local/bin/orca", "~/bin/orca",
            "/opt/orca*/orca", "/opt/orca*/bin/orca",
            "/usr/local/orca*/orca", "/usr/local/bin/orca", "/usr/bin/orca",
            "/Applications/orca*/orca", "~/Applications/orca*/orca", "/opt/homebrew/bin/orca",
            "~/orca*/orca.exe", "~/Downloads/orca*/orca.exe",
            "C:/orca*/orca.exe", "C:/Program Files/orca*/orca.exe", "D:/orca*/orca.exe",
        )
        return _dedupe_paths(env_c + [shutil.which("orca") or ""] + globs)
    if key == "gaussian":
        env_c = _env_var_candidates(("g16root", "g09root", "g03root", "GAUSS_EXEDIR", "EBROOTGAUSSIAN"), bin_names)
        which_c = [shutil.which(b) or "" for b in bin_names]
        globs = _glob_candidates(
            "~/g16*/g16", "~/g09*/g09",
            "~/Programs/g16*/g16", "~/Programs/g09*/g09",
            "~/Programs/gaussian*/g16/g16", "~/Programs/gaussian*/g09/g09", "~/Programs/gaussian*/g03/g03",
            "~/programs/g16*/g16", "~/programs/g09*/g09",
            "~/programs/gaussian*/g16/g16", "~/programs/gaussian*/g09/g09", "~/programs/gaussian*/g03/g03",
            "~/.local/bin/g16", "~/.local/bin/g09",
            "/opt/g16*/g16", "/opt/g09*/g09",
            "/opt/gaussian*/g16/g16", "/opt/gaussian*/g09/g09", "/opt/gaussian*/g03/g03",
            "/usr/local/bin/g16", "/usr/local/bin/g09", "/usr/bin/g16", "/usr/bin/g09",
            "/Applications/g16*/g16", "/Applications/g09*/g09",
            "C:/G16W/g16.exe", "C:/G09W/g09.exe",
            "C:/Program Files/G16W/g16.exe", "C:/Program Files (x86)/G16W/g16.exe", "D:/G16W/g16.exe",
        )
        return _dedupe_paths(env_c + which_c + globs)
    if key == "pyscf":
        cands = [
            sys.executable,
            os.path.abspath(".venv/bin/python"),
            os.path.abspath("venv/bin/python"),
            os.path.abspath(".venv/Scripts/python.exe"),
            os.path.abspath("venv/Scripts/python.exe"),
            shutil.which("python3") or "",
            shutil.which("python") or "",
        ]
        envs = _glob_candidates(
            "~/.venv/bin/python", "~/venv/bin/python", "~/venvs/*/bin/python",
            "~/Programs/*/.venv/bin/python",
            "~/.venv/Scripts/python.exe", "~/venv/Scripts/python.exe",
        )
        return _dedupe_paths(cands + envs)
    if key == "openlowdin":
        env_c = _env_var_candidates(("OPENLOWDIN_HOME", "LOWDIN_HOME", "OPENLOWDIN_DIR"), bin_names)
        globs = _glob_candidates(
            "~/openlowdin*/openlowdin", "~/openlowdin*/bin/openlowdin",
            "~/Programs/openlowdin*/openlowdin", "~/Programs/openlowdin*/bin/openlowdin",
            "~/programs/openlowdin*/openlowdin", "~/programs/openlowdin*/bin/openlowdin",
            "~/.local/bin/openlowdin", "/opt/openlowdin*/bin/openlowdin",
            "/usr/local/bin/openlowdin", "/usr/bin/openlowdin",
        )
        return _dedupe_paths(env_c + [shutil.which("openlowdin") or "", shutil.which("lowdin") or ""] + globs)
    if key == "xtb":
        env_c = _env_var_candidates(("XTBHOME", "XTB_HOME", "EBROOTXTB"), bin_names)
        globs = _glob_candidates(
            "~/.agymolden/bin/xtb", "~/.agymolden/bin/xtb*/bin/xtb",
            "~/Programs/xtb*/bin/xtb", "~/programs/xtb*/bin/xtb",
            "~/.local/bin/xtb", "/opt/xtb*/bin/xtb", "/usr/local/bin/xtb", "/usr/bin/xtb",
            "/opt/homebrew/bin/xtb",
            "~/.agymolden/bin/xtb.exe", "C:/xtb*/bin/xtb.exe",
        )
        return _dedupe_paths(env_c + [shutil.which("xtb") or ""] + globs)
    if key == "qchem":
        env_c = _env_var_candidates(("QC", "QCHEM_HOME", "EBROOTQCHEM"), bin_names)
        globs = _glob_candidates(
            "~/Programs/qchem*/bin/qchem", "~/programs/qchem*/bin/qchem",
            "~/.local/bin/qchem", "/opt/qchem*/bin/qchem", "/usr/local/bin/qchem", "/usr/bin/qchem",
            "/Applications/qchem*/bin/qchem", "/opt/homebrew/bin/qchem",
        )
        return _dedupe_paths(env_c + [shutil.which("qchem") or ""] + globs)
    if key == "psi4":
        env_c = _env_var_candidates(("PSI4_HOME", "PSI_HOME", "EBROOTPSI4"), bin_names)
        globs = _glob_candidates(
            "~/Programs/psi4*/bin/psi4", "~/programs/psi4*/bin/psi4",
            "~/.local/bin/psi4", "/opt/psi4*/bin/psi4", "/usr/local/bin/psi4", "/usr/bin/psi4",
            "/opt/homebrew/bin/psi4",
        )
        return _dedupe_paths(env_c + [shutil.which("psi4") or ""] + globs)
    return _dedupe_paths([shutil.which(b) or "" for b in bin_names])


def _resolve_custom_route(route_to_try: str, key: str) -> tuple[str, str]:
    expanded = os.path.expanduser(route_to_try.strip())
    bin_names = _target_binary_names(key)
    if os.path.isdir(expanded):
        for b in bin_names:
            for cand in (os.path.join(expanded, b), os.path.join(expanded, "bin", b)):
                if os.path.isfile(cand):
                    return cand, cand
        return os.path.join(expanded, bin_names[0]), expanded
    if os.path.isfile(expanded):
        return expanded, expanded
    try:
        tokens = shlex.split(route_to_try)
    except ValueError:
        tokens = route_to_try.split()
    first_token = os.path.expanduser(tokens[0]) if tokens else expanded
    return first_token, route_to_try


def detect_qm_executable(code_key: str, custom_route: str | None = None) -> QMExecutableInfo:
    """Detect QM executable using saved QSettings (shared with AgyMolden), PATH, and common dirs."""
    key = _normalize_code_key(code_key)
    disp = QM_CODE_DISPLAY.get(key, key.capitalize())
    bin_name = " / ".join(_target_binary_names(key))

    route_to_try = (custom_route or "").strip() or get_qm_route(key)
    if route_to_try:
        first_token, normalized_route = _resolve_custom_route(route_to_try, key)
        resolved_bin = shutil.which(first_token) or (
            first_token if (os.path.isabs(first_token) or os.path.isfile(first_token)) else None
        )
        if key == "pyscf":
            ok, ver = _check_python_pyscf(first_token)
            if ok:
                return QMExecutableInfo(key, disp, bin_name, True, normalized_route, ver, f"Found {ver} at {normalized_route}")
            if _check_binary(first_token):
                return QMExecutableInfo(key, disp, bin_name, False, normalized_route, "", f"Python at {first_token} cannot import pyscf")
        elif resolved_bin and _check_binary(resolved_bin):
            return QMExecutableInfo(key, disp, bin_name, True, normalized_route, "", f"Configured route found: {normalized_route}")
        elif shutil.which(first_token):
            return QMExecutableInfo(key, disp, bin_name, True, normalized_route, "", f"Found in PATH: {normalized_route}")
        return QMExecutableInfo(key, disp, bin_name, False, normalized_route, "", f"Configured route not found: {route_to_try}")

    for cand in _probe_paths(key):
        if not cand:
            continue
        if key == "pyscf":
            ok, ver = _check_python_pyscf(cand)
            if ok:
                return QMExecutableInfo(key, disp, bin_name, True, cand, ver, f"Found {ver} at {cand}")
        elif _check_binary(cand):
            return QMExecutableInfo(key, disp, bin_name, True, cand, "", f"Found {disp} at {cand}")

    return QMExecutableInfo(
        key, disp, bin_name, False, "", "",
        f"{disp} executable ({bin_name}) not found. Configure its path in Chem -> Configure QM Engines...",
    )


def search_qm_executable_anywhere(code_key: str, max_depth: int = 5, timeout_sec: float = 4.0) -> list[str]:
    """Search home and standard install folders for a QM executable."""
    key = _normalize_code_key(code_key)
    bin_set = set(_target_binary_names(key))
    found: list[str] = []
    seen: set[str] = set()

    def _record(path: str) -> None:
        norm = os.path.normpath(os.path.abspath(path))
        if norm in seen or not _check_binary(norm):
            return
        if key == "pyscf":
            ok, _ = _check_python_pyscf(norm)
            if not ok:
                return
        seen.add(norm)
        found.append(norm)

    for cand in _probe_paths(key):
        _record(cand)
    if key == "pyscf" and found:
        return found

    if os.name == "nt":
        roots = [os.path.expanduser("~"), "C:/", "D:/", "C:/Program Files", "C:/Program Files (x86)"]
    elif sys.platform == "darwin":
        roots = [os.path.expanduser("~"), "/Applications", "/opt/homebrew/bin", "/opt", "/usr/local"]
    else:
        roots = [os.path.expanduser("~"), "/opt", "/usr/local", "/usr/bin"]
    prune = {".git", ".venv", "venv", "__pycache__", "node_modules", ".cache", "Trash", "proc", "sys", "dev", "tmp", "var"}
    visited: set[tuple[int, int]] = set()
    deadline = time.monotonic() + max(0.5, timeout_sec)

    def _walk(d: str, depth: int) -> None:
        if depth > max_depth or time.monotonic() > deadline:
            return
        try:
            st = os.stat(d)
            did = (st.st_dev, st.st_ino)
            if did in visited:
                return
            visited.add(did)
            with os.scandir(d) as it:
                subs: list[str] = []
                for entry in it:
                    if time.monotonic() > deadline:
                        return
                    if entry.name in bin_set and entry.is_file():
                        _record(entry.path)
                    elif entry.is_dir(follow_symlinks=False) and entry.name not in prune:
                        subs.append(entry.path)
                subs.sort(key=lambda p: (0 if key in os.path.basename(p).lower() else 1, os.path.basename(p).lower()))
                for sub in subs:
                    _walk(sub, depth + 1)
        except OSError:
            return

    for r in roots:
        if os.path.isdir(os.path.expanduser(r)):
            _walk(os.path.expanduser(r), 0)
    found.sort(reverse=True)
    return found


def _gaussian_env(exe: str, work_dir: str) -> dict[str, str]:
    env: dict[str, str] = {}
    exe_path = os.path.abspath(exe) if os.path.isabs(exe) else (shutil.which(exe) or exe)
    if os.path.isfile(exe_path):
        g_dir = os.path.dirname(exe_path)
        g_root = os.path.dirname(g_dir)
        is_g16 = "g16" in exe_path.lower()
        is_g09 = "g09" in exe_path.lower()
        root_var = "g16root" if is_g16 else ("g09root" if is_g09 else "g03root")
        basis_var = "G16BASIS" if is_g16 else ("G09BASIS" if is_g09 else "G03BASIS")
        if not os.environ.get("GAUSS_EXEDIR"):
            env["GAUSS_EXEDIR"] = f"{g_dir}/bsd:{g_dir}"
            env[root_var] = g_root
            env["GAUSS_LEXEDIR"] = f"{g_dir}/linda-exe"
            env["GAUSS_ARCHDIR"] = f"{g_dir}/arch"
            env["GAUSS_BSDDIR"] = f"{g_dir}/bsd"
            env[basis_var] = f"{g_dir}/basis"
        scr_dir = os.environ.get("GAUSS_SCRDIR") or os.path.join(work_dir, "scratch")
        try:
            os.makedirs(scr_dir, exist_ok=True)
        except OSError:
            scr_dir = work_dir
        env["GAUSS_SCRDIR"] = scr_dir
        curr_path = os.environ.get("PATH", "")
        if g_dir not in curr_path:
            env["PATH"] = f"{g_root}/gauopen:{g_dir}/bsd:{g_dir}:{curr_path}"
        curr_ld = os.environ.get("LD_LIBRARY_PATH", "")
        if g_dir not in curr_ld:
            env["LD_LIBRARY_PATH"] = f"{g_dir}/bsd:{g_dir}:{curr_ld}"
    return env


def build_qm_command(
    code_key: str,
    input_file: Path,
    custom_route: str | None = None,
) -> tuple[str, list[str], Path, bool, dict[str, str], bool]:
    """Return (exe, args, output_file, use_stdin, extra_env, file_output_mode)."""
    key = _normalize_code_key(code_key)
    info = detect_qm_executable(key, custom_route=custom_route)
    route_str = (info.resolved_path or _target_binary_names(key)[0]).strip()
    if os.path.isfile(route_str):
        exe = route_str
        extra_args: list[str] = []
    else:
        tokens = shlex.split(route_str, posix=(os.name != "nt")) if route_str else []
        exe = tokens[0] if tokens else key
        extra_args = tokens[1:]

    inp_str = str(input_file)
    stem_path = input_file.with_suffix("")
    use_stdin = False
    file_output_mode = False
    extra_env: dict[str, str] = {}

    if key == "gaussian":
        out_file = Path(f"{stem_path}.log")
        extra_env = _gaussian_env(exe, str(input_file.parent))
        if not extra_args and os.name != "nt":
            args: list[str] = []
            use_stdin = True
        else:
            args = extra_args + [inp_str]
    elif key == "pyscf":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-u", inp_str]
    elif key == "openlowdin":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-i", inp_str]
    elif key == "qchem":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + [inp_str, str(out_file)]
        file_output_mode = True
    elif key == "psi4":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + [inp_str, str(out_file)]
        file_output_mode = True
    elif key == "molpro":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-o", str(out_file), inp_str]
        file_output_mode = True
    else:
        out_file = Path(f"{stem_path}.out")
        args = extra_args + [inp_str]

    return exe, args, out_file, use_stdin, extra_env, file_output_mode


def get_qm_setup_guide(platform_name: str | None = None) -> str:
    """Return newcomer-friendly instructions for locating/configuring QM executables on each OS."""
    plat = platform_name or sys.platform
    if plat == "win32":
        return (
            "Windows quick setup:\n"
            "1. Click 'Search System for Missing Engines' below (scans Home, C:\\, D:\\, Program Files).\n"
            "2. Or click 'Folder...' and pick the install folder (e.g. C:\\orca_6_0_0 or C:\\G16W), "
            "or 'Browse...' to pick the .exe directly (e.g. orca.exe, g16.exe).\n"
            "3. Click Save — AgyEditor and AgyMolden share these paths automatically."
        )
    if plat == "darwin":
        return (
            "macOS quick setup:\n"
            "1. Click 'Search System for Missing Engines' below (scans Home, /Applications, /opt/homebrew, /usr/local).\n"
            "2. Or click 'Folder...' and pick the program folder (e.g. /Applications/orca), "
            "or 'Browse...' to pick the binary directly.\n"
            "3. Click Save — AgyEditor and AgyMolden share these paths automatically."
        )
    return (
        "Linux / WSL quick setup:\n"
        "1. Click 'Search System for Missing Engines' below (scans ~, /opt, /usr/local, /usr/bin).\n"
        "2. Or click 'Folder...' and pick the install folder (e.g. ~/Programs/orca_6_0_1), "
        "or 'Browse...' to pick the binary directly.\n"
        "3. Click Save — AgyEditor and AgyMolden share these paths automatically."
    )


class QMEnginesDialog(QDialog):
    """Configuration dialog for QM executable paths/routes (shared with AgyMolden)."""

    _CODES = ["orca", "gaussian", "openlowdin", "pyscf", "xtb", "qchem", "psi4", "gamess", "nwchem", "molpro"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Configure Quantum Chemistry Engines")
        self.resize(820, 480)
        vbox = QVBoxLayout(self)
        vbox.setSpacing(10)

        lbl = QLabel(
            "<b>Quantum Chemistry Executable Routes</b><br>"
            "Leave blank for auto-detection, click <b>Search System</b>, or pick an executable/folder below."
        )
        lbl.setWordWrap(True)
        vbox.addWidget(lbl)

        self.table = QTableWidget(len(self._CODES), 5, self)
        self.table.setHorizontalHeaderLabels(["QM Program", "Status", "Executable Path / Command Route", "Browse", "Folder"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        self.table.verticalHeader().setVisible(False)
        vbox.addWidget(self.table, 1)

        self._edits: dict[str, QLineEdit] = {}
        self._status_items: dict[str, QTableWidgetItem] = {}

        for row, key in enumerate(self._CODES):
            info = detect_qm_executable(key)
            name_it = QTableWidgetItem(info.display_name)
            name_it.setFlags(name_it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 0, name_it)

            st_it = QTableWidgetItem("")
            st_it.setFlags(st_it.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.table.setItem(row, 1, st_it)
            self._status_items[key] = st_it

            ed = QLineEdit(get_qm_route(key))
            ed.setPlaceholderText(info.resolved_path or f"Auto-detect ({info.binary_name})")
            ed.textChanged.connect(lambda _t, k=key: self._refresh_row(k))
            self.table.setCellWidget(row, 2, ed)
            self._edits[key] = ed

            btn = QPushButton("Browse...")
            btn.setToolTip(f"Select {info.display_name} executable file")
            btn.clicked.connect(lambda _c=False, k=key: self._browse_code(k))
            self.table.setCellWidget(row, 3, btn)

            btn_dir = QPushButton("Folder...")
            btn_dir.setToolTip(f"Select {info.display_name} installation folder")
            btn_dir.clicked.connect(lambda _c=False, k=key: self._browse_folder(k))
            self.table.setCellWidget(row, 4, btn_dir)
            self._refresh_row(key)

        guide_lbl = QLabel(get_qm_setup_guide())
        guide_lbl.setWordWrap(True)
        vbox.addWidget(guide_lbl)

        act_row = QHBoxLayout()
        btn_search = QPushButton("Search System for Missing Engines")
        btn_search.clicked.connect(self._search_system)
        act_row.addWidget(btn_search)
        act_row.addStretch(1)
        vbox.addLayout(act_row)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._save_and_accept)
        btns.rejected.connect(self.reject)
        vbox.addWidget(btns)

    def _refresh_row(self, key: str) -> None:
        ed = self._edits[key]
        custom = ed.text().strip()
        info = detect_qm_executable(key, custom_route=custom or None)
        st_it = self._status_items[key]
        if info.found:
            st_it.setText("Found")
            st_it.setForeground(QBrush(QColor("#10b981")))
        else:
            st_it.setText("Not Found")
            st_it.setForeground(QBrush(QColor("#f59e0b")))
        st_it.setToolTip(info.message)
        if not custom and info.resolved_path:
            ed.setPlaceholderText(info.resolved_path)

    def _browse_code(self, key: str) -> None:
        filt = "Executables (*.exe *.bat *.cmd);;All Files (*)" if os.name == "nt" else "All Files (*)"
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Select {QM_CODE_DISPLAY.get(key, key)} Executable",
            os.path.expanduser("~"),
            filt,
        )
        if path:
            self._edits[key].setText(path)
            self._refresh_row(key)

    def _browse_folder(self, key: str) -> None:
        folder = QFileDialog.getExistingDirectory(
            self,
            f"Select {QM_CODE_DISPLAY.get(key, key)} Installation Folder",
            os.path.expanduser("~"),
        )
        if folder:
            _tok, resolved = _resolve_custom_route(folder, key)
            self._edits[key].setText(resolved)
            self._refresh_row(key)

    def _search_system(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        found_any: list[str] = []
        try:
            for key in self._CODES:
                cur = detect_qm_executable(key, custom_route=self._edits[key].text().strip() or None)
                if not cur.found:
                    matches = search_qm_executable_anywhere(key, timeout_sec=3.0)
                    if matches:
                        self._edits[key].setText(matches[0])
                        self._refresh_row(key)
                        found_any.append(f"{cur.display_name}: {matches[0]}")
        finally:
            QApplication.restoreOverrideCursor()
        if found_any:
            QMessageBox.information(self, "Engines Found", "Found:\n\n" + "\n".join(found_any))
        else:
            QMessageBox.information(self, "Search Complete", "No additional QM executables found.")

    def _save_and_accept(self) -> None:
        for key, ed in self._edits.items():
            save_qm_route(key, ed.text())
        self.accept()
