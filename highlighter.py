# Test comment
import difflib
import gzip
import re
import sys
from pathlib import Path
from PyQt6.QtCore import QRegularExpression
from PyQt6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextCharFormat

def _find_dict_file(name: str) -> Path:
    for base in (
        Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)),
        Path(__file__).resolve().parent,
        Path(sys.prefix) / "share" / "agemacs",
    ):
        cand = base / name
        if cand.is_file():
            return cand
    return Path(__file__).resolve().parent / name


_DICT_FILES = {
    "en": _find_dict_file("words_en.txt.gz"),
    "es": _find_dict_file("words_es.txt.gz"),
    "pt": _find_dict_file("words_pt.txt.gz"),
}
_USER_DICT = Path.home() / ".agemacs_user_dict.txt"

_SCIENTIFIC_WORDS = {
    "agemacs", "agymolden", "agyeditor", "molden", "orca", "gaussian", "gamess", "qchem",
    "nwchem", "psi4", "molpro", "turbomole", "xtb", "crest", "mopac", "cp2k", "vasp",
    "hartree", "fock", "b3lyp", "wb97x", "pbe", "pbe0", "m06", "mp2", "ccsd", "ccsdt",
    "casscf", "caspt2", "nevpt2", "td", "tddft", "dft", "scf", "uhf", "rhf", "rohf",
    "def2", "svp", "tzvp", "tzvpp", "qzvp", "cc", "pvdz", "pvtz", "pvqz", "aug",
    "stoichiometry", "hamiltonian", "lagrangian", "eigenvalue", "eigenvalues",
    "eigenvector", "eigenvectors", "wavefunction", "wavefunctions", "orbital", "orbitals",
    "homo", "lumo", "somo", "conformer", "conformers", "rotamer", "rotamers", "dihedral",
    "angstrom", "angstroms", "kcal", "kj", "eh", "bohr", "hessian", "anharmonic",
    "vibrational", "thermochemistry", "gibbs", "enthalpy", "entropy", "solvation",
    "cpcm", "smd", "cosmo", "dispersion", "d3bj", "gd3bj", "xyz", "zmat", "xyzfile",
    "nprocshared", "nprocs", "maxcore", "tightscf", "opt", "freq", "irc", "neb",
    "synctex", "pdflatex", "xelatex", "lualatex", "bibtex", "biber", "latexmk",
    "maketitle", "tableofcontents", "includegraphics", "textwidth", "linewidth",
    "subsection", "subsubsection", "paragraph", "subparagraph", "textbf", "textit",
    "emph", "texttt", "mathrm", "mathbf", "mathcal", "mathbb", "frac", "sqrt",
    "PyQt", "pyqt", "qplaintextedit", "qmainwindow", "qsplitter", "utf",
}

_SKIP_SPAN_RE = re.compile(
    r"(%[^\n]*)"
    r"|(//[^\n]*)"
    r"|(/\*[^*]*\*+(?:[^/*][^*]*\*+)*/)"
    r"|(\\(?:begin|end|cite[a-zA-Z]*|ref|eqref|pageref|autoref|label|usepackage|documentclass"
    r"|includegraphics|input|include|bibliography|bibliographystyle|url|href|path)\s*(?:\[[^\]]*\])?\s*\{[^}]*\})"
    r"|(\\[a-zA-Z@]+)"
    r"|(#[A-Za-z_][A-Za-z0-9_-]*)"
    r"|(@[A-Za-z_][A-Za-z0-9_:-]*)"
    r"|(\$[^$]*\$)"
    r"|(`[^`]*`)"
    r"|(https?://\S+)"
    r"|(\b[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}\b)"
)

_WORD_RE = re.compile(r"\b[A-Za-zÀ-ÖØ-öø-ÿ]{3,}\b")


