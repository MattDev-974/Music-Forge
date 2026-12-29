# -*- coding: utf-8 -*-
"""Index SQLite reconstructible de la bibliothèque Music Forge."""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

from .. import importer

SCHEMA_VERSION = 2
DB_FILENAME = "library.db"

ProgressCallback = Callable[[str], None]


@dataclass
class ScanReport:
    albums: int = 0
    tracks: int = 0
    archives_present: int = 0
    archives_missing: int = 0
    archives_stale: int = 0
    inputs: int = 0


@dataclass
class AlbumRow:
    id: int
    artist: str
    album: str
    path: Path
    archive_path: Path | None
    archive_status: str
    track_count: int
    total_size: int
    cover_path: Path | None
    mtime: float
    remote_status: str
    remote_synced_at: str | None
    remote_checked_at: str | None


@dataclass
class InputRow:
    id: int
    path: Path
    kind: str
    size: int
    status: str
    error: str | None


def db_path(app_dir: Path) -> Path:
    return app_dir / DB_FILENAME


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=DELETE")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS albums (
            id INTEGER PRIMARY KEY,
            album_artist TEXT NOT NULL,
            album TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            archive_path TEXT,
            archive_status TEXT NOT NULL,
            track_count INTEGER NOT NULL,
            total_size INTEGER NOT NULL,
            cover_path TEXT,
            last_seen INTEGER NOT NULL,
            mtime REAL NOT NULL DEFAULT 0,
            remote_status TEXT NOT NULL DEFAULT 'unknown',
            remote_synced_at TEXT,
            remote_checked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_albums_artist_album
            ON albums(album_artist, album);
        CREATE TABLE IF NOT EXISTS tracks (
            id INTEGER PRIMARY KEY,
            album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
            disc INTEGER NOT NULL,
            track INTEGER NOT NULL,
            title TEXT NOT NULL,
            artist TEXT NOT NULL,
            path TEXT NOT NULL UNIQUE,
            ext TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album_id, disc, track);
        CREATE TABLE IF NOT EXISTS archives (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            album_path TEXT,
            size INTEGER,
            mtime REAL,
            status TEXT NOT NULL,
            last_seen INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS inputs (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            size INTEGER NOT NULL,
            mtime REAL NOT NULL,
            status TEXT NOT NULL,
            last_imported_at TEXT,
            error TEXT,
            last_seen INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS remote_albums (
            id INTEGER PRIMARY KEY,
            path TEXT NOT NULL UNIQUE,
            album_artist TEXT NOT NULL,
            album TEXT NOT NULL,
            checked_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS transfers (
            id INTEGER PRIMARY KEY,
            album_path TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT,
            status TEXT NOT NULL,
            error TEXT
        );
        """
    )
    _migrate(conn)
    conn.execute(
        "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(albums)")}
    additions = {
        "mtime": "REAL NOT NULL DEFAULT 0",
        "remote_status": "TEXT NOT NULL DEFAULT 'unknown'",
        "remote_synced_at": "TEXT",
        "remote_checked_at": "TEXT",
    }
    for name, ddl in additions.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE albums ADD COLUMN {name} {ddl}")
    conn.commit()


def _album_cover(album_dir: Path) -> Path | None:
    try:
        entries = sorted(album_dir.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        return None
    for entry in entries:
        if entry.is_file() and entry.stem.casefold() == "cover" and entry.suffix.lower() in importer.IMAGE_EXTS:
            return entry
    return None


def _iter_albums(music_dir: Path) -> Iterable[tuple[str, Path, list[Path]]]:
    if not music_dir.is_dir():
        return
    for artist_dir in sorted(music_dir.iterdir(), key=lambda item: item.name.lower()):
        if not artist_dir.is_dir() or artist_dir.name.startswith("."):
            continue
        for album_dir in sorted(artist_dir.iterdir(), key=lambda item: item.name.lower()):
            if not album_dir.is_dir() or album_dir.name.startswith("."):
                continue
            audio = [
                path
                for path in importer.walk_files(album_dir)
                if path.is_file() and path.suffix.lower() in importer.AUDIO_EXTS
            ]
            if audio:
                yield artist_dir.name, album_dir, audio


def _track_data(path: Path, artist_dir: str) -> dict[str, object]:
    try:
        track = importer.read_track(path)
        disc = track.disc or 1
        number = track.track or 0
        title = track.title
        artist = track.artist or artist_dir
    except Exception:
        disc = importer.path_disc_hint(path) or 1
        number = importer.number_from_filename(path.stem) or 0
        title = importer.title_from_filename(path.stem) or path.stem
        artist = artist_dir
    try:
        stat = path.stat()
        size = stat.st_size
        mtime = stat.st_mtime
    except OSError:
        size = 0
        mtime = 0.0
    return {
        "disc": disc,
        "track": number,
        "title": title,
        "artist": artist,
        "path": str(path),
        "ext": path.suffix.lower(),
        "size": size,
        "mtime": mtime,
    }


def _archive_status(archive_path: Path, album_dir: Path, deep: bool) -> str:
    if not archive_path.is_file():
        return "missing"
    if deep:
        return "present" if importer.archive_matches(archive_path, album_dir) else "stale"
    try:
        archive_mtime = archive_path.stat().st_mtime
        newest = max(
            (path.stat().st_mtime for path in importer.walk_files(album_dir) if path.is_file()),
            default=0.0,
        )
    except OSError:
        return "stale"
    return "present" if archive_mtime >= newest else "stale"


def _scan_albums(
    conn: sqlite3.Connection,
    music_dir: Path,
    archive_dir: Path,
    scan_id: int,
    deep: bool,
    progress: ProgressCallback | None,
    report: ScanReport,
) -> None:
    for artist_name, album_dir, audio in _iter_albums(music_dir):
        if progress:
            progress(f"Album {artist_name} / {album_dir.name}")
        tracks = [_track_data(path, artist_name) for path in audio]
        total_size = sum(int(item["size"]) for item in tracks)
        album_mtime = max((float(item["mtime"]) for item in tracks), default=0.0)
        archive_path = archive_dir / importer.archive_filename(artist_name, album_dir.name)
        status = _archive_status(archive_path, album_dir, deep)
        if status == "present":
            report.archives_present += 1
        elif status == "missing":
            report.archives_missing += 1
        else:
            report.archives_stale += 1
        cover = _album_cover(album_dir)
        conn.execute(
            """
            INSERT INTO albums(album_artist, album, path, archive_path, archive_status,
                               track_count, total_size, cover_path, last_seen, mtime)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                album_artist=excluded.album_artist,
                album=excluded.album,
                archive_path=excluded.archive_path,
                archive_status=excluded.archive_status,
                track_count=excluded.track_count,
                total_size=excluded.total_size,
                cover_path=excluded.cover_path,
                last_seen=excluded.last_seen,
                mtime=excluded.mtime
            """,
            (
                artist_name,
                album_dir.name,
                str(album_dir),
                str(archive_path),
                status,
                len(tracks),
                total_size,
                str(cover) if cover else None,
                scan_id,
                album_mtime,
            ),
        )
        album_id = conn.execute("SELECT id FROM albums WHERE path=?", (str(album_dir),)).fetchone()[0]
        conn.execute("DELETE FROM tracks WHERE album_id=?", (album_id,))
        conn.executemany(
            """
            INSERT INTO tracks(album_id, disc, track, title, artist, path, ext, size, mtime)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    album_id,
                    item["disc"],
                    item["track"],
                    item["title"],
                    item["artist"],
                    item["path"],
                    item["ext"],
                    item["size"],
                    item["mtime"],
                )
                for item in tracks
            ],
        )
        try:
            archive_stat = archive_path.stat()
            archive_size: int | None = archive_stat.st_size
            archive_mtime: float | None = archive_stat.st_mtime
        except OSError:
            archive_size = None
            archive_mtime = None
        conn.execute(
            """
            INSERT INTO archives(path, album_path, size, mtime, status, last_seen)
            VALUES(?, ?, ?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                album_path=excluded.album_path,
                size=excluded.size,
                mtime=excluded.mtime,
                status=excluded.status,
                last_seen=excluded.last_seen
            """,
            (str(archive_path), str(album_dir), archive_size, archive_mtime, status, scan_id),
        )
        report.albums += 1
        report.tracks += len(tracks)


