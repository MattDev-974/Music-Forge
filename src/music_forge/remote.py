# -*- coding: utf-8 -*-
"""Synchronisation bidirectionnelle avec un serveur Navidrome distant."""

from __future__ import annotations

import base64
import datetime as dt
import os
import shlex
import shutil
import socket
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .lock import library_lock

SCAN_MODES = {"container", "none"}
REMOTE_MODES = {"container", "nfs", "ssh"}
SYNC_MODES = {"push", "pull", "sync"}
CONFLICT_MODES = {"ask", "skip", "push", "pull"}


@dataclass
class RemoteSettings:
    host: str = ""
    user: str = ""
    path: str = "/music"
    archive_path: str = "/archive"
    port: int = 2222
    ssh_key: str | None = None
    delete: bool = False
    scan_mode: str = "container"
    mode: str = "container"

    @property
    def target(self) -> str:
        return f"{self.user}@{self.host}"

    @property
    def destination(self) -> str:
        return f"{self.target}:{self.path.rstrip('/')}/"

    @property
    def archive_destination(self) -> str:
        return f"{self.target}:{self.archive_path.rstrip('/')}/"


@dataclass
class RemoteInventory:
    albums: list[str]
    archives: list[str]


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


def _rsync_local(
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
) -> list[str]:
    command = [
        "rsync",
        "-rlptD",
        "-s",
        "--partial",
        "--human-readable",
        "--info=progress2",
        "--chmod=D755,F644",
    ]
    if dry_run:
        command.append("--dry-run")
    if delete:
        command.append("--delete")
    if bwlimit:
        command += ["--bwlimit", bwlimit]
    return command


