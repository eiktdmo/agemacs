"""Quantum Chemistry input format detection, AgyMolden-compatible executable discovery, and command builder."""

from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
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


def extract_python_cell(text: str, cursor_line: int) -> tuple[str, int, int] | None:
    """If *text* contains Jupyter-style ``# %%`` cell markers, return ``(code, start_line, end_line)``
    for the cell containing 1-based *cursor_line*; otherwise return ``None``."""
    lines = text.splitlines()
    markers = [
        i + 1 for i, ln in enumerate(lines) if re.match(r"^\s*#\s*%%(?:\s|$)", ln)
    ]
    if not markers:
        return None
    cur = max(1, min(len(lines), cursor_line))
    start = 1
    for m in markers:
        if m <= cur:
            start = m
        else:
            break
    end = len(lines)
    for m in markers:
        if m > start:
            end = m - 1
            break
    cell_lines = lines[start - 1 : end]
    if cell_lines and re.match(r"^\s*#\s*%%(?:\s|$)", cell_lines[0]):
        cell_lines = cell_lines[1:]
    return ("\n".join(cell_lines).strip("\n"), start, end)


def next_python_cell_line(text: str, cursor_line: int) -> int | None:
    """Return 1-based line number of the next `# %%` marker after *cursor_line*, or None."""
    for idx, ln in enumerate(text.splitlines(), start=1):
        if idx > cursor_line and re.match(r"^\s*#\s*%%(?:\s|$)", ln):
            return idx
    return None


def prev_python_cell_line(text: str, cursor_line: int) -> int | None:
    """Return 1-based line number of the previous `# %%` marker before *cursor_line*, or None."""
    prev: int | None = None
    for idx, ln in enumerate(text.splitlines(), start=1):
        if idx >= cursor_line:
            break
        if re.match(r"^\s*#\s*%%(?:\s|$)", ln):
            prev = idx
    return prev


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
    "python": "Python",
}

