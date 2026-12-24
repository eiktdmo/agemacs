"""Project-wide search & replace powered by ripgrep (rg), optional agydesk, and pure-Python fallback."""
from __future__ import annotations

import fnmatch
import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", "node_modules", "target", ".mypy_cache", ".pytest_cache"})


@dataclass
class SearchHit:
    file_path: str
    line_no: int
    line_text: str


@dataclass
class ReplacePreview:
    file_path: str
    match_count: int
    line_diffs: list[tuple[int, str, str]] = field(default_factory=list)


def _parse_globs(file_glob: str) -> list[str]:
    if not file_glob or not file_glob.strip():
        return []
    return [g.strip() for g in re.split(r"[,;\s]+", file_glob.strip()) if g.strip()]


def _matches_globs(path: Path, globs: list[str]) -> bool:
    if not globs:
        return True
    name = path.name
    posix = path.as_posix()
    return any(fnmatch.fnmatch(name, g) or fnmatch.fnmatch(posix, g) for g in globs)


def _search_with_ripgrep(
    root_path: Path,
    query: str,
    *,
    case_sensitive: bool,
    use_regex: bool,
    max_hits: int,
    globs: list[str],
) -> list[SearchHit] | None:
    rg_bin = shutil.which("rg")
    if not rg_bin:
        return None
    cmd = [rg_bin, "--json", "--line-number", "--max-count", "50"]
    if not case_sensitive:
        cmd.append("--ignore-case")
    if not use_regex:
        cmd.append("--fixed-strings")
    for g in globs:
        cmd.extend(["--glob", g])
    cmd.extend(["--", query, str(root_path)])
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        hits: list[SearchHit] = []
        for raw in proc.stdout.splitlines():
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if ev.get("type") == "match":
                data = ev["data"]
                fpath = data["path"]["text"]
                lno = int(data["line_number"])
                ltxt = data["lines"]["text"].rstrip("\r\n")
                hits.append(SearchHit(fpath, lno, ltxt))
                if len(hits) >= max_hits:
                    break
        return hits
    except Exception:
        return None


def _search_with_agydesk(
    root_path: Path,
    query: str,
    *,
    case_sensitive: bool,
    use_regex: bool,
    max_hits: int,
    globs: list[str],
) -> list[SearchHit] | None:
    if use_regex or globs:
        return None
    agydesk_bin = shutil.which("agydesk")
    if not agydesk_bin:
        return None
    cmd = [
        agydesk_bin,
        "--cli-search",
        str(root_path),
        query,
        "--mode",
        "content",
        "--max",
        str(max_hits),
    ]
    if case_sensitive:
        cmd.append("--case")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None
        raw_items = json.loads(proc.stdout)
        if not isinstance(raw_items, list):
            return None
        hits: list[SearchHit] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            fpath = str(item.get("path", ""))
            lno = item.get("line_num")
            if not fpath or lno is None:
                continue
            snippet = str(item.get("snippet") or "").rstrip("\r\n")
            hits.append(SearchHit(fpath, int(lno), snippet))
            if len(hits) >= max_hits:
                break
        return hits
    except Exception:
        return None