class LightSpellChecker:
    """Fast in-memory pure-Python spellchecker (EN / ES / PT) with 1-edit + difflib suggestions."""

    def __init__(self) -> None:
        self.language: str = "all"  # "all", "en", "es", "pt"
        self.words: set[str] = set()
        self.ignored: set[str] = set()
        self._by_first_len: dict[tuple[str, int], list[str]] = {}
        self._loaded = False

    def set_language(self, lang: str) -> None:
        if lang not in ("all", "en", "es", "pt"):
            return
        if lang != self.language:
            self.language = lang
            self._loaded = False
            self._by_first_len.clear()

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        words: set[str] = {w.lower() for w in _SCIENTIFIC_WORDS}
        langs = ("en", "es", "pt") if self.language == "all" else (self.language,)
        loaded_any = False
        for lg in langs:
            df = _DICT_FILES.get(lg)
            if df is not None and df.is_file():
                try:
                    with gzip.open(df, "rt", encoding="utf-8") as f:
                        words.update(w.strip().lower() for w in f if w.strip())
                    loaded_any = True
                except OSError:
                    pass
        if not loaded_any and "en" in langs:
            for sys_dict in (Path("/usr/share/dict/words"), Path("/usr/dict/words")):
                if sys_dict.is_file():
                    try:
                        words.update(
                            w.strip().lower()
                            for w in sys_dict.read_text(encoding="utf-8", errors="ignore").splitlines()
                            if w.strip().isalpha()
                        )
                        break
                    except OSError:
                        pass
        if _USER_DICT.is_file():
            try:
                words.update(
                    w.strip().lower()
                    for w in _USER_DICT.read_text(encoding="utf-8", errors="ignore").splitlines()
                    if w.strip()
                )
            except OSError:
                pass
        self.words = words
        for w in words:
            if w:
                self._by_first_len.setdefault((w[0], len(w)), []).append(w)

    def is_misspelled(self, word: str) -> bool:
        self._ensure_loaded()
        if len(word) < 3 or word.isupper():
            return False
        # Skip camelCase / PascalCase internal capitals (e.g. PyQt, CodeEditor)
        if any(c.isupper() for c in word[1:]) and not word.istitle():
            return False
        low = word.lower()
        if low in self.ignored or low in self.words:
            return False
        # Accept common contractions/possessives or plurals of known words
        if low.endswith("s") and low[:-1] in self.words:
            return False
        if low.endswith("es") and low[:-2] in self.words:
            return False
        if low.endswith("ed") and (low[:-2] in self.words or (low[:-1] in self.words)):
            return False
        if low.endswith("ing") and (low[:-3] in self.words or (low[:-3] + "e") in self.words):
            return False
        if low.endswith("ly") and low[:-2] in self.words:
            return False
        return True

    def suggest(self, word: str, limit: int = 6) -> list[str]:
        self._ensure_loaded()
        low = word.lower()
        accent_map = {
            "a": "áàâã",
            "e": "éê",
            "i": "í",
            "o": "óôõ",
            "u": "úü",
            "n": "ñ",
            "c": "ç",
        }
        accent_cands: list[str] = []
        for i, ch in enumerate(low):
            for acc in accent_map.get(ch, ""):
                accent_cands.append(low[:i] + acc + low[i + 1:])
        alpha = "abcdefghijklmnopqrstuvwxyzáéíóúüñãõçêâôà"
        splits = [(low[:i], low[i:]) for i in range(len(low) + 1)]
        transposes = [L + R[1] + R[0] + R[2:] for L, R in splits if len(R) > 1]
        deletes = [L + R[1:] for L, R in splits if R]
        replaces = [L + c + R[1:] for L, R in splits if R for c in alpha]
        inserts = [L + c + R for L, R in splits for c in alpha]

        results: list[str] = []
        seen: set[str] = set()
        for cand in accent_cands + transposes + deletes + replaces + inserts:
            if cand in self.words and cand not in seen:
                seen.add(cand)
                results.append(cand)
                if len(results) >= limit:
                    break

        if len(results) < limit and low:
            pool: list[str] = []
            for dl in (0, -1, 1, -2, 2):
                pool.extend(self._by_first_len.get((low[0], len(low) + dl), []))
            for match in difflib.get_close_matches(low, pool, n=limit, cutoff=0.72):
                if match not in seen:
                    seen.add(match)
                    results.append(match)
                    if len(results) >= limit:
                        break

        if word.istitle():
            return [r.capitalize() for r in results[:limit]]
        if word.isupper():
            return [r.upper() for r in results[:limit]]
        return results[:limit]

    def add_word(self, word: str) -> None:
        self._ensure_loaded()
        low = word.strip().lower()
        if not low:
            return
        self.words.add(low)
        self._by_first_len.setdefault((low[0], len(low)), []).append(low)
        try:
            with open(_USER_DICT, "a", encoding="utf-8") as f:
                f.write(low + "\n")
        except OSError:
            pass

    def ignore_word(self, word: str) -> None:
        self._ensure_loaded()
        low = word.strip().lower()
        if low:
            self.ignored.add(low)


