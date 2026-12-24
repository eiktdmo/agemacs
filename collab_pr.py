"""Push-request (PR) storage, 3-way merge approval, rejection, and line-diff helpers."""

from __future__ import annotations

import difflib
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

PR_DIR_NAME = ".agemacs_pr"


def compute_line_diff_marks(old_text: str, new_text: str) -> tuple[set[int], dict[int, list[str]]]:
    """Return `(added_lines, removed_before)` for 0-based line indices in *new_text*."""
    old_lines = old_text.splitlines()
    new_lines = new_text.splitlines()
    sm = difflib.SequenceMatcher(None, old_lines, new_lines)
    added_lines: set[int] = set()
    removed_before: dict[int, list[str]] = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag in ("insert", "replace"):
            for j in range(j1, j2):
                added_lines.add(j)
        if tag in ("delete", "replace"):
            removed_before.setdefault(j1, []).extend(old_lines[i1:i2])
    return added_lines, removed_before


def create_push_request(
    project_root: Path | str,
    rel_path: str,
    author: str,
    base_text: str,
    proposed_text: str,
    summary: str = "",
) -> dict[str, Any]:
    """Write a pending push request JSON under `<project_root>/.agemacs_pr/` without touching the target file."""
    root = Path(project_root).resolve()
    pr_dir = root / PR_DIR_NAME
    pr_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe_author = re.sub(r"[^A-Za-z0-9_-]", "_", author or "user")[:24] or "user"
    pr_id = f"{stamp}_{safe_author}_{uuid.uuid4().hex[:6]}"
    udiff = "".join(
        difflib.unified_diff(
            base_text.splitlines(keepends=True),
            proposed_text.splitlines(keepends=True),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
        )
    )
    record: dict[str, Any] = {
        "id": pr_id,
        "rel_path": rel_path,
        "author": author or "user",
        "summary": summary.strip() or "Proposed changes",
        "ts": int(time.time() * 1000),
        "status": "pending",
        "base_text": base_text,
        "proposed_text": proposed_text,
        "diff": udiff,
    }
    (pr_dir / f"{pr_id}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def list_push_requests(project_root: Path | str, status: str | None = "pending") -> list[dict[str, Any]]:
    """Return push requests under `<project_root>/.agemacs_pr/` sorted newest-first."""
    pr_dir = Path(project_root) / PR_DIR_NAME
    if not pr_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for fp in pr_dir.glob("*.json"):
        try:
            data = json.loads(fp.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        if status is not None and data.get("status") != status:
            continue
        items.append(data)
    items.sort(key=lambda d: int(d.get("ts", 0)), reverse=True)
    return items


def approve_push_request(
    project_root: Path | str,
    pr_id: str,
    reviewer: str,
) -> tuple[bool, str, Path | None]:
    """Approve and 3-way merge *pr_id* into its target file atomically."""
    from textmerge import merge3

    import re

    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", str(pr_id)):
        return False, f"Invalid push request id: {pr_id}", None
    root = Path(project_root).resolve()
    pr_path = root / PR_DIR_NAME / f"{pr_id}.json"
    if not pr_path.is_file():
        return False, f"Push request {pr_id} not found", None
    try:
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"Could not read push request: {exc}", None

    rel_path = str(pr.get("rel_path", ""))
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return False, f"Blocked unsafe path outside project: {rel_path}", None

    base_text = str(pr.get("base_text", ""))
    proposed_text = str(pr.get("proposed_text", ""))
    current_text = target.read_text(encoding="utf-8", errors="replace") if target.exists() else ""

    if current_text == proposed_text:
        merged_text = proposed_text
    elif current_text == base_text or not target.exists():
        merged_text = proposed_text
    else:
        merged_text, has_conflict = merge3(base_text, current_text, proposed_text)
        if has_conflict:
            backup = target.with_name(f"{target.stem}.agemacs-conflict-pr-{pr_id}{target.suffix}")
            backup.write_text(proposed_text, encoding="utf-8")
            return False, f"Merge conflict — saved proposed version to {backup.name}", None

    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".agemacs-pr-tmp")
    tmp.write_text(merged_text, encoding="utf-8")
    tmp.replace(target)

    pr["status"] = "approved"
    pr["reviewed_by"] = reviewer
    pr["reviewed_at"] = int(time.time() * 1000)
    pr_path.write_text(json.dumps(pr, indent=2), encoding="utf-8")
    return True, f"Approved and merged {rel_path}", target


def reject_push_request(
    project_root: Path | str,
    pr_id: str,
    reviewer: str,
    reason: str = "",
) -> tuple[bool, str]:
    """Mark *pr_id* as rejected without modifying the target file."""
    import re

    if not re.fullmatch(r"[A-Za-z0-9._-]{1,128}", str(pr_id)):
        return False, f"Invalid push request id: {pr_id}"
    root = Path(project_root).resolve()
    pr_path = root / PR_DIR_NAME / f"{pr_id}.json"
    if not pr_path.is_file():
        return False, f"Push request {pr_id} not found"
    try:
        pr = json.loads(pr_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return False, f"Could not read push request: {exc}"
    pr["status"] = "rejected"
    pr["reviewed_by"] = reviewer
    pr["reviewed_at"] = int(time.time() * 1000)
    if reason.strip():
        pr["reason"] = reason.strip()
    pr_path.write_text(json.dumps(pr, indent=2), encoding="utf-8")
    return True, f"Rejected push request {pr_id}"
