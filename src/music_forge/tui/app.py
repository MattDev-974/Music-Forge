# -*- coding: utf-8 -*-
"""Interface texte Music Forge (Textual)."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Container, Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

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
    #config-form { padding: 1 2; }
    #config-form Input, #config-form Select { width: 100%; margin-bottom: 1; }
    #config-form .section { margin-top: 1; text-style: bold; }
    #config-save { margin-top: 1; }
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
        ("n", "refresh_navidrome", "Scan Navidrome"),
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
            with TabPane("Configuration", id="config"):
                with VerticalScroll(id="config-form"):
                    yield Label("Dossiers locaux", classes="section")
                    yield Input(placeholder="Dossier d'entrée", id="cfg-input-dir")
                    yield Input(placeholder="Bibliothèque musicale locale", id="cfg-music-dir")
                    yield Input(placeholder="Archives locales", id="cfg-archive-dir")
                    yield Label("Distant", classes="section")
                    yield Checkbox("Synchronisation distante activée", id="cfg-remote-enabled")
                    yield Select(
                        [
                            ("SSH/rsync direct vers le Pi", "ssh"),
                            ("NFS / dossier monté", "nfs"),
                            ("Conteneur music-sync (legacy)", "container"),
                        ],
                        id="cfg-remote-mode",
                        value="ssh",
                        allow_blank=False,
                    )
                    yield Input(placeholder="Chemin distant Music", id="cfg-remote-path")
                    yield Input(placeholder="Chemin distant Archive", id="cfg-remote-archive")
                    yield Input(placeholder="IP du Raspberry Pi", id="cfg-remote-host")
                    yield Input(placeholder="Utilisateur SSH", id="cfg-remote-user")
                    yield Input(placeholder="Port SSH", id="cfg-remote-port", value="2222")
                    yield Input(placeholder="Clé SSH", id="cfg-remote-key")
                    yield Label("Navidrome API", classes="section")
                    yield Input(placeholder="http://192.168.1.50:4533", id="cfg-navidrome-url")
                    yield Input(placeholder="Utilisateur admin", id="cfg-navidrome-user")
                    yield Input(placeholder="Mot de passe (laisser vide pour conserver)", id="cfg-navidrome-password", password=True)
                    yield Button("Enregistrer", id="config-save", variant="primary")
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
        self.fill_config_form()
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
            self.settings = cli.settings_from_env()
        if self.settings is None:
            self.log_line(
                "Aucune configuration : ouvrez l'onglet Configuration pour la créer."
            )

    def fill_config_form(self) -> None:
        settings = self.settings
        if settings is None:
            return

        def set_input(widget_id: str, value: object) -> None:
            try:
                self.query_one(f"#{widget_id}", Input).value = "" if value is None else str(value)
            except Exception:
                pass

        set_input("cfg-input-dir", settings.input_dir)
        set_input("cfg-music-dir", settings.music_dir)
        set_input("cfg-archive-dir", settings.archive_dir)
        remote = settings.remote
        try:
            self.query_one("#cfg-remote-enabled", Checkbox).value = remote is not None
        except Exception:
            pass
        if remote is not None:
            try:
                self.query_one("#cfg-remote-mode", Select).value = remote.mode
            except Exception:
                pass
            set_input("cfg-remote-path", remote.path)
            set_input("cfg-remote-archive", remote.archive_path)
            set_input("cfg-remote-host", remote.host)
            set_input("cfg-remote-user", remote.user)
            set_input("cfg-remote-port", remote.port)
            set_input("cfg-remote-key", remote.ssh_key or "")
        nav = settings.navidrome
        if nav is not None:
            set_input("cfg-navidrome-url", nav.url)
            set_input("cfg-navidrome-user", nav.user)
            if nav.password_file:
                self.log_line(f"Mot de passe Navidrome : {nav.password_file}")

    def _input_value(self, widget_id: str) -> str:
        return self.query_one(f"#{widget_id}", Input).value.strip()

    def save_config(self) -> None:
        input_raw = self._input_value("cfg-input-dir")
        music_raw = self._input_value("cfg-music-dir")
        archive_raw = self._input_value("cfg-archive-dir")
        if not all((input_raw, music_raw, archive_raw)):
            self.notify("Les trois dossiers locaux sont requis.", severity="error")
            return
        input_dir = Path(input_raw).expanduser()
        music_dir = Path(music_raw).expanduser()
        archive_dir = Path(archive_raw).expanduser()

        current_remote = self.settings.remote if self.settings else None
        remote = None
        try:
            enabled = self.query_one("#cfg-remote-enabled", Checkbox).value
        except Exception:
            enabled = False
        if enabled:
            mode = str(self.query_one("#cfg-remote-mode", Select).value or "nfs")
            remote_path = self._input_value("cfg-remote-path")
            remote_archive = self._input_value("cfg-remote-archive")
            if not remote_path or not remote_archive:
                self.notify("Les chemins distants Music et Archive sont requis.", severity="error")
                return
            host = self._input_value("cfg-remote-host")
            user = self._input_value("cfg-remote-user")
            if mode in {"container", "ssh"} and (not host or not user):
                self.notify("Hôte et utilisateur SSH requis en mode SSH/container.", severity="error")
                return
            try:
                port = int(self._input_value("cfg-remote-port") or "2222")
            except ValueError:
                self.notify("Port SSH invalide.", severity="error")
                return
            remote = cli.RemoteSettings(
                host=host,
                user=user,
                path=remote_path,
                archive_path=remote_archive,
                port=port,
                ssh_key=self._input_value("cfg-remote-key") or None,
                delete=current_remote.delete if current_remote else False,
                scan_mode=current_remote.scan_mode if current_remote else "none",
                mode=mode,
            )

        nav_url = self._input_value("cfg-navidrome-url")
        nav_user = self._input_value("cfg-navidrome-user")
        current_nav = self.settings.navidrome if self.settings else None
        navidrome = None
        if nav_url or nav_user:
            if not nav_url or not nav_user:
                self.notify("URL et utilisateur Navidrome sont requis ensemble.", severity="error")
                return
            password = self._input_value("cfg-navidrome-password")
            password_file = current_nav.password_file if current_nav else None
            if password:
                target = self.app_dir / "config" / "navidrome_password"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(password, encoding="utf-8")
                try:
                    target.chmod(0o600)
                except OSError:
                    pass
                password_file = str(target)
            navidrome = cli.NavidromeSettings(
                url=nav_url,
                user=nav_user,
                password_file=password_file,
                client=current_nav.client if current_nav else "music-forge",
            )

        keep_tags = self.settings.keep_tags if self.settings else cli.DEFAULT_KEEP_TAGS
        settings = cli.Settings(
            input_dir.resolve(),
            music_dir.resolve(),
            archive_dir.resolve(),
            keep_tags=keep_tags,
            remote=remote,
            navidrome=navidrome,
        )
        try:
            cli.save_settings(self.app_dir, settings)
        except cli.ConfigError as exc:
            self.notify(str(exc), severity="error")
            return
        self.settings = settings
        self.notify("Configuration enregistrée.", severity="information")
        self.log_line(f"Configuration enregistrée : {cli.config_path(self.app_dir)}")
        self.load_index()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "config-save":
            self.save_config()

    def action_refresh_navidrome(self) -> None:
        self._start_action("navidrome", ["--refresh-navidrome"], "Scan Navidrome...")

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
