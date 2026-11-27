"""Keybinding registry, Emacs/Vim conflict detection, and Keybindings Map dialog."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QKeySequenceEdit,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

EMACS_RESERVED: dict[str, str] = {
    "Ctrl+A": "Emacs move-beginning-of-line",
    "Ctrl+B": "Emacs backward-char",
    "Ctrl+D": "Emacs delete-char",
    "Ctrl+E": "Emacs move-end-of-line",
    "Ctrl+F": "Emacs forward-char",
    "Ctrl+G": "Emacs keyboard-quit (cancel)",
    "Ctrl+H": "Emacs help / backward-delete",
    "Ctrl+K": "Emacs kill-line",
    "Ctrl+L": "Emacs recenter-top-bottom",
    "Ctrl+N": "Emacs next-line",
    "Ctrl+O": "Emacs open-line",
    "Ctrl+P": "Emacs previous-line",
    "Ctrl+R": "Emacs isearch-backward",
    "Ctrl+S": "Emacs isearch-forward",
    "Ctrl+T": "Emacs transpose-chars",
    "Ctrl+V": "Emacs scroll-up-command",
    "Ctrl+W": "Emacs kill-region",
    "Ctrl+X": "Emacs C-x prefix",
    "Ctrl+Y": "Emacs yank",
    "Ctrl+/": "Emacs undo",
    "Alt+B": "Emacs backward-word",
    "Alt+D": "Emacs kill-word",
    "Alt+F": "Emacs forward-word",
    "Alt+V": "Emacs scroll-down-command",
    "Alt+W": "Emacs kill-ring-save (copy)",
}

VIM_RESERVED: dict[str, str] = {
    "Ctrl+B": "Vim page-up",
    "Ctrl+D": "Vim half-page down",
    "Ctrl+F": "Vim page-down",
    "Ctrl+R": "Vim redo",
    "Ctrl+T": "Vim transpose / tag-pop",
    "Ctrl+U": "Vim half-page up",
    "Ctrl+V": "Vim Visual Block mode",
    "Ctrl+W": "Vim window-command prefix",
}


def normalize_seq(seq: str) -> str:
    """Normalize a QKeySequence string for consistent comparison."""
    if not seq:
        return ""
    return QKeySequence(seq).toString(QKeySequence.SequenceFormat.PortableText)


def check_keybinding_conflict(seq_str: str, mode: str = "all") -> tuple[str | None, str | None]:
    """Check if seq_str overrides an Emacs or Vim keybinding.

    Returns (conflict_label, conflict_reason) or (None, None).
    """
    norm = normalize_seq(seq_str)
    if not norm:
        return None, None
    reasons: list[str] = []
    if mode in ("emacs", "all") and norm in EMACS_RESERVED:
        reasons.append(EMACS_RESERVED[norm])
    if mode in ("vim", "all") and norm in VIM_RESERVED:
        reasons.append(VIM_RESERVED[norm])
    if not reasons:
        return None, None
    return norm, " / ".join(reasons)


def suggest_alternative(seq_str: str, used_keys: set[str], mode: str = "all") -> str:
    """Suggest a non-conflicting alternative shortcut for seq_str."""
    norm = normalize_seq(seq_str)
    base_key = norm.split("+")[-1] if norm else "K"
    candidates: list[str] = []
    if len(base_key) == 1 and base_key.isalnum():
        candidates.extend([
            f"Ctrl+Alt+{base_key}",
            f"Ctrl+Shift+{base_key}",
            f"Alt+Shift+{base_key}",
        ])
    candidates.extend([f"F{n}" for n in range(2, 12)])
    for cand in candidates:
        nc = normalize_seq(cand)
        if nc in used_keys:
            continue
        _, reason = check_keybinding_conflict(nc, mode=mode)
        if reason is None:
            return nc
    return "Ctrl+Alt+Shift+" + (base_key if len(base_key) == 1 else "K")


class KeybindingsDialog(QDialog):
    """Interactive Keybindings Map with search, editing, Emacs/Vim conflict warnings, and reset."""

    def __init__(self, main_window) -> None:
        super().__init__(main_window)
        self.mw = main_window
        self.setWindowTitle("Keybindings Map & Customizer")
        self.resize(760, 480)

        lay = QVBoxLayout(self)

        top = QHBoxLayout()
        top.addWidget(QLabel("Filter:"))
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search action, category, or shortcut...")
        self.search.textChanged.connect(self._filter_rows)
        top.addWidget(self.search, 1)
        lay.addLayout(top)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Category", "Action", "Shortcut", "Emacs / Vim Conflict Notes"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.doubleClicked.connect(self._edit_selected)
        lay.addWidget(self.table, 1)

        btns = QHBoxLayout()
        btn_edit = QPushButton("Change Shortcut...")
        btn_clear = QPushButton("Clear Shortcut")
        btn_reset = QPushButton("Reset Selected")
        btn_reset_all = QPushButton("Reset All Defaults")
        btn_close = QPushButton("Close")

        btn_edit.clicked.connect(self._edit_selected)
        btn_clear.clicked.connect(self._clear_selected)
        btn_reset.clicked.connect(self._reset_selected)
        btn_reset_all.clicked.connect(self._reset_all)
        btn_close.clicked.connect(self.accept)

        for b in (btn_edit, btn_clear, btn_reset, btn_reset_all):
            btns.addWidget(b)
        btns.addStretch(1)
        btns.addWidget(btn_close)
        lay.addLayout(btns)

        self._populate()
        from theme_manager import fit_dialog_to_screen
        fit_dialog_to_screen(self, 760, 480)

    def _populate(self) -> None:
        reg = self.mw._keybinding_registry
        self.table.setRowCount(len(reg))
        for row, entry in enumerate(reg):
            cur_seq = self.mw._get_binding_seq(entry["id"])
            _, reason = check_keybinding_conflict(cur_seq, mode="all")
            note = f"Reserved in {reason}" if reason else "OK (all modes)"
            it_cat = QTableWidgetItem(entry["category"])
            it_cat.setData(Qt.ItemDataRole.UserRole, entry["id"])
            it_act = QTableWidgetItem(entry["label"])
            it_seq = QTableWidgetItem(cur_seq or "(none)")
            it_note = QTableWidgetItem(note)
            self.table.setItem(row, 0, it_cat)
            self.table.setItem(row, 1, it_act)
            self.table.setItem(row, 2, it_seq)
            self.table.setItem(row, 3, it_note)
        self._filter_rows(self.search.text())

    def _filter_rows(self, text: str) -> None:
        q = text.strip().lower()
        for r in range(self.table.rowCount()):
            match = not q or any(
                q in (self.table.item(r, c).text().lower() if self.table.item(r, c) else "")
                for c in range(4)
            )
            self.table.setRowHidden(r, not match)

    def _selected_id(self) -> str | None:
        row = self.table.currentRow()
        if row < 0:
            return None
        it = self.table.item(row, 0)
        return it.data(Qt.ItemDataRole.UserRole) if it else None

    def _edit_selected(self) -> None:
        act_id = self._selected_id()
        if not act_id:
            return
        entry = next((e for e in self.mw._keybinding_registry if e["id"] == act_id), None)
        if not entry:
            return

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Set Shortcut: {entry['label']}")
        vlay = QVBoxLayout(dlg)
        vlay.addWidget(QLabel(f"Press new key combination for '{entry['label']}':"))
        seq_edit = QKeySequenceEdit(QKeySequence(self.mw._get_binding_seq(act_id)))
        vlay.addWidget(seq_edit)
        warn_lbl = QLabel("")
        warn_lbl.setWordWrap(True)
        vlay.addWidget(warn_lbl)

        def _preview_conflict(ks: QKeySequence) -> None:
            s = ks.toString(QKeySequence.SequenceFormat.PortableText)
            _, reason = check_keybinding_conflict(s, mode="all")
            if reason:
                used = {self.mw._get_binding_seq(e["id"]) for e in self.mw._keybinding_registry}
                alt = suggest_alternative(s, used, mode="all")
                warn_lbl.setText(f"⚠ '{s}' overrides {reason}. Suggested alternative: {alt}")
            else:
                warn_lbl.setText("No Emacs/Vim conflict.")

        seq_edit.keySequenceChanged.connect(_preview_conflict)
        _preview_conflict(seq_edit.keySequence())

        hlay = QHBoxLayout()
        b_ok = QPushButton("Apply")
        b_cancel = QPushButton("Cancel")
        b_ok.clicked.connect(dlg.accept)
        b_cancel.clicked.connect(dlg.reject)
        hlay.addStretch(1)
        hlay.addWidget(b_ok)
        hlay.addWidget(b_cancel)
        vlay.addLayout(hlay)

        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_seq = seq_edit.keySequence().toString(QKeySequence.SequenceFormat.PortableText)
        _, reason = check_keybinding_conflict(new_seq, mode="all")
        if reason:
            used = {self.mw._get_binding_seq(e["id"]) for e in self.mw._keybinding_registry}
            alt = suggest_alternative(new_seq, used, mode="all")
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle("Emacs / Vim Keybinding Conflict")
            box.setText(f"'{new_seq}' overrides {reason}.\n\nSuggested non-conflicting alternative: {alt}")
            btn_alt = box.addButton(f"Use Alternative ({alt})", QMessageBox.ButtonRole.AcceptRole)
            btn_force = box.addButton("Override Anyway", QMessageBox.ButtonRole.DestructiveRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            clicked = box.clickedButton()
            if clicked is btn_alt:
                new_seq = alt
            elif clicked is not btn_force:
                return

        self.mw.set_custom_keybinding(act_id, new_seq)
        self._populate()

    def _clear_selected(self) -> None:
        act_id = self._selected_id()
        if act_id:
            self.mw.set_custom_keybinding(act_id, "")
            self._populate()

    def _reset_selected(self) -> None:
        act_id = self._selected_id()
        if act_id:
            self.mw.reset_custom_keybinding(act_id)
            self._populate()

    def _reset_all(self) -> None:
        self.mw.reset_all_keybindings()
        self._populate()