SPELL_CHECKER = LightSpellChecker()


def find_misspelled_spans(text: str) -> list[tuple[int, int, str]]:
    """Return (start, end, word) for all misspelled words in a line of text."""
    skipped: list[tuple[int, int]] = [m.span() for m in _SKIP_SPAN_RE.finditer(text)]
    out: list[tuple[int, int, str]] = []
    for m in _WORD_RE.finditer(text):
        s, e = m.span()
        if any(s < se and e > ss for ss, se in skipped):
            continue
        w = m.group(0)
        if SPELL_CHECKER.is_misspelled(w):
            out.append((s, e, w))
    return out


_SYNTAX_PALETTES = {
    "dark": {
        "comment": "#6a9955",
        "keyword": "#569cd6",
        "string": "#ce9178",
        "number": "#b5cea8",
        "accent": "#c586c0",
    },
    "light": {
        "comment": "#57606a",
        "keyword": "#cf222e",
        "string": "#0a3069",
        "number": "#116329",
        "accent": "#8250df",
    },
    "high_contrast": {
        "comment": "#7ee787",
        "keyword": "#00e5ff",
        "string": "#ffab70",
        "number": "#f2cc60",
        "accent": "#ff7b72",
    },
}


def _fmt(color: str, bold: bool = False, italic: bool = False) -> QTextCharFormat:
    f = QTextCharFormat()
    f.setForeground(QColor(color))
    if bold:
        f.setFontWeight(QFont.Weight.Bold)
    if italic:
        f.setFontItalic(True)
    return f


