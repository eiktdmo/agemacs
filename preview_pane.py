"""Live Preview mixin (Markdown / HTML / CSV / TSV / JSON / XYZ / TeX) for MainWindow."""

from __future__ import annotations

import csv
import html
import io
import json
import re

from PyQt6.QtCore import QTimer

from codeeditor import THEMES


class LivePreviewMixin:
    """Provides side-by-side live preview rendering for MainWindow."""

    def toggle_markdown_preview(self, checked: bool) -> None:
        if checked:
            self.pdf_preview.hide()
            self._consolidate_vertical_panes_to_tabs()
        self.md_preview.setVisible(checked)
        if hasattr(self, "act_md_preview"):
            self.act_md_preview.setChecked(checked)
        if checked:
            self._apply_markdown_theme()
            self._render_preview()
            self._set_preview_half_window(self.md_preview)
            QTimer.singleShot(0, lambda: self._set_preview_half_window(self.md_preview))

    def _update_markdown_preview(self) -> None:
        if self.md_preview.isVisible():
            self._render_preview()

    def _render_preview(self) -> None:
        self._current_preview_source = self.current_file
        text = self.editor.toPlainText()
        ext = self.current_file.suffix.lower() if self.current_file else ".md"
        if ext in (".html", ".htm"):
            self.md_preview.setHtml(text)
        elif ext in (".csv", ".tsv"):
            delim = "\t" if ext == ".tsv" else ","
            rows = list(csv.reader(io.StringIO(text), delimiter=delim))
            trs = "".join(
                "<tr>" + "".join(f"<td style='padding:4px 8px;border:1px solid #666;'>{html.escape(c)}</td>" for c in r) + "</tr>"
                for r in rows[:500]
            )
            self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{trs}</table>")
        elif ext == ".json":
            try:
                pretty = json.dumps(json.loads(text), indent=2)
            except json.JSONDecodeError as exc:
                pretty = f"JSON Error: {exc}\n\n{text}"
            self.md_preview.setPlainText(pretty)
        elif ext == ".xyz":
            lines = text.splitlines()
            trs = ["<tr><th>#</th><th>Atom</th><th>X</th><th>Y</th><th>Z</th></tr>"]
            for idx, line in enumerate(lines[2:], start=1):
                parts = line.split()
                if len(parts) >= 4:
                    trs.append(
                        "<tr>"
                        + "".join(
                            f"<td style='padding:2px 8px;'>{html.escape(v)}</td>"
                            for v in (str(idx), parts[0], parts[1], parts[2], parts[3])
                        )
                        + "</tr>"
                    )
            self.md_preview.setHtml(f"<table style='border-collapse:collapse;'>{''.join(trs)}</table>")
        elif ext == ".tex":
            body = html.escape(text)
            body = re.sub(r"\\section\*?\{([^}]*)\}", r"<h2>\1</h2>", body)
            body = re.sub(r"\\subsection\*?\{([^}]*)\}", r"<h3>\1</h3>", body)
            body = re.sub(r"\\textbf\{([^}]*)\}", r"<b>\1</b>", body)
            body = re.sub(r"\\textit\{([^}]*)\}", r"<i>\1</i>", body)
            body = body.replace("\n\n", "<br><br>")
            self.md_preview.setHtml(body)
        else:
            self.md_preview.setMarkdown(text)

    def toggle_markdown_theme(self) -> None:
        self._md_theme = "dark" if self._md_theme == "light" else "light"
        self._apply_markdown_theme()

    def _apply_markdown_theme(self) -> None:
        t = THEMES[self._md_theme]
        self.md_preview.setStyleSheet(
            f"QTextBrowser {{ background-color: {t['bg']}; color: {t['fg']}; "
            f"border-left: 1px solid {t['gutter_fg']}; padding: 12px; }}"
        )
