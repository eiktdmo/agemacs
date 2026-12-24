"""Tramp-lite SSH/SCP remote file editing for AgyEditor (agemacs)."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

_TRAMP_RE = re.compile(
    r"^/ssh:(?:(?P<user>[^@:/\s]+)@)?(?P<host>[^:#/\s]+)(?:#(?P<port>\d+))?:(?P<path>.+)$"
)


@dataclass(frozen=True)
class TrampSpec:
    user: str
    host: str
    port: int | None
    remote_path: str


def is_tramp_path(raw: str) -> bool:
    return bool(raw and str(raw).strip().startswith("/ssh:"))


def parse_tramp_path(raw: str) -> TrampSpec | None:
    m = _TRAMP_RE.match((raw or "").strip())
    if not m:
        return None
    port_s = m.group("port")
    return TrampSpec(
        user=m.group("user") or "",
        host=m.group("host"),
        port=int(port_s) if port_s else None,
        remote_path=m.group("path"),
    )


def format_tramp_path(spec: TrampSpec) -> str:
    auth = f"{spec.user}@{spec.host}" if spec.user else spec.host
    port_part = f"#{spec.port}" if spec.port else ""
    return f"/ssh:{auth}{port_part}:{spec.remote_path}"


def _scp_target(spec: TrampSpec) -> str:
    auth = f"{spec.user}@{spec.host}" if spec.user else spec.host
    return f"{auth}:{spec.remote_path}"


def build_scp_fetch_cmd(spec: TrampSpec, local_path: Path) -> list[str]:
    scp = shutil.which("scp") or "scp"
    cmd = [scp, "-q", "-o", "BatchMode=yes"]
    if spec.port:
        cmd.extend(["-P", str(spec.port)])
    cmd.extend([_scp_target(spec), str(local_path)])
    return cmd


def build_scp_push_cmd(spec: TrampSpec, local_path: Path) -> list[str]:
    scp = shutil.which("scp") or "scp"
    cmd = [scp, "-q", "-o", "BatchMode=yes"]
    if spec.port:
        cmd.extend(["-P", str(spec.port)])
    cmd.extend([str(local_path), _scp_target(spec)])
    return cmd


def fetch_remote_file(
    spec: TrampSpec,
    cache_dir: Path | None = None,
    timeout: int = 20,
) -> tuple[bool, Path | None, str]:
    base_dir = Path(cache_dir) if cache_dir is not None else (Path(tempfile.gettempdir()) / "agemacs_tramp")
    key = hashlib.sha1(format_tramp_path(spec).encode("utf-8")).hexdigest()[:12]
    local_dir = base_dir / key
    local_dir.mkdir(parents=True, exist_ok=True)
    local_path = local_dir / (Path(spec.remote_path).name or "remote.txt")
    cmd = build_scp_fetch_cmd(spec, local_path)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, None, str(exc)
    if res.returncode != 0:
        return False, None, (res.stderr or res.stdout or f"scp exited {res.returncode}").strip()
    return True, local_path, f"Fetched {format_tramp_path(spec)}"


def push_remote_file(
    spec: TrampSpec,
    local_path: Path,
    timeout: int = 20,
) -> tuple[bool, str]:
    cmd = build_scp_push_cmd(spec, local_path)
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if res.returncode != 0:
        return False, (res.stderr or res.stdout or f"scp exited {res.returncode}").strip()
    return True, f"Saved {format_tramp_path(spec)}"


def shared_remotes_path() -> Path:
    """Resolve ~/.config/agyapps/remotes.json consistently across AgyApps."""
    import os

    override = os.environ.get("AGYAPPS_REMOTES_PATH", "").strip()
    if override:
        return Path(override)
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "agyapps" / "remotes.json"
    if os.name == "nt":
        appdata = os.environ.get("APPDATA", "").strip()
        if appdata:
            return Path(appdata) / "agyapps" / "remotes.json"
    return Path.home() / ".config" / "agyapps" / "remotes.json"


def load_shared_remotes(path: Path | None = None) -> list[dict]:
    """Return non-FTP SSH remote entries from ~/.config/agyapps/remotes.json."""
    import json

    target = path or shared_remotes_path()
    if not target.is_file():
        return []
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        out = []
        for item in data.get("remotes", []):
            if not isinstance(item, dict):
                continue
            if str(item.get("protocol", "sshfs")).lower() == "ftp":
                continue
            if str(item.get("host") or "").strip():
                out.append(item)
        return out
    except Exception:
        return []


def format_shared_remote_as_tramp(entry: dict) -> str:
    host = str(entry.get("host") or "").strip()
    user = str(entry.get("user") or "").strip()
    if "@" in host and not user:
        user, host = host.rsplit("@", 1)
    try:
        port = int(entry.get("port") or 0)
    except (TypeError, ValueError):
        port = 0
    rpath = str(entry.get("remote_path") or ".").strip() or "."
    spec = TrampSpec(user=user, host=host, port=port if port and port != 22 else None, remote_path=rpath)
    return format_tramp_path(spec)


def list_tramp_suggestions(path: Path | None = None) -> list[str]:
    """Combine shared remotes.json entries and ~/.ssh/config hosts as /ssh: suggestions."""
    seen: set[str] = set()
    out: list[str] = []
    for entry in load_shared_remotes(path):
        s = format_shared_remote_as_tramp(entry)
        if s not in seen:
            seen.add(s)
            out.append(s)
    ssh_cfg = Path.home() / ".ssh" / "config"
    if ssh_cfg.is_file():
        try:
            for line in ssh_cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
                t = line.strip()
                if t.lower().startswith("host "):
                    for tok in t[5:].split():
                        if "*" in tok or "?" in tok or tok.startswith("!"):
                            continue
                        s = f"/ssh:{tok}:."
                        if s not in seen:
                            seen.add(s)
                            out.append(s)
        except OSError:
            pass
    return out


def upsert_shared_remote_from_tramp(
    spec: TrampSpec, name: str = "", path: Path | None = None
) -> Path:
    """Insert or update a TrampSpec host in ~/.config/agyapps/remotes.json."""
    import json
    import os
    from pathlib import PurePosixPath

    target = path or shared_remotes_path()
    data: dict = {"version": 1, "remotes": [], "vpns": []}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ValueError(f"Refusing to overwrite corrupt remotes file {target}: {exc}") from exc
        if isinstance(loaded, dict):
            data.update(loaded)

    remotes = [r for r in data.get("remotes", []) if isinstance(r, dict)]
    entry_name = (name or (f"{spec.user}@{spec.host}" if spec.user else spec.host)).strip()
    matched = None
    for r in remotes:
        if r.get("name") == entry_name or (r.get("host") == spec.host and r.get("user", "") == spec.user):
            matched = r
            break
    if matched is None:
        matched = {"protocol": "sshfs"}
        remotes.append(matched)
    matched.pop("password", None)
    matched.update(
        {
            "name": entry_name,
            "protocol": matched.get("protocol", "sshfs"),
            "host": spec.host,
            "user": spec.user or matched.get("user", ""),
            "port": int(spec.port or matched.get("port") or 22),
            "remote_path": str(PurePosixPath(spec.remote_path).parent) if "/" in spec.remote_path else ".",
        }
    )
    data["remotes"] = remotes
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    if os.name != "nt":
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, target)
    return target
