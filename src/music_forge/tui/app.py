# -*- coding: utf-8 -*-
"""Interface texte Music Forge (Textual)."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Footer, Header, RichLog, Static, TabbedContent, TabPane

from .. import cli
from ..library import db as library_db
from ..remote import run_remote_scan


class ConfirmScreen(ModalScreen[bool]):
    """Petite confirmation modale Oui/Non."""

    BINDINGS = [("y", "yes", "Oui"), ("n", "no", "Non"), ("escape", "no", "Annuler")]

    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def compose(self) -> ComposeResult:
        with Container(id="confirm-box"):
            yield Static(self.message, id="confirm-message")
            with Horizontal(id="confirm-buttons"):
                yield Button("Oui", id="yes", variant="primary")
                yield Button("Non", id="no")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(event.button.id == "yes")

    def action_yes(self) -> None:
        self.dismiss(True)

    def action_no(self) -> None:
        self.dismiss(False)


class MusicForgeApp(App[None]):
    """Dashboard, bibliothèque, entrées et actions."""

    TITLE = "Music Forge"
    SUB_TITLE = "Bibliothèque musicale"
    CSS = """
    Screen { layout: vertical; }
    #dashboard { padding: 1 2; height: 1fr; }
    #albums-table, #remote-table, #transfers-table, #inputs-table { height: 1fr; }
    #log-view { height: 1fr; }
    #confirm-box {
        width: 60; height: auto; padding: 1 2;
        border: thick $accent; background: $surface;
        margin: 4 8;
    }
    #confirm-buttons { height: auto; align: right middle; }
    #confirm-buttons Button { margin-left: 1; }
    """
    BINDINGS = [
        ("r", "refresh", "Scanner"),
        ("i", "import", "Importer"),
        ("u", "sync", "Envoyer l'album"),
        ("U", "sync_all", "Envoyer tout"),
        ("l", "pull_all", "Récupérer tout"),
        ("s", "sync_both", "Synchroniser"),
        ("y", "remote_refresh", "Scanner le distant"),
        ("d", "delete_remote", "Supprimer du distant"),
        ("a", "archive", "Archiver l'album"),
        ("A", "archive_all", "Archiver tout"),
        ("v", "verify", "Vérifier l'album"),
        ("V", "verify_all", "Vérifier tout"),
        ("q", "quit", "Quitter"),
    ]

    def __init__(self, app_dir: Path | None = None, auto_scan: bool = False) -> None:
        super().__init__()
        self.app_dir = app_dir or cli.get_app_dir()
        self.database = library_db.db_path(self.app_dir)
        self.settings: cli.Settings | None = None
        self.auto_scan = auto_scan
        self._busy = False
        self._started = False
        self._log_history: list[str] = []
        self._albums: list = []
        self._remote_albums: list = []

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with TabbedContent(initial="dashboard"):
            with TabPane("Tableau de bord", id="dashboard"):
                yield Static(id="dashboard-text")
            with TabPane("Bibliothèque", id="library"):
                yield DataTable(id="albums-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Bibliothèque distante", id="remote"):
                yield DataTable(id="remote-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Transferts", id="transfers"):
                yield DataTable(id="transfers-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Entrées", id="inputs"):
                yield DataTable(id="inputs-table", cursor_type="row", zebra_stripes=True)
            with TabPane("Journal", id="log"):
                yield RichLog(id="log-view", wrap=True, highlight=False, markup=False)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#albums-table", DataTable).add_columns(
            "Artiste", "Album", "Pistes", "Taille", "Archive"
        )
        self.query_one("#remote-table", DataTable).add_columns(
            "Artiste", "Album", "Chemin", "Vérifié"
        )
        self.query_one("#transfers-table", DataTable).add_columns(
            "Date", "Album", "Statut", "Détail"
        )
        self.query_one("#inputs-table", DataTable).add_columns(
            "Chemin", "Type", "Taille", "Statut"
        )
        self.load_settings()
        self.load_index()
        if self.settings and (self.auto_scan or not self.database.is_file()):
            self.scan_library()

    def load_settings(self) -> None:
        try:
            self.settings = cli.load_settings(self.app_dir)
        except cli.ConfigError as exc:
            self.settings = None
            self.log_line(f"[ERREUR] {exc}")
        if self.settings is None:
            self.log_line(
                f"Aucune configuration : {cli.config_path(self.app_dir)}. "
                f"Lancez « {cli.APP_SHORT} --configure »."
            )

    def load_index(self) -> None:
        if not self.database.is_file():
            self.update_dashboard(None)
            return
        try:
            data = library_db.summary(self.database)
            albums = library_db.list_albums(self.database)
            inputs = library_db.list_inputs(self.database)
        except Exception as exc:
            self.log_line(f"[ERREUR] Index illisible : {exc}")
            return
        table = self.query_one("#albums-table", DataTable)
        table.clear()
        labels = {"present": "OK", "missing": "MANQUANTE", "stale": "OBSOLÈTE"}
        self._albums = albums
        for album in albums:
            table.add_row(
                album.artist,
                album.album,
                str(album.track_count),
                cli.format_size(album.total_size),
                labels.get(album.archive_status, album.archive_status),
                key=str(album.id),
            )
        remote_table = self.query_one("#remote-table", DataTable)
        remote_table.clear()
        try:
            remote_albums = library_db.list_remote_albums(self.database)
        except Exception:
            remote_albums = []
        self._remote_albums = remote_albums
        for item in remote_albums:
            remote_table.add_row(
                item["album_artist"],
                item["album"],
                item["path"],
                item["checked_at"],
                key=item["path"],
            )
        transfers_table = self.query_one("#transfers-table", DataTable)
        transfers_table.clear()
        try:
            transfers = library_db.list_transfers(self.database)
        except Exception:
            transfers = []
        for item in transfers:
            transfers_table.add_row(
                str(item.get("finished_at") or item.get("started_at") or ""),
                str(item.get("album_path") or ""),
                str(item.get("status") or ""),
                str(item.get("error") or ""),
            )
        inputs_table = self.query_one("#inputs-table", DataTable)
        inputs_table.clear()
        for item in inputs:
            inputs_table.add_row(
                str(item.path),
                item.kind,
                cli.format_size(item.size),
                item.status,
                key=str(item.id),
            )
        self.update_dashboard(data, len(albums), len(inputs))

    def update_dashboard(
        self,
        data: dict[str, int] | None,
        albums: int = 0,
        inputs: int = 0,
    ) -> None:
        dashboard = self.query_one("#dashboard-text", Static)
        if data is None:
            dashboard.update(
                "\n".join(
                    [
                        "Aucun index SQLite.",
                        "",
                        "Appuyez sur « r » pour scanner la bibliothèque.",
                        "",
                        f"Base : {self.database}",
                    ]
                )
            )
            return
        last_sync = library_db.get_meta(self.database, "remote_synced_at") or "jamais"
        dashboard.update(
            "\n".join(
                [
                    "Music Forge",
                    "",
                    f"  Albums             : {data.get('albums', albums)}",
                    f"  Pistes             : {data.get('tracks', 0)}",
                    f"  Archives présentes : {data.get('archives_present', 0)}",
                    f"  Archives absentes  : {data.get('archives_missing', 0)}",
                    f"  Archives obsolètes : {data.get('archives_stale', 0)}",
                    f"  Entrées affichées  : {inputs}",
                    f"  Entrées nouvelles  : {data.get('inputs_new', 0)}",
                    "",
                    f"  Distant à jour     : {data.get('remote_present', 0)}",
                    f"  Distant absents    : {data.get('remote_absent', 0)}",
                    f"  Distant obsolètes  : {data.get('remote_obsolete', 0)}",
                    f"  Dernière synchro   : {last_sync}",
                    "",
                    f"  Base : {self.database}",
                    "",
                    "  r: scanner  i: importer  y: scan distant  u/U: envoyer",
                    "  a/A: archiver  v/V: vérifier  q: quitter",
                ]
            )
        )

    def log_line(self, message: str) -> None:
        self._log_history.append(message)
        if len(self._log_history) > 2000:
            del self._log_history[:1000]
        self.query_one("#log-view", RichLog).write(message)

    @work(thread=True, exclusive=True, group="scan")
    def scan_library(self) -> None:
        if self.settings is None:
            self.call_from_thread(self.log_line, "Aucune configuration : scan impossible.")
            return
        self.call_from_thread(self.log_line, "Scan de la bibliothèque...")
        try:
            report = library_db.scan(
                self.settings.music_dir,
                self.settings.archive_dir,
                self.settings.input_dir,
                self.database,
                progress=lambda message: self.call_from_thread(self.log_line, message),
            )
        except Exception as exc:
            self.call_from_thread(self.log_line, f"[ERREUR] Scan : {exc}")
            return
        self.call_from_thread(
            self.log_line,
            (
                f"Scan terminé : {report.albums} album(s), {report.tracks} piste(s), "
                f"{report.archives_present} archive(s) OK, "
                f"{report.archives_missing} manquante(s), {report.archives_stale} obsolète(s)."
            ),
        )
        self.call_from_thread(self.load_index)

    def action_refresh(self) -> None:
        self.scan_library()

    def action_import(self) -> None:
        self._start_action("import", ["--keep-input"], "Import des entrées...")

    def _requires_remote(self) -> bool:
        if self.settings is None or self.settings.remote is None:
            self.notify("Aucune configuration [remote] active.", severity="error")
            return False
        return True

    def action_sync(self) -> None:
        if not self._requires_remote():
            return
        album = self.selected_album()
        if album is None:
            self.notify("Sélectionnez un album dans l'onglet Bibliothèque.", severity="warning")
            return
        delete = bool(self.settings.remote and self.settings.remote.delete)
        self._start_action(
            "sync",
            ["--sync-album", str(album.path), "--yes"],
            f"Envoyer « {album.artist} — {album.album} »",
            confirm=delete,
        )

    def action_sync_all(self) -> None:
        if not self._requires_remote():
            return
        delete = bool(self.settings.remote and self.settings.remote.delete)
        self._start_action(
            "push",
            ["--push", "--yes"],
            "Envoyer tous les albums/archives locaux",
            confirm=delete,
        )

    def action_pull_all(self) -> None:
        if not self._requires_remote():
            return
        delete = bool(self.settings.remote and self.settings.remote.delete)
        self._start_action(
            "pull",
            ["--pull", "--yes"],
            "Récupérer les albums/archives distants",
            confirm=delete,
        )

    def action_sync_both(self) -> None:
        if not self._requires_remote():
            return
        delete = bool(self.settings.remote and self.settings.remote.delete)
        self._start_action(
            "sync",
            ["--sync", "--conflict", "skip", "--yes"],
            "Synchronisation bidirectionnelle",
            confirm=delete,
        )

    @work(thread=True, exclusive=True, group="remote")
    def scan_remote(self) -> None:
        if self.settings is None or self.settings.remote is None:
            self.call_from_thread(self.log_line, "Aucune configuration [remote].")
            return
        self.call_from_thread(self.log_line, "Scan de la bibliothèque distante...")
        inventory = run_remote_scan(self.settings.remote)
        if inventory is None:
            self.call_from_thread(self.log_line, "[ERREUR] Scan distant échoué.")
            return
        try:
            counts = library_db.update_remote_scan(self.database, inventory.albums)
        except Exception as exc:
            self.call_from_thread(self.log_line, f"[ERREUR] Index distant : {exc}")
            return
        self.call_from_thread(
            self.log_line,
            (
                f"Scan distant terminé : {len(inventory.albums)} album(s), "
                f"{len(inventory.archives)} archive(s), "
                f"à jour={counts.get('present', 0)}, "
                f"absents={counts.get('absent', 0)}, "
                f"obsolètes={counts.get('obsolete', 0)}."
            ),
        )
        self.call_from_thread(self.load_index)

    def action_remote_refresh(self) -> None:
        self.scan_remote()

    def selected_remote_album(self):
        try:
            if self.query_one(TabbedContent).active != "remote":
                return None
            table = self.query_one("#remote-table", DataTable)
            row = table.cursor_row
            if 0 <= row < len(self._remote_albums):
                return self._remote_albums[row]
        except Exception:
            pass
        return None

    def action_delete_remote(self) -> None:
        if not self._requires_remote():
            return
        album = self.selected_remote_album()
        if album is None:
            self.notify("Sélectionnez un album dans l'onglet Bibliothèque distante.", severity="warning")
            return
        self._start_action(
            "delete",
            ["--remote-delete", album["path"], "--yes"],
            f"Supprimer définitivement « {album['album_artist']} — {album['album']} »",
            confirm=True,
            confirm_count=2,
        )

    def selected_album(self):
        try:
            if self.query_one(TabbedContent).active != "library":
                return None
            table = self.query_one("#albums-table", DataTable)
            row = table.cursor_row
            if 0 <= row < len(self._albums):
                return self._albums[row]
        except Exception:
            pass
        return None

    def action_archive(self) -> None:
        album = self.selected_album()
        if album is None:
            self.action_archive_all()
            return
        self._start_action(
            "archive",
            ["--rebuild-archives", "--album-path", str(album.path)],
            f"Archiver « {album.artist} — {album.album} »",
            confirm=True,
        )

    def action_archive_all(self) -> None:
        self._start_action("archive", ["--rebuild-archives"], "Reconstruire toutes les archives", confirm=True)

    def action_verify(self) -> None:
        album = self.selected_album()
        if album is None:
            self.action_verify_all()
            return
        self._start_action(
            "verify",
            ["--verify-archives", "--album-path", str(album.path)],
            f"Vérifier « {album.artist} — {album.album} »",
        )

    def action_verify_all(self) -> None:
        self._start_action("verify", ["--verify-archives"], "Vérifier toutes les archives")

    def _start_action(
        self,
        name: str,
        args: list[str],
        label: str,
        confirm: bool = False,
        confirm_count: int = 1,
    ) -> None:
        if self.settings is None:
            self.notify("Aucune configuration. Lancez music-forge --configure.", severity="error")
            return
        if self._busy:
            self.notify("Une action est déjà en cours.", severity="warning")
            return
        self._busy = True
        self.run_worker(
            self._execute_action(name, args, label, confirm, confirm_count),
            name=name,
            exclusive=True,
            group="actions",
        )

    async def _execute_action(
        self,
        name: str,
        args: list[str],
        label: str,
        confirm: bool,
        confirm_count: int = 1,
    ) -> None:
        try:
            if confirm:
                for index in range(1, max(1, confirm_count) + 1):
                    suffix = f"\n\nConfirmation {index}/{confirm_count} ?" if confirm_count > 1 else "\n\nConfirmer ?"
                    accepted = await self.push_screen_wait(ConfirmScreen(f"{label}{suffix}"))
                    if not accepted:
                        self.log_line("Action annulée.")
                        return
            self.log_line(label)
            command = self._cli_command(args)
            self.log_line(f"$ {' '.join(command)}")
            process = await asyncio.create_subprocess_exec(
                *command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=os.environ.copy(),
            )
            if process.stdout is not None:
                async for raw in process.stdout:
                    line = raw.decode("utf-8", "replace").rstrip()
                    if line:
                        self.log_line(line)
            code = await process.wait()
            self.log_line(f"Terminé (code {code}).")
            if code == 0:
                self.scan_library()
            self.load_index()
        except Exception as exc:
            self.log_line(f"[ERREUR] {exc}")
        finally:
            self._busy = False

    def _cli_command(self, args: list[str]) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, *args]
        return [sys.executable, "-m", "music_forge", *args]


def run_tui(app_dir: Path | None = None, auto_scan: bool = False) -> int:
    """Lance l'interface texte et retourne un code de sortie."""
    app = MusicForgeApp(app_dir=app_dir, auto_scan=auto_scan)
    app.run()
    return 0