class AgyHighlighter(QSyntaxHighlighter):
    """Lightweight regex-based syntax highlighter + live spellchecker."""

    def __init__(self, document, ext: str = "", theme_name: str = "dark"):
        super().__init__(document)
        self.rules: list[tuple[QRegularExpression, QTextCharFormat]] = []
        self.spellcheck_enabled: bool = True
        self._ext: str = ""
        self._theme_mode: str = self._resolve_theme_mode(theme_name)
        self.set_extension(ext)

    @staticmethod
    def _resolve_theme_mode(theme_name: str) -> str:
        if theme_name == "light":
            return "light"
        if theme_name == "high_contrast":
            return "high_contrast"
        return "dark"

    def set_theme(self, theme_name: str) -> None:
        new_mode = self._resolve_theme_mode(theme_name)
        if new_mode != self._theme_mode:
            self._theme_mode = new_mode
            self.set_extension(self._ext)

    def set_extension(self, ext: str) -> None:
        ext = ext.lower()
        self._ext = ext
        self.rules.clear()
        self.spellcheck_enabled = ext in ("", ".tex", ".md", ".markdown", ".txt", ".rst", ".typ")

        pal = _SYNTAX_PALETTES[self._theme_mode]
        comment_fmt = _fmt(pal["comment"], italic=True)
        keyword_fmt = _fmt(pal["keyword"], bold=True)
        string_fmt = _fmt(pal["string"])
        number_fmt = _fmt(pal["number"])
        accent_fmt = _fmt(pal["accent"], bold=True)

        if ext == ".py":
            kws = (
                "and|as|assert|async|await|break|class|continue|def|del|elif|else|"
                "except|False|finally|for|from|global|if|import|in|is|lambda|None|"
                "nonlocal|not|or|pass|raise|return|True|try|while|with|yield"
            )
            self.rules.append((QRegularExpression(rf"\b({kws})\b"), keyword_fmt))
            self.rules.append((QRegularExpression(r'"[^"\\]*(\\.[^"\\]*)*"'), string_fmt))
            self.rules.append((QRegularExpression(r"'[^'\\]*(\\.[^'\\]*)*'"), string_fmt))
            self.rules.append((QRegularExpression(r"\b\d+(\.\d+)?\b"), number_fmt))
            self.rules.append((QRegularExpression(r"#[^\n]*"), comment_fmt))

        elif ext in (".tex", ".sty", ".cls"):
            self.rules.append((QRegularExpression(r"\\[a-zA-Z@]+"), keyword_fmt))
            self.rules.append((QRegularExpression(r"\$[^$]*\$"), string_fmt))
            self.rules.append((QRegularExpression(r"[{}]"), accent_fmt))
            self.rules.append((QRegularExpression(r"%[^\n]*"), comment_fmt))

        elif ext == ".typ":
            bold_fmt = _fmt(pal["fg"] if "fg" in pal else "#ffffff", bold=True) if "fg" in pal else _fmt("#c586c0", bold=True)
            italic_fmt = _fmt(pal["accent"], italic=True)
            self.rules.append((QRegularExpression(r"^\s*=+[^\n]*"), keyword_fmt))
            self.rules.append((QRegularExpression(r"\*[^*\n]+\*"), accent_fmt))
            self.rules.append((QRegularExpression(r"(?<![A-Za-z0-9_])_[^_\n]+_(?![A-Za-z0-9_])"), italic_fmt))
            self.rules.append((QRegularExpression(r"`[^`\n]+`"), string_fmt))
            self.rules.append((QRegularExpression(r'"[^"\\]*(\\.[^"\\]*)*"'), string_fmt))
            self.rules.append((QRegularExpression(r"\$[^$\n]*\$"), string_fmt))
            self.rules.append((QRegularExpression(r"#[A-Za-z_][A-Za-z0-9_-]*"), keyword_fmt))
            self.rules.append((QRegularExpression(r"@[A-Za-z_][A-Za-z0-9_:-]*|<[A-Za-z_][A-Za-z0-9_:-]*>"), accent_fmt))
            self.rules.append((QRegularExpression(r"\b\d+(\.\d+)?(?:pt|em|mm|cm|in|fr|%)?\b"), number_fmt))
            self.rules.append((QRegularExpression(r"//[^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"/\*[^*]*\*+(?:[^/*][^*]*\*+)*/"), comment_fmt))

        elif ext in (".md", ".markdown"):
            self.rules.append((QRegularExpression(r"^#{1,6}\s+[^\n]*"), keyword_fmt))
            self.rules.append((QRegularExpression(r"\*\*[^*]+\*\*"), accent_fmt))
            self.rules.append((QRegularExpression(r"`[^`]+`"), string_fmt))
            self.rules.append((QRegularExpression(r"!?\[\[[^\]]+\]\]"), accent_fmt))
            self.rules.append((QRegularExpression(r"^>\s*\[![A-Za-z]+\]"), keyword_fmt))
            self.rules.append((QRegularExpression(r"(?<![A-Za-z0-9_#])#[A-Za-z][A-Za-z0-9_/-]*"), string_fmt))

        elif ext in (".inp", ".xyz", ".zmat", ".out", ".log"):
            self.rules.append((QRegularExpression(r"![^\n]*|#[^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"\*[a-zA-Z_]+|%\w+"), accent_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?([eEdD][+-]?\d+)?\b"), number_fmt))

        elif ext in (".gjf", ".com"):
            self.rules.append((QRegularExpression(r"^%[A-Za-z0-9_=]+"), accent_fmt))
            self.rules.append((QRegularExpression(r"^#[pPtTnN]?\s+[^\n]*"), keyword_fmt))
            self.rules.append((QRegularExpression(r"![^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?([eEdD][+-]?\d+)?\b"), number_fmt))

        elif ext in (".pdb", ".ent"):
            self.rules.append((QRegularExpression(r"^(?:ATOM|HETATM|TER|END|MODEL|ENDMDL|CONECT|CRYST1|HELIX|SHEET|HEADER|TITLE)\b"), keyword_fmt))
            self.rules.append((QRegularExpression(r"^REMARK[^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+\.\d+\b"), number_fmt))

        elif ext == ".cif":
            self.rules.append((QRegularExpression(r"^data_[^\s]+|^loop_\b"), accent_fmt))
            self.rules.append((QRegularExpression(r"_[A-Za-z0-9_.\[\]-]+"), keyword_fmt))
            self.rules.append((QRegularExpression(r"'[^']*'"), string_fmt))
            self.rules.append((QRegularExpression(r"#[^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?(\(\d+\))?\b"), number_fmt))

        elif ext in (".mol", ".sdf", ".mol2"):
            self.rules.append((QRegularExpression(r"^@<TRIPOS>[A-Z_]+|\$\$\$\$|^M\s+END\b"), accent_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?\b"), number_fmt))

        elif ext in (".molden", ".fchk", ".cub", ".cube"):
            self.rules.append((QRegularExpression(r"^\[[A-Za-z0-9_ ]+\]|^[A-Za-z][A-Za-z0-9 _/-]{2,}(?=\s+[ICR]\s)"), accent_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?([eEdD][+-]?\d+)?\b"), number_fmt))

        elif ext == ".bib":
            self.rules.append((QRegularExpression(r"@[A-Za-z]+\s*\{"), accent_fmt))
            self.rules.append((QRegularExpression(r"\b[a-zA-Z_]+\s*="), keyword_fmt))
            self.rules.append((QRegularExpression(r'"[^"]*"|\{[^}]*\}'), string_fmt))
            self.rules.append((QRegularExpression(r"%[^\n]*"), comment_fmt))

        elif ext in (".sh", ".slurm", ".pbs"):
            self.rules.append((QRegularExpression(r"^#(?:SBATCH|PBS)[^\n]*"), accent_fmt))
            self.rules.append((QRegularExpression(r"#[^\n]*"), comment_fmt))
            self.rules.append((QRegularExpression(r"\b(?:module|sbatch|qsub|export|if|then|else|fi|for|do|done)\b"), keyword_fmt))
            self.rules.append((QRegularExpression(r'"[^"]*"|\'[^\']*\''), string_fmt))

        elif ext in (".vasp", ".poscar", ".incar", ".kpoints", ".pwin"):
            self.rules.append((QRegularExpression(r"&\w+|/"), accent_fmt))
            self.rules.append((QRegularExpression(r"\b(?:ENCUT|EDIFF|ISMEAR|SIGMA|IBRION|NSW|ISIF|Direct|Cartesian|ATOMIC_SPECIES|ATOMIC_POSITIONS|CELL_PARAMETERS|K_POINTS)\b"), keyword_fmt))
            self.rules.append((QRegularExpression(r"!.*|#.*"), comment_fmt))
            self.rules.append((QRegularExpression(r"-?\b\d+(\.\d+)?([eEdD][+-]?\d+)?\b"), number_fmt))

        self.rehighlight()

    def highlightBlock(self, text: str) -> None:
        for pattern, fmt in self.rules:
            it = pattern.globalMatch(text)
            while it.hasNext():
                m = it.next()
                self.setFormat(m.capturedStart(), m.capturedLength(), fmt)

        if self.spellcheck_enabled and text:
            for s, e, _w in find_misspelled_spans(text):
                fmt = QTextCharFormat(self.format(s))
                fmt.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SpellCheckUnderline)
                fmt.setUnderlineColor(QColor("#ff5555"))
                self.setFormat(s, e - s, fmt)