def _rsync_base(
    remote: RemoteSettings,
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
    return command


def rsync_push(
    remote: RemoteSettings,
    local_path: Path,
    remote_path: str,
    is_dir: bool = True,
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
) -> list[str]:
    if remote.mode == "nfs":
        destination = Path(remote_path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if is_dir:
            destination.mkdir(parents=True, exist_ok=True)
        source = str(local_path.resolve())
        target = str(destination.resolve())
        if is_dir:
            source += "/"
            target += "/"
        return _rsync_local(dry_run, delete, bwlimit) + [source, target]
    source = str(local_path.resolve())
    destination = f"{remote.target}:{remote_path.rstrip('/')}"
    if is_dir:
        source += "/"
        destination += "/"
    return _rsync_base(remote, dry_run, delete, bwlimit) + [source, destination]


def rsync_pull(
    remote: RemoteSettings,
    remote_path: str,
    local_path: Path,
    is_dir: bool = True,
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
) -> list[str]:
    if remote.mode == "nfs":
        source = str(Path(remote_path).resolve())
        destination = str(local_path.resolve())
        if is_dir:
            source += "/"
            destination += "/"
        local_path.parent.mkdir(parents=True, exist_ok=True)
        return _rsync_local(dry_run, delete, bwlimit) + [source, destination]
    source = f"{remote.target}:{remote_path.rstrip('/')}"
    destination = str(local_path.resolve())
    if is_dir:
        source += "/"
        destination += "/"
        local_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        local_path.parent.mkdir(parents=True, exist_ok=True)
    return _rsync_base(remote, dry_run, delete, bwlimit) + [source, destination]


def rsync_differs(
    remote: RemoteSettings,
    local_path: Path,
    remote_path: str,
    is_dir: bool = True,
) -> bool | None:
    """True si local et distant diffèrent, False si identiques, None si erreur."""
    source = str(local_path.resolve())
    if remote.mode == "nfs":
        destination = str(Path(remote_path).resolve())
        command = [
            "rsync",
            "-rlptD",
            "-s",
            "-n",
            "-i",
            "--itemize-changes",
            source,
            destination,
        ]
    else:
        ssh = shlex.join(ssh_base(remote))
        destination = f"{remote.target}:{remote_path.rstrip('/')}"
        command = [
            "rsync",
            "-rlptD",
            "-s",
            "-n",
            "-i",
            "--itemize-changes",
            "-e",
            ssh,
            source,
            destination,
        ]
    if is_dir:
        command[-2] += "/"
        command[-1] += "/"
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def remote_scan_command(remote: RemoteSettings) -> list[str]:
    quoted = shlex.quote(remote.path.rstrip("/") or "/")
    return ssh_command(remote, f"find {quoted} -type d -print")


def remote_archive_scan_command(remote: RemoteSettings) -> list[str]:
    quoted = shlex.quote(remote.archive_path.rstrip("/") or "/")
    return ssh_command(remote, f"find {quoted} -type f -name '*.zip' -print")


def _capture(command: list[str]) -> subprocess.CompletedProcess[str] | None:
    print(f"$ {shlex.join(command)}")
    try:
        return subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError as exc:
        print(f"[ERREUR] Commande distante impossible : {exc}")
        return None


def _relative_paths(output: str, root: str, only_top_level: bool = False) -> list[str]:
    prefix = root.rstrip("/") + "/"
    base = root.rstrip("/")
    paths: list[str] = []
    for line in output.splitlines():
        item = line.strip()
        if not item:
            continue
        if item.startswith(prefix):
            item = item[len(prefix):]
        elif item.startswith(base):
            item = item[len(base):].lstrip("/")
        if not item or ".." in item.split("/"):
            continue
        if only_top_level and "/" in item:
            continue
        if not only_top_level and item.count("/") != 1:
            continue
        paths.append(item)
    return paths


def _scan_nfs(remote: RemoteSettings) -> RemoteInventory | None:
    music = Path(remote.path)
    archive = Path(remote.archive_path)
    if not music.is_dir():
        print(f"[ERREUR] Bibliothèque distante introuvable : {music}")
        return None
    albums: list[str] = []
    try:
        for artist_dir in sorted(music.iterdir(), key=lambda item: item.name.lower()):
            if not artist_dir.is_dir() or artist_dir.name.startswith("."):
                continue
            for album_dir in sorted(artist_dir.iterdir(), key=lambda item: item.name.lower()):
                if album_dir.is_dir() and not album_dir.name.startswith("."):
                    albums.append(f"{artist_dir.name}/{album_dir.name}")
    except OSError as exc:
        print(f"[ERREUR] Scan local distant impossible : {exc}")
        return None
    archives: list[str] = []
    if archive.is_dir():
        archives = sorted(path.name for path in archive.glob("*.zip") if path.is_file())
    return RemoteInventory(albums=albums, archives=archives)


def run_remote_scan(remote: RemoteSettings) -> RemoteInventory | None:
    if remote.mode == "nfs":
        return _scan_nfs(remote)
    result = _capture(remote_scan_command(remote))
    if result is None or result.returncode != 0:
        if result is not None:
            detail = (result.stderr or "").strip()
            print(f"[ERREUR] Scan musique distant échoué (code {result.returncode}).")
            if detail:
                print(detail)
        return None
    albums = _relative_paths(result.stdout, remote.path)

    result = _capture(remote_archive_scan_command(remote))
    if result is None or result.returncode != 0:
        print("[AVERTISSEMENT] Scan des archives distantes impossible ; archives ignorées.")
        archives: list[str] = []
    else:
        archives = _relative_paths(result.stdout, remote.archive_path, only_top_level=True)
    return RemoteInventory(albums=albums, archives=archives)


@contextmanager
def remote_lock(remote: RemoteSettings, owner: str | None = None):
    """Verrou distant partagé avec le worker."""
    if remote.mode == "nfs":
        with library_lock(Path(remote.path), ".music-forge.lock") as acquired:
            yield acquired
        return
    owner = owner or f"pc:{socket.gethostname()}:{os.getpid()}"
    if remote.mode == "ssh":
        lock_path = remote.path.rstrip("/") + "/.music-forge.lock"
        lock_command = ssh_command(remote, f"mkdir {shlex.quote(lock_path)}")
        try:
            result = subprocess.run(lock_command, capture_output=True, text=True, check=False)
        except OSError:
            yield False
            return
        if result.returncode != 0:
            yield False
            return
        try:
            yield True
        finally:
            release = ssh_command(remote, f"rm -rf -- {shlex.quote(lock_path)}")
            try:
                subprocess.run(release, capture_output=True, text=True, check=False)
            except OSError:
                pass
        return
    encoded = base64.b64encode(owner.encode("utf-8")).decode("ascii")
    lock = ssh_command(remote, f"lock {encoded}")
    try:
        result = subprocess.run(lock, capture_output=True, text=True, check=False)
    except OSError:
        result = None
    if result is None or result.returncode != 0:
        yield False
        return
    try:
        yield True
    finally:
        unlock = ssh_command(remote, f"unlock {encoded}")
        try:
            subprocess.run(unlock, capture_output=True, text=True, check=False)
        except OSError:
            pass


def remote_lock_active(remote: RemoteSettings) -> bool | None:
    """True si le worker tient le verrou distant, None si vérification impossible."""
    if remote.mode == "nfs":
        return (Path(remote.path) / ".music-forge.lock").exists()
    if remote.mode == "ssh":
        lock_path = remote.path.rstrip("/") + "/.music-forge.lock"
        command = ssh_command(remote, f"test -d {shlex.quote(lock_path)} && echo yes")
        try:
            result = subprocess.run(command, capture_output=True, text=True, check=False)
        except OSError:
            return None
        return bool(result.stdout.strip())
    command = ssh_command(
        remote,
        f"find {shlex.quote(remote.path.rstrip('/') or '/')} -maxdepth 1 -name .music-forge.lock -print",
    )
    try:
        result = subprocess.run(command, capture_output=True, text=True, check=False)
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return bool(result.stdout.strip())


def delete_album_command(remote: RemoteSettings, relative_path: str) -> list[str]:
    encoded = base64.b64encode(relative_path.encode("utf-8")).decode("ascii")
    return ssh_command(remote, f"delete-album {encoded}")


def _delete_album(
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
    if remote.mode == "ssh":
        target = remote.path.rstrip("/") + "/" + relative
        command = ssh_command(remote, f"rm -rf -- {shlex.quote(target)}")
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
        print(f"Album distant supprimé : {relative}")
        return 0
    if remote.mode == "nfs":
        target = Path(remote.path) / relative
        if dry_run:
            print(f"Simulation : suppression de {target}")
            return 0
        if not target.is_dir():
            print(f"[ERREUR] Album distant introuvable : {target}")
            return 1
        try:
            shutil.rmtree(target)
        except OSError as exc:
            print(f"[ERREUR] Suppression impossible : {exc}")
            return 1
        if db_path is not None and db_path.is_file():
            try:
                from .library import db as library_db

                library_db.remove_remote_album(db_path, relative)
            except Exception:
                pass
        print(f"Album distant supprimé : {relative}")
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
    if remote.mode in {"nfs", "ssh"} or remote.scan_mode == "none":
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


def _conflict_choice(label: str, policy: str) -> str:
    if policy in {"push", "pull", "skip"}:
        return policy
    if not sys.stdin.isatty():
        print(f"[CONFLIT] {label} : ignoré (mode non interactif).")
        return "skip"
    print(f"\n[CONFLIT] {label}")
    print("  [p] Envoyer le local")
    print("  [r] Récupérer le distant")
    print("  [s] Ignorer")
    try:
        answer = input("Choix [s] : ").strip().lower()
    except EOFError:
        answer = ""
    return {"p": "push", "push": "push", "r": "pull", "pull": "pull"}.get(answer, "skip")


def _record(db_path: Path | None, path: Path, started_at: str, status: str, error: str | None = None) -> None:
    if db_path is None or not db_path.is_file():
        return
    try:
        from .library import db as library_db

        library_db.record_transfer(db_path, path, started_at, status, error)
    except Exception:
        pass


def _sync_album_push(
    remote: RemoteSettings,
    local_path: Path,
    relative: str,
    db_path: Path | None,
    dry_run: bool,
    delete: bool,
    bwlimit: str | None,
) -> int:
    destination = f"{remote.path.rstrip('/')}/{relative}"
    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"\n[PUSH] {relative}")
    code = _run(
        rsync_push(remote, local_path, destination, is_dir=True, dry_run=dry_run, delete=delete, bwlimit=bwlimit),
        dry_run=dry_run,
    )
    if code == 0 and not dry_run and db_path is not None:
        try:
            from .library import db as library_db

            library_db.mark_remote_synced(db_path, local_path)
        except Exception:
            pass
    _record(db_path, local_path, started_at, "success" if code == 0 else "failed", None if code == 0 else f"rsync code {code}")
    return code


def _sync_album_pull(
    remote: RemoteSettings,
    local_path: Path,
    relative: str,
    db_path: Path | None,
    dry_run: bool,
    delete: bool,
    bwlimit: str | None,
) -> int:
    source = f"{remote.path.rstrip('/')}/{relative}"
    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"\n[PULL] {relative}")
    code = _run(
        rsync_pull(remote, source, local_path, is_dir=True, dry_run=dry_run, delete=delete, bwlimit=bwlimit),
        dry_run=dry_run,
    )
    _record(db_path, local_path, started_at, "success" if code == 0 else "failed", None if code == 0 else f"rsync code {code}")
    return code


def _sync_archive_push(
    remote: RemoteSettings,
    local_path: Path,
    db_path: Path | None,
    dry_run: bool,
    bwlimit: str | None,
) -> int:
    destination = f"{remote.archive_path.rstrip('/')}/{local_path.name}"
    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"\n[PUSH ARCHIVE] {local_path.name}")
    code = _run(
        rsync_push(remote, local_path, destination, is_dir=False, dry_run=dry_run, bwlimit=bwlimit),
        dry_run=dry_run,
    )
    _record(db_path, local_path, started_at, "success" if code == 0 else "failed", None if code == 0 else f"rsync code {code}")
    return code


