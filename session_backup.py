"""Desktop keyring (secret-tool) and encrypted session backup (openssl) for agemacs."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def store_secret(service: str, account: str, secret: str) -> tuple[bool, str]:
    exe = shutil.which("secret-tool")
    if not exe:
        return False, "secret-tool not found. Install libsecret-tools (e.g. sudo apt install libsecret-tools)."
    try:
        proc = subprocess.run(
            [exe, "store", "--label", service, "service", service, "account", account],
            input=secret,
            text=True,
            capture_output=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        return False, "Keyring timed out"
    return (proc.returncode == 0, "Stored" if proc.returncode == 0 else proc.stderr.strip())


def lookup_secret(service: str, account: str) -> tuple[bool, str]:
    exe = shutil.which("secret-tool")
    if not exe:
        return False, "secret-tool not found. Install libsecret-tools."
    try:
        proc = subprocess.run(
            [exe, "lookup", "service", service, "account", account],
            text=True,
            capture_output=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        return False, "Keyring timed out"
    return (proc.returncode == 0, proc.stdout.strip() if proc.returncode == 0 else "Not found")


def export_encrypted_backup(json_bytes: bytes, passphrase: str, out_path: str | Path) -> None:
    import os

    out = Path(out_path)
    env = os.environ.copy()
    env["AGEMACS_BACKUP_PASS"] = passphrase
    subprocess.run(
        ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-out", str(out), "-pass", "env:AGEMACS_BACKUP_PASS"],
        input=json_bytes,
        env=env,
        check=True,
        capture_output=True,
        timeout=30,
    )


def import_encrypted_backup(in_path: str | Path, passphrase: str) -> bytes:
    import os

    env = os.environ.copy()
    env["AGEMACS_BACKUP_PASS"] = passphrase
    proc = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", str(in_path), "-pass", "env:AGEMACS_BACKUP_PASS"],
        env=env,
        check=True,
        capture_output=True,
        timeout=30,
    )
    return proc.stdout
