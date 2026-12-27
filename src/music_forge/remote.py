# -*- coding: utf-8 -*-
"""Synchronisation de la bibliothèque vers un conteneur Navidrome distant."""

from __future__ import annotations

import base64
import datetime as dt
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

SCAN_MODES = {"container", "none"}


@dataclass
class RemoteSettings:
    host: str
    user: str
    path: str = "/music"
    port: int = 2222
    ssh_key: str | None = None
    delete: bool = False
    scan_mode: str = "container"

    @property
    def target(self) -> str:
        return f"{self.user}@{self.host}"

    @property
    def destination(self) -> str:
        return f"{self.target}:{self.path.rstrip('/')}/"


def ssh_base(remote: RemoteSettings) -> list[str]:
    command = [
        "ssh",
        "-p",
        str(remote.port),
        "-o",
        "BatchMode=yes",
        "-o",
        "ConnectTimeout=10",
        "-o",
        "StrictHostKeyChecking=accept-new",
    ]
    if remote.ssh_key:
        command += ["-i", str(Path(remote.ssh_key).expanduser())]
    return command


def ssh_command(remote: RemoteSettings, command: str) -> list[str]:
    return ssh_base(remote) + [remote.target, command]


def rsync_command(
    remote: RemoteSettings,
    source: Path,
    destination: str | None = None,
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
) -> list[str]:
    ssh = shlex.join(ssh_base(remote))
    command = [
        "rsync",
        "-rlptD",
        "-s",
        "--partial",
        "--human-readable",
        "--info=progress2",
        "--chmod=D755,F644",
        "-e",
        ssh,
    ]
    if dry_run:
        command.append("--dry-run")
    if delete:
        command.append("--delete")
    if bwlimit:
        command += ["--bwlimit", bwlimit]
    command += [str(source.resolve()) + "/", destination or remote.destination]
    return command


def remote_scan_command(remote: RemoteSettings) -> list[str]:
    quoted = shlex.quote(remote.path.rstrip("/") or "/")
    return ssh_command(
        remote,
        f"find {quoted} -type d -print",
    )


def delete_album_command(remote: RemoteSettings, relative_path: str) -> list[str]:
    encoded = base64.b64encode(relative_path.encode("utf-8")).decode("ascii")
    return ssh_command(remote, f"delete-album {encoded}")


def delete_album(
    remote: RemoteSettings,
    relative_path: str,
    db_path: Path | None = None,
    dry_run: bool = False,
    assume_yes: bool = False,
) -> int:
    relative = relative_path.strip().strip("/")
    if relative.count("/") != 1 or ".." in relative.split("/"):
        print(f"[ERREUR] Chemin d'album distant invalide : {relative_path}")
        return 1
    if not dry_run and not assume_yes:
        try:
            first = input(
                f"Supprimer l'album distant « {relative} » ? [o/N] "
            ).strip().lower()
            if first not in {"o", "oui", "y", "yes"}:
                print("Suppression annulée.")
                return 0
            second = input(
                "Confirmer DÉFINITIVEMENT la suppression distante ? [o/N] "
            ).strip().lower()
            if second not in {"o", "oui", "y", "yes"}:
                print("Suppression annulée.")
                return 0
        except EOFError:
            print("Suppression annulée.")
            return 0
    command = delete_album_command(remote, relative)
    print(f"$ {shlex.join(command)}")
    if dry_run:
        print("Simulation : aucun album distant supprimé.")
        return 0
    try:
        result = subprocess.run(command, check=False)
    except OSError as exc:
        print(f"[ERREUR] Suppression distante impossible : {exc}")
        return 1
    if result.returncode != 0:
        print("[ERREUR] Suppression distante échouée.")
        return result.returncode
    if db_path is not None and db_path.is_file():
        try:
            from .library import db as library_db

            library_db.remove_remote_album(db_path, relative)
        except Exception:
            pass
    command = scan_command(remote)
    if command is not None:
        print("Mise à jour de Navidrome...")
        code = _run(command)
        if code != 0:
            print("[AVERTISSEMENT] Album supprimé mais le scan Navidrome a échoué.")
    print(f"Album distant supprimé : {relative}")
    return 0


def scan_command(remote: RemoteSettings) -> list[str] | None:
    if remote.scan_mode == "none":
        return None
    return ssh_command(remote, "scan")


