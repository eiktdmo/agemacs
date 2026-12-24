"""Real-time collaboration runtime mixin for MainWindow."""

from __future__ import annotations

import json
import os
from pathlib import Path

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTextEdit,
    QVBoxLayout,
)

from collab_client import CollabClient


class CollabRuntimeMixin:
    """Live OT, presence, push-request, and project-sync runtime handlers."""

    def toggle_auto_push_on_compile(self, checked: bool, remember: bool = True) -> None:
        self._auto_push_on_compile = bool(checked)
        if hasattr(self, "act_auto_push_compile"):
            self.act_auto_push_compile.setChecked(self._auto_push_on_compile)
        if remember:
            self._save_pref("auto_push_on_compile", self._auto_push_on_compile)
        self.statusBar().showMessage(
            f"Auto-push shared project on compile {'enabled' if self._auto_push_on_compile else 'disabled'}",
            2500,
        )

    def _maybe_auto_push_after_compile(self) -> None:
        """If enabled, push changed files in a shared project after a clean LaTeX compile."""
        if not getattr(self, "_auto_push_on_compile", True):
            return
        info = self._shared_info_for_path(self.current_file)
        if info is None or info["kind"] != "project":
            return
        if not self._unpushed_local_changes():
            return
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
            self._update_shared_doc_banner()
            self.statusBar().showMessage(
                "Compiled & auto-pushed changes to shared project", 4000
            )
        else:
            self.collab_push_current_shared()

    def collab_push_current_shared(self) -> None:
        """Save and push local changes for the current shared project to prevent conflicts."""
        if self.current_file is not None and not self.save_file():
            return
        proj = getattr(self, "_collab_project", None)
        if proj and proj.get("root"):
            from collab_project import load_state

            st = load_state(proj["root"])
            if st.get("mode") == "review" and st.get("owner") and self._collab_user() != st.get("owner"):
                self.collab_submit_push_request()
                return
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
            self._update_shared_doc_banner()
            self.statusBar().showMessage("Pushed local changes to shared project", 4000)
            return
        info = self._shared_info_for_path(self.current_file)
        if info is not None:
            self.collab_join_current_shared()

            def _finish_push() -> None:
                if self.project_sync.is_active():
                    self.project_sync.push_local_changes()
                    self._update_shared_doc_banner()

            QTimer.singleShot(1200, _finish_push)
            self.statusBar().showMessage(
                "Joining shared project to push local changes...", 4000
            )

    def _save_collab_prefs(self, host_port: str, room: str, user: str, has_token: bool = False) -> None:
        import time

        self._last_collab_host = host_port
        self._last_collab_room = room
        self._last_collab_user = user
        if self.current_file is not None:
            from collab_credentials import normalize_server_origin

            try:
                key = str(self.current_file.resolve())
            except OSError:
                key = str(self.current_file)
            links = getattr(self, "_collab_file_links", {})
            server_origin = normalize_server_origin(host_port) or host_port
            links[key] = {
                "server": server_origin,
                "room": room,
                "project": (self._collab_project or {}).get("id", "")
                if getattr(self, "_collab_project", None)
                else "",
                "user": user,
                "has_token": bool(has_token),
                "updated_at": int(time.time()),
            }
            self._collab_file_links = links
        try:
            p = self._prefs_path()
            data = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            data["collab_host"] = host_port
            data["collab_room"] = room
            data["collab_user"] = user
            if getattr(self, "_collab_relay_url", ""):
                data["collab_relay_url"] = str(self._collab_relay_url)
            if getattr(self, "_collab_file_links", None):
                data["collab_file_links"] = self._collab_file_links
            if getattr(self, "_known_shared_projects", None):
                data["known_shared_projects"] = list(self._known_shared_projects)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    def _on_collab_status_changed(self, msg: str) -> None:
        self.statusBar().showMessage(msg, 4000)
        if not hasattr(self, "collab_button"):
            return
        if self.collab.is_connected():
            setup_term = getattr(self, "_collab_setup_term", None)
            if setup_term is not None:
                try:
                    setup_term._close_self()
                except RuntimeError:
                    pass
                self._collab_setup_term = None
            host_port = getattr(self, "_last_collab_host", "127.0.0.1:8765")
            self.collab_button.setText(f"Collab: {self.collab.room} @ {host_port}")
            self.collab_button.setStyleSheet("color: #2ea043; font-weight: bold;")
            self.collab_button.setToolTip(
                f"Connected as {self.collab.username}\nServer: {host_port}\nRoom: {self.collab.room}\nClick to view/copy connection info"
            )
            QTimer.singleShot(150, self._send_collab_cursor)
        else:
            self.collab_button.setText("Collab: Off")
            self.collab_button.setStyleSheet("")
            if hasattr(self, "presence_bar") and not getattr(self, "_following", False):
                self._doc_users = []
                self.presence_bar.set_users([])
            self.collab_button.setToolTip(
                "Click for Collab connection info or Quick Connect"
            )
            if hasattr(self, "editor"):
                self.editor.clear_remote_cursors()
        self._sync_collab_menu_state()
        self._update_shared_doc_banner()

    def _sync_collab_menu_state(self) -> None:
        if not hasattr(self, "act_collab_disc"):
            return
        connected = self.collab.is_connected() or self.project_sync.is_active()
        lan_running = bool(
            getattr(self, "_collab_proc", None) and self._collab_proc.poll() is None
        )
        invite = getattr(self, "_active_collab_invite", "").strip()
        relay = getattr(self, "_collab_relay_url", "").strip()
        last_room = getattr(self, "_last_collab_room", "").strip()
        self.act_collab_copy_invite.setEnabled(bool(invite) and connected)
        self.act_collab_disc.setEnabled(connected)
        self.act_collab_stop.setEnabled(lan_running)
        self.act_collab_relay.setText(
            "Cloud Sharing &Setup (Configured)..."
            if relay
            else "Cloud Sharing &Setup (LAN only)..."
        )
        self.act_collab_quick.setText(
            f"&Reconnect Last Session ({last_room})"
            if last_room
            else "&Reconnect Last Session"
        )

    def collab_copy_invite(self) -> None:
        from PyQt6.QtWidgets import QApplication

        invite = getattr(self, "_active_collab_invite", "").strip()
        if invite:
            QApplication.clipboard().setText(invite)
            self.statusBar().showMessage(f"Invite link copied: {invite}", 3500)
        else:
            self.statusBar().showMessage("No active invite link to copy", 2500)

    def _collab_target_editor(self):
        ed = getattr(self, "_collab_editor", None)
        if ed is not None:
            try:
                ed.document()
                return ed
            except RuntimeError:
                pass
        return self.editor

    def _on_local_contents_change(self, pos: int, removed: int, added: int) -> None:
        if self._applying_remote:
            return
        if not self.collab.is_connected():
            return
        collab_doc = getattr(self, "_collab_doc", None)
        sender_obj = self.sender()
        if collab_doc is not None and sender_obj is not None and sender_obj is not collab_doc:
            return
        ed = self._collab_target_editor()
        mode = self.collab.mode
        if mode == "pending" or (mode == "ot" and (not self.collab.ot.ready or getattr(self, "_collab_reconciling", False))):
            # Not synced yet: the join merge picks this edit up from the buffer.
            self._collab_pending_edit = True
            return
        if added > 0:
            from PyQt6.QtGui import QTextCursor
            doc = ed.document()
            sel = QTextCursor(doc)
            end = max(0, doc.characterCount() - 1)
            sel.setPosition(max(0, min(pos, end)))
            sel.setPosition(max(0, min(pos + added, end)), QTextCursor.MoveMode.KeepAnchor)
            added_text = sel.selectedText().replace("\u2029", "\n")
        else:
            added_text = ""
        c = ed.textCursor()
        from collab_ot import from_delta

        ops = from_delta(pos, removed, added_text)
        if mode == "ot":
            self.collab.send_ops(ops, c.blockNumber() + 1, c.positionInBlock() + 1)
        else:
            self.collab.send_delta(pos, removed, added_text, c.blockNumber() + 1, c.positionInBlock() + 1)
            self._collab_shared = ed.toPlainText()
        self._collab_base_timer.start()
        if getattr(self, "_comments_panel", None) is not None and self.current_file is not None:
            rel = self._project_rel(self.current_file) or self.current_file.name
            self._comments_panel.store.transform_positions(rel, ops, ed.toPlainText())

    def _on_collab_remote_ops(self, ops: list, sender: str, line: int, col: int) -> None:
        """Someone else's edits, already shifted past ours (collab_ot)."""
        if getattr(self, "_collab_reconciling", False):
            return  # the join merge in progress folds them in from the server text
        from PyQt6.QtGui import QTextCursor
        ed = self._collab_target_editor()
        self._applying_remote = True
        try:
            doc = ed.document()
            cur = QTextCursor(doc)
            for kind, pos, arg in ops:
                end = doc.characterCount() - 1
                cur.setPosition(max(0, min(pos, end)))
                if kind == "d":
                    cur.setPosition(max(0, min(pos + arg, end)), QTextCursor.MoveMode.KeepAnchor)
                    cur.removeSelectedText()
                else:
                    cur.insertText(arg)
        finally:
            self._applying_remote = False
        self._collab_base_timer.start()
        if getattr(self, "_comments_panel", None) is not None and self.current_file is not None:
            rel = self._project_rel(self.current_file) or self.current_file.name
            self._comments_panel.store.transform_positions(rel, ops, ed.toPlainText())
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _on_collab_legacy_mode(self) -> None:
        """The server does not number edits; send what was typed before we knew that."""
        if getattr(self, "_collab_pending_edit", False):
            self._collab_pending_edit = False
            if self.collab.synced or self.editor.toPlainText() != getattr(self, "_collab_shared", None):
                self._send_collab_update()

    # ---- base text: what this editor and the shared room last agreed on (per server + room).
    # Saved to disk so a later Join/Push can tell who changed what and merge without asking.
    def _collab_base_file(self) -> Path | None:
        key = getattr(self.collab, "target_key", "")
        if not key:
            return None
        import hashlib
        return self._prefs_path().parent / "collab_base" / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:24] + ".txt")

    def _collab_agreed_text(self) -> str | None:
        if self.collab.mode == "ot":
            return self.collab.ot.shadow
        if self.collab.mode == "legacy":
            # Without numbered edits nothing we send is confirmed: only text the server itself
            # sent counts (a slightly old base just merges the same change on both sides).
            return getattr(self, "_collab_server_text", None)
        return None

    def _save_collab_base(self) -> None:
        self._collab_base_timer.stop()
        f, text = self._collab_base_file(), self._collab_agreed_text()
        if f is None or text is None:
            return
        try:
            f.parent.mkdir(parents=True, exist_ok=True)
            tmp = f.with_suffix(".tmp")
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, f)
        except OSError:
            pass

    def _load_collab_base(self) -> str | None:
        f = self._collab_base_file()
        try:
            return f.read_text(encoding="utf-8") if f is not None and f.is_file() else None
        except OSError:
            return None

    def _project_base_guess(self, local: str, room_text: str) -> str | None:
        """No saved base yet: in a shared project, the last synced file version tells
        which side is unchanged."""
        rel = self._project_rel(self.current_file)
        if not rel:
            return None
        sha = (self.project_sync.state.get("base") or {}).get(rel)
        if not sha:
            return None
        import hashlib

        def h(t: str) -> str:
            return hashlib.sha256(t.encode("utf-8")).hexdigest()

        if h(room_text) == sha:
            return room_text
        if h(local) == sha:
            return local
        return None

    def _on_collab_remote_delta(
        self, pos: int, removed: int, added: str, sender: str, line: int, col: int
    ) -> None:
        self._applying_remote = True
        try:
            doc = self.editor.document()
            c = self.editor.textCursor()
            cur_pos = c.position()
            edit_c = self.editor.textCursor()
            safe_pos = max(0, min(pos, doc.characterCount() - 1))
            edit_c.setPosition(safe_pos)
            if removed > 0:
                edit_c.setPosition(
                    min(safe_pos + removed, doc.characterCount() - 1),
                    edit_c.MoveMode.KeepAnchor,
                )
            edit_c.insertText(added)
            if cur_pos > safe_pos:
                cur_pos = max(safe_pos, cur_pos + len(added) - removed)
            c.setPosition(min(cur_pos, doc.characterCount() - 1))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        self._collab_shared = self.editor.toPlainText()
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _schedule_collab_cursor(self) -> None:
        if not self._applying_remote and self.collab.is_connected():
            self._collab_cursor_timer.start()

    def _send_collab_cursor(self) -> None:
        if self.collab.is_connected():
            c = self.editor.textCursor()
            self.collab.send_cursor(c.blockNumber() + 1, c.positionInBlock() + 1)
            rel = self._project_rel(self.current_file)
            if rel:
                self.project_sync.send_focus(
                    rel, c.blockNumber() + 1, c.positionInBlock() + 1
                )

    def _on_collab_remote_cursor(self, sender: str, line: int, col: int) -> None:
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)

    def _schedule_collab_update(self) -> None:
        if not self._applying_remote:
            self._collab_timer.start()

    def _send_collab_update(self) -> None:
        """Make the shared room hold exactly this editor's text."""
        c = self.editor.textCursor()
        text = self.editor.toPlainText()
        if self.collab.ot_active:
            from collab_ot import diff_ops
            ops = diff_ops(self.collab.ot.local_view(), text)
            if ops:
                self.collab.send_ops(ops, c.blockNumber() + 1, c.positionInBlock() + 1)
        else:
            self.collab.send_update(text, c.blockNumber() + 1, c.positionInBlock() + 1)
        self._collab_shared = text

    def _on_collab_remote_update(self, text: str, sender: str, line: int, col: int) -> None:
        if sender == "server":
            # Joining (Join, Push, following a project file) or re-syncing after a hiccup.
            self._collab_server_text = text
            if text == self.editor.toPlainText():
                self._collab_shared = text
                self._save_collab_base()
                return
            self._collab_reconcile(text)
            return
        # A whole-text update from an older agemacs peer.
        local = self.editor.toPlainText()
        if text != local:
            from textmerge import merge3
            shared = getattr(self, "_collab_shared", None)
            merged = text
            if local.strip() and shared is not None and local != shared:
                # This buffer holds text the room never received: keep it alongside theirs.
                merged, conflict = merge3(shared, local, text)
                if conflict:
                    self._collab_backup(local, "mine")
            self._set_buffer_quietly(merged)
            self._collab_shared = text
            self._collab_server_text = text
            if merged != text:
                self._send_collab_update()
            self._collab_base_timer.start()
        self.editor.set_remote_cursor(sender, line, col)
        self._note_remote_peer(sender, line, col)
        self.statusBar().showMessage(f"Collab: {sender} @ Ln {line}, Col {col}", 2500)

    def _set_buffer_quietly(self, text: str) -> None:
        """Turn the buffer into text with minimal edits, without sending them anywhere."""
        if text == self.editor.toPlainText():
            return
        self._applying_remote = True
        try:
            self._apply_text_edits(text)
        finally:
            self._applying_remote = False

    def _collab_reconcile(self, room_text: str) -> None:
        """The room holds different text than this editor: merge, Overleaf-like.

        Against the base (what both sides last agreed on): if only one side changed, that side
        wins with no question; if both changed different lines, both changes are kept. Only
        when both changed the same lines is the user asked."""
        from textmerge import merge3
        local = self.editor.toPlainText()
        ot = self.collab.mode == "ot"
        base = None
        if ot and self.collab.last_sync_resync and self.collab.sync_base is not None:
            base = self.collab.sync_base
        if base is None:
            base = self._load_collab_base()
        if base is None:
            base = self._project_base_guess(local, room_text)
        msg = ""
        self._collab_reconciling = True
        try:
            if not local.strip():
                merged, msg = room_text, "Collab: loaded the shared version"
            elif base is not None:
                merged, conflict = merge3(base, local, room_text)
                if not conflict:
                    if merged == local:
                        msg = "Collab: your changes were sent to the shared document"
                    elif merged == room_text:
                        msg = "Collab: updated to the shared version (you had no unsent changes)"
                    else:
                        msg = "Collab: your changes and the shared changes were merged"
                else:
                    choice = self._ask_collab_conflict(room_text, can_merge=True)
                    if choice == "mine":
                        merged = local
                    elif choice == "shared":
                        merged = room_text
                    msg = self._collab_conflict_backup(choice, local, room_text)
            elif self._project_disk_is_newer(room_text):
                merged, msg = local, "Collab: room updated from the newer shared file"
            else:
                choice = self._ask_collab_conflict(room_text, can_merge=False)
                merged = local if choice == "mine" else room_text
                msg = self._collab_conflict_backup(choice, local, room_text)
            server_now = self.collab.ot.shadow if ot else room_text
            if ot and server_now is not None and server_now != room_text:
                merged = merge3(room_text, merged, server_now)[0]  # edits that arrived meanwhile
            self._set_buffer_quietly(merged)
            self._collab_shared = merged
            if merged != server_now:
                self._send_collab_update()
        finally:
            self._collab_reconciling = False
        self._save_collab_base()
        self.statusBar().showMessage(msg, 8000)

    def _collab_conflict_backup(self, choice: str, local: str, room_text: str) -> str:
        if choice == "mine":
            saved, msg = self._collab_backup(room_text, "shared"), "Collab: your version was sent to everyone"
        elif choice == "shared":
            saved, msg = self._collab_backup(local, "mine"), "Collab: using the shared version"
        else:
            saved, msg = self._collab_backup(local, "mine"), "Collab: merged; on lines you both changed the shared text was kept"
        if saved is not None:
            msg += f"; the replaced version is saved as {saved.name}"
        return msg

    def _ask_collab_conflict(self, room_text: str, can_merge: bool) -> str:
        """Both sides changed the same lines (can_merge) or there is no base to compare with.
        Returns "merge", "mine" or "shared"."""
        import time as _time
        room_ms = int(getattr(self.collab, "last_sync_ts", 0) or 0)
        local_ms = 0
        if self.editor.document().isModified():
            local_ms = int(_time.time() * 1000)
        elif self.current_file is not None:
            try:
                local_ms = int(self.current_file.stat().st_mtime * 1000)
            except OSError:
                local_ms = 0
        mine_newer = local_ms >= room_ms

        def when(ms: int) -> str:
            return _time.strftime("%Y-%m-%d %H:%M:%S", _time.localtime(ms / 1000)) if ms else "unknown"

        name = self.current_file.name if self.current_file else "this document"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Different Version in Shared Session")
        if can_merge:
            box.setText(
                f"You and a collaborator changed the same lines of {name} while you were not joined.\n\n"
                "Merge keeps every change that does not overlap; on the overlapping lines the shared "
                "text is kept. Whatever is replaced is saved as a backup copy next to the file."
            )
        else:
            box.setText(
                f"The shared session has a different version of {name} than yours.\n\n"
                f"Yours: last changed {when(local_ms)}\n"
                f"Shared session: last changed {when(room_ms)}\n\n"
                f"The {'yours' if mine_newer else 'shared'} version is newer. "
                "Whichever version you do not keep is saved as a backup copy next to the file."
            )
        merge_btn = box.addButton("Merge Both", QMessageBox.ButtonRole.AcceptRole) if can_merge else None
        keep_btn = box.addButton("Keep Mine (send to everyone)", QMessageBox.ButtonRole.AcceptRole)
        use_btn = box.addButton("Use Shared Version", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(merge_btn or (keep_btn if mine_newer else use_btn))
        box.exec()
        clicked = box.clickedButton() or box.defaultButton()
        box.deleteLater()
        if merge_btn is not None and clicked is merge_btn:
            return "merge"
        return "shared" if clicked is use_btn else "mine"

    def _apply_collab_text(self, text: str) -> None:
        old_text = self.editor.toPlainText()
        self._applying_remote = True
        try:
            c = self.editor.textCursor()
            pos = c.position()
            self.editor.setPlainText(text)
            c.setPosition(min(pos, len(text)))
            self.editor.setTextCursor(c)
        finally:
            self._applying_remote = False
        if old_text and old_text != text:
            added, removed = self.editor.show_inline_diff(old_text, text)
            self.statusBar().showMessage(
                f"Updated from collaborator (+{added} / -{removed} lines) — Tools -> Clear Diff Highlights to dismiss",
                5000,
            )

    def collab_submit_push_request(self) -> dict | None:
        """Create a push request (PR) for the current file without overwriting main."""
        from collab_pr import create_push_request
        from collab_project import find_project_root

        if self.current_file is None:
            self.statusBar().showMessage("Save or open a file in a project first", 3000)
            return None
        proj = getattr(self, "_collab_project", None)
        root = Path(proj["root"]) if (proj and proj.get("root")) else (find_project_root(self.current_file) or self.current_file.parent)
        rel = self.current_file.resolve().relative_to(root.resolve()).as_posix()
        summary, ok = QInputDialog.getText(self, "Send Push Request", "Short summary of your changes:", text="Proposed changes")
        if not ok:
            return None
        base_text = getattr(self, "_collab_shared", None)
        if base_text is None:
            base_text = self.current_file.read_text(encoding="utf-8", errors="replace") if self.current_file.exists() else ""
        proposed_text = self.editor.toPlainText()
        author = self._collab_user("guest")
        pr = create_push_request(root, rel, author, base_text, proposed_text, summary)
        if self.project_sync.is_active():
            self.project_sync.push_local_changes()
        self.statusBar().showMessage(f"Sent Push Request ({pr['id']}) for {rel}", 4500)
        return pr

    def open_review_pr_dialog(self) -> QDialog:
        """Open a non-modal dialog for the owner to review, preview, approve, or reject push requests."""
        from collab_pr import approve_push_request, list_push_requests, reject_push_request
        from collab_project import find_project_root
        from PyQt6.QtWidgets import QListWidget, QListWidgetItem, QPlainTextEdit

        proj = getattr(self, "_collab_project", None)
        cur = getattr(self, "current_file", None)
        root = Path(proj["root"]) if (proj and proj.get("root")) else (find_project_root(cur) if cur else Path.cwd())
        if root is None and cur is not None:
            root = cur.parent

        dlg = QDialog(self)
        dlg.setWindowTitle(f"Review Push Requests — {root.name}")
        dlg.setModal(False)
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)

        lst = QListWidget(dlg)
        diff_view = QPlainTextEdit(dlg)
        diff_view.setReadOnly(True)
        lay.addWidget(QLabel("Pending Push Requests:", dlg))
        lay.addWidget(lst, 1)
        lay.addWidget(QLabel("Unified Diff:", dlg))
        lay.addWidget(diff_view, 2)

        def _reload() -> None:
            lst.clear()
            diff_view.clear()
            for pr in list_push_requests(root, "pending"):
                it = QListWidgetItem(f"{pr['rel_path']} — {pr['author']}: {pr['summary']} ({pr['id']})")
                it.setData(Qt.ItemDataRole.UserRole, pr)
                lst.addItem(it)
            if lst.count() > 0:
                lst.setCurrentRow(0)

        def _on_sel() -> None:
            it = lst.currentItem()
            pr = it.data(Qt.ItemDataRole.UserRole) if it else None
            diff_view.setPlainText(pr.get("diff", "(no diff)") if pr else "")

        lst.currentItemChanged.connect(lambda *_: _on_sel())

        row_btns = QHBoxLayout()
        btn_preview = QPushButton("Preview Diff in File", dlg)
        btn_approve = QPushButton("Approve & Merge", dlg)
        btn_reject = QPushButton("Reject", dlg)
        btn_close = QPushButton("Close", dlg)
        row_btns.addWidget(btn_preview)
        row_btns.addWidget(btn_approve)
        row_btns.addWidget(btn_reject)
        row_btns.addStretch(1)
        row_btns.addWidget(btn_close)
        lay.addLayout(row_btns)

        def _current_pr() -> dict | None:
            it = lst.currentItem()
            return it.data(Qt.ItemDataRole.UserRole) if it else None

        def _preview() -> None:
            pr = _current_pr()
            if not pr:
                return
            try:
                target = (root / str(pr.get("rel_path") or "")).resolve()
                target.relative_to(root.resolve())
            except ValueError:
                self.statusBar().showMessage("Blocked unsafe PR path", 4000)
                return
            if target.exists():
                self.open_file(str(target))
            self.editor.show_inline_diff(pr.get("base_text", ""), pr.get("proposed_text", ""))

        def _approve() -> None:
            pr = _current_pr()
            if not pr:
                return
            ok, msg, target = approve_push_request(root, pr["id"], self._collab_user("owner"))
            self.statusBar().showMessage(msg, 4500)
            if ok and target is not None and self.current_file and self.current_file.resolve() == target.resolve():
                old_t = self.editor.toPlainText()
                new_t = target.read_text(encoding="utf-8", errors="replace")
                self.editor.setPlainText(new_t)
                self.editor.show_inline_diff(old_t, new_t)
            if ok and self.project_sync.is_active():
                self.project_sync.push_local_changes()
            _reload()

        def _reject() -> None:
            pr = _current_pr()
            if not pr:
                return
            _, msg = reject_push_request(root, pr["id"], self._collab_user("owner"))
            self.statusBar().showMessage(msg, 3500)
            _reload()

        btn_preview.clicked.connect(_preview)
        btn_approve.clicked.connect(_approve)
        btn_reject.clicked.connect(_reject)
        btn_close.clicked.connect(dlg.close)

        _reload()
        self._pr_review_dlg = dlg
        dlg.show()
        return dlg

    def _collab_backup(self, text: str, label: str) -> Path | None:
        """Save text that is about to be replaced, next to the document (never shared)."""
        import time as _time

        stamp = _time.strftime("%Y%m%d-%H%M%S")
        f = self.current_file
        if f is not None:
            dest = f.with_name(f"{f.stem}.agemacs-conflict-{label}-{stamp}{f.suffix}")
        else:
            dest = Path.home() / f"agemacs-unsaved.agemacs-conflict-{label}-{stamp}.txt"
        try:
            dest.write_text(text, encoding="utf-8")
        except OSError:
            return None
        return dest

    # ------------------------------------------------ project collab helpers
    def _project_rel(self, path) -> str | None:
        proj = getattr(self, "_collab_project", None)
        if not proj or path is None or not self.project_sync.is_active():
            return None
        try:
            return (
                Path(path)
                .resolve()
                .relative_to(Path(proj["root"]).resolve())
                .as_posix()
            )
        except ValueError:
            return None

    def _project_disk_is_newer(self, server_text: str) -> bool:
        """True when the room's stored text predates the latest shared version of this file."""
        rel = self._project_rel(self.current_file)
        if not rel or self.editor.document().isModified():
            return False
        meta = self.project_sync.remote.get(rel) or {}
        if not meta.get("ts") or meta.get("ts", 0) <= self.collab.last_sync_ts:
            return False
        import hashlib

        try:
            disk = self.current_file.read_bytes()
        except OSError:
            return False
        return (
            hashlib.sha256(disk).hexdigest() == meta.get("sha")
            and disk.decode("utf-8", "replace") != server_text
        )

    def _collab_follow_current_file(self) -> None:
        """In a shared project, keep the live document room on the file being edited."""
        if getattr(self, "_following", False):
            return
        rel = self._project_rel(self.current_file)
        if not rel or rel == self._collab_followed_rel and self.collab.is_connected():
            return
        from collab_project import TEXT_EXT

        if Path(rel).suffix.lower() not in TEXT_EXT:
            return
        self._following = True
        try:
            proj = self._collab_project
            prev_rel = getattr(self, "_collab_followed_rel", None)
            if prev_rel and prev_rel != rel:
                self.project_sync.live_paths.discard(prev_rel)
            self._collab_followed_rel = rel
            self.project_sync.live_paths.add(rel)
            room = f"{proj['id']}/{rel}"
            server = proj["server"]
            self.collab.path = rel
            self._collab_editor = self.editor
            self._collab_doc = self.editor.document()
            self._save_collab_base()
            self._collab_pending_edit = False
            self._collab_server_text = None
            self.editor.clear_remote_cursors()
            from collab_credentials import load_collab_token

            tok = load_collab_token(server, scope=room) or load_collab_token(server, scope=proj["id"])
            if CollabClient.is_ws_target(server):
                self.collab.connect_to_target(
                    f"{server}/{room}",
                    room,
                    self._collab_user(),
                    self.editor.toPlainText(),
                    token=tok,
                )
            else:
                host, _, port = server.partition(":")
                self.collab.connect_to_room(
                    host,
                    int(port) if port.isdigit() else 8765,
                    room,
                    self._collab_user(),
                    self.editor.toPlainText(),
                    token=tok,
                )
            self.project_sync.send_focus(rel, 1, 1)
        finally:
            self._following = False

    def _on_project_file_updated(self, rel: str) -> None:
        proj = getattr(self, "_collab_project", None)
        if not proj:
            return
        path = Path(proj["root"]) / rel
        for pane in self._all_editor_panes():
            for i in range(pane.stack.count()):
                ed = pane.stack.widget(i)
                fp = getattr(ed, "_file_path", None)
                if (
                    fp
                    and Path(fp).resolve() == path.resolve()
                    and not ed.document().isModified()
                    and rel not in self.project_sync.live_paths
                ):
                    try:
                        ed.setPlainText(path.read_text(encoding="utf-8"))
                        ed.document().setModified(False)
                    except (OSError, UnicodeDecodeError):
                        pass
        self.statusBar().showMessage(f"Collab: received {rel}", 3000)

    def _visible_collaborators(self, users: list) -> list:
        own = {self.collab.cid, self.project_sync.client.cid}
        seen, out = set(), []
        for u in users:
            if u.get("cid") in own or (
                not u.get("cid") and u.get("name") == self.collab.username
            ):
                continue
            key = u.get("cid") or u.get("name")
            if key in seen:
                continue
            seen.add(key)
            out.append(u)
        return out

    def _unpushed_local_changes(self) -> list[str]:
        """Return list of locally modified/unpushed files in the active shared project."""
        from collab_project import unpushed_files

        info = self._shared_info_for_path(self.current_file)
        dirty: list[str] = []
        if info is not None and info["kind"] == "project":
            dirty = unpushed_files(info["root"], info["state"])
        if (
            hasattr(self, "editor")
            and self.editor.document().isModified()
            and self.current_file is not None
        ):
            name = self.current_file.name
            if name not in dirty:
                dirty.append(name)
        return dirty

    def _on_project_presence(self, users: list) -> None:
        self._proj_users = self._visible_collaborators(users)
        self._refresh_presence()
        cur_names = {
            str(u.get("name", "")).strip() for u in self._proj_users if u.get("name")
        }
        prev = getattr(self, "_known_project_users", set())
        new_names = sorted(n for n in (cur_names - prev) if n)
        self._known_project_users = cur_names
        if new_names:
            dirty = self._unpushed_local_changes()
            if dirty:
                # Notify ALL collaborators in the room to hold off until we push
                self.project_sync.send_sync_alert("hold", dirty)
                who = ", ".join(new_names)
                files_str = ", ".join(dirty[:5])
                self.statusBar().showMessage(
                    f"⚠ {who} joined while you have unpushed changes ({files_str}) — push now to sync!",
                    8000,
                )
                if not getattr(self, "_suppress_sync_dialogs", False):
                    box = QMessageBox(self)
                    box.setIcon(QMessageBox.Icon.Warning)
                    box.setWindowTitle("Push Local Changes Before Collaborator Edits")
                    box.setText(
                        f"<b>{who}</b> just joined the shared project while you have unpushed local changes "
                        f"in: <b>{files_str}</b>."
                    )
                    box.setInformativeText(
                        "An alert has been sent to all collaborators asking them to wait until synchronization finishes.\n\n"
                        "Click 'Push Now' to upload your changes immediately and avoid version conflicts."
                    )
                    btn_push = box.addButton(
                        "↑ Push Now", QMessageBox.ButtonRole.AcceptRole
                    )
                    box.addButton("Later", QMessageBox.ButtonRole.RejectRole)
                    box.exec()
                    if box.clickedButton() is btn_push:
                        self.collab_push_current_shared()

    def _on_project_sync_alert(self, msg: dict) -> None:
        """Handle broadcast sync_alert messages from collaborators (hold / synced)."""
        sender = str(msg.get("user") or "A collaborator")
        my_name = (
            getattr(self.project_sync.client, "username", "") or self._collab_user()
        )
        if sender == my_name:
            return
        action = str(msg.get("action") or "")
        files = [str(f) for f in (msg.get("files") or []) if f]
        files_str = ", ".join(files[:5]) if files else "the shared project"
        if action == "hold":
            self.statusBar().showMessage(
                f"⚠ WAIT: {sender} has unpushed changes in {files_str} — wait for sync before editing!",
                10000,
            )
            if not getattr(self, "_suppress_sync_dialogs", False):
                QMessageBox.warning(
                    self,
                    "Wait for Synchronization",
                    f"<b>{sender}</b> has unpushed local changes in <b>{files_str}</b>.\n\n"
                    "Please wait until synchronization completes before editing to avoid version conflicts.",
                )
        elif action == "synced":
            self.statusBar().showMessage(
                f"✓ {sender} finished pushing changes ({files_str}) — safe to edit!",
                6000,
            )

    def _refresh_presence(self) -> None:
        """Project-room users plus doc-room-only users (e.g. older agemacs clients)."""
        proj = list(
            getattr(self, "_proj_users", []) if self.project_sync.is_active() else []
        )
        keys = {u.get("cid") or u.get("name") for u in proj} | {
            u.get("name") for u in proj
        }
        for u in getattr(self, "_doc_users", []):
            if (u.get("cid") or u.get("name")) not in keys and u.get(
                "name"
            ) not in keys:
                proj.append(u)
        self._collab_users = proj
        self.presence_bar.set_users(proj)

    def _note_remote_peer(self, sender: str, line: int, col: int) -> None:
        """Ensure any active remote sender appears as a clickable collaborator button at the bottom."""
        if not sender or sender == "server":
            return
        users = list(getattr(self, "_doc_users", []))
        rel = self.collab.path or self.collab.room
        for u in users:
            if u.get("name") == sender:
                u["line"] = line
                u["col"] = col
                if rel and not u.get("path"):
                    u["path"] = rel
                break
        else:
            users.append(
                {"cid": "", "name": sender, "path": rel, "line": line, "col": col}
            )
            self.statusBar().showMessage(f"Collab: {sender} connected", 3000)
        self._doc_users = users
        self._refresh_presence()

    def _on_collab_message(self, msg: dict) -> None:
        if msg.get("type") != "presence":
            return
        prev_names = {
            str(u.get("name")) for u in getattr(self, "_doc_users", []) if u.get("name")
        }
        users = self._visible_collaborators(
            [u for u in msg.get("users", []) if isinstance(u, dict)]
        )
        names = {u.get("name") for u in users}
        for gone in [n for n in list(self.editor._remote_cursors) if n not in names]:
            self.editor._remote_cursors.pop(gone, None)
        self.editor.viewport().update()
        rel = self.collab.path or self.collab.room
        for u in users:
            u["path"] = rel  # doc-room users are always in this document
        self._doc_users = users
        self._refresh_presence()
        follow_name = getattr(self, "_follow_collaborator_name", "")
        if follow_name:
            for u in getattr(self, "_doc_users", []) + getattr(self, "_proj_users", []):
                if str(u.get("name", "")) == follow_name:
                    self._follow_collaborator_step(u)
                    break
        joined = [
            str(u.get("name"))
            for u in users
            if u.get("name") and str(u.get("name")) not in prev_names
        ]
        if joined:
            self.statusBar().showMessage(f"Collab: {', '.join(joined)} connected", 3000)

    def _follow_collaborator_step(self, user: dict) -> tuple[int, int]:
        name = str(user.get("name", ""))
        line, col = int(user.get("line") or 1), int(user.get("col") or 1)
        proj = getattr(self, "_collab_project", None)
        rel = str(user.get("path") or "")
        cur_rel = (
            self._project_rel(self.current_file) if proj else (self.collab.path or "")
        )
        if proj and rel and rel != cur_rel:
            target = Path(proj["root"]) / rel
            if target.exists():
                self.open_file(str(target), line=line)
                return line, col
        live = self.editor._remote_cursors.get(name)
        if live:
            line, col = live
        doc = self.editor.document()
        block = doc.findBlockByNumber(max(0, min(line - 1, doc.blockCount() - 1)))
        c = self.editor.textCursor()
        c.setPosition(block.position() + max(0, min(col - 1, block.length() - 1)))
        self.editor.setTextCursor(c)
        self.editor.centerCursor()
        return line, col

    def _jump_to_collaborator(self, user: dict) -> None:
        name = str(user.get("name", ""))
        if getattr(self, "_follow_collaborator_name", "") == name and name:
            self._follow_collaborator_name = ""
            self.statusBar().showMessage(f"Stopped following {name}", 3000)
            return
        self._follow_collaborator_name = name
        line, col = self._follow_collaborator_step(user)
        self.editor.setFocus()
        self.statusBar().showMessage(
            f"Following {name} (Ln {line}, Col {col}) — click again to stop", 3000
        )

    def collab_disconnect_all(self) -> None:
        self.project_sync.stop()
        self.project_sync.live_paths.clear()
        self._collab_project = None
        self._collab_followed_rel = ""
        self._collab_editor = None
        self._collab_doc = None
        self._follow_collaborator_name = ""
        self._active_collab_invite = ""
        self._save_collab_base()
        self.collab.disconnect_room()
        self._doc_users, self._proj_users = [], []
        self.presence_bar.set_users([])
        self._sync_collab_menu_state()
        self._update_shared_doc_banner()

