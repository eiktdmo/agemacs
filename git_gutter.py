"""Git gutter diff parser for agemacs."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def compute_git_line_changes(file_path: str | Path) -> dict[int, str]:
    """Return {1_based_line: 'added' | 'modified' | 'deleted'} for a git-tracked file."""
    git_bin = shutil.which("git")
    if not git_bin:
        return {}
    p = Path(file_path).resolve()
    if not p.is_file():
        return {}
    try:
        proc = subprocess.run(
            [git_bin, "diff", "-U0", "--no-color", "--", p.name],
            cwd=str(p.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
        )
    except Exception:
        return {}
    if proc.returncode not in (0, 1):
        return {}

    changes: dict[int, str] = {}
    for line in proc.stdout.splitlines():
        if not line.startswith("@@"):
            continue
        # Example: @@ -10,2 +10,3 @@
        try:
            parts = line.split("@@")[1].strip().split()
            old_part = parts[0][1:]
            new_part = parts[1][1:]
            old_count = int(old_part.split(",")[1]) if "," in old_part else 1
            new_start = int(new_part.split(",")[0])
            new_count = int(new_part.split(",")[1]) if "," in new_part else 1
            if new_count == 0:
                changes[max(1, new_start)] = "deleted"
            elif old_count == 0:
                for ln in range(new_start, new_start + new_count):
                    changes[ln] = "added"
            else:
                for ln in range(new_start, new_start + new_count):
                    changes[ln] = "modified"
        except Exception:
            continue
    return changes