def _run(command: list[str], dry_run: bool = False) -> int:
    print(f"$ {shlex.join(command)}")
    if dry_run and command[0] == "rsync":
        print("  (rsync --dry-run : aucun fichier ne sera transféré)")
    try:
        result = subprocess.run(command, check=False)
    except FileNotFoundError as exc:
        print(f"[ERREUR] Commande introuvable : {exc}")
        return 127
    except OSError as exc:
        print(f"[ERREUR] Exécution impossible : {exc}")
        return 1
    return result.returncode


def run_remote_scan(remote: RemoteSettings) -> list[str] | None:
    command = remote_scan_command(remote)
    print(f"$ {shlex.join(command)}")
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        print(f"[ERREUR] Scan distant impossible : {exc}")
        return None
    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        print(f"[ERREUR] Scan distant échoué (code {result.returncode}).")
        if detail:
            print(detail)
        return None
    prefix = remote.path.rstrip("/") + "/"
    root = remote.path.rstrip("/")
    paths: list[str] = []
    for line in result.stdout.splitlines():
        item = line.strip()
        if not item:
            continue
        if item.startswith(prefix):
            item = item[len(prefix):]
        elif item.startswith(root):
            item = item[len(root):].lstrip("/")
        if item and item.count("/") == 1:
            paths.append(item)
    return paths


def sync_albums(
    music_dir: Path,
    remote: RemoteSettings,
    albums: list[Path],
    db_path: Path | None = None,
    dry_run: bool = False,
    delete: bool = False,
    assume_yes: bool = False,
    bwlimit: str | None = None,
) -> int:
    for tool in ("rsync", "ssh"):
        if shutil.which(tool) is None:
            print(f"[ERREUR] {tool} est requis pour la synchronisation distante.")
            return 1
    if not albums:
        print("Aucun album à synchroniser.")
        return 0

    if delete and not dry_run and not assume_yes:
        try:
            answer = input(
                "Supprimer les fichiers distants absents en local ? [o/N] "
            ).strip().lower()
        except EOFError:
            answer = ""
        if answer not in {"o", "oui", "y", "yes"}:
            print("Suppression distante annulée ; synchronisation sans --delete.")
            delete = False

    print("Synchronisation distante")
    print(f"  Source : {music_dir}")
    print(f"  Cible  : {remote.destination}")
    print(f"  Albums : {len(albums)}")
    if delete:
        print("  Mode   : miroir (--delete)")
    if dry_run:
        print("  Mode   : simulation (--dry-run)")

    code = 0
    for album_dir in albums:
        try:
            relative = album_dir.resolve().relative_to(music_dir.resolve()).as_posix()
        except ValueError:
            print(f"[ERREUR] Album hors bibliothèque : {album_dir}")
            return 1
        destination = f"{remote.destination}{relative}/"
        started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        print(f"\n[{relative}]")
        code = _run(
            rsync_command(
                remote,
                album_dir,
                destination=destination,
                dry_run=dry_run,
                delete=delete,
                bwlimit=bwlimit,
            ),
            dry_run=dry_run,
        )
        if code != 0:
            print(f"[ERREUR] Transfert échoué : {relative}")
            if not dry_run and db_path is not None and db_path.is_file():
                try:
                    from .library import db as library_db

                    library_db.record_transfer(
                        db_path, album_dir, started_at, "failed", f"rsync code {code}"
                    )
                except Exception:
                    pass
            return code
        if not dry_run and db_path is not None and db_path.is_file():
            try:
                from .library import db as library_db

                library_db.mark_remote_synced(db_path, album_dir)
                library_db.record_transfer(db_path, album_dir, started_at, "success")
            except Exception:
                pass

    if dry_run:
        print("\nSimulation terminée : aucun fichier transféré.")
        return 0

    command = scan_command(remote)
    if command is None:
        print("\nScan Navidrome non déclenché (scan_mode = none).")
    else:
        print("\nDéclenchement du scan Navidrome...")
        code = _run(command)
        if code != 0:
            print(
                "[AVERTISSEMENT] Transfert terminé mais le scan Navidrome a échoué.\n"
                "Vérifiez le script « scan » du conteneur music-sync."
            )
            return code

    if db_path is not None and db_path.is_file():
        try:
            from .library import db as library_db

            library_db.set_meta(
                db_path,
                "remote_synced_at",
                dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            )
        except Exception:
            pass

    print("\nSynchronisation terminée.")
    return 0
