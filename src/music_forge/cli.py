#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Music Forge — lanceur unique et configuration portable."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        tomllib = None  # type: ignore[assignment]

from . import __version__ as APP_VERSION
from . import importer as engine
from .library import db as library_db
from .media import TAGS_A_CONSERVER as DEFAULT_KEEP_TAGS
from .navidrome import NavidromeSettings
from .navidrome import scan as scan_navidrome
from .remote import (
    CONFLICT_MODES,
    REMOTE_MODES,
    SCAN_MODES,
    RemoteSettings,
    delete_album,
    run_remote_scan,
    sync_albums,
    sync_bidirectional,
)

APP_NAME = "Music Forge"
APP_SHORT = "MusicForge"
CONFIG_VERSION = 1


class ConfigError(RuntimeError):
    pass


@dataclass
class Settings:
    input_dir: Path
    music_dir: Path
    archive_dir: Path
    keep_tags: tuple[str, ...] = DEFAULT_KEEP_TAGS
    remote: RemoteSettings | None = None
    navidrome: NavidromeSettings | None = None


def get_version() -> str:
    """Version de Music Forge."""
    return APP_VERSION


def get_app_dir() -> Path:
    """Dossier de l'application, jamais le répertoire courant."""
    override = os.environ.get("MUSIC_FORGE_APP_DIR") or os.environ.get("NMF_APP_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    source_root = Path(__file__).resolve().parents[2]
    if (source_root / "pyproject.toml").is_file():
        return source_root
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return (data_home / "music-forge").resolve()


def config_path(app_dir: Path) -> Path:
    return app_dir / "config" / "settings.toml"


def internal_dirs(app_dir: Path) -> dict[str, Path]:
    return {
        "config": app_dir / "config",
        "temp": app_dir / "temp",
        "logs": app_dir / "logs",
        "quarantine": app_dir / "quarantine",
        "bin": app_dir / "bin",
    }


def ensure_internal_dirs(app_dir: Path) -> None:
    dirs = internal_dirs(app_dir)
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    (dirs["quarantine"] / "input").mkdir(exist_ok=True)
    (dirs["quarantine"] / "reports").mkdir(exist_ok=True)
    (dirs["quarantine"] / "recovery").mkdir(exist_ok=True)


def toml_string(value: str) -> str:
    return json.dumps(str(value), ensure_ascii=False)


def load_settings(app_dir: Path) -> Settings | None:
    path = config_path(app_dir)
    if not path.is_file():
        return None
    if tomllib is None:
        raise ConfigError("Lecture TOML impossible (Python sans tomllib).")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ConfigError(f"Configuration illisible : {exc}") from exc
    paths = data.get("paths")
    if not isinstance(paths, dict):
        raise ConfigError("La section [paths] est absente.")
    values = []
    for key in ("input_dir", "music_dir", "archive_dir"):
        value = paths.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(f"Le chemin « {key} » est absent ou vide.")
        values.append(Path(value).expanduser().resolve())

    tags = data.get("tags")
    if tags is None:
        keep_tags = DEFAULT_KEEP_TAGS
    elif not isinstance(tags, dict):
        raise ConfigError("La section [tags] est invalide.")
    else:
        keep = tags.get("keep", DEFAULT_KEEP_TAGS)
        if not isinstance(keep, list) or not all(isinstance(item, str) and item.strip() for item in keep):
            raise ConfigError("Le champ « keep » de [tags] doit être une liste de noms de tags.")
        keep_tags = tuple(item.strip().lower() for item in keep)

    remote: RemoteSettings | None = None
    remote_data = data.get("remote")
    if remote_data is not None:
        if not isinstance(remote_data, dict):
            raise ConfigError("La section [remote] est invalide.")
        if remote_data.get("enabled", False):
            mode = remote_data.get("mode", "container")
            if mode not in REMOTE_MODES:
                raise ConfigError(f"mode doit être : {', '.join(sorted(REMOTE_MODES))}.")
            host = remote_data.get("host", "")
            user = remote_data.get("user", "")
            path = remote_data.get("path", "/music")
            archive_path = remote_data.get("archive_path", "/archive")
            if mode in {"container", "ssh"}:
                if not isinstance(host, str) or not host.strip():
                    raise ConfigError("Le champ « host » de [remote] est absent.")
                if not isinstance(user, str) or not user.strip():
                    raise ConfigError("Le champ « user » de [remote] est absent.")
            if not isinstance(host, str):
                host = ""
            if not isinstance(user, str):
                user = ""
            if not isinstance(path, str) or not path.strip():
                raise ConfigError("Le champ « path » de [remote] est absent.")
            if not isinstance(archive_path, str) or not archive_path.strip():
                raise ConfigError("Le champ « archive_path » de [remote] est invalide.")
            port = remote_data.get("port", 2222)
            if not isinstance(port, int) or not 1 <= port <= 65535:
                raise ConfigError("Le champ « port » de [remote] est invalide.")
            ssh_key = remote_data.get("ssh_key")
            if ssh_key is not None and not isinstance(ssh_key, str):
                raise ConfigError("Le champ « ssh_key » de [remote] est invalide.")
            scan_mode = remote_data.get("scan_mode", "container")
            if scan_mode not in SCAN_MODES:
                raise ConfigError(f"scan_mode doit être : {', '.join(sorted(SCAN_MODES))}.")
            remote = RemoteSettings(
                host=host.strip(),
                user=user.strip(),
                path=path.strip(),
                archive_path=archive_path.strip(),
                port=port,
                mode=mode,
                ssh_key=ssh_key.strip() if isinstance(ssh_key, str) and ssh_key.strip() else None,
                delete=bool(remote_data.get("delete", False)),
                scan_mode=scan_mode,
            )
    navidrome: NavidromeSettings | None = None
    navidrome_data = data.get("navidrome")
    if navidrome_data is not None:
        if not isinstance(navidrome_data, dict):
            raise ConfigError("La section [navidrome] est invalide.")
        url = navidrome_data.get("url")
        user = navidrome_data.get("user")
        if not isinstance(url, str) or not url.strip():
            raise ConfigError("Le champ « url » de [navidrome] est absent.")
        if not isinstance(user, str) or not user.strip():
            raise ConfigError("Le champ « user » de [navidrome] est absent.")
        password_file = navidrome_data.get("password_file")
        if password_file is not None and not isinstance(password_file, str):
            raise ConfigError("Le champ « password_file » de [navidrome] est invalide.")
        client = navidrome_data.get("client", "music-forge")
        if not isinstance(client, str) or not client.strip():
            client = "music-forge"
        navidrome = NavidromeSettings(
            url=url.strip(),
            user=user.strip(),
            password_file=password_file.strip() if isinstance(password_file, str) and password_file.strip() else None,
            client=client.strip(),
        )
    return Settings(*values, keep_tags=keep_tags, remote=remote, navidrome=navidrome)


def settings_from_env() -> Settings | None:
    """Configuration serveur via variables d'environnement (Docker/Portainer)."""
    input_dir = os.environ.get("MUSIC_FORGE_INPUT_DIR")
    music_dir = os.environ.get("MUSIC_FORGE_MUSIC_DIR")
    archive_dir = os.environ.get("MUSIC_FORGE_ARCHIVE_DIR")
    if not all((input_dir, music_dir, archive_dir)):
        return None
    keep_tags_env = os.environ.get("MUSIC_FORGE_KEEP_TAGS")
    if keep_tags_env:
        keep_tags = tuple(tag.strip().lower() for tag in keep_tags_env.split(",") if tag.strip())
    else:
        keep_tags = DEFAULT_KEEP_TAGS
    navidrome = None
    url = os.environ.get("MUSIC_FORGE_NAVIDROME_URL")
    user = os.environ.get("MUSIC_FORGE_NAVIDROME_USER")
    if url and user:
        navidrome = NavidromeSettings(
            url=url,
            user=user,
            password_file=None,
            client=os.environ.get("MUSIC_FORGE_NAVIDROME_CLIENT", "music-forge"),
        )
    return Settings(
        Path(input_dir).expanduser().resolve(),
        Path(music_dir).expanduser().resolve(),
        Path(archive_dir).expanduser().resolve(),
        keep_tags=keep_tags,
        navidrome=navidrome,
    )


def save_settings(app_dir: Path, settings: Settings) -> None:
    path = config_path(app_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        try:
            shutil.copy2(path, backup)
        except OSError as exc:
            raise ConfigError(f"Sauvegarde de la configuration impossible : {exc}") from exc
    keep = "[" + ", ".join(toml_string(tag) for tag in settings.keep_tags) + "]"
    content = (
        f"version = {CONFIG_VERSION}\n\n"
        "[paths]\n"
        f"input_dir = {toml_string(settings.input_dir)}\n"
        f"music_dir = {toml_string(settings.music_dir)}\n"
        f"archive_dir = {toml_string(settings.archive_dir)}\n\n"
        "[tags]\n"
        f"keep = {keep}\n"
    )
    if settings.navidrome is not None:
        nav = settings.navidrome
        content += (
            "\n[navidrome]\n"
            f"url = {toml_string(nav.url)}\n"
            f"user = {toml_string(nav.user)}\n"
        )
        if nav.password_file:
            content += f"password_file = {toml_string(nav.password_file)}\n"
        content += f"client = {toml_string(nav.client)}\n"
    if settings.remote is not None:
        remote = settings.remote
        content += (
            "\n[remote]\n"
            "enabled = true\n"
            f"mode = {toml_string(remote.mode)}\n"
            f"path = {toml_string(remote.path)}\n"
            f"archive_path = {toml_string(remote.archive_path)}\n"
        )
        if remote.mode != "nfs":
            content += (
                f"host = {toml_string(remote.host)}\n"
                f"user = {toml_string(remote.user)}\n"
                f"port = {remote.port}\n"
            )
        if remote.ssh_key:
            content += f"ssh_key = {toml_string(remote.ssh_key)}\n"
        content += (
            f"delete = {'true' if remote.delete else 'false'}\n"
            f"scan_mode = {toml_string(remote.scan_mode)}\n"
        )
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_text(content, encoding="utf-8")
        os.replace(temporary, path)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise ConfigError(f"Écriture de la configuration impossible : {exc}") from exc


def is_within(child: Path, parent: Path) -> bool:
    try:
        return child.resolve().is_relative_to(parent.resolve())
    except (OSError, ValueError):
        return False


def validate_settings(settings: Settings) -> list[str]:
    errors: list[str] = []
    if not settings.input_dir.is_dir():
        errors.append(f"Le dossier d'entrée n'existe pas : {settings.input_dir}")
    if settings.input_dir.resolve() == settings.music_dir.resolve():
        errors.append("Le dossier d'entrée et la bibliothèque sont identiques.")
    if settings.input_dir.resolve() == settings.archive_dir.resolve():
        errors.append("Le dossier d'entrée et les archives sont identiques.")
    if settings.music_dir.resolve() == settings.archive_dir.resolve():
        errors.append("La bibliothèque et les archives sont identiques.")
    if is_within(settings.input_dir, settings.music_dir):
        errors.append("Le dossier d'entrée ne doit pas être dans la bibliothèque musicale.")
    if is_within(settings.input_dir, settings.archive_dir):
        errors.append("Le dossier d'entrée ne doit pas être dans les archives.")
    if is_within(settings.music_dir, settings.input_dir):
        errors.append("La bibliothèque ne doit pas être dans le dossier d'entrée.")
    if is_within(settings.archive_dir, settings.input_dir):
        errors.append("Les archives ne doivent pas être dans le dossier d'entrée.")
    if is_within(settings.archive_dir, settings.music_dir):
        errors.append("Les archives ne doivent pas être dans la bibliothèque musicale.")
    if is_within(settings.music_dir, settings.archive_dir):
        errors.append("La bibliothèque musicale ne doit pas être dans les archives.")
    for label, path in (("bibliothèque", settings.music_dir), ("archives", settings.archive_dir)):
        parent = path if path.exists() else path.parent
        if not parent.is_dir():
            errors.append(f"Le parent du dossier {label} n'existe pas : {parent}")
        elif not os.access(parent, os.W_OK):
            errors.append(f"Le dossier {label} n'est pas accessible en écriture : {parent}")
    return errors


def require_valid(settings: Settings) -> None:
    errors = validate_settings(settings)
    if errors:
        raise ConfigError("\n".join(errors))


def ensure_external_dirs(settings: Settings) -> None:
    require_valid(settings)
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    settings.archive_dir.mkdir(parents=True, exist_ok=True)


def print_configuration(settings: Settings, app_dir: Path) -> None:
    print("\nConfiguration active :")
    print(f"  Entrée ZIP       : {settings.input_dir}")
    print(f"  Sortie musicale : {settings.music_dir}")
    print(f"  Sortie archives  : {settings.archive_dir}")
    print(f"  Tags conservés   : {', '.join(settings.keep_tags) or '(aucun)'}")
    if settings.remote is None:
        print("  Distant          : non configuré")
    else:
        if settings.remote.mode == "nfs":
            print(f"  Distant          : NFS {settings.remote.path}")
        else:
            print(f"  Distant          : {settings.remote.user}@{settings.remote.host}:{settings.remote.path}")
        print(f"                     mode={settings.remote.mode} scan={settings.remote.scan_mode} delete={settings.remote.delete}")
    if settings.navidrome is None:
        print("  Navidrome API    : non configurée")
    else:
        print(f"  Navidrome API    : {settings.navidrome.url} (user={settings.navidrome.user})")
    print("\nDonnées internes :")
    print(f"  Temporaires      : {app_dir / 'temp'}")
    print(f"  Journaux         : {app_dir / 'logs'}")
    print(f"  Quarantaine      : {app_dir / 'quarantine'}")


def ask(prompt: str, default_yes: bool = True) -> bool:
    suffix = "[O/n]" if default_yes else "[o/N]"
    try:
        answer = input(f"{prompt} {suffix} ").strip().lower()
    except EOFError:
        return default_yes
    if not answer:
        return default_yes
    return answer in {"o", "oui", "y", "yes"}


def ask_path(prompt: str) -> Path | None:
    value = input(f"{prompt}\nChemin : ").strip()
    if not value:
        return None
    return Path(value).expanduser().resolve()


def select_folder(title: str) -> Path | None:
    """Sélecteur graphique système, avec repli texte."""
    env = dict(os.environ)
    if shutil.which("zenity") and (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        try:
            result = subprocess.run(
                ["zenity", "--file-selection", "--directory", f"--title={title}"],
                capture_output=True, text=True, timeout=600, check=False,
            )
            if result.returncode == 0 and result.stdout.strip():
                return Path(result.stdout.strip()).expanduser().resolve()
            return None
        except (OSError, subprocess.SubprocessError):
            pass
    if shutil.which("kdialog") and (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        try:
            result = subprocess.run(
                ["kdialog", "--getexistingdirectory", str(Path.home()), "--title", title],
                capture_output=True, text=True, timeout=600, check=False,
            )
            if result.returncode == 0 and result.stdout.strip():
                return Path(result.stdout.strip()).expanduser().resolve()
            return None
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        selected = filedialog.askdirectory(title=title, mustexist=True)
        root.destroy()
        if selected:
            return Path(selected).expanduser().resolve()
        return None
    except Exception:
        pass
    return ask_path(f"{title} (sélection graphique indisponible)")


def print_box(title: str, lines: list[str] | None = None) -> None:
    engine.print_box(title, lines or [])


def first_run(app_dir: Path) -> Settings | None:
    print_box(APP_NAME + " — PREMIER LANCEMENT", [
        "Sélectionnez les trois dossiers utilisés par l'application.",
        "Vos choix seront enregistrés pour les prochains lancements.",
    ])
    labels = [
        ("1/3", "Sélection du dossier contenant les ZIP", "Dossier des ZIP d'entrée"),
        ("2/3", "Sélection de la bibliothèque musicale", "Bibliothèque musicale"),
        ("3/3", "Sélection du dossier des archives", "Dossier des archives ZIP propres"),
    ]
    paths: list[Path] = []
    for number, label, title in labels:
        print(f"\n[{number}] {label}...")
        selected = select_folder(title)
        if selected is None:
            print("Sélection annulée.")
            return None
        paths.append(selected)
    settings = Settings(*paths)
    errors = validate_settings(settings)
    if errors:
        print("\nConfiguration invalide :")
        for error in errors:
            print(f"  - {error}")
        return None
    print("\nConfiguration :")
    print(f"\n  Entrée ZIP       : {settings.input_dir}")
    print(f"  Sortie musicale : {settings.music_dir}")
    print(f"  Sortie archives  : {settings.archive_dir}")
    if not ask("\nEnregistrer et commencer le traitement ?", True):
        print("Configuration non enregistrée.")
        return None
    try:
        save_settings(app_dir, settings)
    except ConfigError as exc:
        print(f"[ERREUR] {exc}")
        return None
    print(f"\nConfiguration enregistrée dans {config_path(app_dir)}")
    return settings


def configure(app_dir: Path, current: Settings | None) -> Settings | None:
    print_box(APP_NAME + " — RECONFIGURATION")
    values = {
        "input": current.input_dir if current else None,
        "music": current.music_dir if current else None,
        "archive": current.archive_dir if current else None,
    }
    while True:
        print("\n[1] Entrée ZIP       :", values["input"] or "(non défini)")
        print("[2] Sortie musicale :", values["music"] or "(non défini)")
        print("[3] Sortie archives  :", values["archive"] or "(non défini)")
        print("\n  [1] Modifier l'entrée ZIP")
        print("  [2] Modifier la sortie musicale")
        print("  [3] Modifier la sortie des archives")
        print("  [4] Modifier les trois dossiers")
        print("  [E] Enregistrer")
        print("  [Q] Annuler")
        try:
            choice = input("\nChoix : ").strip().lower()
        except EOFError:
            return None
        if choice == "1":
            selected = select_folder("Dossier des ZIP d'entrée")
            if selected:
                values["input"] = selected
        elif choice == "2":
            selected = select_folder("Bibliothèque musicale")
            if selected:
                values["music"] = selected
        elif choice == "3":
            selected = select_folder("Dossier des archives ZIP propres")
            if selected:
                values["archive"] = selected
        elif choice == "4":
            for key, title in (
                ("input", "Dossier des ZIP d'entrée"),
                ("music", "Bibliothèque musicale"),
                ("archive", "Dossier des archives ZIP propres"),
            ):
                selected = select_folder(title)
                if selected:
                    values[key] = selected
        elif choice in {"e", "enregistrer"}:
            if not all(values.values()):
                print("Les trois dossiers doivent être définis.")
                continue
            settings = Settings(
                values["input"],
                values["music"],
                values["archive"],
                keep_tags=current.keep_tags if current else DEFAULT_KEEP_TAGS,
                remote=current.remote if current else None,
                navidrome=current.navidrome if current else None,
            )
            errors = validate_settings(settings)
            if errors:
                print("\nConfiguration invalide :")
                for error in errors:
                    print(f"  - {error}")
                continue
            print("\nRécapitulatif :")
            print(f"  Entrée ZIP       : {settings.input_dir}")
            print(f"  Sortie musicale : {settings.music_dir}")
            print(f"  Sortie archives  : {settings.archive_dir}")
            if not ask("Enregistrer cette configuration ?", True):
                continue
            try:
                save_settings(app_dir, settings)
            except ConfigError as exc:
                print(f"[ERREUR] {exc}")
                continue
            print(f"Configuration enregistrée dans {config_path(app_dir)}")
            return settings
        elif choice in {"q", "quitter"}:
            print("Reconfiguration annulée.")
            return None


def show_config(app_dir: Path) -> int:
    try:
        settings = load_settings(app_dir)
    except ConfigError as exc:
        print(f"[ERREUR] {exc}")
        return 1
    if settings is None:
        print(f"Aucune configuration : {config_path(app_dir)}")
        return 1
    print(f"Fichier : {config_path(app_dir)}")
    print(f"  Entrée ZIP       : {settings.input_dir}")
    print(f"  Sortie musicale : {settings.music_dir}")
    print(f"  Sortie archives  : {settings.archive_dir}")
    print(f"  Tags conservés   : {', '.join(settings.keep_tags) or '(aucun)'}")
    if settings.remote is None:
        print("  Distant          : non configuré")
    else:
        if settings.remote.mode == "nfs":
            print(f"  Distant          : NFS {settings.remote.path}")
        else:
            print(f"  Distant          : {settings.remote.user}@{settings.remote.host}:{settings.remote.path}")
        print(f"                     mode={settings.remote.mode} scan={settings.remote.scan_mode} delete={settings.remote.delete}")
    if settings.navidrome is None:
        print("  Navidrome API    : non configurée")
    else:
        print(f"  Navidrome API    : {settings.navidrome.url} (user={settings.navidrome.user})")
    return 0


def format_size(size: int) -> str:
    value = float(size)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if value < 1024 or unit == "Tio":
            return f"{int(value)} o" if unit == "o" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} o"


def run_scan(settings: Settings, app_dir: Path, deep: bool = False, verbose: bool = False) -> int:
    database = library_db.db_path(app_dir)
    progress = (lambda message: print(f"  {message}")) if verbose else None
    report = library_db.scan(
        settings.music_dir,
        settings.archive_dir,
        settings.input_dir,
        database,
        deep=deep,
        progress=progress,
    )
    print(f"Index mis à jour : {database}")
    print(f"  Albums          : {report.albums}")
    print(f"  Pistes          : {report.tracks}")
    print(f"  Archives OK     : {report.archives_present}")
    print(f"  Archives absentes: {report.archives_missing}")
    print(f"  Archives obsolètes: {report.archives_stale}")
    print(f"  Entrées         : {report.inputs}")
    return 0


def run_list(app_dir: Path, missing_only: bool = False) -> int:
    database = library_db.db_path(app_dir)
    if not database.is_file():
        print("Aucun index. Lancez d'abord « music-forge --scan-library ».")
        return 1
    albums = library_db.list_albums(database, missing_only=missing_only)
    if not albums:
        print("Aucun album indexé.")
        return 0
    labels = {"present": "OK", "missing": "MANQUANTE", "stale": "OBSOLÈTE"}
    remote_labels = {
        "unknown": "INCONNU",
        "absent": "ABSENT",
        "present": "OK",
        "obsolete": "OBSOLÈTE",
    }
    print(f"{'Artiste':<28} {'Album':<34} {'Pistes':>6} {'Taille':>9}  {'Archive':<10}  Distant")
    print("-" * 112)
    for album in albums:
        print(
            f"{album.artist[:28]:<28} {album.album[:34]:<34} "
            f"{album.track_count:>6} {format_size(album.total_size):>9}  "
            f"{labels.get(album.archive_status, album.archive_status):<10}  "
            f"{remote_labels.get(album.remote_status, album.remote_status)}"
        )
    print(f"\n{len(albums)} album(s).")
    return 0


def run_status(app_dir: Path) -> int:
    database = library_db.db_path(app_dir)
    if not database.is_file():
        print("Aucun index. Lancez d'abord « music-forge --scan-library ».")
        return 1
    data = library_db.summary(database)
    print(f"Index : {database}")
    print(f"  Albums            : {data['albums']}")
    print(f"  Pistes            : {data['tracks']}")
    print(f"  Archives présentes: {data['archives_present']}")
    print(f"  Archives absentes : {data['archives_missing']}")
    print(f"  Archives obsolètes: {data['archives_stale']}")
    print(f"  Entrées nouvelles : {data['inputs_new']}")
    print(f"  Entrées traitées  : {data['inputs_processed']}")
    print(f"  Entrées en erreur : {data['inputs_error']}")
    print(f"  Remote à jour     : {data['remote_present']}")
    print(f"  Remote absents    : {data['remote_absent']}")
    print(f"  Remote obsolètes  : {data['remote_obsolete']}")
    print(f"  Remote inconnus   : {data['remote_unknown']}")
    return 0


def _tool_status(app_dir: Path, name: str) -> tuple[str | None, str]:
    local = app_dir / "bin" / name
    path = local if local.is_file() else shutil.which(name)
    if path is None:
        return None, "introuvable"
    try:
        result = subprocess.run(
            [str(path), "-version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        text = (result.stdout or result.stderr or "").strip().splitlines()
        return str(path), text[0] if text else "présent"
    except Exception as exc:
        return str(path), f"erreur : {exc}"


def run_doctor(app_dir: Path) -> int:
    print(f"{APP_NAME} — diagnostic")
    print("=" * 72)
    ok = True
    print(f"  Version           : {APP_VERSION}")
    print(f"  Python            : {sys.version.split()[0]}")
    print(f"  Dossier de travail: {app_dir}")

    try:
        settings = load_settings(app_dir)
    except ConfigError as exc:
        settings = None
        print(f"  Configuration    : ERREUR — {exc}")
        ok = False
    else:
        if settings is None:
            print(f"  Configuration    : absente ({config_path(app_dir)})")
            print("                     lancez music-forge --configure")
        else:
            print(f"  Configuration    : {config_path(app_dir)}")
            print(f"    Entrée         : {settings.input_dir}")
            print(f"    Bibliothèque   : {settings.music_dir}")
            print(f"    Archives       : {settings.archive_dir}")
            problems = validate_settings(settings)
            if problems:
                ok = False
                print("    Validation     : ERREUR")
                for problem in problems:
                    print(f"      - {problem}")
            else:
                print("    Validation     : OK")
                for label, path in (("bibliothèque", settings.music_dir), ("archives", settings.archive_dir)):
                    try:
                        usage = shutil.disk_usage(path if path.exists() else path.parent)
                        free = usage.free
                        print(f"    Disque {label:<12}: {format_size(free)} libres")
                        if free < 1024**3:
                            print("      AVERTISSEMENT : moins de 1 Gio libre")
                    except OSError as exc:
                        print(f"    Disque {label:<12}: erreur — {exc}")
                if settings.remote is None:
                    print("    Distant        : non configuré")
                else:
                    print(f"    Distant        : {settings.remote.user}@{settings.remote.host}:{settings.remote.path}")
                    print(f"                     scan={settings.remote.scan_mode} delete={settings.remote.delete}")
                    for tool in ("rsync", "ssh"):
                        if shutil.which(tool) is None:
                            print(f"      ERREUR : {tool} introuvable")
                            ok = False
                if settings.navidrome is not None:
                    print(f"    Navidrome      : {settings.navidrome.url} (user={settings.navidrome.user})")
                    if settings.navidrome.password_file:
                        if not Path(settings.navidrome.password_file).expanduser().is_file():
                            print("      ERREUR : password_file introuvable")
                            ok = False

    print("  Outils :")
    for name in ("ffmpeg", "ffprobe"):
        path, status = _tool_status(app_dir, name)
        print(f"    {name:<8} : {path or '—'}")
        print(f"               {status}")
        if path is None:
            ok = False

    database = library_db.db_path(app_dir)
    if database.is_file():
        try:
            data = library_db.summary(database)
            print(f"  Index             : {database}")
            print(f"    Albums={data['albums']} pistes={data['tracks']} "
                  f"archives_ok={data['archives_present']} absentes={data['archives_missing']} "
                  f"obsolètes={data['archives_stale']}")
        except Exception as exc:
            print(f"  Index             : ERREUR — {exc}")
            ok = False
    else:
        print("  Index             : absent (music-forge --scan-library)")

    try:
        import importlib.util

        has_tui = importlib.util.find_spec("textual") is not None
    except Exception:
        has_tui = False
    print(f"  TUI Textual       : {'disponible' if has_tui else 'non installée (pip install music-forge[tui])'}")

    print("=" * 72)
    print("Diagnostic : OK" if ok else "Diagnostic : problèmes détectés")
    return 0 if ok else 1


def ensure_tools(app_dir: Path) -> dict[str, str]:
    bin_dir = app_dir / "bin"
    bin_dir.mkdir(exist_ok=True)
    os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
    tools: dict[str, str] = {}
    for name in ("ffmpeg", "ffprobe"):
        local = bin_dir / name
        if local.is_file():
            if not os.access(local, os.X_OK):
                try:
                    os.chmod(local, 0o755)
                except OSError:
                    pass
            tools[name] = str(local)
            continue
        found = shutil.which(name)
        if found:
            tools[name] = found
            continue
        print(f"[ERREUR] {name} ou ffprobe est introuvable.\n")
        print("Installez FFmpeg (paquets ffmpeg / ffprobe) via votre gestionnaire")
        print("de paquets, ou placez les exécutables dans :")
        print(f"\n    {bin_dir}/\n")
        print("Ils doivent aussi être disponibles dans le PATH.")
        raise SystemExit(1)
    return tools


def make_layout(app_dir: Path, settings: Settings) -> engine.Layout:
    return engine.Layout(
        root=app_dir,
        entree=settings.input_dir,
        music=settings.music_dir,
        archive=settings.archive_dir,
        quarantine=app_dir / "quarantine" / "input",
        logs=app_dir / "logs",
        staging=app_dir / "temp",
    )


def handle_interrupted_jobs(app_dir: Path, dry_run: bool) -> None:
    temp_dir = app_dir / "temp"
    jobs = sorted([p for p in temp_dir.iterdir() if p.is_dir() and p.name.startswith("job-")]) if temp_dir.is_dir() else []
    if not jobs:
        return
    print(f"\n[INFO] {len(jobs)} traitement(s) interrompu(s) détecté(s) dans {temp_dir}.")
    if dry_run:
        print("[INFO] Simulation : aucun dossier temporaire supprimé.")
        return
    if not sys.stdin.isatty():
        print("[INFO] Dossiers temporaires conservés (exécution non interactive).")
        return
    try:
        answer = input("Nettoyer ces dossiers temporaires ? [O/n] ").strip().lower()
    except EOFError:
        answer = "n"
    if answer in {"", "o", "oui", "y", "yes"}:
        for job in jobs:
            shutil.rmtree(job, ignore_errors=True)
        print("[OK] Dossiers temporaires nettoyés.")


class ProcessedRegistry:
    """Liste locale des ZIP déjà traités, sans les supprimer."""

    HEADER = "# name\tsize\tmtime_ns\tsha256\tdate\tpath\n"

    def __init__(self, app_dir: Path):
        self.path = app_dir / "config" / "processed_zips.tsv"
        self.keys: set[tuple[str, int, int]] = set()
        if self.path.is_file():
            try:
                for line in self.path.read_text(encoding="utf-8").splitlines():
                    if not line or line.startswith("#"):
                        continue
                    parts = line.split("\t")
                    if len(parts) >= 3:
                        try:
                            self.keys.add((parts[0], int(parts[1]), int(parts[2])))
                        except ValueError:
                            continue
            except OSError:
                pass

    @staticmethod
    def key(path: Path) -> tuple[str, int, int]:
        stat = path.stat()
        return (path.name, stat.st_size, stat.st_mtime_ns)

    def is_processed(self, path: Path) -> bool:
        try:
            return self.key(path) in self.keys
        except OSError:
            return False

    def mark(self, path: Path, sha256: str) -> None:
        try:
            key = self.key(path)
        except OSError:
            return
        if key in self.keys:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        is_new = not self.path.exists()
        line = "\t".join([
            path.name.replace("\t", " "),
            str(key[1]),
            str(key[2]),
            sha256,
            dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            str(path).replace("\t", " "),
        ]) + "\n"
        try:
            with self.path.open("a", encoding="utf-8") as handle:
                if is_new:
                    handle.write(self.HEADER)
                handle.write(line)
            self.keys.add(key)
        except OSError as exc:
            print(f"[ERREUR] Liste des traités non mise à jour : {exc}")


def append_report(outcome: engine.Outcome, text: str) -> None:
    if outcome.report_path is None or not outcome.report_path.is_file():
        return
    try:
        with outcome.report_path.open("a", encoding="utf-8") as handle:
            handle.write("\nDISPOSITION FINALE\n")
            handle.write("-" * 72 + "\n")
            handle.write(text.rstrip() + "\n")
    except OSError:
        pass


def move_processed(path: Path, target_dir: Path) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / path.name
    if target.exists():
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        target = target_dir / f"{path.stem}-{stamp}{path.suffix}"
        counter = 2
        while target.exists():
            target = target_dir / f"{path.stem}-{stamp}-{counter}{path.suffix}"
            counter += 1
    shutil.move(str(path), str(target))
    return target


def delete_verified_input(path: Path, outcome: engine.Outcome) -> bool:
    if not path.exists():
        return False
    try:
        if outcome.input_sha256 and engine.sha256_file(path) != outcome.input_sha256:
            print(f"[ERREUR] {path.name} a changé depuis l'import : non supprimé.")
            append_report(outcome, "ZIP conservé : empreinte modifiée depuis l'import.")
            return False
        path.unlink()
        print(f"[SUPPRIMÉ] {path.name}")
        append_report(outcome, "ZIP supprimé après vérification.")
        return True
    except OSError as exc:
        print(f"[ERREUR] Suppression impossible pour {path.name} : {exc}")
        append_report(outcome, f"Échec de la suppression : {exc}")
        return False


def dispose_successful_zips(
    successful: list[tuple[Path, engine.Outcome]],
    settings: Settings,
    app_dir: Path,
    registry: ProcessedRegistry,
    args: argparse.Namespace,
) -> None:
    if not successful or args.dry_run:
        return
    if args.delete_input:
        for path, outcome in successful:
            delete_verified_input(path, outcome)
        return
    if args.keep_input:
        print("\nZIP d'entrée conservés (--keep-input).")
        for _path, outcome in successful:
            append_report(outcome, "ZIP conservé (--keep-input).")
        return
    if not sys.stdin.isatty():
        print("\nZIP d'entrée conservés (exécution non interactive).")
        for _path, outcome in successful:
            append_report(outcome, "ZIP conservé (exécution non interactive).")
        return

    print_box("FIN DE TRAITEMENT", [f"{len(successful)} ZIP traité(s) avec succès."])
    print("Que faire des ZIP d'entrée ?")
    print(f"  [1] Déplacer vers {settings.input_dir / 'Traites'} (recommandé)")
    print("  [2] Supprimer définitivement")
    print("  [3] Laisser et marquer comme déjà traités")
    print("  [4] Laisser sans marquer")
    try:
        choice = input("Choix [1] : ").strip().lower() or "1"
    except EOFError:
        choice = "4"

    if choice in {"1", "d", "deplacer", "déplacer"}:
        target_dir = settings.input_dir / "Traites"
        for path, outcome in successful:
            if not path.exists():
                continue
            try:
                target = move_processed(path, target_dir)
                print(f"[DÉPLACÉ] {path.name} -> {target}")
                append_report(outcome, f"ZIP déplacé vers {target}")
            except OSError as exc:
                print(f"[ERREUR] Déplacement impossible pour {path.name} : {exc}")
                append_report(outcome, f"Échec du déplacement : {exc}")
    elif choice in {"2", "s", "supprimer"}:
        if not ask(f"Supprimer définitivement {len(successful)} ZIP ?", default_yes=False):
            print("Suppression annulée ; ZIP conservés.")
            for _path, outcome in successful:
                append_report(outcome, "ZIP conservé (suppression annulée).")
            return
        for path, outcome in successful:
            delete_verified_input(path, outcome)
    elif choice in {"3", "m", "marquer"}:
        for path, outcome in successful:
            if not path.exists():
                continue
            registry.mark(path, outcome.input_sha256)
            print(f"[MARQUÉ] {path.name} (ne sera plus reprocessé)")
            append_report(outcome, "ZIP conservé et marqué comme déjà traité.")
    else:
        print("ZIP laissés en place, sans marquage.")
        for _path, outcome in successful:
            append_report(outcome, "ZIP conservé sans marquage (sera retraité).")


def group_audio_inputs(paths: list[Path]) -> list[list[Path]]:
    """Regroupe les fichiers audio isolés par album, pour éviter les albums d'une piste."""
    groups: dict[tuple[str, str], list[Path]] = {}
    singles: list[list[Path]] = []
    for path in paths:
        try:
            track = engine.read_track(path)
        except Exception:
            track = None
        if track is None or not track.album:
            singles.append([path])
            continue
        artist = (track.album_artist or track.artist or "").casefold()
        key = (artist, track.album.casefold())
        groups.setdefault(key, []).append(path)
    return list(groups.values()) + singles


def run_import(layout: engine.Layout, settings: Settings, app_dir: Path, args: argparse.Namespace) -> int:
    options = engine.Options(
        dry_run=args.dry_run,
        cleanup_input=False,
        quarantine_errors=args.quarantine_errors,
        convert_lossy=args.convert_lossy_to_flac,
        alac_to_flac=args.alac_to_flac,
        keep_staging=args.keep_staging,
        verbose=args.verbose,
        cover_policy=args.cover_policy,
    )
    print_box(APP_NAME, ["ZIP musicaux → bibliothèque musicale + archives propres"])
    print_configuration(settings, app_dir)
    if args.dry_run:
        print_box("SIMULATION — AUCUN FICHIER NE SERA MODIFIÉ")
    print("\nRecherche des archives...")
    registry = ProcessedRegistry(app_dir)
    raw_inputs = engine.discover_inputs(layout)
    inputs: list[tuple[str, object]] = []
    audio_paths: list[Path] = []
    skipped: list[Path] = []
    for kind, path in raw_inputs:
        if kind == "folder" and path.name.casefold() in {"traites", "processed", "_traites"}:
            continue
        if kind == "zip" and registry.is_processed(path):
            skipped.append(path)
            continue
        if kind == "audio":
            audio_paths.append(path)
        else:
            inputs.append((kind, path))
    for group in group_audio_inputs(audio_paths):
        if len(group) == 1:
            inputs.append(("audio", group[0]))
        else:
            inputs.append(("audio-group", group))
    if skipped:
        print(f"{len(skipped)} ZIP déjà marqué(s) comme traité(s) :")
        for path in skipped[:10]:
            print(f"  - {path.name}")
        if len(skipped) > 10:
            print(f"  … et {len(skipped) - 10} autre(s)")
    if not inputs:
        print(f"Aucune nouvelle entrée à traiter dans {settings.input_dir}.")
        return 0
    print(f"{len(inputs)} entrée(s) à traiter.")

    codes: list[int] = []
    successful_zips: list[tuple[Path, engine.Outcome]] = []
    results: list[tuple[str, object, engine.Outcome]] = []
    for kind, item in inputs:
        if kind == "zip":
            outcome = engine.process_zip(item, layout, options)
        elif kind == "audio-group":
            outcome = engine.process_direct_group(item, layout, options)
        else:
            outcome = engine.process_direct(item, layout, options)
        codes.append(outcome.code)
        results.append((kind, item, outcome))
        if kind == "zip" and outcome.success:
            successful_zips.append((item, outcome))
    failures = [code for code in codes if code != 0]
    success = len(codes) - len(failures)
    print("\n" + "═" * (engine.BOX_WIDTH + 2))
    print(f"Import(s) réussi(s) : {success}/{len(codes)}")
    dispose_successful_zips(successful_zips, settings, app_dir, registry, args)
    database = library_db.db_path(app_dir)
    if database.is_file():
        for kind, item, outcome in results:
            paths = item if kind == "audio-group" else [item]
            status = "processed" if outcome.success else "error"
            error = None if outcome.success else (outcome.errors[0] if outcome.errors else None)
            for path in paths:
                library_db.mark_input(database, path, status, error)
        for path in skipped:
            library_db.mark_input(database, path, "processed")
        try:
            library_db.scan(
                settings.music_dir,
                settings.archive_dir,
                settings.input_dir,
                database,
            )
        except Exception:
            pass
    if not failures:
        return 0
    unique = sorted(set(failures))
    return unique[0] if len(unique) == 1 else 1


def open_tui() -> int:
    try:
        from .tui.app import run_tui
    except ImportError:
        print(
            "Interface texte indisponible. Installez-la avec : "
            "pip install 'music-forge[tui]'"
        )
        return 1
    return run_tui(get_app_dir())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=APP_SHORT,
        description="Music Forge — ZIP musicaux → bibliothèque musicale + archives propres.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {get_version()}")
    parser.add_argument("--dry-run", action="store_true", help="simulation complète, aucune modification")
    parser.add_argument("--configure", action="store_true", help="modifier les trois dossiers")
    parser.add_argument("--show-config", action="store_true", help="afficher la configuration")
    parser.add_argument("--ui", "--tui", dest="ui", action="store_true",
                        help="ouvrir l'interface texte interactive")
    parser.add_argument("--scan-library", "--scan", dest="scan_library", action="store_true",
                        help="analyser la bibliothèque et mettre à jour l'index SQLite")
    parser.add_argument("--deep", action="store_true",
                        help="vérification complète des archives pendant le scan")
    parser.add_argument("--list-albums", action="store_true", help="lister les albums indexés")
    parser.add_argument("--missing-archive", action="store_true",
                        help="avec --list-albums, afficher seulement les archives manquantes/obsolètes")
    parser.add_argument("--status", action="store_true", help="afficher le résumé de l'index")
    parser.add_argument("--doctor", action="store_true", help="diagnostic de l'installation")
    parser.add_argument("--refresh-navidrome", action="store_true", help="déclencher le scan Navidrome via l'API")
    parser.add_argument("--remote-scan", action="store_true", help="lister la bibliothèque distante en SSH")
    parser.add_argument("--remote-delete", default=None, metavar="ARTISTE/ALBUM",
                        help="supprimer un album distant (double confirmation)")
    transfer_group = parser.add_mutually_exclusive_group()
    transfer_group.add_argument("--push", action="store_true", help="envoyer le local vers le serveur")
    transfer_group.add_argument("--pull", action="store_true", help="récupérer le serveur vers le local")
    transfer_group.add_argument("--sync", action="store_true", help="synchronisation bidirectionnelle")
    transfer_group.add_argument("--sync-album", type=Path, default=None, help="envoyer un album local précis")
    parser.add_argument("--conflict", choices=sorted(CONFLICT_MODES), default="ask",
                        help="comportement en cas de conflit (défaut : ask)")
    parser.add_argument("--sync-delete", action="store_true", help="autoriser --delete pendant la synchro")
    parser.add_argument("--yes", action="store_true", help="ne pas demander confirmation (--sync-delete / --remote-delete)")
    parser.add_argument("--bwlimit", default=None, help="limite rsync, ex. 10M")
    parser.add_argument("--watch", action="store_true", help="surveiller l'Inbox (mode worker)")
    parser.add_argument("--watch-once", action="store_true", help="traiter l'Inbox une seule fois")
    parser.add_argument("--watch-interval", type=float, default=30.0, help="intervalle de surveillance (secondes)")
    parser.add_argument("--watch-stability", type=float, default=5.0, help="délai de stabilité d'un fichier (secondes)")
    input_group = parser.add_mutually_exclusive_group()
    input_group.add_argument("--keep-input", action="store_true", help="conserver les ZIP bruts sans demander déplacement/suppression")
    input_group.add_argument("--delete-input", action="store_true", help="supprimer les ZIP après réussite, sans demander")
    parser.add_argument("--quarantine-errors", action="store_true", help="déplacer les ZIP en erreur dans quarantine/input")
    parser.add_argument("--rebuild-archives", action="store_true", help="recréer les ZIP propres depuis la bibliothèque")
    parser.add_argument("--verify-archives", action="store_true", help="vérifier la bibliothèque et les archives")
    parser.add_argument("--album-path", type=Path, default=None,
                        help="limiter --rebuild-archives/--verify-archives à cet album")
    parser.add_argument("--convert-lossy-to-flac", action="store_true", help="autoriser explicitement lossy → FLAC")
    parser.add_argument("--alac-to-flac", action="store_true", help="convertir l'ALAC en FLAC")
    parser.add_argument("--keep-staging", action="store_true", help="conserver temp/job-* en cas d'erreur")
    parser.add_argument("--cover-policy", choices=("majority", "first", "largest", "none"),
                        default="majority", help="choix de la pochette intégrée (défaut : majority)")
    parser.add_argument("--verbose", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if not raw_args and sys.stdin.isatty():
        return open_tui()
    args = build_parser().parse_args(raw_args)
    app_dir = get_app_dir()
    try:
        ensure_internal_dirs(app_dir)
    except OSError as exc:
        print(f"[ERREUR] Dossier de l'application non accessible : {exc}")
        return 1

    if args.doctor:
        return run_doctor(app_dir)

    if args.ui:
        return open_tui()

    if args.show_config:
        return show_config(app_dir)

    try:
        settings = load_settings(app_dir)
    except ConfigError as exc:
        if not args.configure:
            print(f"[ERREUR] {exc}")
            print(f"Lancez « {APP_SHORT} --configure » pour définir une configuration valide.")
            return 1
        settings = None

    if settings is None and not args.configure:
        settings = settings_from_env()

    if args.configure:
        new_settings = configure(app_dir, settings)
        if new_settings is None:
            return 0
        settings = new_settings
        if not ask("Lancer le traitement maintenant ?", True):
            return 0
    elif settings is None:
        if (
            args.dry_run
            or args.scan_library
            or args.list_albums
            or args.status
            or args.remote_scan
            or args.remote_delete
            or args.push
            or args.pull
            or args.sync
            or args.sync_album
            or args.watch
            or args.watch_once
            or args.refresh_navidrome
        ):
            print(f"[ERREUR] Aucune configuration. Lancez d'abord « {APP_SHORT} --configure ».")
            return 1
        settings = first_run(app_dir)
        if settings is None:
            return 1

    engine.core.TAGS_A_CONSERVER = settings.keep_tags

    if args.refresh_navidrome:
        if settings.navidrome is None:
            print("[ERREUR] Aucune configuration [navidrome].")
            return 1
        return scan_navidrome(settings.navidrome)

    try:
        ensure_external_dirs(settings)
    except ConfigError as exc:
        print(f"[ERREUR] {exc}")
        return 1

    if args.scan_library:
        code = run_scan(settings, app_dir, deep=args.deep, verbose=args.verbose)
        if code != 0 or not (args.list_albums or args.status):
            return code
    if args.list_albums:
        code = run_list(app_dir, missing_only=args.missing_archive)
        if code != 0 or not args.status:
            return code
    if args.status:
        return run_status(app_dir)

    if args.watch or args.watch_once:
        from .watch import watch_loop

        return watch_loop(
            settings,
            app_dir,
            interval=args.watch_interval,
            stability=args.watch_stability,
            once=args.watch_once,
        )

    if (
        args.remote_scan
        or args.remote_delete
        or args.push
        or args.pull
        or args.sync
        or args.sync_album
    ):
        if settings.remote is None:
            print("[ERREUR] Aucune configuration [remote] active.")
            print("Ajoutez une section [remote] avec enabled = true dans settings.toml.")
            return 1
        database = library_db.db_path(app_dir)
        if args.remote_delete:
            code = delete_album(
                settings.remote,
                args.remote_delete,
                db_path=database if database.is_file() else None,
                dry_run=args.dry_run,
                assume_yes=args.yes,
            )
            if code == 0 and not args.dry_run and settings.remote.mode in {"nfs", "ssh"} and settings.navidrome is not None:
                scan_navidrome(settings.navidrome)
            return code
        report = library_db.scan(
            settings.music_dir,
            settings.archive_dir,
            settings.input_dir,
            database,
        )
        print(f"Index local : {report.albums} album(s), {report.tracks} piste(s).")
        inventory = run_remote_scan(settings.remote)
        if inventory is None:
            return 1
        counts = library_db.update_remote_scan(database, inventory.albums)
        print(f"Albums distants : {len(inventory.albums)} | archives distantes : {len(inventory.archives)}")
        print(
            f"  À jour={counts.get('present', 0)} "
            f"absents={counts.get('absent', 0)} "
            f"obsolètes={counts.get('obsolete', 0)}"
        )
        if args.remote_scan and not (args.push or args.pull or args.sync or args.sync_album):
            return 0
        if args.sync_album:
            album_path = args.sync_album.expanduser().resolve()
            if not album_path.is_dir():
                print(f"[ERREUR] Album introuvable : {album_path}")
                return 1
            try:
                album_path.relative_to(settings.music_dir.resolve())
            except ValueError:
                print(f"[ERREUR] Album hors bibliothèque : {album_path}")
                return 1
            delete = args.sync_delete or settings.remote.delete
            code = sync_albums(
                settings.music_dir,
                settings.remote,
                [album_path],
                database,
                dry_run=args.dry_run,
                delete=delete,
                assume_yes=args.yes,
                bwlimit=args.bwlimit,
            )
            if code == 0 and not args.dry_run and settings.remote.mode in {"nfs", "ssh"} and settings.navidrome is not None:
                scan_navidrome(settings.navidrome)
            return code
        mode = "push" if args.push else ("pull" if args.pull else "sync")
        delete = args.sync_delete or settings.remote.delete
        if delete and not args.dry_run and not args.yes:
            try:
                answer = input(
                    "Activer --delete (miroir) pendant la synchronisation ? [o/N] "
                ).strip().lower()
            except EOFError:
                answer = ""
            if answer not in {"o", "oui", "y", "yes"}:
                print("--delete désactivé.")
                delete = False
        code = sync_bidirectional(
            settings.music_dir,
            settings.archive_dir,
            settings.remote,
            inventory,
            database,
            mode=mode,
            conflict=args.conflict,
            dry_run=args.dry_run,
            delete=delete,
            bwlimit=args.bwlimit,
        )
        if code == 0 and not args.dry_run:
            library_db.scan(
                settings.music_dir,
                settings.archive_dir,
                settings.input_dir,
                database,
            )
            library_db.update_remote_scan(database, inventory.albums)
            if settings.remote.mode in {"nfs", "ssh"} and settings.navidrome is not None:
                scan_navidrome(settings.navidrome)
        return code

    if args.rebuild_archives and args.verify_archives:
        print("[ERREUR] --rebuild-archives et --verify-archives sont incompatibles.")
        return 1

    layout = make_layout(app_dir, settings)
    handle_interrupted_jobs(app_dir, args.dry_run)

    options = engine.Options(
        dry_run=args.dry_run,
        cleanup_input=False,
        quarantine_errors=args.quarantine_errors,
        convert_lossy=args.convert_lossy_to_flac,
        alac_to_flac=args.alac_to_flac,
        keep_staging=args.keep_staging,
        verbose=args.verbose,
        cover_policy=args.cover_policy,
    )
    if args.verify_archives:
        return engine.verify_archives(layout, options, album_path=args.album_path)
    if args.rebuild_archives:
        return engine.rebuild_archives(layout, options, album_path=args.album_path)

    try:
        ensure_tools(app_dir)
    except SystemExit as exc:
        return int(exc.code or 1)
    return run_import(layout, settings, app_dir, args)


if __name__ == "__main__":
    sys.exit(main())
