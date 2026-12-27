from __future__ import annotations

import shutil
import struct
import subprocess
import zlib
from pathlib import Path

import pytest
from mutagen.flac import FLAC, Picture

from music_forge import importer

pytestmark = pytest.mark.integration


def _png(color: tuple[int, int, int], size: int = 16) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(color) * size for _ in range(size))
    header = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _make_flac(
    path: Path,
    title: str,
    track: int,
    cover: bytes,
) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t",
            "0.1",
            "-c:a",
            "flac",
            str(path),
        ],
        check=True,
    )
    audio = FLAC(path)
    audio["title"] = [title]
    audio["artist"] = ["Artiste"]
    audio["albumartist"] = ["Artiste"]
    audio["album"] = ["Album"]
    audio["tracknumber"] = [str(track)]
    audio["date"] = ["2026"]
    audio["genre"] = ["Test"]
    audio["comment"] = ["tag inutile"]
    audio["copyright"] = ["inutile"]
    audio["replaygain_track_gain"] = ["-6 dB"]
    picture = Picture()
    picture.type = 3
    picture.mime = "image/png"
    picture.desc = "cover"
    picture.data = cover
    audio.add_picture(picture)
    audio.save()


def test_folder_import_majority_cover_and_tag_pruning(tmp_path: Path) -> None:
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("ffmpeg/ffprobe indisponibles")

    cover_a = _png((255, 0, 0))
    cover_b = _png((0, 0, 255))
    album_dir = tmp_path / "input" / "Artiste" / "Album"
    album_dir.mkdir(parents=True)
    _make_flac(album_dir / "01 - Premier.flac", "Premier", 1, cover_a)
    _make_flac(album_dir / "02 - Second.flac", "Second", 2, cover_a)
    _make_flac(album_dir / "03 - Troisieme.flac", "Troisieme", 3, cover_b)

    root = tmp_path / "app"
    layout = importer.Layout(
        root=root,
        entree=tmp_path / "input",
        music=root / "music",
        archive=root / "archive",
        quarantine=root / "quarantine",
        logs=root / "logs",
        staging=root / "temp",
    )
    for directory in (layout.music, layout.archive, layout.quarantine, layout.logs, layout.staging):
        directory.mkdir(parents=True)

    outcome = importer.process_direct(album_dir, layout, importer.Options(cover_policy="majority"))

    assert outcome.success, outcome.errors
    output_album = layout.music / "Artiste" / "Album"
    tracks = sorted(output_album.glob("*.flac"))
    assert len(tracks) == 3
    audio = FLAC(tracks[0])
    assert audio["title"] == ["Premier"]
    assert audio["artist"] == ["Artiste"]
    assert audio["album"] == ["Album"]
    assert "comment" not in audio
    assert "copyright" not in audio
    assert "replaygain_track_gain" not in audio
    assert len(audio.pictures) == 1

    output_cover = output_album / "cover.png"
    assert output_cover.is_file()
    assert output_cover.read_bytes() == cover_a
    assert (layout.archive / "Artiste - Album.zip").is_file()
