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
