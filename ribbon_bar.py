"""Toggleable, context-aware, user-customizable Action Ribbon for AgyEditor."""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QSettings, QSize, Qt
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

# (id, label, category, default_enabled)
RIBBON_CATALOG: list[tuple[str, str, str, bool]] = [
    ("save", "Save", "common", True),
    ("undo", "Undo", "common", True),
    ("redo", "Redo", "common", True),
    ("find", "Find", "common", True),
    ("split", "Split", "common", True),
    ("terminal", "Terminal", "common", True),
    ("annotate", "Pen", "common", True),
    ("tex_compile", "Compile", "tex", True),
    ("tex_view_pdf", "PDF", "tex", True),
    ("tex_synctex", "SyncTeX", "tex", True),
    ("tex_bold", "Bold", "tex", True),
    ("tex_italic", "Italic", "tex", True),
    ("tex_underline", "Underline", "tex", False),
    ("tex_code", "Code", "tex", False),
    ("tex_section", "Section", "tex", True),
    ("tex_inline_math", "Math $", "tex", True),
    ("tex_eq", "Equation", "tex", True),
    ("tex_frac", "Frac", "tex", False),
    ("tex_symbols", "Symbols", "tex", True),
    ("tex_figure", "Figure", "tex", True),
    ("tex_table", "Table", "tex", True),
    ("tex_itemize", "Bullets", "tex", False),
    ("tex_enumerate", "Numbers", "tex", False),
    ("tex_cite", "Cite", "tex", False),
    ("tex_ref", "Ref", "tex", False),
    ("tex_label", "Label", "tex", False),
    ("tex_comment", "Comment", "tex", False),
    ("tex_outline", "Outline", "tex", True),
    ("tex_eq_preview", "Eq Preview", "tex", False),
    ("tex_spell", "Spell", "tex", False),
    ("tex_snapshot", "Snapshot", "tex", True),
    ("qm_run", "Run QM", "qm", True),
    ("qm_agymol", "AgyMolden", "qm", True),
    ("qm_nav", "QM Nav", "qm", True),
    ("py_run", "Run Py", "py", True),
    ("md_preview", "Preview", "md", True),
]

