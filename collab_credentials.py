"""Secure credential storage for agemacs collaboration (tokens & URL stripping)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

KEYRING_SERVICE = "agemacs-collab"


def default_credentials_path() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or (Path.home() / ".config"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return base / "agemacs" / "collab_credentials.json"


def normalize_server_origin(target: str) -> str:
    """Normalize a server or invite URL to its origin ('wss://host[:port]' or 'host:port')."""
    raw = (target or "").strip()
    if not raw:
        return ""
    low = raw.lower()
    if low.startswith(("ws://", "wss://", "http://", "https://")):
        parsed = urlparse(raw)
        scheme = parsed.scheme.lower()
        if scheme == "https":
            scheme = "wss"
        elif scheme == "http":
            scheme = "ws"
        netloc = parsed.netloc.lower()
        return f"{scheme}://{netloc}" if netloc else ""
    host = raw.split("/", 1)[0].strip().lower()
    return host


def parse_invite_credentials(raw: str) -> tuple[str, str]:
    """Extract (?token=...) from an invite URL/target and return (clean_url, token)."""
    text = (raw or "").strip()
    if not text or "?" not in text:
        return text, ""
    parsed = urlparse(text)
    if not parsed.query:
        return text, ""
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    token = ""
    kept: list[tuple[str, str]] = []
    for k, v in pairs:
        if k.lower() == "token" and not token:
            token = v.strip()
        else:
            kept.append((k, v))
    if not token:
        return text, ""
    clean = urlunparse(parsed._replace(query=urlencode(kept)))
    return clean, token


def extract_invite_scopes(raw: str) -> tuple[str, str, str]:
    """Strip ?token=... and return (server_origin, room, project_id)."""
    clean, _ = parse_invite_credentials(raw)
    text = (clean or "").strip()
    if not text:
        return "", "", ""
    origin = normalize_server_origin(text)
    low = text.lower()
    if low.startswith(("ws://", "wss://", "http://", "https://")):
        parsed = urlparse(text)
        room = parsed.path.strip("/")
    else:
        _, _, room = text.partition("/")
        room = room.strip("/")
    project_id = room.split("/", 1)[0] if "/" in room else ""
    return origin, room, project_id


def credential_key(server: str, scope: str = "") -> str:
    origin = normalize_server_origin(server)
    if not origin:
        return ""
    sc = (scope or "").strip().strip("/")
    return f"{origin}|{sc}" if sc else origin


def _read_store(path: Path) -> dict[str, str]:
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}
    except (OSError, json.JSONDecodeError):
        pass
    return {}


def _write_store(path: Path, data: dict[str, str]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".collab_creds_", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
            if os.name != "nt":
                os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, path)
            return True
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
    except OSError:
        return False


def save_collab_token(
    server: str,
    token: str,
    scope: str = "",
    *,
    store_path: Path | None = None,
    use_keyring: bool = True,
) -> bool:
    """Persist a collaboration token securely (keyring or 0600 JSON fallback)."""
    key = credential_key(server, scope)
    if not key:
        return False
    tok = (token or "").strip()
    path = store_path or default_credentials_path()
    if not tok:
        delete_collab_token(server, scope, store_path=store_path)
        return True
    if use_keyring and store_path is None:
        try:
            from session_backup import store_secret

            ok, _ = store_secret(KEYRING_SERVICE, key, tok)
            if ok:
                data = _read_store(path)
                if key in data:
                    data.pop(key, None)
                    _write_store(path, data)
                return True
        except Exception:
            pass
    data = _read_store(path)
    data[key] = tok
    return _write_store(path, data)


def load_collab_token(
    server: str,
    scope: str = "",
    *,
    store_path: Path | None = None,
    use_keyring: bool = True,
) -> str:
    """Load a collaboration token for (server, scope), falling back to server-level token."""
    keys: list[str] = []
    for sc in (scope, ""):
        k = credential_key(server, sc)
        if k and k not in keys:
            keys.append(k)
    if not keys:
        return ""
    path = store_path or default_credentials_path()
    data = _read_store(path)
    for k in keys:
        if use_keyring and store_path is None:
            try:
                from session_backup import lookup_secret

                ok, val = lookup_secret(KEYRING_SERVICE, k)
                if ok and val:
                    return val
            except Exception:
                pass
        if k in data and data[k]:
            return data[k]
    return ""


def load_collab_token_for_target(
    server: str,
    room: str = "",
    project_id: str = "",
    *,
    store_path: Path | None = None,
    use_keyring: bool = True,
) -> str:
    """Resolve a token checking room, then project_id, then server-level scope."""
    proj = (project_id or "").strip()
    if not proj and "/" in (room or ""):
        proj = room.split("/", 1)[0].strip()
    for sc in (room, proj, ""):
        if sc == "" and not (server or "").strip():
            continue
        tok = load_collab_token(
            server,
            scope=sc,
            store_path=store_path,
            use_keyring=use_keyring,
        )
        if tok:
            return tok
    return ""


def delete_collab_token(
    server: str,
    scope: str = "",
    *,
    store_path: Path | None = None,
) -> None:
    """Remove a stored collaboration token."""
    key = credential_key(server, scope)
    if not key:
        return
    path = store_path or default_credentials_path()
    data = _read_store(path)
    if key in data:
        data.pop(key, None)
        _write_store(path, data)
    if store_path is None:
        exe = shutil.which("secret-tool")
        if exe:
            try:
                subprocess.run(
                    [exe, "clear", "service", KEYRING_SERVICE, "account", key],
                    capture_output=True,
                    timeout=3,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
