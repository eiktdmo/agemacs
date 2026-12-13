"""Theme palette, QSS builder, and global UI scale mixin for MainWindow."""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QIcon, QPalette
from PyQt6.QtWidgets import QApplication, QPushButton, QToolButton

from codeeditor import THEMES
from native_style import build_breeze_palette


def fit_dialog_to_screen(
    dlg,
    base_w: int,
    base_h: int,
    ui_scale: float | None = None,
) -> tuple[int, int]:
    """Scale a dialog by ui_scale, clamp to 90% of screen geometry, and add pointer cursors."""
    raw_scale = ui_scale if ui_scale is not None else getattr(dlg.parent(), "_ui_scale", 1.0)
    scale = max(0.8, min(2.0, float(raw_scale)))
    target_w = int(round(base_w * scale))
    target_h = max(int(round(base_h * scale)), dlg.sizeHint().height())

    app = QApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    if screen is not None:
        avail = screen.availableGeometry()
        if avail.width() > 0 and avail.height() > 0:
            target_w = min(target_w, int(avail.width() * 0.9))
            target_h = min(target_h, int(avail.height() * 0.9))

    dlg.resize(target_w, target_h)
    for btn in dlg.findChildren(QPushButton) + dlg.findChildren(QToolButton):
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
    return target_w, target_h


def build_theme_palette(theme_name: str, theme: dict) -> QPalette:
    """Build an explicit QPalette so OS dark/light themes never override button or text contrast."""
    app = QApplication.instance()
    if theme_name == "system":
        sys_pal = build_breeze_palette("system")
        if sys_pal is not None:
            return sys_pal
        return app.palette() if app is not None else QPalette()
    if app is not None and app.style().objectName().lower() == "breeze" and theme_name in ("light", "dark"):
        breeze_pal = build_breeze_palette(theme_name)
        if breeze_pal is not None:
            return breeze_pal
    pal = QPalette()
    if theme_name == "light":
        c_win = QColor("#f6f8fa")
        c_base = QColor("#ffffff")
        c_fg = QColor("#1f2328")
        c_btn = QColor("#f6f8fa")
        c_hi = QColor("#cfe3ff")
        c_dis_fg = QColor("#6e7781")
        c_dis_btn = QColor("#eef1f4")
        c_tip_bg = QColor("#ffffff")
        c_bright = QColor("#0969da")
    elif theme_name == "high_contrast":
        c_win = QColor("#000000")
        c_base = QColor("#000000")
        c_fg = QColor("#ffffff")
        c_btn = QColor("#111111")
        c_hi = QColor("#005f87")
        c_dis_fg = QColor("#9e9e9e")
        c_dis_btn = QColor("#0a0a0a")
        c_tip_bg = QColor("#000000")
        c_bright = QColor("#00e5ff")
    else:
        c_win = QColor(theme["gutter_bg"])
        c_base = QColor(theme["bg"])
        c_fg = QColor(theme["fg"])
        c_btn = QColor(theme["line_hl"])
        c_hi = QColor(theme["sel_bg"])
        c_dis_fg = QColor(theme["gutter_fg"])
        c_dis_btn = QColor(theme["gutter_bg"])
        c_tip_bg = QColor(theme["bg"])
        c_bright = QColor(theme["gutter_active"])

    for grp in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
        pal.setColor(grp, QPalette.ColorRole.Window, c_win)
        pal.setColor(grp, QPalette.ColorRole.WindowText, c_fg)
        pal.setColor(grp, QPalette.ColorRole.Base, c_base)
        pal.setColor(grp, QPalette.ColorRole.AlternateBase, c_btn)
        pal.setColor(grp, QPalette.ColorRole.Text, c_fg)
        pal.setColor(grp, QPalette.ColorRole.Button, c_btn)
        pal.setColor(grp, QPalette.ColorRole.ButtonText, c_fg)
        pal.setColor(grp, QPalette.ColorRole.BrightText, c_bright)
        pal.setColor(grp, QPalette.ColorRole.Highlight, c_hi)
        pal.setColor(grp, QPalette.ColorRole.HighlightedText, c_fg)
        pal.setColor(grp, QPalette.ColorRole.ToolTipBase, c_tip_bg)
        pal.setColor(grp, QPalette.ColorRole.ToolTipText, c_fg)
        pal.setColor(grp, QPalette.ColorRole.PlaceholderText, c_dis_fg)

    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Window, c_win)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, c_dis_fg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Base, c_base)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, c_dis_fg)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Button, c_dis_btn)
    pal.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, c_dis_fg)
    return pal


