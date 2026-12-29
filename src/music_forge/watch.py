# -*- coding: utf-8 -*-
"""Mode worker : surveille un Inbox et traite les nouveaux dépôts."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from . import importer
from .library import db as library_db
from .lock import library_lock
from .navidrome import scan as scan_navidrome

SKIP_NAMES = {"traites", "traité", "processed", "_traites"}


def mailbox_signature(path: Path) -> tuple[int, int, int]:
    if path.is_file():
        try:
            stat = path.stat()
            return (1, stat.st_size, stat.st_mtime_ns)
        except OSError:
            return (1, 0, 0)
    total = 0
    newest = 0
    count = 0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    stat = child.stat()
                    total += stat.st_size
                    newest = max(newest, stat.st_mtime_ns)
                    count += 1
                except OSError:
                    pass
    except OSError:
        pass
    return (count, total, newest)


def move_to_traites(entry: Path, input_dir: Path, subdir: str = "Traites") -> Path | None:
    target_dir = input_dir / subdir
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / entry.name
        if target.exists():
            stamp = time.strftime("%Y%m%d-%H%M%S")
            candidate = target_dir / f"{entry.stem}-{stamp}{entry.suffix}"
            counter = 2
            while candidate.exists():
                candidate = target_dir / f"{entry.stem}-{stamp}-{counter}{entry.suffix}"
                counter += 1
            target = candidate
        shutil.move(str(entry), str(target))
        return target
    except OSError as exc:
        print(f"[ERREUR] Déplacement vers {subdir} impossible pour {entry.name} : {exc}")
        return None


def _entries(layout: importer.Layout) -> list[tuple[str, Path]]:
    result: list[tuple[str, Path]] = []
    for kind, path in importer.discover_inputs(layout):
        if kind == "folder" and path.name.casefold() in SKIP_NAMES:
            continue
        if path.name.casefold() in SKIP_NAMES:
            continue
        result.append((kind, path))
    return result


def _stable(entries: list[tuple[str, Path]], pending: dict[Path, tuple[tuple[int, int, int], float]], stability: float) -> list[tuple[str, Path]]:
    now = time.monotonic()
    stable: list[tuple[str, Path]] = []
    current: set[Path] = set()
    for kind, path in entries:
        current.add(path)
        signature = mailbox_signature(path)
        previous = pending.get(path)
        if previous is not None and previous[0] == signature:
            if now - previous[1] >= stability:
                stable.append((kind, path))
                pending.pop(path, None)
        else:
            pending[path] = (signature, now)
    for path in list(pending):
        if path not in current:
            pending.pop(path, None)
    return stable


def process_once(
    settings,
    app_dir: Path,
    pending: dict[Path, tuple[tuple[int, int, int], float]] | None = None,
    stability: float = 5.0,
    once: bool = False,
) -> int:
    from . import cli

    layout = cli.make_layout(app_dir, settings)
    entries = _entries(layout)
    if once:
        stable = [
            (kind, path)
            for kind, path in entries
            if stability <= 0 or time.time() - (path.stat().st_mtime if path.exists() else time.time()) >= stability
        ]
    else:
        stable = _stable(entries, pending if pending is not None else {}, stability)
    if not stable:
        return 0

    options = importer.Options()
    processed = 0
    errors = 0
    audio_entries = [path for kind, path in stable if kind == "audio"]
    other_entries = [(kind, path) for kind, path in stable if kind != "audio"]

    work: list[tuple[str, object]] = list(other_entries)
    for group in cli.group_audio_inputs(audio_entries):
        work.append(("audio-group", group) if len(group) > 1 else ("audio", group[0]))

    for kind, item in work:
        if kind == "zip":
            outcome = importer.process_zip(item, layout, options)
            paths = [item]
        elif kind == "folder":
            outcome = importer.process_direct(item, layout, options)
            paths = [item]
        elif kind == "audio-group":
            outcome = importer.process_direct_group(item, layout, options)
            paths = list(item)
        else:
            outcome = importer.process_direct(item, layout, options)
            paths = [item]
        if outcome.success:
            processed += 1
            for path in paths:
                if path.exists():
                    move_to_traites(path, settings.input_dir, "Traites")
        else:
            errors += 1
            for path in paths:
                if path.exists():
                    move_to_traites(path, settings.input_dir, "Traites/Erreurs")

    database = library_db.db_path(app_dir)
    try:
        library_db.scan(
            settings.music_dir,
            settings.archive_dir,
            settings.input_dir,
            database,
        )
    except Exception as exc:
        print(f"[AVERTISSEMENT] Index local non mis à jour : {exc}")

    if processed and getattr(settings, "navidrome", None) is not None:
        scan_navidrome(settings.navidrome)
    return processed if errors == 0 else 1


def watch_loop(
    settings,
    app_dir: Path,
    interval: float = 30.0,
    stability: float = 5.0,
    once: bool = False,
) -> int:
    from . import cli

    try:
        cli.ensure_external_dirs(settings)
    except cli.ConfigError as exc:
        print(f"[ERREUR] {exc}")
        return 1
    try:
        cli.ensure_tools(app_dir)
    except SystemExit as exc:
        return int(exc.code or 1)

    if once:
        with library_lock(settings.music_dir, ".music-forge.lock") as acquired:
            if not acquired:
                print("[ERREUR] Un autre importateur est déjà actif.")
                return 1
            return process_once(settings, app_dir, once=True, stability=stability)

    pending: dict[Path, tuple[tuple[int, int, int], float]] = {}
    print(f"Surveillance de {settings.input_dir} (intervalle {interval:g}s, stabilité {stability:g}s)")
    try:
        while True:
            with library_lock(settings.music_dir, ".music-forge.lock") as acquired:
                if not acquired:
                    print("[INFO] Verrou occupé : cycle ignoré.")
                else:
                    pending = pending if isinstance(pending, dict) else {}
                    process_once(settings, app_dir, pending=pending, stability=stability)
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\nArrêt de la surveillance.")
        return 0


if __name__ == "__main__":  # pragma: no cover
    print("Ce module est appelé par music-forge --watch.")