def _sync_archive_pull(
    remote: RemoteSettings,
    local_path: Path,
    db_path: Path | None,
    dry_run: bool,
    bwlimit: str | None,
) -> int:
    source = f"{remote.archive_path.rstrip('/')}/{local_path.name}"
    started_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    print(f"\n[PULL ARCHIVE] {local_path.name}")
    code = _run(
        rsync_pull(remote, source, local_path, is_dir=False, dry_run=dry_run, bwlimit=bwlimit),
        dry_run=dry_run,
    )
    _record(db_path, local_path, started_at, "success" if code == 0 else "failed", None if code == 0 else f"rsync code {code}")
    return code


def _sync_bidirectional(
    music_dir: Path,
    archive_dir: Path,
    remote: RemoteSettings,
    inventory: RemoteInventory,
    db_path: Path | None = None,
    mode: str = "sync",
    conflict: str = "ask",
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
) -> int:
    if mode not in SYNC_MODES:
        print(f"[ERREUR] Mode de synchronisation inconnu : {mode}")
        return 1
    if conflict not in CONFLICT_MODES:
        print(f"[ERREUR] Politique de conflit inconnue : {conflict}")
        return 1
    for tool in ("rsync", "ssh"):
        if shutil.which(tool) is None:
            print(f"[ERREUR] {tool} est requis pour la synchronisation distante.")
            return 1

    local_albums: dict[str, Path] = {}
    if db_path is not None and db_path.is_file():
        try:
            from .library import db as library_db

            for row in library_db.list_albums(db_path):
                try:
                    relative = row.path.resolve().relative_to(music_dir.resolve()).as_posix()
                except ValueError:
                    continue
                local_albums[relative] = row.path
        except Exception:
            pass
    if not local_albums and music_dir.is_dir():
        for album_dir in sorted(music_dir.glob("*/*")):
            if album_dir.is_dir():
                local_albums[album_dir.relative_to(music_dir).as_posix()] = album_dir

    local_archives = {path.name: path for path in archive_dir.glob("*.zip") if path.is_file()}
    remote_albums = set(inventory.albums)
    remote_archives = set(inventory.archives)
    all_albums = sorted(set(local_albums) | remote_albums)
    all_archives = sorted(set(local_archives) | remote_archives)

    print("Synchronisation bidirectionnelle")
    print(f"  Albums locaux   : {len(local_albums)}")
    print(f"  Albums distants : {len(remote_albums)}")
    print(f"  Archives locales: {len(local_archives)}")
    print(f"  Archives distantes: {len(remote_archives)}")
    print(f"  Mode : {mode} | conflits : {conflict}")
    if dry_run:
        print("  Simulation : aucun fichier ne sera modifié.")
    if delete:
        print("  --delete activé")

    errors = 0
    music_changed = False
    for relative in all_albums:
        local_path = local_albums.get(relative)
        remote_exists = relative in remote_albums
        action: str | None = None
        if local_path is not None and not remote_exists:
            action = "push" if mode in {"push", "sync"} else None
        elif local_path is None and remote_exists:
            action = "pull" if mode in {"pull", "sync"} else None
        elif local_path is not None and remote_exists:
            differs = rsync_differs(remote, local_path, f"{remote.path.rstrip('/')}/{relative}", is_dir=True)
            if differs is None:
                print(f"[ERREUR] Impossible de comparer l'album {relative}.")
                errors += 1
                continue
            if not differs:
                continue
            if mode == "push":
                action = "push"
            elif mode == "pull":
                action = "pull"
            else:
                action = _conflict_choice(f"Album {relative}", conflict)
        if action is None:
            continue
        if action == "push":
            local_path = local_path or music_dir / relative
            if not local_path.is_dir():
                print(f"[ERREUR] Album local introuvable : {local_path}")
                errors += 1
                continue
            code = _sync_album_push(remote, local_path, relative, db_path, dry_run, delete, bwlimit)
            music_changed = music_changed or code == 0 and not dry_run
        elif action == "pull":
            local_path = local_path or music_dir / relative
            code = _sync_album_pull(remote, local_path, relative, db_path, dry_run, delete, bwlimit)
            music_changed = music_changed or code == 0 and not dry_run
        else:
            continue
        if code != 0:
            errors += 1

    for name in all_archives:
        if "/" in name or ".." in name.split("/"):
            continue
        local_path = local_archives.get(name)
        remote_exists = name in remote_archives
        action: str | None = None
        if local_path is not None and not remote_exists:
            action = "push" if mode in {"push", "sync"} else None
        elif local_path is None and remote_exists:
            action = "pull" if mode in {"pull", "sync"} else None
        elif local_path is not None and remote_exists:
            differs = rsync_differs(
                remote,
                local_path,
                f"{remote.archive_path.rstrip('/')}/{name}",
                is_dir=False,
            )
            if differs is None:
                print(f"[ERREUR] Impossible de comparer l'archive {name}.")
                errors += 1
                continue
            if not differs:
                continue
            if mode == "push":
                action = "push"
            elif mode == "pull":
                action = "pull"
            else:
                action = _conflict_choice(f"Archive {name}", conflict)
        if action == "push":
            local_path = local_path or archive_dir / name
            if not local_path.is_file():
                print(f"[ERREUR] Archive locale introuvable : {local_path}")
                errors += 1
                continue
            code = _sync_archive_push(remote, local_path, db_path, dry_run, bwlimit)
        elif action == "pull":
            local_path = local_path or archive_dir / name
            code = _sync_archive_pull(remote, local_path, db_path, dry_run, bwlimit)
        else:
            continue
        if code != 0:
            errors += 1

    if music_changed and not dry_run:
        command = scan_command(remote)
        if command is not None:
            print("\nMise à jour de Navidrome...")
            if _run(command) != 0:
                print("[AVERTISSEMENT] Scan Navidrome échoué.")
                errors += 1
    print("\nSynchronisation terminée." if errors == 0 else "\nSynchronisation terminée avec erreurs.")
    return 1 if errors else 0


