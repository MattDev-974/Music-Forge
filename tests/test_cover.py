from __future__ import annotations

from mutagen.flac import Picture

from music_forge.importer import choose_embedded_cover


def make_picture(data: bytes, mime: str = "image/jpeg") -> Picture:
    picture = Picture()
    picture.mime = mime
    picture.data = data
    return picture


def test_choose_embedded_cover_majority() -> None:
    a = make_picture(b"a" * 10)
    b = make_picture(b"b" * 20)
    assert choose_embedded_cover([a, b, a], "majority") is a


def test_choose_embedded_cover_tie_largest() -> None:
    a = make_picture(b"a" * 10)
    b = make_picture(b"b" * 20)
    assert choose_embedded_cover([a, b], "majority") is b


def test_choose_embedded_cover_first_and_largest() -> None:
    a = make_picture(b"a" * 10)
    b = make_picture(b"b" * 20)
    assert choose_embedded_cover([a, b], "first") is a
    assert choose_embedded_cover([a, b], "largest") is b


def test_choose_embedded_cover_none() -> None:
    assert choose_embedded_cover([make_picture(b"a")], "none") is None
    assert choose_embedded_cover([], "majority") is None
