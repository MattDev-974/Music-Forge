from __future__ import annotations

import zipfile
from pathlib import Path

from music_forge import importer
from music_forge.library import db


def _make_library(tmp_path: Path) -> tuple[Path, Path, Path]:
    music = tmp_path / "music"
    archive = tmp_path / "archive"
    inputs = tmp_path / "input"
    for path in (music, archive, inputs):
        path.mkdir()
    album = music / "Artiste" / "Album"
    album.mkdir(parents=True)
    (album / "01 - Premier.flac").write_bytes(b"")
    (album / "02 - Second.flac").write_bytes(b"")
    (album / "cover.jpg").write_bytes(b"cover")
    (inputs / "album.zip").write_bytes(b"PK")
    folder = inputs / "dossier"
    folder.mkdir()
    (folder / "01 - Test.flac").write_bytes(b"")
    return music, archive, inputs


def _make_archive(archive_path: Path, album_dir: Path) -> None:
    entries = importer.expected_archive_entries(album_dir)
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_STORED) as zf:
        for name in entries:
            relative = Path(name).relative_to(album_dir.name)
            zf.writestr(name, (album_dir / relative).read_bytes())


def test_scan_indexes_albums_and_inputs(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"

    report = db.scan(music, archive, inputs, database)

    assert report.albums == 1
    assert report.tracks == 2
    assert report.archives_missing == 1
    assert report.inputs == 2
    albums = db.list_albums(database)
    assert len(albums) == 1
    assert albums[0].artist == "Artiste"
    assert albums[0].album == "Album"
    assert albums[0].track_count == 2
    assert albums[0].archive_status == "missing"
    assert albums[0].cover_path == music / "Artiste" / "Album" / "cover.jpg"
    assert {row.kind for row in db.list_inputs(database)} == {"zip", "folder"}


def test_deep_scan_detects_present_archive(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    album_dir = music / "Artiste" / "Album"
    archive_path = archive / "Artiste - Album.zip"
    _make_archive(archive_path, album_dir)
    database = tmp_path / "library.db"

    report = db.scan(music, archive, inputs, database, deep=True)

    assert report.archives_present == 1
    assert db.list_albums(database)[0].archive_status == "present"


def test_input_status_is_preserved_until_file_changes(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)
    db.mark_input(database, inputs / "album.zip", "processed")

    db.scan(music, archive, inputs, database)
    statuses = {row.path.name: row.status for row in db.list_inputs(database)}
    assert statuses["album.zip"] == "processed"
    assert statuses["dossier"] == "new"


def test_summary_counts(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)

    data = db.summary(database)

    assert data["albums"] == 1
    assert data["tracks"] == 2
    assert data["archives_missing"] == 1
    assert data["inputs_new"] == 2


def test_mark_input_upserts_unindexed_input(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)
    new_file = inputs / "nouveau.zip"
    new_file.write_bytes(b"PK")

    db.mark_input(database, new_file, "processed")

    statuses = {row.path.name: row.status for row in db.list_inputs(database)}
    assert statuses["nouveau.zip"] == "processed"


def test_remote_scan_statuses_and_meta(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    album_a = music / "Artiste" / "Album"
    album_b = music / "Autre" / "Album B"
    album_b.mkdir(parents=True)
    (album_b / "01 - B.flac").write_bytes(b"")
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)

    counts = db.update_remote_scan(database, ["Artiste/Album", "Orphelin/Album"])
    assert counts == {"present": 1, "absent": 1, "obsolete": 0}
    albums = {row.album: row for row in db.list_albums(database)}
    assert albums["Album"].remote_status == "present"
    assert albums["Album B"].remote_status == "absent"
    assert [row["path"] for row in db.list_remote_albums(database)] == [
        "Artiste/Album",
        "Orphelin/Album",
    ]
    assert db.get_meta(database, "remote_checked_at") is not None

    db.mark_remote_synced(database, album_a)
    db.update_remote_scan(database, ["Artiste/Album"])
    albums = {row.album: row for row in db.list_albums(database)}
    assert albums["Album"].remote_status == "present"
    assert albums["Album B"].remote_status == "absent"

    # Un fichier local plus récent que la synchro rend l'album obsolète.
    import os
    import time

    target = album_a / "01 - Premier.flac"
    now = time.time() + 10
    os.utime(target, (now, now))
    db.scan(music, archive, inputs, database)
    db.update_remote_scan(database, ["Artiste/Album"])
    albums = {row.album: row for row in db.list_albums(database)}
    assert albums["Album"].remote_status == "obsolete"


def test_transfer_history(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)
    album = music / "Artiste" / "Album"

    db.record_transfer(database, album, "2026-01-01T10:00:00", "success")
    db.record_transfer(database, album, "2026-01-01T11:00:00", "failed", "rsync")

    rows = db.list_transfers(database)
    assert len(rows) == 2
    assert rows[0]["status"] == "failed"
    assert rows[0]["error"] == "rsync"
    assert rows[1]["status"] == "success"


def test_remove_remote_album(tmp_path: Path) -> None:
    music, archive, inputs = _make_library(tmp_path)
    database = tmp_path / "library.db"
    db.scan(music, archive, inputs, database)
    db.update_remote_scan(database, ["Artiste/Album"])

    db.remove_remote_album(database, "Artiste/Album")

    assert db.list_remote_albums(database) == []
    assert db.list_albums(database)[0].remote_status == "absent"