def _entry_signature(path: Path) -> tuple[int, float]:
    """Taille totale et mtime le plus récent (dossier ou fichier)."""
    if path.is_file():
        try:
            stat = path.stat()
            return stat.st_size, stat.st_mtime
        except OSError:
            return 0, 0.0
    total = 0
    newest = 0.0
    try:
        for child in path.rglob("*"):
            if child.is_file():
                try:
                    stat = child.stat()
                    total += stat.st_size
                    newest = max(newest, stat.st_mtime)
                except OSError:
                    pass
    except OSError:
        pass
    try:
        newest = max(newest, path.stat().st_mtime)
    except OSError:
        pass
    return total, newest


def _input_kind(path: Path) -> str | None:
    if path.is_file():
        suffix = path.suffix.lower()
        if suffix == ".zip":
            return "zip"
        if suffix in importer.AUDIO_EXTS:
            return "audio"
        return None
    if path.is_dir():
        if any(
            child.is_file() and child.suffix.lower() in importer.AUDIO_EXTS
            for child in importer.walk_files(path)
        ):
            return "folder"
    return None


def _scan_inputs(
    conn: sqlite3.Connection,
    input_dir: Path,
    scan_id: int,
    report: ScanReport,
) -> None:
    if not input_dir.is_dir():
        return
    try:
        entries = sorted(input_dir.iterdir(), key=lambda item: item.name.lower())
    except OSError:
        return
    for entry in entries:
        if entry.name.startswith("."):
            continue
        kind = _input_kind(entry)
        if kind is None:
            continue
        size, mtime = _entry_signature(entry)
        existing = conn.execute(
            "SELECT id, size, mtime, status FROM inputs WHERE path=?", (str(entry),)
        ).fetchone()
        if existing is None:
            status = "new"
            conn.execute(
                """
                INSERT INTO inputs(path, kind, size, mtime, status, last_seen)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (str(entry), kind, size, mtime, status, scan_id),
            )
        else:
            status = existing["status"]
            if existing["size"] != size or abs(existing["mtime"] - mtime) > 0.001:
                status = "new"
            conn.execute(
                """
                UPDATE inputs SET kind=?, size=?, mtime=?, status=?, last_seen=?
                WHERE id=?
                """,
                (kind, size, mtime, status, scan_id, existing["id"]),
            )
        report.inputs += 1


def scan(
    music_dir: Path,
    archive_dir: Path,
    input_dir: Path,
    path: Path,
    deep: bool = False,
    progress: ProgressCallback | None = None,
) -> ScanReport:
    """Met à jour l'index à partir du système de fichiers."""
    scan_id = time.time_ns()
    report = ScanReport()
    conn = connect(path)
    try:
        with conn:
            _scan_albums(conn, music_dir, archive_dir, scan_id, deep, progress, report)
            _scan_inputs(conn, input_dir, scan_id, report)
            conn.execute("DELETE FROM albums WHERE last_seen != ?", (scan_id,))
            conn.execute("DELETE FROM archives WHERE last_seen != ?", (scan_id,))
            conn.execute("DELETE FROM inputs WHERE last_seen != ?", (scan_id,))
    finally:
        conn.close()
    return report


def summary(path: Path) -> dict[str, int]:
    conn = connect(path)
    try:
        result: dict[str, int] = {}
        for table in ("albums", "tracks", "archives", "inputs", "remote_albums", "transfers"):
            result[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        for status in ("present", "missing", "stale"):
            result[f"archives_{status}"] = int(
                conn.execute("SELECT COUNT(*) FROM archives WHERE status=?", (status,)).fetchone()[0]
            )
        for status in ("new", "processed", "error", "ignored"):
            result[f"inputs_{status}"] = int(
                conn.execute("SELECT COUNT(*) FROM inputs WHERE status=?", (status,)).fetchone()[0]
            )
        for status in ("unknown", "absent", "present", "obsolete"):
            result[f"remote_{status}"] = int(
                conn.execute("SELECT COUNT(*) FROM albums WHERE remote_status=?", (status,)).fetchone()[0]
            )
        return result
    finally:
        conn.close()


def list_albums(path: Path, missing_only: bool = False) -> list[AlbumRow]:
    conn = connect(path)
    try:
        query = """
            SELECT id, album_artist, album, path, archive_path, archive_status,
                   track_count, total_size, cover_path, mtime,
                   remote_status, remote_synced_at, remote_checked_at
            FROM albums
        """
        params: tuple[object, ...] = ()
        if missing_only:
            query += " WHERE archive_status IN ('missing', 'stale')"
        query += " ORDER BY album_artist COLLATE NOCASE, album COLLATE NOCASE"
        rows = conn.execute(query, params).fetchall()
        return [
            AlbumRow(
                id=row["id"],
                artist=row["album_artist"],
                album=row["album"],
                path=Path(row["path"]),
                archive_path=Path(row["archive_path"]) if row["archive_path"] else None,
                archive_status=row["archive_status"],
                track_count=row["track_count"],
                total_size=row["total_size"],
                cover_path=Path(row["cover_path"]) if row["cover_path"] else None,
                mtime=row["mtime"],
                remote_status=row["remote_status"],
                remote_synced_at=row["remote_synced_at"],
                remote_checked_at=row["remote_checked_at"],
            )
            for row in rows
        ]
    finally:
        conn.close()


def set_meta(path: Path, key: str, value: str) -> None:
    conn = connect(path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
    finally:
        conn.close()


def get_meta(path: Path, key: str) -> str | None:
    conn = connect(path)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None
    finally:
        conn.close()


def update_remote_scan(path: Path, remote_paths: list[str]) -> dict[str, int]:
    """Remplace la liste distante et recalcule les statuts locaux."""
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    conn = connect(path)
    counts = {"present": 0, "absent": 0, "obsolete": 0}
    try:
        with conn:
            conn.execute("DELETE FROM remote_albums")
            for remote_path in remote_paths:
                parts = remote_path.split("/", 1)
                if len(parts) != 2:
                    continue
                artist, album = parts
                conn.execute(
                    "INSERT OR IGNORE INTO remote_albums(path, album_artist, album, checked_at) "
                    "VALUES(?, ?, ?, ?)",
                    (remote_path, artist, album, now),
                )
            remote_keys = {item.casefold() for item in remote_paths}
            rows = conn.execute(
                "SELECT id, album_artist, album, mtime, remote_synced_at FROM albums"
            ).fetchall()
            for row in rows:
                key = f"{row['album_artist']}/{row['album']}".casefold()
                if key not in remote_keys:
                    status = "absent"
                elif row["remote_synced_at"]:
                    try:
                        synced = dt.datetime.fromisoformat(row["remote_synced_at"]).timestamp()
                    except ValueError:
                        synced = 0.0
                    status = "obsolete" if float(row["mtime"]) > synced + 1 else "present"
                else:
                    status = "present"
                counts[status] = counts.get(status, 0) + 1
                conn.execute(
                    "UPDATE albums SET remote_status=?, remote_checked_at=? WHERE id=?",
                    (status, now, row["id"]),
                )
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('remote_checked_at', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (now,),
            )
        return counts
    finally:
        conn.close()


def list_remote_albums(path: Path) -> list[dict[str, str]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT path, album_artist, album, checked_at FROM remote_albums "
            "ORDER BY album_artist COLLATE NOCASE, album COLLATE NOCASE"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def mark_remote_synced(path: Path, album_path: Path) -> None:
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    conn = connect(path)
    try:
        with conn:
            conn.execute(
                "UPDATE albums SET remote_status='present', remote_synced_at=?, "
                "remote_checked_at=? WHERE path=?",
                (now, now, str(album_path)),
            )
    finally:
        conn.close()


def remove_remote_album(path: Path, remote_path: str) -> None:
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    conn = connect(path)
    try:
        with conn:
            conn.execute("DELETE FROM remote_albums WHERE path=?", (remote_path,))
            conn.execute(
                "UPDATE albums SET remote_status='absent', remote_checked_at=? "
                "WHERE lower(album_artist) || '/' || lower(album) = lower(?)",
                (now, remote_path),
            )
    finally:
        conn.close()


def record_transfer(
    path: Path,
    album_path: Path,
    started_at: str,
    status: str,
    error: str | None = None,
) -> None:
    finished_at = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    conn = connect(path)
    try:
        with conn:
            conn.execute(
                "INSERT INTO transfers(album_path, started_at, finished_at, status, error) "
                "VALUES(?, ?, ?, ?, ?)",
                (str(album_path), started_at, finished_at, status, error),
            )
    finally:
        conn.close()


def list_transfers(path: Path, limit: int = 100) -> list[dict[str, object]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT album_path, started_at, finished_at, status, error "
            "FROM transfers ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def list_inputs(path: Path) -> list[InputRow]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT id, path, kind, size, status, error FROM inputs ORDER BY path COLLATE NOCASE"
        ).fetchall()
        return [
            InputRow(
                id=row["id"],
                path=Path(row["path"]),
                kind=row["kind"],
                size=row["size"],
                status=row["status"],
                error=row["error"],
            )
            for row in rows
        ]
    finally:
        conn.close()


def mark_input(path: Path, input_path: Path, status: str, error: str | None = None) -> None:
    if not input_path.exists():
        return
    kind = _input_kind(input_path) or "file"
    size, mtime = _entry_signature(input_path)
    conn = connect(path)
    try:
        with conn:
            conn.execute(
                """
                INSERT INTO inputs(path, kind, size, mtime, status, error,
                                   last_imported_at, last_seen)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    kind=excluded.kind,
                    size=excluded.size,
                    mtime=excluded.mtime,
                    status=excluded.status,
                    error=excluded.error,
                    last_imported_at=excluded.last_imported_at,
                    last_seen=excluded.last_seen
                """,
                (
                    str(input_path),
                    kind,
                    size,
                    mtime,
                    status,
                    error,
                    time.strftime("%Y-%m-%dT%H:%M:%S"),
                    time.time_ns(),
                ),
            )
    finally:
        conn.close()


def album_tracks(path: Path, album_id: int) -> list[dict[str, object]]:
    conn = connect(path)
    try:
        rows = conn.execute(
            "SELECT disc, track, title, artist, path, size FROM tracks "
            "WHERE album_id=? ORDER BY disc, track",
            (album_id,),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def file_digest(path: Path) -> str:
    """Empreinte SHA-256 utilitaire (utilisée par les tests et la TUI)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def remove_index(path: Path) -> None:
    for candidate in (path, path.with_suffix(path.suffix + "-wal"), path.with_suffix(path.suffix + "-shm")):
        try:
            os.remove(candidate)
        except OSError:
            pass
