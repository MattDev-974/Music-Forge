from __future__ import annotations

from pathlib import Path

from music_forge.importer import Track, apply_folder_fallback


def make_track(path: Path, album: str = "", album_artist: str = "") -> Track:
    return Track(
        source=path,
        ext=path.suffix.lower(),
        raw_tags={},
        tags={},
        album_artist=album_artist,
        artist=album_artist,
        album=album,
        title=path.stem,
        track=1,
        disc=1,
    )


def test_folder_fallback_single_album(tmp_path: Path) -> None:
    album_dir = tmp_path / "Artiste" / "Album"
    album_dir.mkdir(parents=True)
    track = make_track(album_dir / "01 - Titre.flac")

    apply_folder_fallback([track], album_dir)

    assert track.album == "Album"
    assert track.album_artist == "Artiste"


def test_folder_fallback_multi_album_container(tmp_path: Path) -> None:
    root = tmp_path / "Artiste"
    album_dir = root / "Album"
    album_dir.mkdir(parents=True)
    track = make_track(album_dir / "01 - Titre.flac")

    apply_folder_fallback([track], root)

    assert track.album == "Album"
    assert track.album_artist == "Artiste"


def test_folder_fallback_disc_folder(tmp_path: Path) -> None:
    album_dir = tmp_path / "Artiste" / "Album"
    disc_dir = album_dir / "CD1"
    disc_dir.mkdir(parents=True)
    track = make_track(disc_dir / "01 - Titre.flac")

    apply_folder_fallback([track], album_dir)

    assert track.album == "Album"
    assert track.album_artist == "Artiste"


def test_folder_fallback_keeps_tags(tmp_path: Path) -> None:
    album_dir = tmp_path / "Dossier"
    album_dir.mkdir()
    track = make_track(album_dir / "01 - Titre.flac", album="Tag Album", album_artist="Tag Artiste")

    apply_folder_fallback([track], album_dir)

    assert track.album == "Tag Album"
    assert track.album_artist == "Tag Artiste"
    assert track.warnings == []


def test_select_albums_filters_by_path(tmp_path: Path) -> None:
    from music_forge import importer

    album_a = tmp_path / "Artiste" / "Album A"
    album_b = tmp_path / "Artiste" / "Album B"
    albums = [("Artiste", album_a), ("Artiste", album_b)]

    assert importer._select_albums(albums, None) == albums
    assert importer._select_albums(albums, album_a) == [("Artiste", album_a)]
    assert importer._select_albums(albums, tmp_path / "Autre") == []