def build_theme_qss(theme_name: str, theme: dict, ui_scale: float = 1.0) -> str:
    """Build complete cross-OS/cross-theme QSS with scaled fonts and explicit clickable choice states."""
    scale = max(0.8, min(2.0, float(ui_scale)))
    ui_px = max(11, int(round(13 * scale)))
    pad_v = max(3, int(round(5 * scale)))
    pad_h = max(8, int(round(10 * scale)))
    btn_h = max(22, int(round(24 * scale)))
    item_h = max(22, int(round(24 * scale)))
    ind_px = max(13, int(round(15 * scale)))
    drop_w = max(20, int(round(22 * scale)))

    if theme_name == "system":
        return ""
    app = QApplication.instance()
    if app is not None and app.style().objectName().lower() == "breeze":
        return ""
    if theme_name == "light":
        win_bg, base_bg, fg = "#ffffff", "#ffffff", "#1f2328"
        bar_bg, btn_bg, btn_hover = "#f6f8fa", "#f6f8fa", "#eef1f4"
        sel_bg, sel_fg = "#ddf4ff", "#0a3069"
        inp_sel_bg, inp_sel_fg = "#cfe3ff", "#1f2328"
        border, acc = "#d0d7de", "#0969da"
        btn_border, btn_hover_border = "#afb8c1", "#8c959f"
        dis_bg, dis_fg, dis_border = "#eef1f4", "#6e7781", "#d0d7de"
        tab_fg, sep_bg = "#57606a", "#d8dee4"
        def_bg, def_fg = "#0969da", "#ffffff"
        scroll_bg, scroll_h, scroll_hh = "#f6f8fa", "#c9d1d9", "#afb8c1"
        radius, tool_radius = 6, 5
    elif theme_name == "high_contrast":
        win_bg, base_bg, fg = "#000000", "#000000", "#ffffff"
        bar_bg, btn_bg, btn_hover = "#000000", "#111111", "#005f87"
        sel_bg, sel_fg = "#005f87", "#ffffff"
        inp_sel_bg, inp_sel_fg = "#005f87", "#ffffff"
        border, acc = "#00e5ff", "#00e5ff"
        btn_border, btn_hover_border = "#00e5ff", "#ffffff"
        dis_bg, dis_fg, dis_border = "#0a0a0a", "#9e9e9e", "#444444"
        tab_fg, sep_bg = "#cccccc", "#00e5ff"
        def_bg, def_fg = "#005f87", "#ffffff"
        scroll_bg, scroll_h, scroll_hh = "#0a0a0a", "#00e5ff", "#ffffff"
        radius, tool_radius = 3, 3
    else:
        bg, fg_t, g_bg, g_fg, l_hl, sel, g_acc = (
            theme["bg"], theme["fg"], theme["gutter_bg"], theme["gutter_fg"],
            theme["line_hl"], theme["sel_bg"], theme["gutter_active"],
        )
        win_bg, base_bg, fg = g_bg, bg, fg_t
        bar_bg, btn_bg, btn_hover = g_bg, l_hl, sel
        sel_bg, sel_fg = sel, fg_t
        inp_sel_bg, inp_sel_fg = sel, fg_t
        border, acc = sel, g_acc
        btn_border, btn_hover_border = sel, g_acc
        dis_bg, dis_fg, dis_border = g_bg, g_fg, l_hl
        tab_fg, sep_bg = g_fg, l_hl
        def_bg, def_fg = "#1f6feb", "#ffffff"
        scroll_bg, scroll_h, scroll_hh = g_bg, sel, g_fg
        radius, tool_radius = 6, 5

    return (
        f"QMenuBar, QMenu, QPushButton, QToolButton, QLabel, QLineEdit, QComboBox, QSpinBox, "
        f"QCheckBox, QRadioButton, QTabBar, QStatusBar, QTreeView, QListWidget, QTableWidget, QHeaderView, "
        f"QDialog, QMessageBox {{ font-size: {ui_px}px; }}"
        f"QMainWindow, QDialog, QMessageBox, QInputDialog, QWidget {{ background-color: {win_bg}; color: {fg}; }}"
        f"QMenuBar, QStatusBar, QToolBar {{ background-color: {bar_bg}; color: {fg}; border-color: {border}; }}"
        f"QToolBar {{ spacing: 4px; padding: 3px 6px; border-bottom: 1px solid {border}; }}"
        f"QStatusBar {{ border-top: 1px solid {border}; padding: 1px 6px; }}"
        f"QMenuBar {{ border-bottom: 1px solid {border}; padding: 1px 4px; }}"
        f"QMenuBar::item {{ background: transparent; color: {fg}; padding: {pad_v}px {pad_h}px; border-radius: {tool_radius}px; }}"
        f"QMenuBar::item:selected {{ background-color: {sel_bg}; color: {sel_fg}; }}"
        f"QMenu {{ background-color: {base_bg}; color: {fg}; border: 1px solid {border}; border-radius: {radius}px; padding: 5px; }}"
        f"QMenu::item {{ background-color: transparent; color: {fg}; padding: {pad_v}px {pad_h + 10}px {pad_v}px {pad_h}px; min-height: {item_h}px; border-radius: 3px; }}"
        f"QMenu::item:selected {{ background-color: {sel_bg}; color: {sel_fg}; }}"
        f"QMenu::item:disabled {{ color: {dis_fg}; }}"
        f"QMenu::indicator {{ width: {ind_px}px; height: {ind_px}px; margin-left: 4px; border: 1px solid {btn_border}; border-radius: 3px; background-color: {base_bg}; }}"
        f"QMenu::indicator:checked {{ background-color: {acc}; border-color: {acc}; }}"
        f"QMenu::separator {{ height: 1px; background: {sep_bg}; margin: 4px 8px; }}"
        f"QPushButton {{ background-color: {btn_bg}; color: {fg}; border: 1px solid {btn_border}; padding: {pad_v}px {pad_h}px; min-height: {btn_h}px; border-radius: {radius}px; }}"
        f"QToolButton {{ background-color: {btn_bg}; color: {fg}; border: 1px solid {btn_border}; padding: 2px; border-radius: {tool_radius}px; min-width: {btn_h}px; min-height: {btn_h}px; }}"
        "QLineEdit QToolButton { background: transparent; border: none; padding: 0px; min-width: 16px; min-height: 16px; }"
        f"QPushButton:hover, QToolButton:hover {{ background-color: {btn_hover}; color: {fg}; border-color: {btn_hover_border}; }}"
        f"QPushButton:pressed, QToolButton:pressed {{ background-color: {sel_bg}; color: {sel_fg}; border-color: {acc}; }}"
        f"QPushButton:checked, QToolButton:checked {{ background-color: {sel_bg}; color: {sel_fg}; border-color: {acc}; }}"
        f"QPushButton:disabled, QToolButton:disabled {{ background-color: {dis_bg}; color: {dis_fg}; border-color: {dis_border}; }}"
        f"QPushButton:default {{ background-color: {def_bg}; color: {def_fg}; border-color: {acc}; font-weight: bold; }}"
        f"QPushButton:flat, QStatusBar QPushButton {{ background-color: transparent; color: {fg}; border: 1px solid transparent; padding: {max(2, pad_v - 1)}px {max(4, pad_h - 4)}px; min-height: {max(18, btn_h - 4)}px; border-radius: {tool_radius}px; }}"
        f"QPushButton:flat:hover, QStatusBar QPushButton:hover {{ background-color: {btn_hover}; color: {fg}; border-color: {btn_border}; }}"
        f"QLabel {{ color: {fg}; background: transparent; }}"
        f"QCheckBox, QRadioButton {{ color: {fg}; background: transparent; spacing: 6px; padding: 2px 4px; }}"
        f"QCheckBox:disabled, QRadioButton:disabled {{ color: {dis_fg}; }}"
        f"QCheckBox::indicator {{ width: {ind_px}px; height: {ind_px}px; border: 1px solid {btn_border}; border-radius: 3px; background-color: {base_bg}; }}"
        f"QRadioButton::indicator {{ width: {ind_px}px; height: {ind_px}px; border: 1px solid {btn_border}; border-radius: {max(7, ind_px // 2)}px; background-color: {base_bg}; }}"
        f"QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {acc}; }}"
        f"QCheckBox::indicator:checked, QRadioButton::indicator:checked {{ background-color: {acc}; border-color: {acc}; }}"
        f"QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox {{ background-color: {base_bg if theme_name in ('light', 'high_contrast') else btn_bg}; color: {fg}; border: 1px solid {border}; selection-background-color: {inp_sel_bg}; selection-color: {inp_sel_fg}; padding: {max(2, pad_v - 1)}px {max(4, pad_h - 3)}px; border-radius: {tool_radius}px; }}"
        f"QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border: 1px solid {acc}; }}"
        f"QComboBox::drop-down {{ border-left: 1px solid {border}; width: {drop_w}px; background-color: {btn_bg}; }}"
        f"QComboBox QAbstractItemView {{ background-color: {base_bg}; color: {fg}; border: 1px solid {border}; selection-background-color: {sel_bg}; selection-color: {sel_fg}; outline: 0; }}"
        f"QComboBox QAbstractItemView::item {{ min-height: {item_h}px; padding: {max(2, pad_v - 1)}px {pad_h}px; color: {fg}; background-color: {base_bg}; }}"
        f"QComboBox QAbstractItemView::item:selected {{ background-color: {sel_bg}; color: {sel_fg}; }}"
        f"QTreeView, QListWidget, QTableWidget, QAbstractItemView {{ background-color: {base_bg}; color: {fg}; border: 1px solid {border}; selection-background-color: {sel_bg}; selection-color: {sel_fg}; }}"
        f"QTreeView::item, QListWidget::item, QTableWidget::item {{ min-height: {item_h}px; padding: 2px 4px; }}"
        f"QTreeView::item:selected, QListWidget::item:selected, QTableWidget::item:selected {{ background-color: {sel_bg}; color: {sel_fg}; }}"
        f"QTreeView::item:hover, QListWidget::item:hover, QTableWidget::item:hover {{ background-color: {btn_hover}; color: {fg}; }}"
        f"QTabBar::tab {{ background-color: {bar_bg}; color: {tab_fg}; padding: {pad_v + 1}px {pad_h + 2}px; border: 1px solid {border}; border-bottom: none; border-top-left-radius: {tool_radius}px; border-top-right-radius: {tool_radius}px; margin-right: 2px; }}"
        f"QTabBar::tab:hover {{ background-color: {btn_hover}; color: {fg}; }}"
        f"QTabBar::tab:selected {{ background-color: {base_bg if theme_name == 'light' else (sel_bg if theme_name == 'high_contrast' else btn_bg)}; color: {fg}; border-top: 2px solid {acc}; font-weight: bold; }}"
        f"QHeaderView::section {{ background-color: {bar_bg}; color: {fg}; border: 1px solid {border}; padding: {max(3, pad_v - 1)}px; font-weight: bold; }}"
        f"QSplitter::handle {{ background-color: {border}; }}"
        "QSplitter::handle:horizontal { width: 3px; }"
        "QSplitter::handle:vertical { height: 3px; }"
        f"QSplitter::handle:hover {{ background-color: {acc}; }}"
        f"QScrollBar:vertical, QScrollBar:horizontal {{ background: {scroll_bg}; border: none; width: 9px; height: 9px; }}"
        f"QScrollBar::handle {{ background: {scroll_h}; border-radius: 4px; min-height: 24px; min-width: 24px; }}"
        f"QScrollBar::handle:hover {{ background: {scroll_hh}; }}"
        "QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }"
        f"QToolTip {{ background-color: {base_bg}; color: {fg}; border: 1px solid {border}; border-radius: {tool_radius}px; padding: 5px 8px; }}"
    )


