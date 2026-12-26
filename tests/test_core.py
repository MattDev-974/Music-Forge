from __future__ import annotations

import pytest

import music_forge.media as media
from music_forge import __version__
from music_forge.importer import (
    archive_filename,
    clean_text,
    human_size,
    number_from_filename,
    parse_pair,
    safe_component,
    safe_filename,
    title_from_filename,
)
from music_forge.media import (
    clean_album_name,
    clean_artist_tag,
    clean_title,
    extract_track_from_filename,
    make_filename,
    normalize_number,
    sanitize_name,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Artiste   Test  ", "Artiste Test"),
        ("A\u0000B", "AB"),
        ("Normal", "Normal"),
    ],
)
def test_clean_text(raw: str, expected: str) -> None:
    assert clean_text(raw) == expected


def test_safe_component_removes_forbidden_chars() -> None:
    assert safe_component('A/B\\C*D?E:"F"<G>|H') == "ABCDEFGH"
    assert safe_component("   ", fallback="Inconnu") == "Inconnu"


def test_safe_filename_and_archive_filename() -> None:
    assert safe_filename(3, "Titre", ".flac") == "03 - Titre.flac"
    assert archive_filename("Artiste", "Album") == "Artiste - Album.zip"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("1/12", (1, 12)),
        ("03", (3, None)),
        ("abc", (None, None)),
    ],
)
def test_parse_pair(raw: str, expected: tuple[int | None, int | None]) -> None:
    assert parse_pair(raw) == expected


@pytest.mark.parametrize(
    ("stem", "expected"),
    [
        ("01 - Intro", 1),
        ("7. Outro", 7),
        ("2026 - Annee", None),
        ("Titre", None),
    ],
)
def test_number_from_filename(stem: str, expected: int | None) -> None:
    assert number_from_filename(stem) == expected


def test_title_from_filename_strips_number_and_artist() -> None:
    assert title_from_filename("01 - Artiste - Titre", "Artiste") == "Titre"


def test_human_size() -> None:
    assert human_size(0) == "0 o"
    assert human_size(1024) == "1.0 Kio"


def test_media_name_helpers() -> None:
    assert sanitize_name('A/B:C*D?') == "ABCD"
    assert clean_album_name("Album [Explicit] (Deluxe)") == "Album"
    assert clean_artist_tag("A & B") == "A; B"
    assert clean_title("01 - Titre") == "Titre"
    assert extract_track_from_filename("7. Titre.flac") == "07"
    assert normalize_number("03/12") == "03"
    assert normalize_number("7") == "07"


def test_make_filename() -> None:
    meta = {"track": "01", "title": "Titre"}
    assert make_filename(meta) == "01 - Titre.flac"


def test_version_is_available() -> None:
    assert __version__.count(".") >= 1


def test_vorbis_keep_keys_default() -> None:
    keys = media.vorbis_keep_keys()
    assert {"title", "artist", "album", "albumartist", "tracknumber", "tracktotal", "discnumber", "disctotal", "date", "genre", "composer"} <= keys
    assert "metadata_block_picture" in keys
    assert "copyright" not in keys


def test_vorbis_no_lyrics_when_suppressed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media, "SUPPRIMER_TAGS_PAROLES", True)
    assert "lyrics" not in media.vorbis_keep_keys()


def test_vorbis_keep_lyrics_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media, "SUPPRIMER_TAGS_PAROLES", False)
    assert "lyrics" in media.vorbis_keep_keys()


def test_prune_vorbis_tags(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media, "SUPPRIMER_TAGS_PAROLES", True)
    tags = {
        "title": ["Titre"],
        "comment": ["inutile"],
        "metadata_block_picture": ["pochette"],
        "replaygain_track_gain": ["-6 dB"],
    }
    media.prune_vorbis_tags(tags)
    assert tags == {"title": ["Titre"], "metadata_block_picture": ["pochette"]}


def test_prune_id3_tags() -> None:
    tags = {
        "TIT2": "Titre",
        "TCOP": "copyright",
        "APIC:": "pochette",
        "TXXX:REPLAYGAIN_TRACK_GAIN": "-6 dB",
    }
    media.prune_id3_tags(tags)
    assert tags == {"TIT2": "Titre", "APIC:": "pochette"}


def test_prune_mp4_tags() -> None:
    tags = {
        "\xa9nam": "Titre",
        "cprt": "copyright",
        "covr": "pochette",
        "----:com.apple.iTunes:ISRC": "FRXXX",
    }
    media.prune_mp4_tags(tags)
    assert tags == {"\xa9nam": "Titre", "covr": "pochette"}


def test_custom_keep_list(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(media, "TAGS_A_CONSERVER", ("title", "comment"))
    keys = media.vorbis_keep_keys()
    assert "title" in keys
    assert "comment" in keys
    assert "artist" not in keys
