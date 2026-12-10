"""Per-project `.agemacs.json` configuration loader and saver."""

from __future__ import annotations

import json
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
