"""Parameterized command templates for agemacs terminal."""
from __future__ import annotations

import re
from dataclasses import dataclass

from PyQt6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout


@dataclass
class CommandTemplate:
    name: str
    category: str
    template: str
    description: str


DEFAULT_TEMPLATES: list[CommandTemplate] = [
    CommandTemplate("SLURM Submit", "HPC", "sbatch --job-name={{job_name}} --cpus-per-task={{cpus}} {{script}}", "Submit a SLURM batch job"),
    CommandTemplate("Rsync Mirror", "Sync", "rsync -avz --progress {{src}} {{dest}}", "Mirror directories over SSH"),
    CommandTemplate("SSH Tunnel", "SSH", "ssh -N -L {{local_port}}:127.0.0.1:{{remote_port}} {{host}}", "Forward a remote port locally"),
    CommandTemplate("ORCA Run", "Chem", "orca {{input}}.inp > {{input}}.out &", "Launch an ORCA calculation"),
]


def extract_placeholders(template: str) -> list[str]:
    seen: list[str] = []
    for m in re.finditer(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", template):
        k = m.group(1)
        if k not in seen:
            seen.append(k)
    return seen


def render_template(template: str, values: dict[str, str]) -> str:
    out = template
    for k, v in values.items():
        out = re.sub(r"\{\{\s*" + re.escape(k) + r"\s*\}\}", lambda _m, _v=v: _v, out)
    return out


class CommandTemplateDialog(QDialog):
    def __init__(self, tpl: CommandTemplate, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Command Template: {tpl.name}")
        self._tpl = tpl
        self._inputs: dict[str, QLineEdit] = {}
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(tpl.description))
        form = QFormLayout()
        for key in extract_placeholders(tpl.template):
            ed = QLineEdit()
            ed.setPlaceholderText(key)
            self._inputs[key] = ed
            form.addRow(f"{key}:", ed)
        lay.addLayout(form)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def rendered_command(self) -> str:
        return render_template(self._tpl.template, {k: v.text() for k, v in self._inputs.items()})
