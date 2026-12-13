"""Desktop keyring (secret-tool) and encrypted session backup (openssl) for agemacs."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def store_secret(service: str, account: str, secret: str) -> tuple[bool, str]:
    exe = shutil.which("secret-tool")
    if not exe:
        return False, "secret-tool not found. Install libsecret-tools (e.g. sudo apt install libsecret-tools)."
    proc = subprocess.run(
        [exe, "store", "--label", service, "service", service, "account", account],
        input=secret,
        text=True,
        capture_output=True,
    )
    return (proc.returncode == 0, "Stored" if proc.returncode == 0 else proc.stderr.strip())


def lookup_secret(service: str, account: str) -> tuple[bool, str]:
    exe = shutil.which("secret-tool")
    if not exe:
        return False, "secret-tool not found. Install libsecret-tools."
    proc = subprocess.run(
        [exe, "lookup", "service", service, "account", account],
        text=True,
        capture_output=True,
    )
    return (proc.returncode == 0, proc.stdout.strip() if proc.returncode == 0 else "Not found")


def export_encrypted_backup(json_bytes: bytes, passphrase: str, out_path: str | Path) -> None:
    out = Path(out_path)
    tmp = out.with_suffix(".tmp_plain.json")
    tmp.write_bytes(json_bytes)
    try:
        subprocess.run(
            ["openssl", "enc", "-aes-256-cbc", "-pbkdf2", "-salt", "-in", str(tmp), "-out", str(out), "-pass", f"pass:{passphrase}"],
            check=True,
            capture_output=True,
        )
    finally:
        tmp.unlink(missing_ok=True)


def import_encrypted_backup(in_path: str | Path, passphrase: str) -> bytes:
    proc = subprocess.run(
        ["openssl", "enc", "-d", "-aes-256-cbc", "-pbkdf2", "-in", str(in_path), "-pass", f"pass:{passphrase}"],
        check=True,
        capture_output=True,
    )
    return proc.stdout
