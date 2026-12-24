"""Collaboration dialogs, relay setup, and session-join mixin for MainWindow."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
import re

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
)

from collab_client import CollabClient
from theme_manager import fit_dialog_to_screen


def is_latex_project_dir(path: Path | None) -> bool:
    """Return True if *path* is a LaTeX file or inside a folder with .tex/.bib/figures/.agemacs.json."""
    if path is None:
        return False
    p = Path(path)
    if p.suffix.lower() in (".tex", ".ltx"):
        return True
    d = p.parent if p.is_file() or not p.exists() else p
    if not d.is_dir():
        return False
    if (d / ".agemacs.json").is_file() or (d / "figures").is_dir():
        return True
    return any(d.glob("*.tex")) or any(d.glob("*.bib"))


_TEX_REF_RE = re.compile(
    r"\\(?:includegraphics|includesvg|input|include|bibliography|addbibresource)\*?(?:\[[^\]]*\])?\{([^}]+)\}"
)


def find_external_latex_refs(project_root: Path | str) -> list[tuple[Path, str, Path]]:
    """Return `[(tex_file, raw_ref, resolved_path)]` for LaTeX refs resolving outside *project_root*."""
    root = Path(project_root).resolve()
    external: list[tuple[Path, str, Path]] = []
    skip = {".git", ".venv", "venv", ".build", ".agemacs_snapshots", "__pycache__", "node_modules"}
    for tex_file in root.rglob("*.tex"):
        if any(part in skip for part in tex_file.parts):
            continue
        try:
            text = tex_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in _TEX_REF_RE.finditer(text):
            for raw in m.group(1).split(","):
                ref = raw.strip()
                if not ref or ref.startswith("http://") or ref.startswith("https://"):
                    continue
                cand = (tex_file.parent / ref).resolve()
                try:
                    cand.relative_to(root)
                except ValueError:
                    external.append((tex_file, ref, cand))
    return external


def copy_external_refs_into_project(
    project_root: Path | str,
    refs: list[tuple[Path, str, Path]],
) -> int:
    """Copy existing external files into *project_root* (`figures/` for images) and update `.tex` paths."""
    import shutil

    root = Path(project_root).resolve()
    copied = 0
    for tex_file, raw_ref, src in refs:
        actual_src = src
        if not actual_src.exists() and not actual_src.suffix:
            for ext in (".png", ".pdf", ".jpg", ".jpeg", ".eps", ".svg", ".tex", ".bib"):
                cand = Path(str(actual_src) + ext)
                if cand.exists():
                    actual_src = cand
                    break
        if not actual_src.is_file():
            continue
        is_img = actual_src.suffix.lower() in {".png", ".jpg", ".jpeg", ".pdf", ".eps", ".svg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
        dest_dir = (root / "figures") if is_img else root
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / actual_src.name
        idx = 2
        while dest.exists() and dest.resolve() != actual_src.resolve():
            dest = dest_dir / f"{actual_src.stem}_{idx}{actual_src.suffix}"
            idx += 1
        shutil.copy2(actual_src, dest)
        new_rel = dest.resolve().relative_to(tex_file.parent.resolve()).as_posix()
        try:
            txt = tex_file.read_text(encoding="utf-8", errors="replace")
            if raw_ref in txt:
                tex_file.write_text(txt.replace(raw_ref, new_rel), encoding="utf-8")
        except OSError:
            pass
        copied += 1
    return copied


class CollabDialogsMixin:
    """Provides collaboration info, cloud relay setup, share/join, and LAN server dialogs."""

    def show_collab_info_dialog(self) -> None:
        connected = self.collab.is_connected()
        if not connected:
            self.collab_quick_connect()
            return
        host_port = getattr(self, "_last_collab_host", "127.0.0.1:8765")
        if self.collab.is_ws_target(host_port):
            share_text = host_port
            info_lines = [
                "Status: Connected (Cloud WebSocket)",
                f"Invite URL: {host_port}",
                f"Room: {self.collab.room}",
                f"Your name: {self.collab.username}",
            ]
        else:
            lan_ip = self._detect_lan_ip()
            port = getattr(self, "_collab_port", 8765)
            share_host = f"{lan_ip}:{port}" if lan_ip and host_port.startswith(("127.0.0.1", "localhost")) else host_port
            info_lines = [
                "Status: Connected",
                f"Server (host:port): {host_port}",
                f"Room: {self.collab.room}",
                f"Your name: {self.collab.username}",
            ]
            if lan_ip:
                info_lines.append(f"Your LAN IP: {lan_ip}:{port}")
            share_text = f"{share_host}/{self.collab.room}"
        box = QMessageBox(self)
        box.setWindowTitle("Collab Connection Info")
        box.setText("\n".join(info_lines))
        copy_btn = box.addButton("Copy Share Info", QMessageBox.ButtonRole.ActionRole)
        disc_btn = box.addButton("Disconnect", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() is copy_btn:
            QApplication.clipboard().setText(share_text)
            self.statusBar().showMessage("Copied collab share info to clipboard", 3000)
        elif box.clickedButton() is disc_btn:
            self.collab.disconnect_room()

    def _relay_dir(self) -> Path | None:
        """Folder holding the Cloudflare Worker (worker.js + wrangler.toml), if shipped."""
        roots = [Path(__file__).resolve().parent]
        if getattr(sys, "_MEIPASS", None):
            roots.insert(0, Path(sys._MEIPASS))
        for root in roots:
            cand = root / "relay"
            if (cand / "wrangler.toml").is_file() and (cand / "worker.js").is_file():
                return cand
        return None

    def _relay_setup_command(self, relay_dir: Path | None) -> str:
        """Shell command that deploys the relay with wrangler on this OS."""
        where = str(relay_dir) if relay_dir else "<agemacs folder>/relay"
        if sys.platform == "win32":
            return (
                f'where npx >nul 2>nul && cd /d "{where}" && npx --yes wrangler login && npx --yes wrangler deploy '
                "|| echo Setup did not finish. Node.js is required: winget install OpenJS.NodeJS.LTS, then reopen agemacs."
            )
        return (
            "command -v npx >/dev/null || { echo 'Node.js is required: install it first (see the setup dialog).'; false; } && "
            f'cd "{where}" && npx --yes wrangler login && npx --yes wrangler deploy'
        )

    def _probe_relay_url(self, raw_url: str) -> tuple[bool, str]:
        """Ping a Cloudflare Worker relay URL and return (reachable, status_detail)."""
        cleaned = CollabClient.normalize_target(raw_url.strip().rstrip("/"))
        if not cleaned:
            return False, "Enter a relay URL first."
        if cleaned.lower().startswith("wss://"):
            http_url = "https://" + cleaned[6:]
        elif cleaned.lower().startswith("ws://"):
            http_url = "http://" + cleaned[5:]
        elif cleaned.lower().startswith(("http://", "https://")):
            http_url = cleaned
        else:
            http_url = "https://" + cleaned
        import urllib.request
        try:
            with urllib.request.urlopen(http_url, timeout=4) as resp:
                body = resp.read(160).decode("utf-8", errors="replace").strip()
                return (resp.status == 200), (body or f"HTTP {resp.status}")
        except Exception as exc:
            return False, str(exc)

    def collab_set_relay_url(self) -> None:
        """Explain the one-time Cloudflare relay setup for this OS and store/test the relay URL."""
        relay_dir = self._relay_dir()
        here = str(relay_dir) if relay_dir else "<agemacs folder>/relay"
        cur_key = "win32" if sys.platform == "win32" else ("darwin" if sys.platform == "darwin" else "linux")
        if cur_key == "win32":
            here_win = here.replace("/", "\\")
            os_label = "Windows"
            os_html = (
                "<ol>"
                "<li>Install Node.js (LTS): <code>winget install OpenJS.NodeJS.LTS</code> in PowerShell "
                "(or nodejs.org), then restart agemacs.</li>"
                f"<li>Run in PowerShell:<br><code>cd \"{here_win}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )
        elif cur_key == "darwin":
            os_label = "macOS"
            os_html = (
                "<ol>"
                "<li>Install Node.js (LTS): <code>brew install node</code> (or nodejs.org).</li>"
                f"<li>Run in Terminal:<br><code>cd \"{here}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )
        else:
            os_label = "Linux"
            os_html = (
                "<ol>"
                "<li>Install Node.js (Fedora: <code>sudo dnf install nodejs</code>, "
                "Debian/Ubuntu: <code>sudo apt install nodejs npm</code>, or LTS from nodejs.org).</li>"
                f"<li>Run in Terminal (<code>F12</code>):<br><code>cd \"{here}\"</code><br>"
                "<code>npx wrangler login</code><br><code>npx wrangler deploy</code></li>"
                "</ol>"
            )

        missing = (
            ""
            if relay_dir
            else "<p><b>Note:</b> the <code>relay</code> folder was not found next to this agemacs installation. "
            "Run the commands inside the <code>relay/</code> folder from the agemacs repository.</p>"
        )
        html = (
            "<p>Share over the internet 24/7 using <b>your own</b> free Cloudflare Worker relay "
            "(one-time setup, $0/month; collaborators only need the invite link).</p>"
            + missing
            + f"<h4>Setup on {os_label}</h4>"
            + os_html
            + "<p>Paste the printed <code>workers.dev</code> URL below, click <b>Test Relay</b>, and Save. "
            "Leave empty to share on same Wi-Fi / LAN only.</p>"
        )

        dlg = QDialog(self)
        dlg.setWindowTitle("Cloud Sharing Setup")
        lay = QVBoxLayout(dlg)
        info = QTextBrowser(dlg)
        info.setOpenExternalLinks(True)
        info.setHtml(html)
        lay.addWidget(info, 1)

        btn_row = QHBoxLayout()
        run_btn = QPushButton("Run Setup in Terminal", dlg)
        run_btn.setToolTip("Runs wrangler login + deploy for this OS")
        run_btn.setEnabled(relay_dir is not None)
        copy_btn = QPushButton("Copy Commands", dlg)
        cf_btn = QPushButton("Cloudflare Sign-up", dlg)
        node_btn = QPushButton("Node.js Download", dlg)
        for b in (run_btn, copy_btn, cf_btn, node_btn):
            btn_row.addWidget(b)
        lay.addLayout(btn_row)

        lay.addWidget(QLabel("Relay URL (wss://... or https://...workers.dev):", dlg))
        url_row = QHBoxLayout()
        url_edit = QLineEdit(getattr(self, "_collab_relay_url", ""), dlg)
        url_edit.setPlaceholderText("wss://agemacs-collab.your-subdomain.workers.dev")
        test_btn = QPushButton("Test Relay", dlg)
        url_row.addWidget(url_edit, 1)
        url_row.addWidget(test_btn)
        lay.addLayout(url_row)

        test_lbl = QLabel("", dlg)
        test_lbl.setWordWrap(True)
        lay.addWidget(test_lbl)

        def _on_test() -> None:
            ok, detail = self._probe_relay_url(url_edit.text())
            if ok:
                test_lbl.setStyleSheet("color: #2ea043; font-weight: bold;")
                test_lbl.setText(f"Relay reachable: {detail}")
            else:
                test_lbl.setStyleSheet("color: #f85149;")
                test_lbl.setText(f"Could not reach relay: {detail}")

        test_btn.clicked.connect(_on_test)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel, dlg)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        cmd = self._relay_setup_command(relay_dir)
        run_btn.clicked.connect(lambda: self._run_in_terminal_or_open(cmd))
        copy_btn.clicked.connect(
            lambda: (QApplication.clipboard().setText(cmd), self.statusBar().showMessage("Relay setup commands copied", 3000))
        )
        cf_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://dash.cloudflare.com/sign-up")))
        node_btn.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://nodejs.org/en/download")))

        fit_dialog_to_screen(dlg, 560, 440)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cleaned = CollabClient.normalize_target(url_edit.text().strip().rstrip("/"))
        if cleaned.lower().startswith("https://"):
            cleaned = "wss://" + cleaned[8:]
        elif cleaned.lower().startswith("http://"):
            cleaned = "ws://" + cleaned[7:]
        self._collab_relay_url = cleaned
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_relay_url"] = cleaned
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass
        self._sync_collab_menu_state()
        self.statusBar().showMessage(
            f"Cloud relay set to {cleaned}" if cleaned else "Cleared cloud relay (using same Wi-Fi / LAN mode)",
            3500,
        )

    def _connect_collab_with(self, host_port: str, room: str, user: str, token: str = "") -> None:
        from collab_credentials import load_collab_token, parse_invite_credentials, save_collab_token

        clean_host, url_tok = parse_invite_credentials(host_port)
        proj_id = room.split("/", 1)[0] if "/" in room else ""
        resolved_tok = (
            (token or "").strip()
            or url_tok
            or load_collab_token(clean_host, scope=room)
            or (load_collab_token(clean_host, scope=proj_id) if proj_id else "")
        )
        if (token or "").strip() or url_tok:
            save_collab_token(clean_host, resolved_tok, scope=room)
            if proj_id:
                save_collab_token(clean_host, resolved_tok, scope=proj_id)
        self._save_collab_base()  # the room we leave: remember what it held
        self._collab_pending_edit = False
        self._collab_server_text = None
        self._collab_editor = self.editor
        self._collab_doc = self.editor.document()
        self._save_collab_prefs(clean_host, room, user, has_token=bool(resolved_tok))
        # What the room is known to hold; a join that brings different text is resolved explicitly.
        self._collab_shared = self.editor.toPlainText()
        self.collab.connect_to_target(clean_host, room, user, self.editor.toPlainText(), token=resolved_tok)

    def _collab_user(self, default: str = "user") -> str:
        return getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or default

    def _ensure_lan_server(self, port: int) -> bool:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            return True
        srv_script = Path(__file__).resolve().parent / "collab_server.py"
        if not srv_script.is_file():
            QMessageBox.warning(self, "Collab Error", f"Server script not found:\n{srv_script}")
            return False
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._collab_proc = subprocess.Popen(
            [sys.executable, str(srv_script), "--host", "0.0.0.0", "--port", str(port)], **kwargs
        )
        self._collab_port = port
        self._sync_collab_menu_state()
        return True

    def _ask_share_project(self) -> bool | None:
        """True = share the folder, False = only this document, None = cancel."""
        if self.current_file is None:
            return False
        from collab_project import find_project_root, scan_project
        root = find_project_root(self.current_file) or self.current_file.parent
        files = scan_project(root)
        others = [r for r in files if (root / r) != self.current_file]
        if not others:
            return False
        size_mb = sum((root / r).stat().st_size for r in files if (root / r).exists()) / 1e6
        preview = ", ".join(others[:6]) + (f", ... (+{len(others) - 6} more)" if len(others) > 6 else "")
        box = QMessageBox(self)
        box.setWindowTitle("Share Project Folder?")
        box.setText(
            f"Share the whole folder '{root.name}' so collaborators can compile?\n\n"
            f"{len(files)} files, {size_mb:.1f} MB: {preview}\n\n"
            "Figures, .bib, styles and other sources are kept in sync both ways. "
            "Build files (.aux, .log, compiled PDF, ...) are not shared."
        )
        proj_btn = box.addButton("Share Folder", QMessageBox.ButtonRole.AcceptRole)
        doc_btn = box.addButton("Only This Document", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(proj_btn)
        box.exec()
        if box.clickedButton() is proj_btn:
            return True
        if box.clickedButton() is doc_btn:
            return False
        return None

    def _start_project_share(self, server_for_sync: str, invite_base: str, user: str) -> tuple[str, str]:
        """Start project sync for the current file's folder. Returns (room, invite)."""
        from collab_project import find_project_root, load_state, new_project_id
        root = find_project_root(self.current_file) or self.current_file.parent
        state = load_state(root)
        project_id = state.get("project") or new_project_id(root)
        rel = self.current_file.relative_to(root).as_posix()
        self._collab_project = {"root": root, "id": project_id, "server": server_for_sync}
        self.project_sync.live_paths = {rel}
        self._collab_followed_rel = rel
        from collab_credentials import load_collab_token

        tok = load_collab_token(server_for_sync, scope=project_id) or load_collab_token(server_for_sync)
        self.project_sync.start(server_for_sync, project_id, root, user, token=tok)
        room = f"{project_id}/{rel}"
        return room, f"{invite_base.rstrip('/')}/{project_id}/{rel}"

    def collab_one_click_share(self) -> None:
        """Start a collab session and copy a single invite URL/code."""
        from PyQt6.QtCore import QSettings

        user = self._collab_user("host")
        relay = CollabClient.normalize_target(getattr(self, "_collab_relay_url", "").strip().rstrip("/"))
        lan_port = getattr(self, "_collab_port", 8765)
        if not relay:
            box = QMessageBox(self)
            box.setWindowTitle("Share Document")
            box.setText(
                "No cloud relay is configured yet.\n\n"
                "Internet sharing uses your own free Cloudflare relay (one-time setup, a few minutes).\n"
                "Without it, sharing only works with people on the same Wi-Fi / LAN."
            )
            setup_btn = box.addButton("Set Up Cloud Relay...", QMessageBox.ButtonRole.AcceptRole)
            lan_btn = box.addButton("Share on LAN Only", QMessageBox.ButtonRole.ActionRole)
            box.addButton(QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is setup_btn:
                self.collab_set_relay_url()
                if getattr(self, "_collab_relay_url", "").strip():
                    self.collab_one_click_share()
                return
            if box.clickedButton() is not lan_btn:
                return
            if not self._ensure_lan_server(lan_port):
                return

        settings = QSettings("AgyEditor", "agemacs")
        auto_latex = bool(settings.value("collab/auto_share_latex_project", True, type=bool))
        true_one_click = bool(relay and auto_latex and is_latex_project_dir(getattr(self, "current_file", None)))
        if true_one_click:
            share_project = True
        else:
            share_project = self._ask_share_project()
            if share_project is None:
                return
        if share_project and is_latex_project_dir(getattr(self, "current_file", None)):
            from collab_project import find_project_root

            chk_root = find_project_root(self.current_file) or self.current_file.parent
            ext_refs = find_external_latex_refs(chk_root)
            if ext_refs:
                preview_lines = "\n".join(f"• {r[1]} (in {r[0].name})" for r in ext_refs[:8])
                if len(ext_refs) > 8:
                    preview_lines += f"\n... and {len(ext_refs) - 8} more"
                warn = QMessageBox(self)
                warn.setIcon(QMessageBox.Icon.Warning)
                warn.setWindowTitle("External Files Referenced")
                warn.setText(
                    "This LaTeX project references files outside the shared folder.\n"
                    "Collaborators will not be able to compile unless they are inside the project:\n\n"
                    f"{preview_lines}"
                )
                btn_copy = warn.addButton("Copy into Project && Update Paths", QMessageBox.ButtonRole.AcceptRole)
                btn_anyway = warn.addButton("Share Anyway", QMessageBox.ButtonRole.ActionRole)
                warn.addButton(QMessageBox.StandardButton.Cancel)
                warn.exec()
                clicked = warn.clickedButton()
                if clicked is btn_copy:
                    n_copied = copy_external_refs_into_project(chk_root, ext_refs)
                    if self.current_file and self.current_file.exists():
                        self.editor.setPlainText(self.current_file.read_text(encoding="utf-8", errors="replace"))
                    self.statusBar().showMessage(f"Copied {n_copied} external file(s) into project", 4000)
                elif clicked is not btn_anyway:
                    return
        self.project_sync.stop()
        self._collab_project = None
        lan_ip = self._detect_lan_ip() or "127.0.0.1"
        if relay:
            invite_base, sync_server, doc_target = relay, relay, None
        else:
            invite_base, sync_server = f"{lan_ip}:{lan_port}", f"127.0.0.1:{lan_port}"
            doc_target = f"127.0.0.1:{lan_port}"
        if share_project:
            room, invite = self._start_project_share(sync_server, invite_base, user)
            self.collab.path = room.split("/", 1)[1]
            try:
                from collab_project import load_state, save_state

                proj_root = self._collab_project["root"]
                st = load_state(proj_root)
                st["mode"] = str(settings.value("collab/default_mode", "live", type=str) or "live")
                st["owner"] = user
                st["user"] = user
                st["server"] = sync_server
                save_state(proj_root, st)
            except Exception:
                pass
            known = (
                self._load_known_shared_projects()
                if hasattr(self, "_load_known_shared_projects")
                else list(getattr(self, "_known_shared_projects", []))
            )
            r_str = str(proj_root)
            if r_str not in known:
                known.append(r_str)
            self._known_shared_projects = known
            if hasattr(self, "_save_known_shared_projects"):
                self._save_known_shared_projects(known)
            if hasattr(self, "save_preferences"):
                self.save_preferences()
            from collab_credentials import load_collab_token, save_collab_token

            proj_id = self._collab_project.get("id", "")
            srv_tok = load_collab_token(sync_server, scope=proj_id) or load_collab_token(sync_server)
            if srv_tok and proj_id:
                save_collab_token(sync_server, srv_tok, scope=proj_id)
        else:
            room = (self.current_file.name if self.current_file else "paper").replace("/", "_")
            invite = f"{invite_base}/{room}"
            self.collab.path = room
        if relay:
            self._connect_collab_with(invite, room, user)
        else:
            from collab_credentials import load_collab_token

            lan_tok = load_collab_token(doc_target, scope=room)
            self.collab.connect_to_room("127.0.0.1", lan_port, room, user, self.editor.toPlainText(), token=lan_tok)
            self._save_collab_prefs(doc_target, room, user, has_token=bool(lan_tok))
        self._active_collab_invite = invite
        self._sync_collab_menu_state()
        QApplication.clipboard().setText(invite)
        if true_one_click:
            self.statusBar().showMessage(f"1-Click Shared LaTeX project! Invite copied: {invite}", 6000)
            return
        self.statusBar().showMessage(f"Sharing live! Invite copied: {invite}", 5000)
        where = "your 24/7 Cloud Relay" if relay else "this Wi-Fi / LAN only (open TCP port 8765 in your firewall)"
        what = "the project folder and this document" if share_project else "this document"
        QMessageBox.information(
            self,
            "Sharing Live",
            f"Sharing {what} through {where}.\nInvite copied to your clipboard:\n\n  {invite}\n\n"
            "Send it to your collaborator: they paste it into Tools -> Join Shared Session...",
        )

    def open_collab_settings_dialog(self) -> QDialog:
        """Open a non-modal dialog for backstage collaboration settings."""
        from PyQt6.QtCore import QSettings
        from PyQt6.QtWidgets import QCheckBox, QComboBox

        settings = QSettings("AgyEditor", "agemacs")
        dlg = QDialog(self)
        dlg.setWindowTitle("Collaboration Settings")
        dlg.setModal(False)
        lay = QVBoxLayout(dlg)

        lay.addWidget(QLabel("Cloud Relay URL (wss://...):", dlg))
        cur_relay = str(getattr(self, "_collab_relay_url", "") or "")
        ed_relay = QLineEdit(cur_relay, dlg)
        ed_relay.setPlaceholderText("wss://agemacs-collab.your-subdomain.workers.dev")
        lay.addWidget(ed_relay)

        from collab_credentials import load_collab_token, save_collab_token

        lay.addWidget(QLabel("Relay Auth Token / Credential (optional):", dlg))
        ed_token = QLineEdit(load_collab_token(cur_relay), dlg)
        ed_token.setEchoMode(QLineEdit.EchoMode.Password)
        ed_token.setPlaceholderText("Bearer token if relay enforces RELAY_TOKEN")
        lay.addWidget(ed_token)
        chk_show_tok = QCheckBox("Show token", dlg)
        chk_show_tok.toggled.connect(
            lambda on: ed_token.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password)
        )
        lay.addWidget(chk_show_tok)

        chk_auto_latex = QCheckBox("1-Click Share: auto-share LaTeX project folders without prompting", dlg)
        chk_auto_latex.setChecked(bool(settings.value("collab/auto_share_latex_project", True, type=bool)))
        lay.addWidget(chk_auto_latex)

        lay.addWidget(QLabel("Default Collaboration Mode:", dlg))
        cmb_mode = QComboBox(dlg)
        cmb_mode.addItem("Live Co-Editing (Real-time OT)", "live")
        cmb_mode.addItem("Reviewed / Push-Request Mode (Owner Approves)", "review")
        cur_mode = str(settings.value("collab/default_mode", "live", type=str) or "live")
        idx = cmb_mode.findData(cur_mode)
        if idx >= 0:
            cmb_mode.setCurrentIndex(idx)
        lay.addWidget(cmb_mode)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close, dlg)

        def _save() -> None:
            relay_val = CollabClient.normalize_target(ed_relay.text().strip().rstrip("/"))
            self._collab_relay_url = relay_val
            settings.setValue("collab/relay_url", relay_val)
            save_collab_token(relay_val, ed_token.text().strip())
            if hasattr(self, "_save_pref"):
                self._save_pref("collab_relay_url", relay_val)
            settings.setValue("collab/auto_share_latex_project", bool(chk_auto_latex.isChecked()))
            mode_val = str(cmb_mode.currentData() or "live")
            settings.setValue("collab/default_mode", mode_val)
            proj = getattr(self, "_collab_project", None)
            if proj and proj.get("root"):
                try:
                    from collab_project import load_state, save_state

                    st = load_state(proj["root"])
                    st["mode"] = mode_val
                    save_state(proj["root"], st)
                except Exception:
                    pass
            self.statusBar().showMessage("Saved collaboration settings", 3000)

        buttons.accepted.connect(_save)
        buttons.rejected.connect(dlg.close)
        lay.addWidget(buttons)
        fit_dialog_to_screen(dlg, 460, 220)
        self._collab_settings_dlg = dlg
        dlg.show()
        return dlg

    def collab_one_click_join(self) -> None:
        """Join a shared document or project using a single invite URL/code and display name."""
        clip = (QApplication.clipboard().text() or "").strip()
        clip_norm = CollabClient.normalize_target(clip)
        is_clip_invite = " " not in clip and (CollabClient.is_ws_target(clip_norm) or (":" in clip and "/" in clip))
        info = self._shared_info_for_path(self.current_file) if hasattr(self, "_shared_info_for_path") else None
        if info and info.get("server") and info.get("room"):
            from collab_credentials import normalize_server_origin

            origin = normalize_server_origin(info["server"]) or info["server"].rstrip("/")
            _saved_invite = f"{origin}/{info['room'].lstrip('/')}"
        else:
            last_host = getattr(self, "_last_collab_host", "")
            last_room = getattr(self, "_last_collab_room", "")
            if CollabClient.is_ws_target(CollabClient.normalize_target(last_host)):
                from urllib.parse import urlparse
                _p = urlparse(CollabClient.normalize_target(last_host))
                if not _p.path.strip("/") and last_room:
                    _saved_invite = f"{last_host.rstrip('/')}/{last_room.lstrip('/')}"
                else:
                    _saved_invite = last_host
            else:
                _saved_invite = f"{last_host}/{last_room}".strip("/")
        default_invite = clip if is_clip_invite else _saved_invite
        dlg = QDialog(self)
        dlg.setWindowTitle("Join Shared Session")
        lay = QVBoxLayout(dlg)
        lay.addWidget(QLabel("Invite URL or Code (wss://... or host:port/room):", dlg))
        inv_edit = QLineEdit(default_invite, dlg)
        inv_edit.setPlaceholderText("wss://agemacs-collab.your-subdomain.workers.dev/paper-1a2b3c/main.tex")
        lay.addWidget(inv_edit)
        lay.addWidget(QLabel("Your Display Name:", dlg))
        name_edit = QLineEdit(self._collab_user("guest"), dlg)
        lay.addWidget(name_edit)
        from collab_credentials import (
            extract_invite_scopes,
            load_collab_token_for_target,
            parse_invite_credentials,
        )

        _clean_def, _def_tok = parse_invite_credentials(default_invite)
        _def_origin, _def_room, _def_proj = extract_invite_scopes(default_invite)
        _init_tok = _def_tok or load_collab_token_for_target(
            _def_origin or _clean_def, room=_def_room, project_id=_def_proj
        )
        lay.addWidget(QLabel("Access Token / Password (optional):", dlg))
        tok_edit = QLineEdit(_init_tok, dlg)
        tok_edit.setEchoMode(QLineEdit.EchoMode.Password)
        tok_edit.setPlaceholderText("Saved automatically when provided")
        lay.addWidget(tok_edit)

        def _on_invite_changed(txt: str) -> None:
            if tok_edit.isModified():
                return
            _c, _ut = parse_invite_credentials(txt)
            if _ut:
                tok_edit.setText(_ut)
                return
            _orig, _rm, _pj = extract_invite_scopes(txt)
            _saved_t = load_collab_token_for_target(_orig or _c, room=_rm, project_id=_pj)
            if _saved_t:
                tok_edit.setText(_saved_t)

        inv_edit.textChanged.connect(_on_invite_changed)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, dlg)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Join")
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        fit_dialog_to_screen(dlg, 460, 230)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        invite = inv_edit.text().strip()
        if not invite:
            return
        chosen_name = name_edit.text().strip() or self._collab_user("guest")
        self.join_invite(invite, user=chosen_name, token=tok_edit.text().strip())

    def join_invite(self, raw: str, user: str | None = None, token: str | None = None) -> None:
        from urllib.parse import unquote, urlparse
        from collab_credentials import load_collab_token, parse_invite_credentials, save_collab_token

        user = user.strip() if user and user.strip() else self._collab_user("guest")
        self._last_collab_user = user
        clean_raw, url_token = parse_invite_credentials(raw)
        raw = CollabClient.normalize_target(clean_raw)
        self._active_collab_invite = raw
        if CollabClient.is_ws_target(raw):
            parsed = urlparse(raw)
            room = unquote(parsed.path.strip("/"))
            server = f"{parsed.scheme}://{parsed.netloc}"
            if raw.lower().startswith("https://"):
                server = "wss://" + parsed.netloc
            elif raw.lower().startswith("http://"):
                server = "ws://" + parsed.netloc
        else:
            server, _, room = raw.partition("/")
        room = room or (self.current_file.name if self.current_file else "paper")
        eff_token = (token or "").strip() or url_token or load_collab_token(server, scope=room)
        if eff_token:
            save_collab_token(server, eff_token, scope=room)
            if not load_collab_token(server):
                save_collab_token(server, eff_token)
        self.project_sync.stop()
        self._collab_project = None
        if "/" in room and not room.endswith("/.project"):
            project_id, rel = room.split("/", 1)
            if eff_token:
                save_collab_token(server, eff_token, scope=project_id)
            root = self._choose_project_folder(project_id)
            if root is None:
                return
            self._collab_project = {"root": root, "id": project_id, "server": server}
            self._pending_project_open = {"root": root, "rel": rel, "server": server, "room": room, "user": user, "token": eff_token}
            self._last_collab_host = server
            self._last_collab_room = room
            self._last_collab_user = user
            known = self._load_known_shared_projects() if hasattr(self, "_load_known_shared_projects") else list(getattr(self, "_known_shared_projects", []))
            r_str = str(root)
            if r_str not in known:
                known.append(r_str)
                self._known_shared_projects = known
            if hasattr(self, "_save_known_shared_projects"):
                self._save_known_shared_projects(known)
            if hasattr(self, "_sync_shared_projects_with_relay"):
                self._sync_shared_projects_with_relay(
                    server,
                    user,
                    entry={"project_id": project_id, "title": project_id, "invite_url": raw, "role": "member"},
                    token=eff_token,
                )
            if hasattr(self, "save_preferences"):
                self.save_preferences()
            self.project_sync.live_paths = {rel}
            self.project_sync.start(server, project_id, root, user, token=eff_token)
            self.statusBar().showMessage(f"Collab: downloading project '{project_id}'...", 5000)
            QTimer.singleShot(20000, self._open_pending_project_doc)
            return
        self.collab.path = room
        if CollabClient.is_ws_target(server):
            self._connect_collab_with(f"{server}/{room}", room.split("/")[-1], user, token=eff_token)
        else:
            self._connect_collab_with(server.strip(), room.strip() or "paper", user, token=eff_token)

    def _choose_project_folder(self, project_id: str) -> Path | None:
        from collab_project import load_state
        default = Path.home() / "agemacs-shared" / project_id
        box = QMessageBox(self)
        box.setWindowTitle("Join Shared Project")
        box.setText(
            f"This invite shares a whole project folder.\n\nFiles will be kept in sync in:\n  {default}\n\n"
            "You can compile there as usual; your changes are sent back to the others."
        )
        ok_btn = box.addButton("Use This Folder", QMessageBox.ButtonRole.AcceptRole)
        other_btn = box.addButton("Choose Folder...", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is ok_btn:
            root = default
        elif box.clickedButton() is other_btn:
            picked = QFileDialog.getExistingDirectory(self, "Folder for the shared project", str(Path.home()))
            if not picked:
                return None
            root = Path(picked)
            st = load_state(root)
            if any(root.iterdir()) and st.get("project") != project_id:
                root = root / project_id
        else:
            return None
        try:
            root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Collab Error", f"Cannot create {root}:\n{exc}")
            return None
        return root

    def _open_pending_project_doc(self) -> None:
        pend = getattr(self, "_pending_project_open", None)
        if not pend:
            return
        self._pending_project_open = None
        from collab_project import safe_local_path
        path = safe_local_path(pend["root"], pend["rel"])
        if path is None:
            return
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("", encoding="utf-8")
        self._collab_followed_rel = pend["rel"]
        self.open_file(str(path))
        self.collab.path = pend["rel"]
        server = pend["server"]
        tok = pend.get("token", "")
        if CollabClient.is_ws_target(server):
            self._connect_collab_with(f"{server}/{pend['room']}", pend["room"], pend["user"], token=tok)
        else:
            self._connect_collab_with(server, pend["room"], pend["user"], token=tok)

    def collab_quick_connect(self) -> None:
        """One-click connect using remembered shared doc/project or saved collab address/room."""
        if hasattr(self, "_shared_info_for_path") and self._shared_info_for_path(self.current_file) is not None:
            self.collab_join_current_shared()
            return
        host_port = getattr(self, "_last_collab_host", "")
        room = getattr(self, "_last_collab_room", "")
        user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "author"
        if host_port and room:
            self._connect_collab_with(host_port, room, user)
            return
        self.collab_connect_dialog()

    def _detect_lan_ip(self) -> str | None:
        """Return this machine's LAN IPv4 address, if any."""
        try:
            import socket
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect(("8.8.8.8", 80))
                return sock.getsockname()[0]
        except Exception:
            return None

    def collab_host_server(self) -> None:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            lan_ip = self._detect_lan_ip()
            port = getattr(self, "_collab_port", 8765)
            lines = [f"Collab server is already running on port {port}."]
            if lan_ip:
                lines.append(f"Local LAN address: {lan_ip}:{port}")
            QMessageBox.information(self, "Collab Server Running", "\n".join(lines))
            return

        port, ok = QInputDialog.getInt(self, "Host Collab Server", "TCP Port:", 8765, 1024, 65535)
        if not ok:
            return
        srv_script = Path(__file__).resolve().parent / "collab_server.py"
        if not srv_script.is_file():
            QMessageBox.warning(self, "Collab Error", f"Server script not found:\n{srv_script}")
            return
        kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._collab_proc = subprocess.Popen(
            [sys.executable, str(srv_script), "--host", "0.0.0.0", "--port", str(port)],
            **kwargs,
        )
        self._collab_port = port
        lan_ip = self._detect_lan_ip()
        lines = [f"Collab server started on port {port}."]
        lines.append("\n(LAN only. For internet collaboration use Tools -> Set Cloud Relay URL.)")
        if lan_ip:
            lines.append(f"\nSame-Wi-Fi / LAN address:\n  {lan_ip}:{port}")
        lines.append(f"\nConnect yourself to 127.0.0.1:{port} now?")
        ans = QMessageBox.question(
            self,
            "Collab Server Started",
            "\n".join(lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        self.statusBar().showMessage(f"Collab server listening on port {port}", 4000)
        if ans == QMessageBox.StandardButton.Yes:
            self._last_collab_host = f"127.0.0.1:{port}"
            self.collab_connect_dialog()

    def collab_stop_server(self) -> None:
        proc = getattr(self, "_collab_proc", None)
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
            self._collab_proc = None
            self.statusBar().showMessage("Collab server stopped", 3000)
        else:
            self.statusBar().showMessage("No local collab server is running", 3000)
        self._sync_collab_menu_state()

    def collab_connect_dialog(self) -> None:
        default_host = getattr(self, "_last_collab_host", "127.0.0.1:8765") or "127.0.0.1:8765"
        host_port, ok1 = QInputDialog.getText(self, "Collab Host", "Server (host:port):", text=default_host)
        if not ok1 or not host_port.strip():
            return
        default_room = getattr(self, "_last_collab_room", "") or (self.current_file.name if self.current_file else "paper")
        room, ok2 = QInputDialog.getText(self, "Collab Room", "Room name:", text=default_room)
        if not ok2 or not room.strip():
            return
        default_user = getattr(self, "_last_collab_user", "") or os.environ.get("USER") or os.environ.get("USERNAME") or "author"
        user, ok3 = QInputDialog.getText(self, "Collab Name", "Your name:", text=default_user)
        if not ok3 or not user.strip():
            return
        self._connect_collab_with(host_port.strip(), room.strip(), user.strip())

    def _load_known_shared_projects(self) -> list:
        from PyQt6.QtCore import QSettings
        import json

        settings = QSettings("AgyEditor", "agemacs")
        raw = settings.value("shared_projects_json", "[]")
        try:
            data = json.loads(raw) if isinstance(raw, str) else list(raw or [])
        except Exception:
            data = []
        self._known_shared_projects = [str(x) for x in data if x]
        return list(self._known_shared_projects)

    def _save_known_shared_projects(self, projects=None) -> None:
        from PyQt6.QtCore import QSettings
        import json

        items = list(projects if projects is not None else getattr(self, "_known_shared_projects", []))
        deduped = list(dict.fromkeys(str(x) for x in items if x))
        self._known_shared_projects = deduped
        settings = QSettings("AgyEditor", "agemacs")
        settings.setValue("shared_projects_json", json.dumps(deduped))

    def _sync_shared_projects_with_relay(self, server: str, user: str, entry: dict | None = None, token: str = "") -> list[dict]:
        """Register/fetch user's shared projects from the Cloudflare relay /user-projects endpoint."""
        import json
        import urllib.parse
        import urllib.request
        from collab_credentials import load_collab_token

        if not server or not (server.startswith("wss://") or server.startswith("ws://") or server.startswith("https://") or server.startswith("http://")):
            return []
        http_base = server.replace("wss://", "https://", 1).replace("ws://", "http://", 1).rstrip("/")
        url = f"{http_base}/user-projects?user={urllib.parse.quote((user or 'author').strip())}"
        tok = (token or "").strip() or load_collab_token(server)
        hdrs: dict[str, str] = {}
        if tok:
            hdrs["Authorization"] = f"Bearer {tok}"
        try:
            if entry is not None:
                hdrs["Content-Type"] = "application/json"
                req = urllib.request.Request(
                    url,
                    data=json.dumps(entry).encode("utf-8"),
                    headers=hdrs,
                    method="POST",
                )
            else:
                req = urllib.request.Request(url, headers=hdrs, method="GET")
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
            projects = payload.get("projects", []) if isinstance(payload, dict) else []
            self._remote_shared_projects = projects
            return projects
        except Exception:
            return []