_NON_QM_INPUT_EXTS = {
    ".tex",
    ".ltx",
    ".dtx",
    ".md",
    ".markdown",
    ".html",
    ".htm",
    ".xhtml",
    ".svg",
    ".xml",
    ".csv",
    ".tsv",
    ".json",
    ".log",
    ".out",
    ".pdf",
    ".sh",
    ".bash",
    ".zsh",
    ".ksh",
    ".fish",
    ".bat",
    ".cmd",
    ".ps1",
    ".slurm",
    ".pbs",
    ".xyz",
    ".pdb",
    ".molden",
    ".fchk",
    ".bib",
    ".cls",
    ".sty",
    ".rst",
    ".yaml",
    ".yml",
    ".txt",
    ".text",
    ".toml",
    ".ini",
    ".cfg",
    ".conf",
    ".css",
    ".sql",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".rb",
    ".pl",
    ".r",
    ".jl",
    ".lua",
    ".php",
    ".go",
    ".rs",
    ".c",
    ".h",
    ".cpp",
    ".hpp",
    ".cc",
    ".cxx",
    ".f90",
    ".f95",
    ".awk",
    ".tcl",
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
    if "python" in k:
        return "python"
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

    if re.search(r"^\s*molecule\s+\w*\s*\{", low, re.MULTILINE) and re.search(
        r"(?:energy|optimize|frequency|gradient|properties)\s*\(|^\s*set\s+",
        low,
        re.MULTILINE,
    ):
        return "psi4"

    # ORCA: ! keyword line, * xyz / * xyzfile / * int, or %pal/%maxcore/%scf/%tddft/%geom
    has_orca_bang = any(re.match(r"^\s*!\s*[A-Za-z0-9_]", ln) for ln in lines[:40])
    has_orca_xyz = bool(
        re.search(r"^\s*\*\s*(?:xyz|xyzfile|int|gzmt)\b", low, re.MULTILINE)
    )
    has_orca_block = bool(
        re.search(
            r"^\s*%(?:pal|maxcore|scf|tddft|geom|basis|mp2|mdci|cpcm)\b",
            low,
            re.MULTILINE,
        )
    )
    if has_orca_bang or has_orca_xyz or has_orca_block:
        return "orca"

    # Gaussian by content: # route line + (%mem/%nprocshared/%chk or blank-separated charge/mult)
    has_gaus_route = any(
        re.match(r"^\s*#[pntPNT]?(?:\s+[A-Za-z0-9_/()=-]+)", ln) for ln in lines[:30]
    )
    has_gaus_link0 = bool(
        re.search(r"^\s*%(?:nprocshared|mem|chk|rwf)\b", low, re.MULTILINE)
    )
    if has_gaus_route and (has_gaus_link0 or "\n\n" in text):
        return "gaussian"

    if (
        ext == ".xcontrol"
        or "$chrg" in low
        or "$uhf" in low
        or "# run with: xtb" in low
    ):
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


def _env_var_candidates(
    var_names: tuple[str, ...], bin_names: tuple[str, ...]
) -> list[str]:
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
        return (
            ("g16.exe", "g09.exe", "g03.exe")
            if os.name == "nt"
            else ("g16", "g09", "g03")
        )
    if key == "pyscf":
        return (
            ("python.exe", "python3", "python")
            if os.name == "nt"
            else ("python3", "python")
        )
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
    if key == "python":
        return (
            ("python.exe", "python3.exe", "python3", "python")
            if os.name == "nt"
            else ("python3", "python")
        )
    return (key,)


_USER_SEARCH_PATH_CACHE: str | None = None
_APPIMAGE_STRIP_VARS = (
    "APPIMAGE",
    "APPDIR",
    "ARGV0",
    "OWD",
    "PYTHONHOME",
    "QT_PLUGIN_PATH",
    "QML2_IMPORT_PATH",
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "GSETTINGS_SCHEMA_DIR",
    "PERLLIB",
)


_CONDA_PATH_TOKENS = (
    "conda",
    "anaconda",
    "miniconda",
    "mambaforge",
    "miniforge",
    "micromamba",
    "mamba",
)
_CONDA_STRIP_VARS = (
    "CONDA_PREFIX",
    "CONDA_DEFAULT_ENV",
    "CONDA_EXE",
    "CONDA_PYTHON_EXE",
    "CONDA_SHLVL",
    "CONDA_PROMPT_MODIFIER",
    "_CE_CONDA",
    "_CE_M",
    "MAMBA_ROOT_PREFIX",
    "MAMBA_EXE",
)


def _is_conda_path(path_str: str) -> bool:
    """Return True if path_str belongs to a Conda/Anaconda/Mamba installation."""
    if not path_str:
        return False
    low = os.path.normpath(os.path.expanduser(path_str)).lower()
    parts = [seg for seg in low.replace("\\", "/").split("/") if seg]
    return any(tok in seg for seg in parts for tok in _CONDA_PATH_TOKENS)


def _is_frozen_or_appimage() -> bool:
    return bool(
        getattr(sys, "frozen", False)
        or os.environ.get("APPIMAGE")
        or os.environ.get("APPDIR")
    )


def _internal_mount_prefixes() -> list[str]:
    prefixes: list[str] = []
    for cand in (os.environ.get("APPDIR", ""), getattr(sys, "_MEIPASS", "")):
        if cand:
            prefixes.append(os.path.normpath(os.path.abspath(cand)))
    return prefixes


def _strip_mount_entries(raw_val: str, extra_prefixes: list[str] | None = None) -> str:
    if not raw_val:
        return ""
    prefixes = _internal_mount_prefixes() + (extra_prefixes or [])
    out: list[str] = []
    seen: set[str] = set()
    for part in raw_val.split(os.pathsep):
        p = part.strip()
        if not p:
            continue
        norm = os.path.normpath(p)
        if _is_conda_path(norm):
            continue
        if any(
            norm == pref or norm.startswith(pref + os.sep) or "/.mount_" in norm
            for pref in prefixes
        ):
            continue
        if norm not in seen:
            seen.add(norm)
            out.append(p)
    return os.pathsep.join(out)


def _clean_base_env() -> dict[str, str]:
    """Return os.environ stripped of AppImage/PyInstaller/Conda overrides and GUI LD_PRELOAD."""
    env = dict(os.environ)
    for var in _APPIMAGE_STRIP_VARS + _CONDA_STRIP_VARS:
        env.pop(var, None)

    if "_AGYMOLDEN_ORIG_LD_PRELOAD" in env:
        orig_preload = env.pop("_AGYMOLDEN_ORIG_LD_PRELOAD", "")
        env.pop("_AGYMOLDEN_LIBSTDCPP_CHECKED", None)
        if orig_preload:
            env["LD_PRELOAD"] = orig_preload
        else:
            env.pop("LD_PRELOAD", None)

    orig_ld = os.environ.get("APPIMAGE_ORIG_LD_LIBRARY_PATH")
    if orig_ld is not None:
        cleaned_ld = _strip_mount_entries(orig_ld)
        if cleaned_ld:
            env["LD_LIBRARY_PATH"] = cleaned_ld
        else:
            env.pop("LD_LIBRARY_PATH", None)
    elif "LD_LIBRARY_PATH" in env:
        cleaned_ld = _strip_mount_entries(env["LD_LIBRARY_PATH"])
        if cleaned_ld:
            env["LD_LIBRARY_PATH"] = cleaned_ld
        else:
            env.pop("LD_LIBRARY_PATH", None)

    for var in ("DYLD_LIBRARY_PATH", "PYTHONPATH"):
        if var in env:
            cleaned = _strip_mount_entries(env[var])
            if cleaned:
                env[var] = cleaned
            else:
                env.pop(var, None)

    if "PATH" in env:
        env["PATH"] = _strip_mount_entries(env["PATH"])
    return env


def _merge_path_entries(*path_strings: str) -> str:
    merged: list[str] = []
    seen: set[str] = set()
    for ps in path_strings:
        if not ps:
            continue
        for item in ps.split(os.pathsep):
            item = item.strip()
            if not item:
                continue
            norm = os.path.normpath(os.path.expanduser(item))
            if norm not in seen:
                seen.add(norm)
                merged.append(norm)
    return os.pathsep.join(merged)


def _parse_shell_rc_paths() -> list[str]:
    out: list[str] = []
    for rc_name in (".bashrc", ".zshrc", ".bash_profile", ".profile"):
        rc_path = Path.home() / rc_name
        if not rc_path.is_file():
            continue
        try:
            text = rc_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in re.finditer(
            r'^\s*(?:export\s+)?PATH\s*=\s*["\']?([^"\'#\n]+)', text, re.MULTILINE
        ):
            for seg in m.group(1).split(":"):
                seg = seg.strip()
                if not seg or seg.startswith("$") or "${" in seg:
                    continue
                exp = os.path.expanduser(seg)
                if os.path.isdir(exp):
                    out.append(exp)
    return out


def get_user_search_path(force_refresh: bool = False) -> str:
    """Return user PATH augmented with OS registry/login-shell/standard binary dirs."""
    global _USER_SEARCH_PATH_CACHE
    if _USER_SEARCH_PATH_CACHE is not None and not force_refresh:
        return _USER_SEARCH_PATH_CACHE

    base_path = _strip_mount_entries(os.environ.get("PATH", ""))
    parts: list[str] = [base_path]

    if os.name == "nt":
        try:
            import winreg  # type: ignore

            for root, subkey in (
                (winreg.HKEY_CURRENT_USER, r"Environment"),
                (
                    winreg.HKEY_LOCAL_MACHINE,
                    r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
                ),
            ):
                try:
                    with winreg.OpenKey(root, subkey) as k:
                        val, _ = winreg.QueryValueEx(k, "Path")
                        if val:
                            parts.append(os.path.expandvars(str(val)))
                except OSError:
                    pass
        except ImportError:
            pass
        parts.extend(
            _glob_candidates(
                "~/AppData/Local/Programs/Python/Python3*", "~/scoop/shims"
            )
        )
        appdata = os.environ.get("APPDATA", "")
        localapp = os.environ.get("LOCALAPPDATA", "")
        win_extra = [
            os.path.join(appdata, "TinyTeX", "bin", "windows") if appdata else "",
            os.path.join(localapp, "Programs", "MiKTeX", "miktex", "bin", "x64")
            if localapp
            else "",
            "C:/Program Files/MiKTeX/miktex/bin/x64",
            "C:/Program Files/nodejs",
            "C:/Program Files/Git/bin",
            os.path.expanduser("~/.cargo/bin"),
        ]
        parts.extend(p for p in win_extra if p and os.path.isdir(p))
    else:
        shell = os.environ.get("SHELL", "")
        if not (shell and os.path.isfile(shell)):
            shell = (
                "/bin/zsh"
                if sys.platform == "darwin" and os.path.isfile("/bin/zsh")
                else "/bin/bash"
            )
        if os.path.isfile(shell):
            try:
                proc = subprocess.run(
                    [shell, "-lc", 'printf "%s" "$PATH"'],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                    env=_clean_base_env(),
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    parts.append(_strip_mount_entries(proc.stdout.strip()))
            except Exception:
                pass
        parts.extend(_parse_shell_rc_paths())
        parts.extend(
            p
            for p in (
                os.path.expanduser("~/.local/bin"),
                os.path.expanduser("~/bin"),
                os.path.expanduser("~/.pixi/bin"),
                "/opt/homebrew/bin",
                "/usr/local/bin",
                "/usr/bin",
                "/bin",
            )
            if os.path.isdir(p)
        )
        if sys.platform == "darwin":
            if os.path.isdir("/Library/TeX/texbin"):
                parts.append("/Library/TeX/texbin")
            parts.extend(
                p
                for p in _glob_candidates("~/Library/TinyTeX/bin/*")
                if os.path.isdir(p)
            )
        else:
            parts.extend(
                p
                for p in _glob_candidates(
                    "~/.TinyTeX/bin/*", "/usr/local/texlive/*/bin/*"
                )
                if os.path.isdir(p)
            )

    merged_raw = _merge_path_entries(*parts)
    _USER_SEARCH_PATH_CACHE = os.pathsep.join(
        p for p in merged_raw.split(os.pathsep) if p and not _is_conda_path(p)
    )
    return _USER_SEARCH_PATH_CACHE


def _which_in_user_path(bin_name: str) -> str | None:
    if not bin_name:
        return None
    return shutil.which(bin_name, path=get_user_search_path())


def build_clean_subprocess_env(
    exe: str | None = None, extra_env: dict[str, str] | None = None
) -> dict[str, str]:
    """Build an AppImage/frozen-safe environment with user PATH and exe directory prepended."""
    env = _clean_base_env()
    path_parts: list[str] = []
    if exe and os.path.isfile(exe):
        path_parts.append(os.path.dirname(os.path.abspath(exe)))
    if extra_env and extra_env.get("PATH"):
        path_parts.append(extra_env["PATH"])
    path_parts.append(get_user_search_path())
    env["PATH"] = _merge_path_entries(*path_parts)

    if extra_env:
        for k, v in extra_env.items():
            if k == "PATH":
                continue
            if k == "LD_LIBRARY_PATH" and env.get("LD_LIBRARY_PATH"):
                env[k] = _merge_path_entries(v, env["LD_LIBRARY_PATH"])
            else:
                env[k] = v
    return env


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
            [
                python_path,
                "-c",
                "import pyscf; print(getattr(pyscf, '__version__', 'available'))",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            env=_clean_base_env(),
        )
        if proc.returncode == 0:
            return True, f"PySCF v{proc.stdout.strip()}"
    except Exception:
        pass
    return False, ""


def _windows_drive_globs(*rel_patterns: str) -> list[str]:
    if os.name != "nt":
        return []
    pats: list[str] = []
    for drv in ("C:", "D:", "E:", "F:"):
        if os.path.isdir(drv + os.sep):
            for rel in rel_patterns:
                pats.append(f"{drv}/{rel}")
    return _glob_candidates(*pats)


def _probe_paths(key: str) -> list[str]:
    key = _normalize_code_key(key)
    bin_names = _target_binary_names(key)
    if key == "orca":
        env_c = _env_var_candidates(
            ("ORCA_BIN", "ORCA_HOME", "ORCA_DIR", "EBROOTORCA"), bin_names
        )
        globs = _glob_candidates(
            "~/orca*/orca",
            "~/orca*/bin/orca",
            "~/Programs/orca*/orca",
            "~/Programs/orca*/bin/orca",
            "~/programs/orca*/orca",
            "~/programs/orca*/bin/orca",
            "~/Software/orca*/orca",
            "~/software/orca*/orca",
            "~/Downloads/orca*/orca",
            "~/Desktop/orca*/orca",
            "~/.local/bin/orca",
            "~/bin/orca",
            "/opt/orca*/orca",
            "/opt/orca*/bin/orca",
            "/usr/local/orca*/orca",
            "/usr/local/bin/orca",
            "/usr/bin/orca",
            "/Applications/orca*/orca",
            "/Applications/ORCA*/orca",
            "~/Applications/orca*/orca",
            "/opt/homebrew/bin/orca",
            "~/orca*/orca.exe",
            "~/Downloads/orca*/orca.exe",
            "~/Desktop/orca*/orca.exe",
        ) + _windows_drive_globs(
            "orca*/orca.exe",
            "ORCA*/orca.exe",
            "Program Files/orca*/orca.exe",
            "Program Files/ORCA*/orca.exe",
        )
        cands = _dedupe_paths(env_c + [_which_in_user_path("orca") or ""] + globs)
    elif key == "gaussian":
        env_c = _env_var_candidates(
            ("g16root", "g09root", "g03root", "GAUSS_EXEDIR", "EBROOTGAUSSIAN"),
            bin_names,
        )
        which_c = [_which_in_user_path(b) or "" for b in bin_names]
        globs = _glob_candidates(
            "~/g16*/g16",
            "~/g09*/g09",
            "~/Programs/g16*/g16",
            "~/Programs/g09*/g09",
            "~/Programs/gaussian*/g16/g16",
            "~/Programs/gaussian*/g09/g09",
            "~/Programs/gaussian*/g03/g03",
            "~/programs/g16*/g16",
            "~/programs/g09*/g09",
            "~/programs/gaussian*/g16/g16",
            "~/programs/gaussian*/g09/g09",
            "~/programs/gaussian*/g03/g03",
            "~/.local/bin/g16",
            "~/.local/bin/g09",
            "/opt/g16*/g16",
            "/opt/g09*/g09",
            "/opt/gaussian*/g16/g16",
            "/opt/gaussian*/g09/g09",
            "/opt/gaussian*/g03/g03",
            "/usr/local/bin/g16",
            "/usr/local/bin/g09",
            "/usr/bin/g16",
            "/usr/bin/g09",
            "/Applications/g16*/g16",
            "/Applications/g09*/g09",
        ) + _windows_drive_globs(
            "G16W/g16.exe",
            "G09W/g09.exe",
            "Program Files/G16W/g16.exe",
            "Program Files (x86)/G16W/g16.exe",
        )
        cands = _dedupe_paths(env_c + which_c + globs)
    elif key == "pyscf":
        base_cands = [
            "" if _is_frozen_or_appimage() else sys.executable,
            os.path.abspath(".venv/bin/python"),
            os.path.abspath("venv/bin/python"),
            os.path.abspath(".venv/Scripts/python.exe"),
            os.path.abspath("venv/Scripts/python.exe"),
            _which_in_user_path("python3") or "",
            _which_in_user_path("python") or "",
        ]
        envs = _glob_candidates(
            "~/.venv/bin/python",
            "~/venv/bin/python",
            "~/venvs/*/bin/python",
            "~/programs/*/andres-venv/bin/python",
            "~/program/*/andres-venv/bin/python",
            "~/programs/*/bin/python",
            "~/programs/*/.venv/bin/python",
            "~/Programs/*/.venv/bin/python",
            "~/.venv/Scripts/python.exe",
            "~/venv/Scripts/python.exe",
        )
        cands = _dedupe_paths(base_cands + envs)
    elif key == "openlowdin":
        env_c = _env_var_candidates(
            ("OPENLOWDIN_HOME", "LOWDIN_HOME", "OPENLOWDIN_DIR"), bin_names
        )
        globs = _glob_candidates(
            "~/openlowdin*/openlowdin",
            "~/openlowdin*/bin/openlowdin",
            "~/Programs/openlowdin*/openlowdin",
            "~/Programs/openlowdin*/bin/openlowdin",
            "~/programs/openlowdin*/openlowdin",
            "~/programs/openlowdin*/bin/openlowdin",
            "~/.local/bin/openlowdin",
            "/opt/openlowdin*/bin/openlowdin",
            "/usr/local/bin/openlowdin",
            "/usr/bin/openlowdin",
        )
        cands = _dedupe_paths(
            env_c
            + [
                _which_in_user_path("openlowdin") or "",
                _which_in_user_path("lowdin") or "",
            ]
            + globs
        )
    elif key == "xtb":
        env_c = _env_var_candidates(("XTBHOME", "XTB_HOME", "EBROOTXTB"), bin_names)
        globs = _glob_candidates(
            "~/.agymolden/bin/xtb",
            "~/.agymolden/bin/xtb*/bin/xtb",
            "~/Programs/xtb*/bin/xtb",
            "~/programs/xtb*/bin/xtb",
            "~/.local/bin/xtb",
            "/opt/xtb*/bin/xtb",
            "/usr/local/bin/xtb",
            "/usr/bin/xtb",
            "/opt/homebrew/bin/xtb",
            "~/.agymolden/bin/xtb.exe",
        ) + _windows_drive_globs("xtb*/bin/xtb.exe", "xtb*/xtb.exe")
        cands = _dedupe_paths(env_c + [_which_in_user_path("xtb") or ""] + globs)
    elif key == "qchem":
        env_c = _env_var_candidates(("QC", "QCHEM_HOME", "EBROOTQCHEM"), bin_names)
        globs = _glob_candidates(
            "~/Programs/qchem*/bin/qchem",
            "~/programs/qchem*/bin/qchem",
            "~/.local/bin/qchem",
            "/opt/qchem*/bin/qchem",
            "/usr/local/bin/qchem",
            "/usr/bin/qchem",
            "/Applications/qchem*/bin/qchem",
            "/opt/homebrew/bin/qchem",
        )
        cands = _dedupe_paths(env_c + [_which_in_user_path("qchem") or ""] + globs)
    elif key == "psi4":
        env_c = _env_var_candidates(("PSI4_HOME", "PSI_HOME", "EBROOTPSI4"), bin_names)
        globs = _glob_candidates(
            "~/Programs/psi4*/bin/psi4",
            "~/programs/psi4*/bin/psi4",
            "~/.local/bin/psi4",
            "/opt/psi4*/bin/psi4",
            "/usr/local/bin/psi4",
            "/usr/bin/psi4",
            "/opt/homebrew/bin/psi4",
        )
        cands = _dedupe_paths(env_c + [_which_in_user_path("psi4") or ""] + globs)
    else:
        cands = _dedupe_paths([_which_in_user_path(b) or "" for b in bin_names])
    return [c for c in cands if not _is_conda_path(c)]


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


def _is_valid_python_interpreter(path: str) -> bool:
    if not _check_binary(path):
        return False
    norm = os.path.normpath(os.path.abspath(path))
    if _is_conda_path(norm):
        return False
    if any(
        norm == pref or norm.startswith(pref + os.sep)
        for pref in _internal_mount_prefixes()
    ):
        return False
    if _is_frozen_or_appimage() and norm == os.path.normpath(
        os.path.abspath(sys.executable)
    ):
        return False
    base = os.path.basename(norm).lower()
    return base.startswith("python") or base.startswith("pypy")


def detect_python_executable(
    script_dir: Path | None = None, custom_route: str | None = None
) -> QMExecutableInfo:
    """Resolve a Python interpreter for running .py scripts across OSes, venvs, and AppImage/frozen builds."""
    bin_name = " / ".join(_target_binary_names("python"))
    explicit_custom = (custom_route or "").strip()
    saved_route = "" if explicit_custom else get_qm_route("python")
    route_to_try = explicit_custom or saved_route
    if route_to_try:
        first_token, normalized_route = _resolve_custom_route(route_to_try, "python")
        resolved = _which_in_user_path(first_token) or (
            first_token
            if (os.path.isabs(first_token) or os.path.isfile(first_token))
            else None
        )
        if resolved and _is_valid_python_interpreter(resolved):
            return QMExecutableInfo(
                "python",
                "Python",
                bin_name,
                True,
                normalized_route,
                "",
                f"Configured route found: {normalized_route}",
            )
        if explicit_custom:
            return QMExecutableInfo(
                "python",
                "Python",
                bin_name,
                False,
                normalized_route,
                "",
                f"Configured Python not found: {route_to_try}",
            )

    cands: list[str] = []
    if script_dir is not None:
        for base in (script_dir, script_dir.parent):
            for vname in (".venv", "venv"):
                if os.name == "nt":
                    cands.append(str(base / vname / "Scripts" / "python.exe"))
                else:
                    cands.extend(
                        [
                            str(base / vname / "bin" / "python"),
                            str(base / vname / "bin" / "python3"),
                        ]
                    )

    ev = os.environ.get("VIRTUAL_ENV", "").strip()
    if ev and "agemacs_env" not in ev and not _is_conda_path(ev):
        cands.append(
            os.path.join(ev, "Scripts", "python.exe")
            if os.name == "nt"
            else os.path.join(ev, "bin", "python")
        )

    if not _is_frozen_or_appimage() and "agemacs_env" not in sys.executable:
        cands.append(sys.executable)

    for b in _target_binary_names("python"):
        w = _which_in_user_path(b)
        if w and "agemacs_env" not in w and not _is_conda_path(w):
            cands.append(w)

    if os.name == "nt":
        cands.extend(
            _glob_candidates("~/AppData/Local/Programs/Python/Python3*/python.exe")
        )
        cands.extend(
            _windows_drive_globs(
                "Python3*/python.exe", "Program Files/Python3*/python.exe"
            )
        )
    else:
        cands.extend(
            [
                "/opt/homebrew/bin/python3",
                "/usr/local/bin/python3",
                "/usr/bin/python3",
                "/usr/bin/python",
            ]
        )

    if not _is_frozen_or_appimage():
        cands.append(sys.executable)

    for cand in _dedupe_paths(cands):
        if _is_valid_python_interpreter(cand):
            return QMExecutableInfo(
                "python", "Python", bin_name, True, cand, "", f"Found Python at {cand}"
            )

    return QMExecutableInfo(
        "python",
        "Python",
        bin_name,
        False,
        "",
        "",
        "Python interpreter not found. Configure its path in Chem -> Configure QM Engines...",
    )


def detect_qm_executable(
    code_key: str,
    custom_route: str | None = None,
    allow_deep_search: bool = False,
) -> QMExecutableInfo:
    """Detect QM executable using saved QSettings (shared with AgyMolden), PATH, and common dirs."""
    key = _normalize_code_key(code_key)
    if key == "python":
        return detect_python_executable(custom_route=custom_route)

    disp = QM_CODE_DISPLAY.get(key, key.capitalize())
    bin_name = " / ".join(_target_binary_names(key))

    explicit_custom = (custom_route or "").strip()
    saved_route = "" if explicit_custom else get_qm_route(key)
    route_to_try = explicit_custom or saved_route
    if route_to_try and (explicit_custom or not _is_conda_path(route_to_try)):
        first_token, normalized_route = _resolve_custom_route(route_to_try, key)
        resolved_bin = _which_in_user_path(first_token) or (
            first_token
            if (os.path.isabs(first_token) or os.path.isfile(first_token))
            else None
        )
        if key == "pyscf":
            ok, ver = _check_python_pyscf(first_token)
            if ok and not _is_conda_path(first_token):
                return QMExecutableInfo(
                    key,
                    disp,
                    bin_name,
                    True,
                    normalized_route,
                    ver,
                    f"Found {ver} at {normalized_route}",
                )
            if explicit_custom and _check_binary(first_token):
                return QMExecutableInfo(
                    key,
                    disp,
                    bin_name,
                    False,
                    normalized_route,
                    "",
                    f"Python at {first_token} cannot import pyscf",
                )
        elif resolved_bin and _check_binary(resolved_bin):
            return QMExecutableInfo(
                key,
                disp,
                bin_name,
                True,
                normalized_route,
                "",
                f"Configured route found: {normalized_route}",
            )
        elif _which_in_user_path(first_token):
            return QMExecutableInfo(
                key,
                disp,
                bin_name,
                True,
                normalized_route,
                "",
                f"Found in PATH: {normalized_route}",
            )
        if explicit_custom:
            return QMExecutableInfo(
                key,
                disp,
                bin_name,
                False,
                normalized_route,
                "",
                f"Configured route not found: {route_to_try}",
            )

    for cand in _probe_paths(key):
        if not cand:
            continue
        if key == "pyscf":
            ok, ver = _check_python_pyscf(cand)
            if ok:
                return QMExecutableInfo(
                    key, disp, bin_name, True, cand, ver, f"Found {ver} at {cand}"
                )
        elif _check_binary(cand):
            return QMExecutableInfo(
                key, disp, bin_name, True, cand, "", f"Found {disp} at {cand}"
            )

    if allow_deep_search and not (custom_route or "").strip():
        matches = search_qm_executable_anywhere(key, max_depth=5, timeout_sec=3.5)
        if matches:
            save_qm_route(key, matches[0])
            return QMExecutableInfo(
                key,
                disp,
                bin_name,
                True,
                matches[0],
                "",
                f"Auto-discovered {disp} at {matches[0]}",
            )

    return QMExecutableInfo(
        key,
        disp,
        bin_name,
        False,
        "",
        "",
        f"{disp} executable ({bin_name}) not found. Configure its path in Chem -> Configure QM Engines...",
    )


def search_qm_executable_anywhere(
    code_key: str, max_depth: int = 5, timeout_sec: float = 4.0
) -> list[str]:
    """Search home and standard install folders for a QM executable."""
    key = _normalize_code_key(code_key)
    bin_set = set(_target_binary_names(key))
    found: list[str] = []
    seen: set[str] = set()

    def _record(path: str) -> None:
        norm = os.path.normpath(os.path.abspath(path))
        if norm in seen or _is_conda_path(norm) or not _check_binary(norm):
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
        roots = [
            os.path.expanduser("~"),
            "C:/",
            "D:/",
            "C:/Program Files",
            "C:/Program Files (x86)",
        ]
    elif sys.platform == "darwin":
        roots = [
            os.path.expanduser("~"),
            "/Applications",
            "/opt/homebrew/bin",
            "/opt",
            "/usr/local",
        ]
    else:
        roots = [os.path.expanduser("~"), "/opt", "/usr/local", "/usr/bin"]
    prune = {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "node_modules",
        ".cache",
        "Trash",
        "proc",
        "sys",
        "dev",
        "tmp",
        "var",
    }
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
                    elif (
                        entry.is_dir(follow_symlinks=False)
                        and entry.name not in prune
                        and not _is_conda_path(entry.path)
                    ):
                        subs.append(entry.path)
                subs.sort(
                    key=lambda p: (
                        0 if key in os.path.basename(p).lower() else 1,
                        os.path.basename(p).lower(),
                    )
                )
                for sub in subs:
                    _walk(sub, depth + 1)
        except OSError:
            return

    for r in roots:
        if os.path.isdir(os.path.expanduser(r)):
            _walk(os.path.expanduser(r), 0)
    found.sort(reverse=True)
    return found


def _is_openmpi_mpirun(mpirun_path: str) -> bool:
    """Return True if mpirun_path is an Open MPI launcher (not MPICH/Hydra)."""
    try:
        proc = subprocess.run(
            [mpirun_path, "--version"],
            capture_output=True,
            text=True,
            timeout=2,
            env=_clean_base_env(),
        )
        out = f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()
        return "open mpi" in out or "open-mpi" in out
    except (OSError, subprocess.SubprocessError):
        return False


def _resolve_orca_mpi_env(orca_exe: str | None = None) -> dict[str, str]:
    """Ensure an OpenMPI mpirun + libmpi.so.40 are used on Linux and no Conda paths leak."""
    if sys.platform != "linux":
        return {}

    clean_path_str = get_user_search_path()
    clean_path_parts = [
        p for p in clean_path_str.split(os.pathsep) if p and not _is_conda_path(p)
    ]
    first_mpirun = (
        shutil.which("mpirun", path=os.pathsep.join(clean_path_parts))
        if clean_path_parts
        else None
    )
    if first_mpirun and _is_openmpi_mpirun(first_mpirun):
        prefix = os.path.dirname(os.path.dirname(os.path.abspath(first_mpirun)))
        sibling_lib = ""
        for sub in ("lib", "lib64"):
            cand_lib = os.path.join(prefix, sub)
            if os.path.isfile(os.path.join(cand_lib, "libmpi.so.40")):
                sibling_lib = cand_lib
                break
        out_env: dict[str, str] = {
            "PATH": os.path.dirname(os.path.abspath(first_mpirun)),
            "OMPI_MCA_rmaps_base_oversubscribe": "1",
            "OMPI_MCA_btl_vader_single_copy_mechanism": "none",
            "PMIX_MCA_gds": "hash",
        }
        if orca_exe and os.path.isfile(orca_exe):
            out_env["PATH"] = (
                f"{os.path.dirname(os.path.abspath(orca_exe))}{os.pathsep}{out_env['PATH']}"
            )
        if sibling_lib:
            out_env["LD_LIBRARY_PATH"] = sibling_lib
        return out_env

    candidates: list[tuple[str, str]] = []
    seen_bins: set[str] = set()

    def _add_candidate(bin_dir: str, lib_dir: str) -> None:
        if not bin_dir or bin_dir in seen_bins or _is_conda_path(bin_dir):
            return
        seen_bins.add(bin_dir)
        candidates.append((bin_dir, lib_dir))

    for p_dir in clean_path_parts:
        if os.path.normpath(p_dir) in ("/usr/bin", "/bin"):
            continue
        cand_bin = os.path.join(p_dir, "mpirun")
        if os.path.isfile(cand_bin) and os.access(cand_bin, os.X_OK):
            prefix = os.path.dirname(os.path.normpath(p_dir))
            lib_dir = ""
            for sub in ("lib", "lib64"):
                cand_lib = os.path.join(prefix, sub)
                if os.path.isfile(os.path.join(cand_lib, "libmpi.so.40")):
                    lib_dir = cand_lib
                    break
            _add_candidate(p_dir, lib_dir)

    for prefix in sorted(glob.glob("/opt/openmpi*") + glob.glob("/usr/local/openmpi*")):
        _add_candidate(os.path.join(prefix, "bin"), os.path.join(prefix, "lib"))

    for prefix in ("/usr/lib64/openmpi", "/usr/lib/x86_64-linux-gnu/openmpi"):
        _add_candidate(os.path.join(prefix, "bin"), os.path.join(prefix, "lib"))

    _add_candidate("/usr/bin", "/usr/lib/x86_64-linux-gnu")

    chosen: tuple[str, str] | None = None
    fallback_match: tuple[str, str] | None = None
    for bin_dir, lib_dir in candidates:
        mpirun_bin = os.path.join(bin_dir, "mpirun")
        if not (os.path.isfile(mpirun_bin) and os.access(mpirun_bin, os.X_OK)):
            continue
        if not _is_openmpi_mpirun(mpirun_bin):
            continue
        if lib_dir and os.path.isfile(os.path.join(lib_dir, "libmpi.so.40")):
            chosen = (bin_dir, lib_dir)
            break
        if fallback_match is None:
            fallback_match = (bin_dir, lib_dir)

    chosen = chosen or fallback_match
    if chosen is None:
        return {}
    bin_dir, lib_dir = chosen
    env_out: dict[str, str] = {
        "PATH": bin_dir,
        "OMPI_MCA_rmaps_base_oversubscribe": "1",
        "OMPI_MCA_btl_vader_single_copy_mechanism": "none",
        "PMIX_MCA_gds": "hash",
    }
    if orca_exe and os.path.isfile(orca_exe):
        orca_dir = os.path.dirname(os.path.abspath(orca_exe))
        env_out["PATH"] = f"{orca_dir}{os.pathsep}{bin_dir}"
        if lib_dir and os.path.isfile(os.path.join(lib_dir, "libmpi.so.40")):
            env_out["LD_LIBRARY_PATH"] = f"{lib_dir}{os.pathsep}{orca_dir}"
    elif lib_dir and os.path.isfile(os.path.join(lib_dir, "libmpi.so.40")):
        env_out["LD_LIBRARY_PATH"] = lib_dir
    return env_out


def orca_requested_nprocs(text: str) -> int:
    """Return the highest core count requested by %pal nprocs or ! PAL<N> in an ORCA input."""
    max_n = 1
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("!"):
            for m in re.finditer(r"\bPAL(\d+)\b", s, re.IGNORECASE):
                max_n = max(max_n, int(m.group(1)))
    for m in re.finditer(r"%pal\b(.*?)\bend\b", text or "", re.IGNORECASE | re.DOTALL):
        for nm in re.finditer(r"\bnprocs\s+(\d+)\b", m.group(1), re.IGNORECASE):
            max_n = max(max_n, int(nm.group(1)))
    return max_n


def has_working_mpi(platform_name: str | None = None) -> bool:
    """Return True if a compatible MPI runtime (OpenMPI on POSIX, MS-MPI on Windows) is available."""
    plat = platform_name or sys.platform
    if plat == "win32":
        if _which_in_user_path("mpiexec.exe") or _which_in_user_path("mpiexec"):
            return True
        return os.path.isfile("C:/Program Files/Microsoft MPI/Bin/mpiexec.exe")
    if plat == "darwin":
        mpirun = _which_in_user_path("mpirun")
        return bool(mpirun and _is_openmpi_mpirun(mpirun))
    return bool(_resolve_orca_mpi_env().get("PATH"))


def rewrite_orca_input_single_core(text: str) -> str:
    """Rewrite an ORCA input so %pal nprocs is 1 and ! PAL<N> keywords are removed."""
    out_lines: list[str] = []
    for line in (text or "").splitlines(keepends=True):
        if line.lstrip().startswith("!"):
            cleaned = re.sub(r"\s*\bPAL\d+\b", "", line, flags=re.IGNORECASE)
            out_lines.append(cleaned)
        else:
            out_lines.append(line)
    rewritten = "".join(out_lines)
    rewritten = re.sub(
        r"(%pal\b.*?\bnprocs\s+)\d+(\b.*?\bend\b)",
        r"\g<1>1\2",
        rewritten,
        flags=re.IGNORECASE | re.DOTALL,
    )
    return rewritten


_MPI_FAILURE_PATTERNS = (
    r"\bmpirun\b",
    r"\bmpiexec\b",
    r"libmpi\.so",
    r"\bopenmpi\b",
    r"\borte_error\b",
    r"\bpmix\b",
    r"not enough slots",
    r"\bopal_init\b",
    r"\bhydra\b",
    r"\bmsmpi\b",
    r"calling command:.*mpi",
    r"error termination.*mpi",
    r"unable to find.*mpi",
)


def is_mpi_failure_output(output_text: str) -> bool:
    """Return True if ORCA output/stderr indicates an MPI launch or runtime failure."""
    low = (output_text or "").lower()
    return any(re.search(pat, low) for pat in _MPI_FAILURE_PATTERNS)


def cleanup_orca_stale_files(input_file: Path) -> None:
    """Remove stale ORCA guess/temp files before a run unless MORead/%moinp is requested."""
    try:
        inp_text = input_file.read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return
    if "moread" in inp_text or "moinp" in inp_text:
        return
    stem_path = input_file.with_suffix("")
    for stale_ext in (".ges", ".gbw", ".prop", ".molden", ".molden.input"):
        stale = Path(f"{stem_path}{stale_ext}")
        if stale.is_file():
            try:
                stale.unlink()
            except OSError:
                pass
    stem_base = input_file.stem
    try:
        for entry in input_file.parent.iterdir():
            if (
                entry.name.startswith(stem_base)
                and entry.name.endswith(".tmp")
                and entry.is_file()
            ):
                try:
                    entry.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def _xtb_env() -> dict[str, str]:
    if not os.environ.get("OMP_STACKSIZE"):
        return {"OMP_STACKSIZE": "4G"}
    return {}


def _qchem_env(exe: str, work_dir: str) -> dict[str, str]:
    env: dict[str, str] = {}
    if not os.environ.get("QC") and exe and os.path.isfile(exe):
        q_bin_dir = os.path.dirname(os.path.abspath(exe))
        q_root = os.path.dirname(q_bin_dir)
        if os.path.basename(q_bin_dir) == "bin" and os.path.isdir(q_root):
            env["QC"] = q_root
    if not os.environ.get("QCSCRATCH"):
        scr = os.path.join(work_dir, "qchem_scratch")
        try:
            os.makedirs(scr, exist_ok=True)
        except OSError:
            scr = work_dir
        env["QCSCRATCH"] = scr
    return env


def _gaussian_env(exe: str, work_dir: str) -> dict[str, str]:
    env: dict[str, str] = {}
    exe_path = (
        os.path.abspath(exe)
        if os.path.isabs(exe)
        else (_which_in_user_path(exe) or exe)
    )
    if os.path.isfile(exe_path):
        g_dir = os.path.dirname(exe_path)
        g_root = os.path.dirname(g_dir)
        is_g16 = "g16" in exe_path.lower()
        is_g09 = "g09" in exe_path.lower()
        root_var = "g16root" if is_g16 else ("g09root" if is_g09 else "g03root")
        basis_var = "G16BASIS" if is_g16 else ("G09BASIS" if is_g09 else "G03BASIS")
        if not os.environ.get("GAUSS_EXEDIR"):
            env["GAUSS_EXEDIR"] = f"{g_dir}/bsd{os.pathsep}{g_dir}"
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
        env["PATH"] = f"{g_root}/gauopen{os.pathsep}{g_dir}/bsd{os.pathsep}{g_dir}"
        env["LD_LIBRARY_PATH"] = f"{g_dir}/bsd{os.pathsep}{g_dir}"
        env["PGI_TERM"] = "trace,abort"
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
        exe = os.path.abspath(route_str)
        extra_args: list[str] = []
    else:
        tokens = shlex.split(route_str, posix=(os.name != "nt")) if route_str else []
        raw_exe = tokens[0] if tokens else key
        resolved_exe = _which_in_user_path(raw_exe) or (
            raw_exe if os.path.isfile(raw_exe) else ""
        )
        exe = os.path.abspath(resolved_exe) if resolved_exe else raw_exe
        extra_args = [
            (
                os.path.abspath(_which_in_user_path(tok) or tok)
                if (
                    tok.endswith("orca")
                    and not os.path.isabs(tok)
                    and _which_in_user_path(tok)
                )
                else tok
            )
            for tok in tokens[1:]
        ]

    # Use relative filenames since QProcess workingDirectory is input_file.parent
    # (critical for ORCA, which truncates paths containing spaces).
    inp_arg = input_file.name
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
            args = extra_args + [inp_arg]
    elif key == "orca":
        out_file = Path(f"{stem_path}.out")
        extra_env = _resolve_orca_mpi_env(exe)
        args = extra_args + [inp_arg]
    elif key == "pyscf":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-u", inp_arg]
    elif key == "openlowdin":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-i", inp_arg]
    elif key == "xtb":
        out_file = Path(f"{stem_path}.out")
        extra_env = _xtb_env()
        args = extra_args + [inp_arg]
    elif key == "qchem":
        out_file = Path(f"{stem_path}.out")
        extra_env = _qchem_env(exe, str(input_file.parent))
        args = extra_args + [inp_arg, out_file.name]
        file_output_mode = True
    elif key == "psi4":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + [inp_arg, out_file.name]
        file_output_mode = True
    elif key == "molpro":
        out_file = Path(f"{stem_path}.out")
        args = extra_args + ["-o", out_file.name, inp_arg]
        file_output_mode = True
    else:
        out_file = Path(f"{stem_path}.out")
        args = extra_args + [inp_arg]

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
            "3. Click Save — agemacs and agymol share these paths automatically."
        )
    if plat == "darwin":
        return (
            "macOS quick setup:\n"
            "1. Click 'Search System for Missing Engines' below (scans Home, /Applications, /opt/homebrew, /usr/local).\n"
            "2. Or click 'Folder...' and pick the program folder (e.g. /Applications/orca), "
            "or 'Browse...' to pick the binary directly.\n"
            "3. Click Save — agemacs and agymol share these paths automatically."
        )
    return (
        "Linux / WSL quick setup:\n"
        "1. Click 'Search System for Missing Engines' below (scans ~, /opt, /usr/local, /usr/bin).\n"
        "2. Or click 'Folder...' and pick the install folder (e.g. ~/Programs/orca_6_0_1), "
        "or 'Browse...' to pick the binary directly.\n"
        "3. Click Save — agemacs and agymol share these paths automatically."
    )


class QMEnginesDialog(QDialog):
    """Configuration dialog for QM executable paths/routes (shared with AgyMolden)."""

    _CODES = [
        "orca",
        "gaussian",
        "openlowdin",
        "pyscf",
        "xtb",
        "qchem",
        "psi4",
        "gamess",
        "nwchem",
        "molpro",
        "python",
    ]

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
        self.table.setHorizontalHeaderLabels(
            [
                "QM Program",
                "Status",
                "Executable Path / Command Route",
                "Browse",
                "Folder",
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.ResizeToContents
        )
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
            ed.setPlaceholderText(
                info.resolved_path or f"Auto-detect ({info.binary_name})"
            )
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

        btns = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
        )
        btns.accepted.connect(self._save_and_accept)
        btns.rejected.connect(self.reject)
        vbox.addWidget(btns)
        from theme_manager import fit_dialog_to_screen

        fit_dialog_to_screen(self, 820, 480)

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
        filt = (
            "Executables (*.exe *.bat *.cmd);;All Files (*)"
            if os.name == "nt"
            else "All Files (*)"
        )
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
                cur = detect_qm_executable(
                    key, custom_route=self._edits[key].text().strip() or None
                )
                if not cur.found:
                    matches = search_qm_executable_anywhere(key, timeout_sec=3.0)
                    if matches:
                        self._edits[key].setText(matches[0])
                        self._refresh_row(key)
                        found_any.append(f"{cur.display_name}: {matches[0]}")
        finally:
            QApplication.restoreOverrideCursor()
        if found_any:
            QMessageBox.information(
                self, "Engines Found", "Found:\n\n" + "\n".join(found_any)
            )
        else:
            QMessageBox.information(
                self, "Search Complete", "No additional QM executables found."
            )

    def _save_and_accept(self) -> None:
        for key, ed in self._edits.items():
            save_qm_route(key, ed.text())
        self.accept()


_RUNNABLE_SCRIPT_EXTS = {
    ".sh",
    ".bash",
    ".zsh",
    ".ksh",
    ".fish",
    ".bat",
    ".cmd",
    ".ps1",
    ".js",
    ".mjs",
    ".cjs",
    ".ts",
    ".rb",
    ".pl",
    ".r",
    ".jl",
    ".lua",
    ".php",
    ".go",
    ".awk",
    ".tcl",
    ".c",
    ".cpp",
    ".cc",
    ".cxx",
    ".f90",
    ".f95",
}

_NON_SHEBANG_EXTS = {
    ".tex",
    ".ltx",
    ".dtx",
    ".md",
    ".markdown",
    ".html",
    ".htm",
    ".xhtml",
    ".svg",
    ".csv",
    ".tsv",
    ".json",
    ".xyz",
    ".out",
    ".log",
}


def has_python_shebang(text: str) -> bool:
    """Return True if the first line is a #! shebang invoking Python or PyPy."""
    first = (text or "").splitlines()[0].strip() if (text or "").strip() else ""
    if not first.startswith("#!"):
        return False
    low = first.lower()
    return "python" in low or "pypy" in low


def is_runnable_script(file_path: Path | None, text: str = "") -> bool:
    """Return True if file_path or its #! shebang represents a runnable script/program."""
    ext = file_path.suffix.lower() if file_path is not None else ""
    if ext in _RUNNABLE_SCRIPT_EXTS:
        return True
    if ext in _NON_SHEBANG_EXTS:
        return False
    first = (text or "").splitlines()[0].strip() if (text or "").strip() else ""
    return first.startswith("#!")


def _resolve_shebang_command(
    file_path: Path,
    text: str,
) -> tuple[str | None, list[str], str, str | None]:
    first = (text or "").splitlines()[0].strip()
    if not first.startswith("#!"):
        return (
            None,
            [],
            "Script",
            f"Cannot run {file_path.name}: no interpreter or shebang found",
        )
    body = first[2:].strip()
    try:
        tokens = shlex.split(body)
    except ValueError:
        tokens = body.split()
    if not tokens:
        return None, [], "Script", f"Cannot run {file_path.name}: empty shebang"
    if os.path.basename(tokens[0]) == "env":
        idx = 1
        while idx < len(tokens) and tokens[idx].startswith("-"):
            idx += 1
        if idx >= len(tokens):
            return (
                None,
                [],
                "Script",
                f"Cannot run {file_path.name}: missing command after env",
            )
        cmd_name = tokens[idx]
        extra_args = tokens[idx + 1 :]
    else:
        cmd_name = tokens[0]
        extra_args = tokens[1:]

    resolved = _which_in_user_path(cmd_name) or (
        cmd_name if os.path.isabs(cmd_name) and _check_binary(cmd_name) else None
    )
    if not resolved and os.path.isabs(cmd_name):
        resolved = _which_in_user_path(os.path.basename(cmd_name))
    if not resolved:
        return (
            None,
            [],
            os.path.basename(cmd_name),
            f"Cannot run {file_path.name}: '{cmd_name}' not found in PATH",
        )
    return resolved, extra_args + [str(file_path)], os.path.basename(cmd_name), None


def build_script_command(
    file_path: Path,
    text: str = "",
    platform_name: str | None = None,
) -> tuple[str | None, list[str], str, str | None]:
    """Build (exe, args, label, error_msg) to execute a script or single-file program."""
    plat = platform_name or sys.platform
    is_win = plat == "win32"
    ext = file_path.suffix.lower()
    fpath_str = str(file_path)

    if ext in (".bat", ".cmd"):
        if not is_win:
            return (
                None,
                [],
                "Batch",
                "Windows batch scripts (.bat/.cmd) require Windows",
            )
        return "cmd.exe", ["/c", fpath_str], "Batch", None

    if ext == ".ps1":
        pwsh = _which_in_user_path("pwsh")
        if pwsh:
            return (
                pwsh,
                ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", fpath_str],
                "PowerShell",
                None,
            )
        if is_win:
            ps = _which_in_user_path("powershell") or "powershell.exe"
            return (
                ps,
                ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", fpath_str],
                "PowerShell",
                None,
            )
        return (
            None,
            [],
            "PowerShell",
            f"Cannot run {file_path.name}: 'pwsh' not found in PATH",
        )

    if ext in (".sh", ".bash", ".zsh", ".ksh", ".fish"):
        shell_name = "bash" if ext == ".sh" else ext.lstrip(".")
        label = shell_name
        exe = _which_in_user_path(shell_name)
        if not exe and ext == ".sh":
            exe = _which_in_user_path("sh")
        if not exe and is_win and ext in (".sh", ".bash"):
            git_bash = "C:/Program Files/Git/bin/bash.exe"
            if os.path.isfile(git_bash):
                exe = git_bash
        if not exe:
            return (
                None,
                [],
                label,
                f"Cannot run {file_path.name}: '{shell_name}' not found in PATH",
            )
        return exe, [fpath_str], label, None

    if ext in (".js", ".mjs", ".cjs"):
        for cand in ("node", "bun"):
            exe = _which_in_user_path(cand)
            if exe:
                return exe, [fpath_str], cand, None
        deno = _which_in_user_path("deno")
        if deno:
            return deno, ["run", fpath_str], "deno", None
        return (
            None,
            [],
            "Node.js",
            f"Cannot run {file_path.name}: 'node' not found in PATH",
        )

    if ext == ".ts":
        for cand in ("tsx", "bun", "ts-node"):
            exe = _which_in_user_path(cand)
            if exe:
                return exe, [fpath_str], cand, None
        deno = _which_in_user_path("deno")
        if deno:
            return deno, ["run", fpath_str], "deno", None
        return (
            None,
            [],
            "TypeScript",
            f"Cannot run {file_path.name}: 'tsx' not found in PATH",
        )

    simple_map: dict[str, tuple[str, list[str], str]] = {
        ".rb": ("ruby", [fpath_str], "Ruby"),
        ".pl": ("perl", [fpath_str], "Perl"),
        ".r": ("Rscript", [fpath_str], "R"),
        ".jl": ("julia", [fpath_str], "Julia"),
        ".lua": ("lua", [fpath_str], "Lua"),
        ".php": ("php", [fpath_str], "PHP"),
        ".go": ("go", ["run", fpath_str], "Go"),
        ".awk": ("awk", ["-f", fpath_str], "AWK"),
        ".tcl": ("tclsh", [fpath_str], "Tcl"),
    }
    if ext in simple_map:
        bin_name, args, label = simple_map[ext]
        exe = _which_in_user_path(bin_name)
        if not exe:
            return (
                None,
                [],
                label,
                f"Cannot run {file_path.name}: '{bin_name}' not found in PATH",
            )
        return exe, args, label, None

    compiled_map: dict[str, tuple[tuple[str, ...], str]] = {
        ".c": (("cc", "gcc", "clang"), "C"),
        ".cpp": (("c++", "g++", "clang++"), "C++"),
        ".cc": (("c++", "g++", "clang++"), "C++"),
        ".cxx": (("c++", "g++", "clang++"), "C++"),
        ".f90": (("gfortran",), "Fortran"),
        ".f95": (("gfortran",), "Fortran"),
    }
    if ext in compiled_map:
        compilers, label = compiled_map[ext]
        comp_exe = next(
            (_which_in_user_path(c) for c in compilers if _which_in_user_path(c)), None
        )
        if not comp_exe:
            return (
                None,
                [],
                label,
                f"Cannot run {file_path.name}: '{compilers[0]}' not found in PATH",
            )
        suffix = ".exe" if is_win else ""
        out_bin = os.path.join(
            tempfile.gettempdir(), f"agemacs_run_{file_path.stem}{suffix}"
        )
        if is_win:
            cmd_line = f'"{comp_exe}" "{fpath_str}" -o "{out_bin}" && "{out_bin}"'
            return "cmd.exe", ["/c", cmd_line], label, None
        sh_exe = _which_in_user_path("sh") or "/bin/sh"
        cmd_line = f"{shlex.quote(comp_exe)} {shlex.quote(fpath_str)} -o {shlex.quote(out_bin)} && {shlex.quote(out_bin)}"
        return sh_exe, ["-c", cmd_line], label, None

    return _resolve_shebang_command(file_path, text)