def search_project(
    root: str | Path,
    query: str,
    *,
    case_sensitive: bool = False,
    use_regex: bool = False,
    max_hits: int = 500,
    file_glob: str = "",
    backend: str = "auto",
) -> tuple[list[SearchHit], bool]:
    """Search files under root. Returns (hits, used_ripgrep)."""
    if not query:
        return [], False
    root_path = Path(root)
    if not root_path.exists():
        return [], False
    globs = _parse_globs(file_glob)

    if backend in ("auto", "ripgrep"):
        rg_hits = _search_with_ripgrep(
            root_path,
            query,
            case_sensitive=case_sensitive,
            use_regex=use_regex,
            max_hits=max_hits,
            globs=globs,
        )
        if rg_hits is not None:
            return rg_hits, True

    if backend in ("auto", "agydesk"):
        desk_hits = _search_with_agydesk(
            root_path,
            query,
            case_sensitive=case_sensitive,
            use_regex=use_regex,
            max_hits=max_hits,
            globs=globs,
        )
        if desk_hits is not None:
            return desk_hits, False

    # Pure-Python fallback
    flags = 0 if case_sensitive else re.IGNORECASE
    pattern = re.compile(query if use_regex else re.escape(query), flags)
    hits: list[SearchHit] = []
    if root_path.is_file():
        files_iter: Iterable[Path] = [root_path]
    else:
        def _walk() -> Iterable[Path]:
            for dirpath, dirnames, filenames in os.walk(root_path):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
                for fname in sorted(filenames):
                    yield Path(dirpath) / fname
        files_iter = _walk()

    for fpath in files_iter:
        if not _matches_globs(fpath, globs):
            continue
        try:
            if fpath.stat().st_size > 2 * 1024 * 1024:
                continue
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for idx, line in enumerate(f, 1):
                    if pattern.search(line):
                        hits.append(SearchHit(str(fpath), idx, line.rstrip("\r\n")))
                        if len(hits) >= max_hits:
                            return hits, False
        except OSError:
            continue
    return hits, False


def _compile_pattern(query: str, case_sensitive: bool, use_regex: bool) -> re.Pattern[str]:
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(query if use_regex else re.escape(query), flags)


def _collect_candidate_files(
    hits_or_files: str | Path | Iterable[str | Path | SearchHit],
    query: str,
    *,
    case_sensitive: bool,
    use_regex: bool,
    file_glob: str,
) -> list[Path]:
    if isinstance(hits_or_files, (str, Path)):
        hits, _ = search_project(
            hits_or_files,
            query,
            case_sensitive=case_sensitive,
            use_regex=use_regex,
            file_glob=file_glob,
            max_hits=5000,
        )
        raw_items: list[str | Path | SearchHit] = list(hits)
    else:
        raw_items = list(hits_or_files)

    seen: set[Path] = set()
    files: list[Path] = []
    globs = _parse_globs(file_glob)
    for item in raw_items:
        p = Path(item.file_path if isinstance(item, SearchHit) else item)
        try:
            rp = p.resolve()
        except OSError:
            rp = p
        if rp in seen or not rp.is_file():
            continue
        if globs and not _matches_globs(rp, globs):
            continue
        seen.add(rp)
        files.append(rp)
    return files


def preview_replace_in_project(
    hits_or_files: str | Path | Iterable[str | Path | SearchHit],
    query: str,
    replacement: str,
    *,
    case_sensitive: bool = False,
    use_regex: bool = False,
    file_glob: str = "",
) -> list[ReplacePreview]:
    """Compute per-file ReplacePreview without modifying disk."""
    if not query:
        return []
    pattern = _compile_pattern(query, case_sensitive, use_regex)
    files = _collect_candidate_files(
        hits_or_files,
        query,
        case_sensitive=case_sensitive,
        use_regex=use_regex,
        file_glob=file_glob,
    )
    previews: list[ReplacePreview] = []
    repl_arg = replacement if use_regex else (lambda _m: replacement)
    for fpath in files:
        try:
            raw = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        diffs: list[tuple[int, str, str]] = []
        total = 0
        for idx, line in enumerate(raw.splitlines(), start=1):
            new_line, count = pattern.subn(repl_arg, line)
            if count > 0 and new_line != line:
                total += count
                diffs.append((idx, line, new_line))
        if total > 0:
            previews.append(ReplacePreview(str(fpath), total, diffs))
    return previews