_ICON_THEME_MAP: dict[str, tuple[str, QStyle.StandardPixmap]] = {
    "save": ("document-save", QStyle.StandardPixmap.SP_DialogSaveButton),
    "undo": ("edit-undo", QStyle.StandardPixmap.SP_ArrowBack),
    "redo": ("edit-redo", QStyle.StandardPixmap.SP_ArrowForward),
    "find": ("edit-find", QStyle.StandardPixmap.SP_FileDialogContentsView),
    "split": ("view-split-left-right", QStyle.StandardPixmap.SP_TitleBarNormalButton),
    "terminal": ("utilities-terminal", QStyle.StandardPixmap.SP_ComputerIcon),
    "tex_compile": ("media-playback-start", QStyle.StandardPixmap.SP_MediaPlay),
    "tex_view_pdf": ("application-pdf", QStyle.StandardPixmap.SP_FileIcon),
    "tex_synctex": ("go-jump", QStyle.StandardPixmap.SP_ArrowRight),
    "tex_bold": ("format-text-bold", QStyle.StandardPixmap.SP_DialogYesButton),
    "tex_italic": ("format-text-italic", QStyle.StandardPixmap.SP_ArrowForward),
    "tex_underline": ("format-text-underline", QStyle.StandardPixmap.SP_ArrowDown),
    "tex_code": ("format-text-code", QStyle.StandardPixmap.SP_FileDialogContentsView),
    "tex_section": ("format-indent-more", QStyle.StandardPixmap.SP_FileDialogListView),
    "tex_inline_math": ("accessories-calculator", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "tex_eq": ("accessories-calculator", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "tex_frac": ("accessories-calculator", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "tex_symbols": ("character-set", QStyle.StandardPixmap.SP_MessageBoxQuestion),
    "tex_figure": ("insert-image", QStyle.StandardPixmap.SP_DesktopIcon),
    "tex_itemize": ("format-list-unordered", QStyle.StandardPixmap.SP_FileDialogListView),
    "tex_enumerate": ("format-list-ordered", QStyle.StandardPixmap.SP_FileDialogListView),
    "tex_cite": ("insert-link", QStyle.StandardPixmap.SP_FileLinkIcon),
    "tex_ref": ("go-next", QStyle.StandardPixmap.SP_ArrowRight),
    "tex_label": ("bookmark-new", QStyle.StandardPixmap.SP_DialogSaveButton),
    "tex_comment": ("format-text-strikethrough", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "tex_outline": ("view-list-tree", QStyle.StandardPixmap.SP_FileDialogListView),
    "tex_table": ("insert-table", QStyle.StandardPixmap.SP_FileDialogDetailedView),
    "tex_eq_preview": ("accessories-calculator", QStyle.StandardPixmap.SP_MessageBoxInformation),
    "tex_spell": ("tools-check-spelling", QStyle.StandardPixmap.SP_DialogApplyButton),
    "tex_snapshot": ("document-save-as", QStyle.StandardPixmap.SP_DriveHDIcon),
    "qm_run": ("media-playback-start", QStyle.StandardPixmap.SP_MediaPlay),
    "qm_agymol": ("applications-science", QStyle.StandardPixmap.SP_DesktopIcon),
    "qm_nav": ("view-list-tree", QStyle.StandardPixmap.SP_FileDialogListView),
    "py_run": ("media-playback-start", QStyle.StandardPixmap.SP_MediaPlay),
    "md_preview": ("view-preview", QStyle.StandardPixmap.SP_FileDialogInfoView),
}

_TEX_EXTS = {".tex", ".bib", ".cls", ".sty"}
_QM_EXTS = {".inp", ".out", ".log", ".xyz", ".gjf", ".com"}
_PY_EXTS = {".py", ".pyw"}
_MD_EXTS = {".md", ".markdown", ".html", ".htm", ".csv", ".tsv", ".json"}


_GLYPH_ICON_MAP: dict[str, tuple[str, bool, bool]] = {
    "tex_bold": ("B", True, False),
    "tex_italic": ("I", False, True),
    "tex_underline": ("U", False, False),
    "tex_code": ("<>", True, False),
    "tex_section": ("§", True, False),
    "tex_inline_math": ("$", True, False),
    "tex_eq": ("∑", True, False),
    "tex_frac": ("½", False, False),
    "tex_symbols": ("Ω", True, False),
    "tex_figure": ("▣", False, False),
    "tex_table": ("⊞", False, False),
    "tex_itemize": ("•", True, False),
    "tex_enumerate": ("1.", True, False),
    "tex_cite": ("@", True, False),
    "tex_ref": ("→", True, False),
    "tex_label": ("#", True, False),
    "tex_comment": ("%", True, False),
    "annotate": ("✎", True, False),
}


def _glyph_icon(text: str, fg: QColor, bold: bool = False, italic: bool = False) -> QIcon:
    px = QPixmap(20, 20)
    px.fill(Qt.GlobalColor.transparent)
    p = QPainter(px)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    f = QFont()
    f.setPixelSize(13 if len(text) == 1 else 10)
    f.setBold(bold)
    f.setItalic(italic)
    p.setFont(f)
    p.setPen(fg)
    p.drawText(px.rect(), Qt.AlignmentFlag.AlignCenter, text)
    p.end()
    return QIcon(px)


def _icon_for(aid: str, widget: QWidget) -> QIcon:
    if aid in _GLYPH_ICON_MAP:
        glyph, bold, italic = _GLYPH_ICON_MAP[aid]
        fg = widget.palette().windowText().color()
        return _glyph_icon(glyph, fg, bold=bold, italic=italic)
    theme_name, std_pix = _ICON_THEME_MAP.get(aid, ("", QStyle.StandardPixmap.SP_FileIcon))
    if theme_name:
        ico = QIcon.fromTheme(theme_name)
        if not ico.isNull():
            return ico
    return widget.style().standardIcon(std_pix)


def category_for_path(path: Path | None) -> str:
    """Return ribbon context category ('tex', 'qm', 'py', 'md', or 'common') for a file path."""
    if not path:
        return "common"
    ext = path.suffix.lower()
    if ext in _TEX_EXTS:
        return "tex"
    if ext in _QM_EXTS:
        return "qm"
    if ext in _PY_EXTS:
        return "py"
    if ext in _MD_EXTS:
        return "md"
    return "common"


def load_ribbon_enabled_ids() -> set[str]:
    """Load user-selected ribbon action IDs from QSettings."""
    raw = QSettings("AgyEditor", "agemacs").value("ui/ribbon_actions", "", type=str)
    if raw:
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return {str(x) for x in data}
        except (ValueError, TypeError):
            pass
    return {aid for aid, _lbl, _cat, default_on in RIBBON_CATALOG if default_on}


def save_ribbon_enabled_ids(ids: set[str]) -> None:
    """Persist user-selected ribbon action IDs to QSettings."""
    QSettings("AgyEditor", "agemacs").setValue("ui/ribbon_actions", json.dumps(sorted(ids)))


class CustomizeRibbonDialog(QDialog):
    """Dialog allowing users to toggle which icons/actions appear on the Action Ribbon."""

    def __init__(self, enabled_ids: set[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Customize Action Ribbon")
        self.resize(380, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Select actions to show on the ribbon (context-aware by file type):"))
        self.list_widget = QListWidget(self)
        for aid, label, cat, _default in RIBBON_CATALOG:
            item = QListWidgetItem(f"[{cat.upper()}]  {label}")
            item.setData(Qt.ItemDataRole.UserRole, aid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if aid in enabled_ids else Qt.CheckState.Unchecked)
            self.list_widget.addItem(item)
        lay.addWidget(self.list_widget)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Reset Defaults", self)
        btn_reset.clicked.connect(self._reset_defaults)
        btn_row.addWidget(btn_reset)
        btn_row.addStretch()
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        btn_row.addWidget(buttons)
        lay.addLayout(btn_row)

    def _reset_defaults(self) -> None:
        defaults = {aid for aid, _lbl, _cat, d in RIBBON_CATALOG if d}
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            aid = item.data(Qt.ItemDataRole.UserRole)
            item.setCheckState(Qt.CheckState.Checked if aid in defaults else Qt.CheckState.Unchecked)

    def selected_ids(self) -> set[str]:
        out: set[str] = set()
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                out.add(str(item.data(Qt.ItemDataRole.UserRole)))
        return out


class ActionRibbon(QWidget):
    """Compact, context-aware, user-customizable action ribbon safe on small screens."""

    def __init__(self, action_map: dict[str, QAction], parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("ActionRibbon")
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(34)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._scroll = QScrollArea(self)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self._scroll.setWidgetResizable(True)
        self._strip = QWidget(self._scroll)
        self._layout = QHBoxLayout(self._strip)
        self._layout.setContentsMargins(4, 2, 4, 2)
        self._layout.setSpacing(2)
        self._scroll.setWidget(self._strip)
        outer.addWidget(self._scroll)
        self._action_map = action_map
        self._enabled_ids = load_ribbon_enabled_ids()
        self._current_category = "common"
        self._buttons: list[QToolButton] = []
        self.refresh(None)

    def refresh(self, path: Path | None) -> None:
        self._current_category = category_for_path(path)
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._buttons.clear()
        for aid, label, cat, _default in RIBBON_CATALOG:
            if aid not in self._enabled_ids:
                continue
            if cat != "common" and cat != self._current_category:
                continue
            act = self._action_map.get(aid)
            if act is not None:
                btn = QToolButton(self._strip)
                btn.setDefaultAction(act)
                btn.setIcon(_icon_for(aid, self))
                btn.setIconSize(QSize(15, 15))
                btn.setText(label)
                btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
                btn.setAutoRaise(True)
                self._layout.addWidget(btn)
                self._buttons.append(btn)
        self._layout.addStretch()

    def set_enabled_ids(self, ids: set[str], current_path: Path | None = None) -> None:
        self._enabled_ids = set(ids)
        save_ribbon_enabled_ids(self._enabled_ids)
        self.refresh(current_path)
