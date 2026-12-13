"""Per-project `.agemacs.json` configuration and named WorkspaceManager."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any

PROJECT_CONFIG_FILENAME = ".agemacs.json"


def find_project_config_root(start_path: Path | str | None) -> Path | None:
    """Walk up from *start_path* to find the nearest directory containing `.agemacs.json`."""
    if not start_path:
        return None
    p = Path(start_path)
    if p.is_file() or not p.exists():
        p = p.parent
    for parent in (p, *p.parents):
        if (parent / PROJECT_CONFIG_FILENAME).is_file():
            return parent
    return None


def load_project_config(
    start_path: Path | str | None,
) -> tuple[Path | None, dict[str, Any]]:
    """Return `(root_dir, config_dict)` for the nearest `.agemacs.json`, or `(None, {})`."""
    root = find_project_config_root(start_path)
    if root is None:
        return None, {}
    cfg_path = root / PROJECT_CONFIG_FILENAME
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return root, data
    except Exception:
        pass
    return root, {}


def save_project_config(root_dir: Path | str, data: dict[str, Any]) -> Path:
    """Write *data* to `<root_dir>/.agemacs.json` and return its path."""
    root = Path(root_dir)
    root.mkdir(parents=True, exist_ok=True)
    cfg_path = root / PROJECT_CONFIG_FILENAME
    cfg_path.write_text(
        json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return cfg_path


def default_workspaces_path() -> Path:
    """Return XDG/AppData path for named agemacs workspaces."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "agemacs" / "workspaces.json"


class WorkspaceManager:
    """Persist and restore named editor workspaces (tabs, lines, split, terminal cwd)."""

    def __init__(self, storage_path: Path | str | None = None) -> None:
        self.storage_path = Path(storage_path) if storage_path is not None else default_workspaces_path()

    def _read_all(self) -> dict[str, dict[str, Any]]:
        if not self.storage_path.is_file():
            return {}
        try:
            raw = json.loads(self.storage_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                workspaces = raw.get("workspaces", raw)
                if isinstance(workspaces, dict):
                    return {
                        str(k): dict(v)
                        for k, v in workspaces.items()
                        if isinstance(v, dict)
                    }
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def _write_all(self, data: dict[str, dict[str, Any]]) -> None:
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": 1, "workspaces": data}
        self.storage_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def list_workspaces(self) -> list[dict[str, Any]]:
        """Return all saved workspaces sorted alphabetically by name."""
        all_ws = self._read_all()
        return [all_ws[k] for k in sorted(all_ws.keys(), key=str.lower)]

    def get_workspace(self, name: str) -> dict[str, Any] | None:
        return self._read_all().get(name)

    def save_workspace(
        self,
        name: str,
        *,
        root_dir: str = "",
        tabs: list[dict[str, Any]] | None = None,
        split_orientation: str = "single",
        terminal_cwd: str = "",
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Workspace name must not be empty")
        normalized_tabs: list[dict[str, Any]] = []
        for t in tabs or []:
            if not isinstance(t, dict) or not t.get("path"):
                continue
            normalized_tabs.append(
                {
                    "path": str(t["path"]),
                    "line": max(1, int(t.get("line", 1))),
                    "active": bool(t.get("active", False)),
                }
            )
        entry: dict[str, Any] = {
            "name": clean_name,
            "root_dir": str(root_dir),
            "tabs": normalized_tabs,
            "split_orientation": split_orientation if split_orientation in ("single", "horizontal", "vertical") else "single",
            "terminal_cwd": str(terminal_cwd),
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        all_ws = self._read_all()
        all_ws[clean_name] = entry
        self._write_all(all_ws)
        return entry

    def delete_workspace(self, name: str) -> bool:
        all_ws = self._read_all()
        if name not in all_ws:
            return False
        del all_ws[name]
        self._write_all(all_ws)
        return True

    def rename_workspace(self, old_name: str, new_name: str) -> bool:
        clean_new = new_name.strip()
        if not clean_new:
            return False
        all_ws = self._read_all()
        if old_name not in all_ws:
            return False
        entry = dict(all_ws.pop(old_name))
        entry["name"] = clean_new
        all_ws[clean_new] = entry
        self._write_all(all_ws)
        return True