def _atomic_write_utf8(fpath: Path, text: str) -> None:
    st_mode = fpath.stat().st_mode if fpath.exists() else None
    fd, tmp_name = tempfile.mkstemp(prefix=".agemacs_rep_", dir=str(fpath.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        if st_mode is not None:
            try:
                os.chmod(tmp_path, st_mode)
            except OSError:
                pass
        os.replace(tmp_path, fpath)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def replace_in_project(
    hits_or_files: str | Path | Iterable[str | Path | SearchHit],
    query: str,
    replacement: str,
    *,
    case_sensitive: bool = False,
    use_regex: bool = False,
    file_glob: str = "",
    dry_run: bool = False,
) -> dict:
    """Replace matches across files atomically (UTF-8 safe) and return summary + previews."""
    if not query:
        return {"previews": [], "files_changed": 0, "replacements": 0, "modified_files": [], "errors": {}}

    pattern = _compile_pattern(query, case_sensitive, use_regex)
    files = _collect_candidate_files(
        hits_or_files,
        query,
        case_sensitive=case_sensitive,
        use_regex=use_regex,
        file_glob=file_glob,
    )
    previews: list[ReplacePreview] = []
    modified_files: list[str] = []
    errors: dict[str, str] = {}
    total_replacements = 0

    repl_arg = replacement if use_regex else (lambda _m: replacement)
    for fpath in files:
        try:
            original = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors[str(fpath)] = str(exc)
            continue

        new_text, count = pattern.subn(repl_arg, original)
        if count <= 0 or new_text == original:
            continue

        diffs: list[tuple[int, str, str]] = []
        for idx, line in enumerate(original.splitlines(), start=1):
            new_line, lcnt = pattern.subn(repl_arg, line)
            if lcnt > 0 and new_line != line:
                diffs.append((idx, line, new_line))

        previews.append(ReplacePreview(str(fpath), count, diffs))
        if not dry_run:
            try:
                _atomic_write_utf8(fpath, new_text)
                modified_files.append(str(fpath))
                total_replacements += count
            except Exception as exc:
                errors[str(fpath)] = str(exc)
        else:
            total_replacements += count

    return {
        "previews": previews,
        "files_changed": len(modified_files) if not dry_run else len(previews),
        "replacements": total_replacements,
        "modified_files": modified_files,
        "errors": errors,
    }


try:
    from PyQt6.QtCore import Qt, QThread, pyqtSignal
    from PyQt6.QtWidgets import (
        QCheckBox,
        QDialog,
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QLineEdit,
        QMessageBox,
        QPlainTextEdit,
        QPushButton,
        QSplitter,
        QTreeWidget,
        QTreeWidgetItem,
        QVBoxLayout,
    )
except ImportError:  # pragma: no cover
    QDialog = None  # type: ignore[assignment]


if QDialog is not None:

    class _DialogSearchWorker(QThread):
        finished_hits = pyqtSignal(list, bool)

        def __init__(self, root: Path, query: str, case_sensitive: bool, use_regex: bool, file_glob: str, parent=None):
            super().__init__(parent)
            self._root = root
            self._query = query
            self._case = case_sensitive
            self._regex = use_regex
            self._glob = file_glob

        def run(self) -> None:
            self.error_message = ""
            try:
                hits, used_rg = search_project(
                    self._root,
                    self._query,
                    case_sensitive=self._case,
                    use_regex=self._regex,
                    file_glob=self._glob,
                    max_hits=1000,
                )
            except re.error as exc:
                self.error_message = f"Invalid regex: {exc}"
                hits, used_rg = [], False
            self.finished_hits.emit(hits, used_rg)


    class ProjectSearchDialog(QDialog):
        """Interactive Project-Wide Search & Replace dialog with match tree and live replace preview."""

        jump_requested = pyqtSignal(str, int)
        files_modified = pyqtSignal(list)

        def __init__(self, root_dir: str | Path, parent=None) -> None:
            super().__init__(parent)
            self.setWindowTitle("Project Search & Replace (Ctrl+Shift+F)")
            self.resize(840, 560)
            self._worker: _DialogSearchWorker | None = None
            self._last_hits: list[SearchHit] = []

            lay = QVBoxLayout(self)
            lay.setSpacing(6)

            row_q = QHBoxLayout()
            row_q.addWidget(QLabel("Find:"))
            self.query_edit = QLineEdit(self)
            self.query_edit.setPlaceholderText("Search across project...")
            self.query_edit.returnPressed.connect(self.run_search)
            row_q.addWidget(self.query_edit, 1)

            row_q.addWidget(QLabel("Replace:"))
            self.replace_edit = QLineEdit(self)
            self.replace_edit.setPlaceholderText("Replacement text...")
            row_q.addWidget(self.replace_edit, 1)
            lay.addLayout(row_q)

            row_opts = QHBoxLayout()
            row_opts.addWidget(QLabel("Root:"))
            self.root_edit = QLineEdit(str(root_dir), self)
            row_opts.addWidget(self.root_edit, 1)
            btn_browse = QPushButton("Browse...", self)
            btn_browse.clicked.connect(self._browse_root)
            row_opts.addWidget(btn_browse)

            row_opts.addWidget(QLabel("Files:"))
            self.glob_edit = QLineEdit(self)
            self.glob_edit.setPlaceholderText("*.tex, *.py, *.typ")
            self.glob_edit.setMaximumWidth(160)
            row_opts.addWidget(self.glob_edit)

            self.chk_case = QCheckBox("Case Sensitive", self)
            self.chk_regex = QCheckBox("Regex", self)
            row_opts.addWidget(self.chk_case)
            row_opts.addWidget(self.chk_regex)

            self.btn_search = QPushButton("Search", self)
            self.btn_search.clicked.connect(self.run_search)
            row_opts.addWidget(self.btn_search)
            lay.addLayout(row_opts)

            splitter = QSplitter(Qt.Orientation.Vertical, self)
            self.results_tree = QTreeWidget(self)
            self.results_tree.setHeaderLabels(["Match / File", "Line", "Preview"])
            self.results_tree.setColumnWidth(0, 320)
            self.results_tree.setColumnWidth(1, 60)
            self.results_tree.itemActivated.connect(self._on_item_activated)
            self.results_tree.itemClicked.connect(self._on_item_activated)
            splitter.addWidget(self.results_tree)

            self.preview_box = QPlainTextEdit(self)
            self.preview_box.setReadOnly(True)
            self.preview_box.setPlaceholderText("Replace preview diffs will appear here...")
            splitter.addWidget(self.preview_box)
            splitter.setSizes([320, 170])
            lay.addWidget(splitter, 1)

            row_btn = QHBoxLayout()
            self.status_lbl = QLabel("Enter a search query and press Enter or Search.", self)
            row_btn.addWidget(self.status_lbl, 1)

            self.btn_preview = QPushButton("Preview Replace", self)
            self.btn_preview.clicked.connect(self.update_replace_preview)
            self.btn_replace_selected = QPushButton("Replace Selected", self)
            self.btn_replace_selected.clicked.connect(self.replace_selected)
            self.btn_replace_all = QPushButton("Replace All", self)
            self.btn_replace_all.clicked.connect(self.replace_all)
            btn_close = QPushButton("Close", self)
            btn_close.clicked.connect(self.close)

            row_btn.addWidget(self.btn_preview)
            row_btn.addWidget(self.btn_replace_selected)
            row_btn.addWidget(self.btn_replace_all)
            row_btn.addWidget(btn_close)
            lay.addLayout(row_btn)

            try:
                from theme_manager import fit_dialog_to_screen
                fit_dialog_to_screen(self, 840, 560)
            except Exception:
                pass

        def _browse_root(self) -> None:
            d = QFileDialog.getExistingDirectory(self, "Select Search Root", self.root_edit.text())
            if d:
                self.root_edit.setText(d)

        def run_search(self) -> None:
            query = self.query_edit.text()
            if not query:
                return
            root = Path(self.root_edit.text().strip() or ".")
            if self._worker is not None and self._worker.isRunning():
                self._worker.requestInterruption()
                self._worker.wait(200)
            self.results_tree.clear()
            self.preview_box.clear()
            self.status_lbl.setText("Searching...")
            w = _DialogSearchWorker(
                root,
                query,
                self.chk_case.isChecked(),
                self.chk_regex.isChecked(),
                self.glob_edit.text().strip(),
                self,
            )
            w.finished_hits.connect(self._on_hits_ready)
            self._worker = w
            w.start()

        def _on_hits_ready(self, hits: list[SearchHit], used_rg: bool) -> None:
            self._last_hits = hits
            self.results_tree.clear()
            grouped: dict[str, list[SearchHit]] = {}
            for h in hits:
                grouped.setdefault(h.file_path, []).append(h)

            root_path = Path(self.root_edit.text().strip() or ".")
            for fpath, fhits in grouped.items():
                try:
                    disp = str(Path(fpath).relative_to(root_path))
                except Exception:
                    disp = fpath
                f_item = QTreeWidgetItem([f"{disp} ({len(fhits)})", "", ""])
                f_item.setFlags(f_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                f_item.setCheckState(0, Qt.CheckState.Checked)
                f_item.setData(0, Qt.ItemDataRole.UserRole, (fpath, fhits[0].line_no))
                for h in fhits:
                    c_item = QTreeWidgetItem([Path(fpath).name, str(h.line_no), h.line_text.strip()[:140]])
                    c_item.setData(0, Qt.ItemDataRole.UserRole, (fpath, h.line_no))
                    f_item.addChild(c_item)
                f_item.setExpanded(True)
                self.results_tree.addTopLevelItem(f_item)

            err_msg = getattr(self._worker, "error_message", "") if self._worker else ""
            if err_msg:
                self.status_lbl.setText(err_msg)
                return
            backend_name = "ripgrep" if used_rg else ("agydesk/python" if shutil.which("agydesk") else "Python")
            self.status_lbl.setText(f"{len(hits)} match(es) across {len(grouped)} file(s) [{backend_name}]")
            if self.replace_edit.text():
                self.update_replace_preview()

        def _on_item_activated(self, item: QTreeWidgetItem, _col: int = 0) -> None:
            data = item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(data, tuple) and len(data) == 2:
                self.jump_requested.emit(str(data[0]), int(data[1]))

        def _selected_file_paths(self) -> list[str]:
            out: list[str] = []
            for i in range(self.results_tree.topLevelItemCount()):
                item = self.results_tree.topLevelItem(i)
                if item.checkState(0) == Qt.CheckState.Checked:
                    data = item.data(0, Qt.ItemDataRole.UserRole)
                    if isinstance(data, tuple):
                        out.append(str(data[0]))
            return out

        def update_replace_preview(self) -> None:
            query = self.query_edit.text()
            repl = self.replace_edit.text()
            files = self._selected_file_paths()
            if not query or not files:
                self.preview_box.clear()
                return
            try:
                previews = preview_replace_in_project(
                    files,
                    query,
                    repl,
                    case_sensitive=self.chk_case.isChecked(),
                    use_regex=self.chk_regex.isChecked(),
                )
            except re.error as exc:
                self.status_lbl.setText(f"Invalid regex: {exc}")
                self.preview_box.clear()
                return
            lines: list[str] = []
            for pv in previews:
                lines.append(f"=== {pv.file_path} ({pv.match_count} replacement(s)) ===")
                for ln, old_l, new_l in pv.line_diffs[:25]:
                    lines.append(f"  L{ln} - {old_l}")
                    lines.append(f"  L{ln} + {new_l}")
            self.preview_box.setPlainText("\n".join(lines) if lines else "No changes to preview.")

        def _apply_replace(self, files: list[str]) -> None:
            query = self.query_edit.text()
            repl = self.replace_edit.text()
            if not query or not files:
                return
            try:
                res = replace_in_project(
                    files,
                    query,
                    repl,
                    case_sensitive=self.chk_case.isChecked(),
                    use_regex=self.chk_regex.isChecked(),
                )
            except re.error as exc:
                self.status_lbl.setText(f"Invalid regex: {exc}")
                return
            mod = res["modified_files"]
            errs = res["errors"]
            msg = f"Replaced {res['replacements']} occurrence(s) across {res['files_changed']} file(s)."
            if errs:
                msg += f" Errors in {len(errs)} file(s)."
            self.status_lbl.setText(msg)
            if mod:
                self.files_modified.emit(mod)
            self.run_search()

        def replace_selected(self) -> None:
            files = self._selected_file_paths()
            if not files:
                return
            self._apply_replace(files)

        def replace_all(self) -> None:
            files = sorted({h.file_path for h in self._last_hits})
            if not files:
                return
            reply = QMessageBox.question(
                self,
                "Confirm Replace All",
                f"Replace '{self.query_edit.text()}' across {len(files)} file(s)?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._apply_replace(files)