def _sync_albums(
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

    errors = 0
    for album_dir in albums:
        try:
            relative = album_dir.resolve().relative_to(music_dir.resolve()).as_posix()
        except ValueError:
            print(f"[ERREUR] Album hors bibliothèque : {album_dir}")
            return 1
        code = _sync_album_push(remote, album_dir, relative, db_path, dry_run, delete, bwlimit)
        if code != 0:
            errors += 1

    if not dry_run:
        command = scan_command(remote)
        if command is not None:
            print("\nDéclenchement du scan Navidrome...")
            if _run(command) != 0:
                print("[AVERTISSEMENT] Transfert terminé mais le scan Navidrome a échoué.")
                errors += 1

    print("\nSynchronisation terminée." if errors == 0 else "\nSynchronisation terminée avec erreurs.")
    return 1 if errors else 0


def delete_album(
    remote: RemoteSettings,
    relative_path: str,
    db_path: Path | None = None,
    dry_run: bool = False,
    assume_yes: bool = False,
    use_lock: bool = True,
) -> int:
    if not use_lock or dry_run:
        return _delete_album(remote, relative_path, db_path, dry_run, assume_yes)
    with remote_lock(remote) as acquired:
        if not acquired:
            print("[ERREUR] Le serveur est occupé par un autre importateur.")
            return 1
        return _delete_album(remote, relative_path, db_path, dry_run, assume_yes)


def sync_bidirectional(
    music_dir: Path,
    archive_dir: Path,
    remote: RemoteSettings,
    inventory: RemoteInventory,
    db_path: Path | None = None,
    mode: str = "sync",
    conflict: str = "ask",
    dry_run: bool = False,
    delete: bool = False,
    bwlimit: str | None = None,
    use_lock: bool = True,
) -> int:
    if not use_lock or dry_run:
        return _sync_bidirectional(
            music_dir, archive_dir, remote, inventory, db_path, mode, conflict, dry_run, delete, bwlimit
        )
    with remote_lock(remote) as acquired:
        if not acquired:
            print("[ERREUR] Le serveur est occupé par un autre importateur.")
            return 1
        return _sync_bidirectional(
            music_dir, archive_dir, remote, inventory, db_path, mode, conflict, dry_run, delete, bwlimit
        )


def sync_albums(
    music_dir: Path,
    remote: RemoteSettings,
    albums: list[Path],
    db_path: Path | None = None,
    dry_run: bool = False,
    delete: bool = False,
    assume_yes: bool = False,
    bwlimit: str | None = None,
    use_lock: bool = True,
) -> int:
    if not use_lock or dry_run:
        return _sync_albums(music_dir, remote, albums, db_path, dry_run, delete, assume_yes, bwlimit)
    with remote_lock(remote) as acquired:
        if not acquired:
            print("[ERREUR] Le serveur est occupé par un autre importateur.")
            return 1
        return _sync_albums(music_dir, remote, albums, db_path, dry_run, delete, assume_yes, bwlimit)