class ThemeManagerMixin:
    """Provides global UI scaling and cross-OS/cross-theme styling for MainWindow."""

    def set_ui_scale(self, scale: float, scale_editor: bool = True, remember: bool = True) -> None:
        """Scale all UI chrome, menus, buttons, dialogs, and optionally editor font size."""
        clamped = round(max(0.8, min(2.0, float(scale))), 2)
        self._ui_scale = clamped
        pct = int(round(clamped * 100))

        app = QApplication.instance()
        base_pt = max(8, int(round(10 * clamped)))
        if app is not None:
            f = QFont(app.font())
            f.setPointSize(base_pt)
            app.setFont(f)
        wf = QFont(self.font())
        wf.setPointSize(base_pt)
        self.setFont(wf)

        if scale_editor and hasattr(self, "panes"):
            ed_pt = max(8, min(36, int(round(12 * clamped))))
            for pane in self._all_editor_panes():
                for i in range(pane.stack.count()):
                    ed = pane.stack.widget(i)
                    if hasattr(ed, "font"):
                        ef = QFont(ed.font())
                        ef.setPointSize(ed_pt)
                        ed.setFont(ef)

        if hasattr(self, "ui_scale_button"):
            self.ui_scale_button.setText(f"UI: {pct}%")
        for p_key, act in getattr(self, "_ui_scale_actions", {}).items():
            act.setChecked(abs(p_key - pct) <= 2)

        self.set_theme(getattr(self, "_theme", "dark"))
        if remember:
            self._save_pref("ui_scale", clamped)
        self.statusBar().showMessage(f"UI scale: {pct}%", 2000)

    def adjust_ui_scale(self, delta: float) -> None:
        self.set_ui_scale(getattr(self, "_ui_scale", 1.0) + delta)

    def cycle_ui_scale(self) -> None:
        presets = (1.0, 1.15, 1.3, 1.5, 1.75, 2.0)
        cur = getattr(self, "_ui_scale", 1.0)
        nxt = next((p for p in presets if p > cur + 0.03), presets[0])
        self.set_ui_scale(nxt)

    def cycle_theme(self) -> None:
        if self.focusWidget() is self.md_preview:
            self.toggle_markdown_theme()
            return
        next_theme = "light" if self._theme != "light" else "dark"
        self.set_theme(next_theme)

    def _build_theme_palette(self, theme_name: str, theme: dict) -> QPalette:
        return build_theme_palette(theme_name, theme)

    def set_theme(self, theme_name: str) -> None:
        if theme_name not in THEMES and theme_name != "system":
            theme_name = "system"
        self._theme = theme_name
        app = QApplication.instance()
        if theme_name == "system":
            sys_pal = build_breeze_palette("system")
            if sys_pal is not None:
                pal = sys_pal
            elif app is not None:
                pal = app.palette()
            else:
                pal = QPalette()
            light = pal.color(QPalette.ColorRole.Window).lightness() > 128
            editor_theme = "light" if light else "dark"
            t = THEMES[editor_theme]
        else:
            editor_theme = theme_name
            light = theme_name == "light"
            t = THEMES[theme_name]
            pal = self._build_theme_palette(theme_name, t)
        self.editor.set_theme(editor_theme)
        if hasattr(self.editor, "highlighter"):
            self.editor.highlighter.set_theme(editor_theme)
        for p in self.panes:
            p.set_theme(editor_theme)
            if hasattr(p, "highlighter"):
                p.highlighter.set_theme(editor_theme)
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            for i in range(pane.stack.count()):
                ed = pane.stack.widget(i)
                if hasattr(ed, "set_theme"):
                    ed.set_theme(editor_theme)
                if hasattr(ed, "highlighter"):
                    ed.highlighter.set_theme(editor_theme)
        labels = {
            "system": "System",
            "light": "Light",
            "dark": "Dark",
            "high_contrast": "High-Contrast",
            "dracula": "Dracula",
            "nord": "Nord",
            "solarized_dark": "Solarized Dark",
            "gruvbox_dark": "Gruvbox Dark",
        }
        self.theme_button.setText(f"Theme: {labels.get(theme_name, theme_name)}")
        if hasattr(self, "shared_doc_banner"):
            self._update_shared_doc_banner()

        if app is not None:
            from PyQt6.QtWidgets import QStyleFactory
            if "Breeze" not in QStyleFactory.keys() and app.style().objectName().lower() != "fusion":
                app.setStyle("Fusion")
            if isinstance(pal, QPalette):
                app.setPalette(pal)
        if not hasattr(self, "_orig_icon_theme"):
            self._orig_icon_theme = QIcon.themeName()
        if light and self._orig_icon_theme.lower().endswith("-dark"):
            QIcon.setThemeName(self._orig_icon_theme[:-5])
        elif not light and self._orig_icon_theme:
            QIcon.setThemeName(self._orig_icon_theme)
        if isinstance(pal, QPalette):
            self.setPalette(pal)
        ui_scale = getattr(self, "_ui_scale", 1.0)
        small_px = max(10, int(round(11 * ui_scale)))
        self._apply_chrome_theme(light, theme=t, ui_scale=ui_scale)
        if hasattr(self, "pdf_preview") and hasattr(self.pdf_preview, "apply_theme"):
            self.pdf_preview.apply_theme(t, light=light, ui_scale=ui_scale)
        if hasattr(self, "md_preview"):
            self._apply_markdown_theme()
        if hasattr(self, "qm_nav") and hasattr(self.qm_nav, "apply_theme"):
            self.qm_nav.apply_theme(t, light=light, ui_scale=ui_scale)

        qss = build_theme_qss(theme_name, t, ui_scale=ui_scale)
        if app is not None:
            app.setStyleSheet(qss)
        self.setStyleSheet(qss)
        is_breeze = app is not None and app.style().objectName().lower() == "breeze"
        if is_breeze and theme_name in ("system", "light", "dark"):
            self.emacs_hint_bar.setStyleSheet(
                f"background-color: palette(window); color: palette(highlight); border-top: 1px solid palette(mid); font-size: {small_px}px;"
            )
        elif light:
            self.emacs_hint_bar.setStyleSheet(
                f"background-color: #f6f8fa; color: #0a3069; border-top: 1px solid #d0d7de; font-size: {small_px}px;"
            )
        elif theme_name == "high_contrast":
            self.emacs_hint_bar.setStyleSheet(
                f"background-color: #0a0a0a; color: #00e5ff; border-top: 1px solid #00e5ff; font-size: {small_px}px; font-weight: bold;"
            )
        else:
            self.emacs_hint_bar.setStyleSheet(
                f"background-color: {t['gutter_bg']}; color: {t['gutter_active']}; border-top: 1px solid {t['sel_bg']}; font-size: {small_px}px;"
            )
        if hasattr(self, "_update_shared_doc_banner"):
            self._update_shared_doc_banner()

    def _apply_chrome_theme(self, light: bool, theme: dict | None = None, ui_scale: float | None = None) -> None:
        """Pane headers, tabs, modeline, sidebars and terminals follow the light/dark choice & UI scale."""
        from editor_widgets import set_chrome_theme
        from terminal_pane import TerminalPane, set_terminal_theme

        scale = max(0.8, min(2.0, float(ui_scale if ui_scale is not None else getattr(self, "_ui_scale", 1.0))))
        set_chrome_theme(light, theme=theme, ui_scale=scale)
        set_terminal_theme(light)
        if light:
            bg, fg, border = "#f6f8fa", "#1f2328", "#d0d7de"
        elif theme is not None:
            bg, fg, border = theme["line_hl"], theme["fg"], theme["sel_bg"]
        else:
            bg, fg, border = "#30363d", "#f0f6fc", "#484f58"
        mode_px = max(11, int(round(12 * scale)))
        self.emacs_modeline.setStyleSheet(
            f"background-color: {bg}; color: {fg}; padding: 2px 8px; "
            f"font-family: monospace; font-size: {mode_px}px; border-top: 1px solid {border};"
        )
        self.emacs_modeline.setFixedHeight(max(22, int(round(24 * scale))))
        self.emacs_hint_bar.setFixedHeight(max(24, int(round(26 * scale))))
        if hasattr(self, "file_tree"):
            self.file_tree.setMaximumWidth(max(240, int(round(240 * scale))))
        if hasattr(self, "outline_list"):
            self.outline_list.setMaximumWidth(max(240, int(round(240 * scale))))
        for pane in self._all_editor_panes() if hasattr(self, "panes") else []:
            if hasattr(pane, "apply_chrome"):
                pane.apply_chrome()
        for term in self.findChildren(TerminalPane):
            term.apply_theme()
        if hasattr(self, "panes"):
            self._update_title()
