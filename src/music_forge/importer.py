#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Importeur musical transactionnel.

Entrée principale : Musique/Entree/*.zip
Sorties :
  Musique/Music/<Album Artist>/<Album>/...      bibliothèque musicale
  Musique/Archive/<Album Artist>/<Album>.zip   archives propres
  Musique/Logs/<nom>.log                       rapports
  Musique/A_verifier/                          imports en erreur
  Musique/.staging/                            travail temporaire (jamais scanné)

Un dossier ou un fichier audio déposé directement dans Entree est aussi accepté
(la source est alors laissée en place).

Sécurité : le ZIP d'entrée n'est supprimé qu'avec --cleanup-input, après
validation complète. Aucun fichier existant n'est écrasé silencieusement.
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Iterable

# Primitives fiables de l'ancien script : tags, pochettes, ffprobe, conversion.
from . import default_work_dir
from . import media as core

core.EXTENSION_SORTIE = ".flac"
core.SUPPRIMER_TAGS_PAROLES = False
core.FREQUENCE_MAX = 655_350
core.DOWNMIX_STEREO = False
core.APPLIQUER_DITHER = True
core.TAG_ALIASES["tracktotal"] = ("tracktotal", "TRACKTOTAL", "TXXX:TRACKTOTAL")
core.TAG_ALIASES["disctotal"] = ("disctotal", "DISCTOTAL", "TXXX:DISCTOTAL")

BASE_DIR = default_work_dir()
DEFAULT_ROOT = BASE_DIR / "Musique"

AUDIO_EXTS = {
    ".flac", ".opus", ".ogg", ".oga", ".mp3", ".m4a", ".m4b", ".mp4",
    ".aac", ".wav", ".aiff", ".aif", ".ape", ".wv", ".wma", ".mka",
    ".tta", ".mpc", ".dsf", ".dff",
}
COPY_EXTS = {".flac", ".opus", ".ogg", ".oga", ".mp3", ".m4a", ".m4b", ".mp4", ".aac"}
FLAC_CONVERT_EXTS = {".wav", ".aiff", ".aif", ".ape", ".wv", ".tta"}
LOSSY_CONVERT_EXTS = {".wma", ".mpc"}
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
ASSET_EXTS = IMAGE_EXTS | {".lrc", ".pdf"}
COVER_STEMS = {"cover", "folder", "front", "album", "artwork"}
IGNORED_DIRS = {"__macosx", "@eadir", "#recycle", "$recycle.bin", "lost+found", ".stfolder"}

MAX_ENTRIES = 20_000
MAX_TOTAL_UNCOMPRESSED = 20 * 1024**3
MAX_SINGLE_FILE = 8 * 1024**3
MAX_COMPRESSION_RATIO = 1000
MIN_FREE_SPACE = 1024**3
MAX_COMPONENT_BYTES = 180
MAX_FILENAME_BYTES = 240
MIN_COVER_SIDE = 200
VALIDATION_DECODE = True
DECODE_TIMEOUT = 900
ZIP_COMPRESSION = zipfile.ZIP_STORED

EXIT_OK = 0
EXIT_GENERAL = 1
EXIT_INVALID_ZIP = 2
EXIT_AMBIGUOUS = 3
EXIT_COLLISION = 4
EXIT_AUDIO = 5
EXIT_ARCHIVE = 6


class ImportFailure(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class Layout:
    root: Path
    entree: Path
    music: Path
    archive: Path
    quarantine: Path
    logs: Path
    staging: Path


@dataclass
class Options:
    dry_run: bool = False
    cleanup_input: bool = False
    quarantine_errors: bool = False
    convert_lossy: bool = False
    alac_to_flac: bool = False
    keep_staging: bool = False
    verbose: bool = False
    cover_policy: str = "majority"


@dataclass
class Track:
    source: Path
    ext: str
    raw_tags: dict[str, str]
    tags: dict[str, str]
    album_artist: str
    artist: str
    album: str
    title: str
    track: int
    disc: int
    track_total: int | None = None
    disc_total: int | None = None
    warnings: list[str] = field(default_factory=list)
    action: str = ""
    out_ext: str = ""
    dest: Path | None = None
    work: Path | None = None
    sha256: str = ""
    audio_sha: str = ""
    codec: str = ""
    size: int = 0
    duration: float = 0.0
    already: bool = False
    lossy_conversion: bool = False
    album_ref: "Album | None" = None

    def meta(self) -> dict[str, str]:
        return {
            "album_artist": self.album_artist,
            "artist": self.artist,
            "album": self.album,
            "title": self.title,
            "track": f"{self.track:02d}",
            "composer": self.tags.get("composer", ""),
            "disc": str(self.disc),
        }


@dataclass
class Album:
    album_artist: str
    album: str
    tracks: list[Track]
    source_root: Path
    dest_dir: Path
    archive_path: Path
    multidisc: bool = False
    cover_source: Path | None = None
    cover_dest: Path | None = None
    cover_copy: bool = False
    embedded_cover: object | None = None
    raw_images: list[Path] = field(default_factory=list)
    raw_lyrics: list[Path] = field(default_factory=list)
    raw_pdfs: list[Path] = field(default_factory=list)
    images: list[tuple[Path, Path]] = field(default_factory=list)
    lyrics: list[tuple[Track, Path, Path]] = field(default_factory=list)
    booklets: list[tuple[Path, Path]] = field(default_factory=list)
    changed: bool = False
    warnings: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.album_artist} — {self.album}"


@dataclass
class ArchiveRecord:
    album: Album
    final: Path
    tmp: Path | None = None
    backup: Path | None = None
    action: str = "unchanged"
    committed: bool = False


@dataclass
class Outcome:
    input_path: Path
    kind: str
    code: int = EXIT_OK
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    albums: list[Album] = field(default_factory=list)
    tracks: list[Track] = field(default_factory=list)
    archives: list[Path] = field(default_factory=list)
    installed: list[Path] = field(default_factory=list)
    input_sha256: str = ""
    decision: str = ""
    report_path: Path | None = None
    staging: Path | None = None
    started: str = ""

    @property
    def success(self) -> bool:
        return self.code == EXIT_OK


@dataclass
class Transaction:
    installed: list[Path] = field(default_factory=list)
    created_dirs: set[Path] = field(default_factory=set)
    archives: list[ArchiveRecord] = field(default_factory=list)


def nfc(text: str) -> str:
    return unicodedata.normalize("NFC", str(text))


def strip_text(text: str) -> str:
    text = nfc(text or "")
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    return text.strip()


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", strip_text(text))


def truncate_bytes(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", "ignore").rstrip(" .-")


def safe_component(text: str, fallback: str = "Inconnu") -> str:
    # Même logique que l'ancien script : suppression des caractères interdits,
    # sans remplacer ni fusionner les espaces.
    text = strip_text(text)
    text = re.sub(r'[\\/*?:"<>|]', "", text).strip()
    if not text or text in {".", ".."}:
        text = fallback
    return truncate_bytes(text, MAX_COMPONENT_BYTES).strip() or fallback


def safe_filename(number: int, title: str, ext: str) -> str:
    title = safe_component(title, "Titre")
    base = truncate_bytes(f"{number:02d} - {title}", MAX_FILENAME_BYTES - len(ext))
    return nfc(base.rstrip(" .-") + ext)


def archive_filename(artist_name: str, album_name: str) -> str:
    """Nom du ZIP propre : <Artiste> - <Album>.zip, sans sous-dossier."""
    base = truncate_bytes(
        f"{artist_name} - {album_name}", MAX_FILENAME_BYTES - len(".zip")
    ).rstrip(" .-")
    return nfc(base + ".zip")


def sha256_file(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            data = handle.read(chunk)
            if not data:
                break
            digest.update(data)
    return digest.hexdigest()


def find_equivalent_path(path: Path) -> Path | None:
    """Retrouve un chemin existant dont seule la forme Unicode diffère (NFD/NFC)."""
    if path.exists():
        return path
    parent = path.parent
    try:
        if not parent.is_dir():
            return None
        target = nfc(path.name)
        for entry in parent.iterdir():
            if nfc(entry.name) == target:
                return entry
    except OSError:
        return None
    return None


def resolve_dir(path: Path) -> Path:
    found = find_equivalent_path(path)
    return found if found is not None and found.is_dir() else path


def resolve_file(path: Path) -> Path:
    found = find_equivalent_path(path)
    return found if found is not None and found.is_file() else path


def is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().is_relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("o", "Kio", "Mio", "Gio", "Tio"):
        if value < 1024 or unit == "Tio":
            return f"{int(value)} o" if unit == "o" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} o"


def run(command: list[str], timeout: int | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except FileNotFoundError as exc:
        raise ImportFailure(EXIT_GENERAL, f"Outil introuvable : {command[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ImportFailure(EXIT_GENERAL, f"Délai dépassé : {command[0]}") from exc


def ffprobe_json(path: Path) -> dict:
    result = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], 120)
    if result.returncode != 0:
        lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
        raise ImportFailure(EXIT_AUDIO, f"ffprobe a échoué sur {path.name} : {lines[-1] if lines else 'erreur'}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ImportFailure(EXIT_AUDIO, f"Réponse ffprobe illisible pour {path.name}") from exc


def probe_media(path: Path) -> dict:
    data = ffprobe_json(path)
    audio = next((s for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    if not audio:
        raise ImportFailure(EXIT_AUDIO, f"Aucun flux audio dans {path.name}")
    try:
        duration = float(data.get("format", {}).get("duration") or audio.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    return {
        "codec": (audio.get("codec_name") or "").lower(),
        "duration": duration,
        "sample_rate": int(audio.get("sample_rate") or 0),
        "channels": int(audio.get("channels") or 0),
        "bit_rate": int(data.get("format", {}).get("bit_rate") or 0),
    }


def image_dimensions(path: Path) -> tuple[int, int]:
    result = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                  "stream=width,height", "-of", "csv=p=0:s=x", str(path)], 30)
    if result.returncode != 0:
        return (0, 0)
    match = re.match(r"(\d+)x(\d+)", (result.stdout or "").strip())
    return (int(match.group(1)), int(match.group(2))) if match else (0, 0)


def decode_audio(path: Path) -> None:
    if not VALIDATION_DECODE:
        return
    result = run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(path),
                  "-map", "0:a:0", "-f", "null", "-"], DECODE_TIMEOUT)
    if result.returncode != 0:
        lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
        raise ImportFailure(EXIT_AUDIO, f"Décodage impossible pour {path.name} : {lines[-1] if lines else 'erreur'}")


def audio_pcm_sha(path: Path) -> str:
    """Empreinte du PCM décodé : ignore les tags et compare le vrai contenu audio."""
    command = ["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-i", str(path),
               "-map", "0:a:0", "-f", "f32le", "-"]
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError as exc:
        raise ImportFailure(EXIT_GENERAL, "ffmpeg est introuvable") from exc
    digest = hashlib.sha256()
    assert process.stdout is not None
    while True:
        chunk = process.stdout.read(1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    stderr = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
    if process.wait() != 0:
        lines = [line for line in stderr.splitlines() if line.strip()]
        raise ImportFailure(EXIT_AUDIO, f"Décodage audio impossible pour {path.name} : {lines[-1] if lines else 'erreur'}")
    return digest.hexdigest()


def validate_audio(path: Path, expected_duration: float = 0.0) -> dict:
    info = probe_media(path)
    if info["duration"] <= 0:
        raise ImportFailure(EXIT_AUDIO, f"Durée nulle ou illisible pour {path.name}")
    if expected_duration > 0:
        tolerance = max(2.0, expected_duration * 0.01)
        if abs(info["duration"] - expected_duration) > tolerance:
            raise ImportFailure(EXIT_AUDIO, f"Durée incohérente pour {path.name} : {info['duration']:.1f}s au lieu de {expected_duration:.1f}s")
    decode_audio(path)
    return info


def walk_files(root: Path) -> Iterable[Path]:
    for current, directories, files in os.walk(root):
        directories[:] = sorted(d for d in directories if not d.startswith(".") and d.lower() not in IGNORED_DIRS)
        for name in sorted(files, key=str.lower):
            path = Path(current) / name
            if name.startswith(".") or name.startswith("._") or path.is_symlink():
                continue
            yield path


def path_disc_hint(path: Path) -> int | None:
    match = re.search(r"(?:^|/)(?:cd|disc|disque)\s*([0-9]{1,2})(?:/|$)", nfc(path.as_posix()), re.I)
    return int(match.group(1)) if match else None


def parse_pair(value: str) -> tuple[int | None, int | None]:
    match = re.match(r"^\s*([0-9]{1,3})(?:\s*/\s*([0-9]{1,3}))?\s*$", clean_text(value))
    if not match:
        return (None, None)
    return (int(match.group(1)), int(match.group(2)) if match.group(2) else None)


def number_from_filename(stem: str) -> int | None:
    match = re.match(r"^\s*([0-9]{1,3})\s*[-._)]\s*", clean_text(stem))
    if not match:
        match = re.match(r"^\s*([0-9]{1,3})\s+", clean_text(stem))
    if not match:
        return None
    number = int(match.group(1))
    return number if 0 < number <= 999 else None


def title_from_filename(stem: str, artist: str = "") -> str:
    title = clean_text(stem)
    title = re.sub(r"^\s*[0-9]{1,3}\s*[-._)]\s*", "", title)
    title = re.sub(r"^\s*[0-9]{1,3}\s+", "", title)
    if artist:
        title = re.sub(rf"^{re.escape(clean_text(artist))}\s*[-–—:]\s*", "", title, flags=re.I)
    return title.strip(" -–—_")


def tag_value(tags: dict[str, str], key: str) -> str:
    return clean_text(tags.get(key, ""))


# ---------------------------------------------------------------------------
# Lecture des pistes
# ---------------------------------------------------------------------------


def read_track(path: Path) -> Track:
    ext = path.suffix.lower()
    try:
        raw = core.read_tags(path)
    except Exception as exc:
        raise ImportFailure(EXIT_AMBIGUOUS, f"Tags illisibles pour {path.name} : {exc}") from exc
    raw = {key: strip_text(value) for key, value in raw.items()}

    album_artist = core.clean_string(raw.get("albumartist", ""), only_first=True)
    artist = core.clean_artist_tag(raw.get("artist", ""))
    album = core.clean_album_name(raw.get("album", ""))
    title = strip_text(raw.get("title", ""))
    track_no, track_total = parse_pair(tag_value(raw, "tracknumber"))
    disc_no, disc_total = parse_pair(tag_value(raw, "discnumber"))
    if track_total is None:
        track_total = parse_pair(tag_value(raw, "tracktotal"))[0]
    if disc_total is None:
        disc_total = parse_pair(tag_value(raw, "disctotal"))[0]

    warnings: list[str] = []
    filename_track = number_from_filename(path.stem)
    if filename_track is not None:
        if track_no is None:
            track_no = filename_track
            warnings.append("TRACKNUMBER déduit du nom de fichier")
        elif track_no != filename_track:
            warnings.append(
                f"TRACKNUMBER {track_no} corrigé en {filename_track} d'après le nom de fichier"
            )
            track_no = filename_track
    if not title:
        title = title_from_filename(path.stem, artist or album_artist)
        if title:
            warnings.append("TITLE déduit du nom de fichier")
    if disc_no is None:
        hint = path_disc_hint(path)
        disc_no = hint or 1
        if hint:
            warnings.append(f"DISCNUMBER déduit du chemin (CD{hint})")

    return Track(
        source=path,
        ext=ext,
        raw_tags=dict(raw),
        tags=dict(raw),
        album_artist=album_artist,
        artist=artist,
        album=album,
        title=title,
        track=track_no or 0,
        disc=disc_no or 1,
        track_total=track_total,
        disc_total=disc_total,
        warnings=warnings,
        size=path.stat().st_size if path.exists() else 0,
    )


DISC_DIR_RE = re.compile(r"^(?:cd|disc|disque)\s*[0-9]+$", re.I)


def _album_dir_for(source: Path) -> Path:
    parent = source.parent
    return parent.parent if DISC_DIR_RE.match(parent.name) else parent


def apply_folder_fallback(tracks: list[Track], source_root: Path) -> None:
    """Complète ALBUM / ALBUMARTIST manquants à partir de l'arborescence."""
    for track in tracks:
        album_dir = _album_dir_for(track.source)
        if not track.album:
            track.album = album_dir.name if album_dir != source_root else source_root.name
            track.warnings.append("ALBUM déduit du dossier")
        if not track.album_artist:
            if album_dir != source_root:
                track.album_artist = album_dir.parent.name
            elif source_root.parent.name:
                track.album_artist = source_root.parent.name
            else:
                track.album_artist = album_dir.name
            track.warnings.append("ALBUMARTIST déduit du dossier")


def analyze_albums(
    tracks: list[Track], source_root: Path, layout: Layout
) -> tuple[list[Album], list[str]]:
    issues: list[str] = []

    # Si un seul ALBUMARTIST est renseigné pour un album, on complète les pistes
    # qui n'ont que le même ARTIST : règle fiable, journalisée.
    by_album: dict[str, list[Track]] = defaultdict(list)
    for track in tracks:
        if track.album:
            by_album[track.album.casefold()].append(track)
    for same_album in by_album.values():
        present = {item.album_artist for item in same_album if item.album_artist}
        if len(present) == 1:
            reference = next(iter(present))
            for item in same_album:
                if not item.album_artist and (
                    not item.artist or item.artist.casefold() == reference.casefold()
                ):
                    item.album_artist = reference
                    item.warnings.append("ALBUMARTIST complété depuis les autres pistes de l'album")

    groups: dict[tuple[str, str], list[Track]] = defaultdict(list)
    for track in tracks:
        groups[(track.album_artist.casefold(), track.album.casefold())].append(track)

    albums: list[Album] = []
    for group in groups.values():
        group.sort(key=lambda item: (item.disc, item.track, item.source.name.lower()))
        group_issues: list[str] = []
        album_names = {item.album for item in group if item.album}
        if not album_names:
            issues.append("ALBUM absent sur " + ", ".join(item.source.name for item in group[:4]))
            continue
        if len(album_names) > 1:
            issues.append("ALBUM contradictoire dans un même groupe de pistes")
            continue
        album_name = next(iter(album_names))

        album_artists = {item.album_artist for item in group if item.album_artist}
        if len(album_artists) > 1:
            issues.append(f"ALBUMARTIST contradictoire pour « {album_name} » : " + ", ".join(sorted(album_artists)))
            continue

        if len(album_artists) == 1:
            album_artist = next(iter(album_artists))
            for item in group:
                if not item.album_artist:
                    item.album_artist = album_artist
                    item.warnings.append("ALBUMARTIST complété depuis les autres pistes")
        else:
            artists = {item.artist for item in group if item.artist}
            if len(artists) != 1:
                issues.append(f"ALBUMARTIST absent et ARTIST ambigus pour « {album_name} »")
                continue
            album_artist = next(iter(artists))
            for item in group:
                item.album_artist = album_artist
                item.warnings.append("ALBUMARTIST déduit de ARTIST (unique)")

        for item in group:
            if not item.artist:
                item.artist = item.album_artist
                item.warnings.append("ARTIST complété depuis ALBUMARTIST")
            if not item.title:
                group_issues.append(f"TITLE absent sur {item.source.name}")
            if item.track <= 0:
                group_issues.append(f"TRACKNUMBER absent ou invalide sur {item.source.name}")
            if item.disc <= 0:
                item.disc = 1
        if group_issues:
            issues.extend(group_issues)
            continue

        max_disc = max(item.disc for item in group)
        disc_total = max([max_disc] + [item.disc_total or 0 for item in group])
        for item in group:
            item.disc_total = disc_total

        by_disc: dict[int, list[Track]] = defaultdict(list)
        for item in group:
            by_disc[item.disc].append(item)
        for disc_tracks in by_disc.values():
            max_track = max(item.track for item in disc_tracks)
            for item in disc_tracks:
                item.track_total = max(item.track_total or 0, max_track) or None

        seen: dict[tuple[int, int], Track] = {}
        for item in group:
            key = (item.disc, item.track)
            if key in seen:
                group_issues.append(
                    f"Numéro de piste dupliqué : CD{item.disc} piste {item.track:02d} "
                    f"({seen[key].source.name} / {item.source.name})"
                )
            else:
                seen[key] = item
        if group_issues:
            issues.extend(group_issues)
            continue

        parents = [item.source.parent for item in group]
        if len(parents) == 1:
            album_root = parents[0]
        else:
            try:
                album_root = Path(os.path.commonpath([str(parent) for parent in parents]))
            except ValueError:
                album_root = source_root

        artist_component = safe_component(album_artist, "Artiste inconnu")
        album_component = safe_component(album_name, "Album inconnu")
        artist_dir = resolve_dir(layout.music / artist_component)
        dest_dir = resolve_dir(artist_dir / album_component)
        archive_path = resolve_file(
            layout.archive / archive_filename(dest_dir.parent.name, dest_dir.name)
        )
        album = Album(
            album_artist=clean_text(album_artist),
            album=clean_text(album_name),
            tracks=group,
            source_root=album_root,
            dest_dir=dest_dir,
            archive_path=archive_path,
            multidisc=disc_total > 1 or any(item.disc != 1 for item in group),
        )
        for item in group:
            item.album_ref = album
        albums.append(album)

    albums.sort(key=lambda item: (item.album_artist.casefold(), item.album.casefold()))
    return albums, issues


def collect_assets(root: Path) -> list[Path]:
    return [path for path in walk_files(root) if path.suffix.lower() in ASSET_EXTS]


def assign_assets(albums: list[Album], assets: list[Path]) -> None:
    for asset in assets:
        candidates = [album for album in albums if is_within(asset, album.source_root)]
        if not candidates and len(albums) == 1:
            candidates = albums
        if not candidates:
            continue
        depth = max(len(album.source_root.parts) for album in candidates)
        candidates = [album for album in candidates if len(album.source_root.parts) == depth]
        for album in candidates:
            suffix = asset.suffix.lower()
            if suffix == ".lrc":
                album.raw_lyrics.append(asset)
            elif suffix == ".pdf":
                album.raw_pdfs.append(asset)
            else:
                album.raw_images.append(asset)


def unique_images(album: Album) -> list[tuple[Path, str]]:
    seen: set[str] = set()
    result: list[tuple[Path, str]] = []
    for image in album.raw_images:
        try:
            digest = sha256_file(image)
        except OSError:
            continue
        if digest in seen:
            continue
        seen.add(digest)
        result.append((image, digest))
    return result


def pick_cover(images: list[tuple[Path, str]]) -> tuple[Path | None, str | None, str | None]:
    candidates: list[tuple[float, Path, str]] = []
    for image, digest in images:
        width, height = image_dimensions(image)
        if width < MIN_COVER_SIDE or height < MIN_COVER_SIDE:
            continue
        stem = image.stem.casefold()
        score = 0.0
        if stem in COVER_STEMS or any(stem.startswith(name + " ") for name in COVER_STEMS):
            score += 10_000
        if width == height:
            score += 1_000
        score += min(width * height, 16_000_000) / 1_000
        if image.suffix.lower() in {".jpg", ".jpeg", ".png"}:
            score += 100
        candidates.append((score, image, digest))
    if not candidates:
        return (None, None, None)
    candidates.sort(key=lambda item: (-item[0], item[1].name.lower()))
    _, best, digest = candidates[0]
    extension = best.suffix.lower()
    if extension == ".jpeg":
        extension = ".jpg"
    return (best, "cover" + extension, digest)


def extra_image_name(image: Path, used: set[str], index: int) -> str:
    stem = clean_text(image.stem).casefold()
    extension = image.suffix.lower()
    if extension == ".jpeg":
        extension = ".jpg"
    if "back" in stem:
        base = "back"
    elif "disc" in stem or re.search(r"\bcd\s*[0-9]", stem):
        base = "disc"
    elif "booklet" in stem or "book" in stem:
        base = "booklet"
    else:
        base = safe_component(image.stem, f"artwork-{index:02d}")
    name = base + extension
    counter = 2
    while name in used:
        name = f"{base}-{counter}{extension}"
        counter += 1
    used.add(name)
    return name


def choose_embedded_cover(pictures: list, policy: str = "majority"):
    """Choisit une pochette intégrée selon la politique demandée."""
    pictures = [picture for picture in pictures if picture is not None]
    if not pictures or policy == "none":
        return None
    if policy == "first":
        return pictures[0]
    if policy == "largest":
        return max(pictures, key=lambda picture: len(getattr(picture, "data", b"") or b""))
    counts: Counter[str] = Counter()
    first: dict[str, object] = {}
    for picture in pictures:
        data = bytes(getattr(picture, "data", b"") or b"")
        digest = hashlib.sha256(data).hexdigest()
        counts[digest] += 1
        first.setdefault(digest, picture)
    digest = max(
        counts,
        key=lambda item: (
            counts[item],
            len(bytes(getattr(first[item], "data", b"") or b"")),
        ),
    )
    return first[digest]


def attach_assets(album: Album, cover_policy: str = "majority") -> None:
    images = unique_images(album)
    cover, cover_name, cover_digest = pick_cover(images)
    used: set[str] = set()
    album.images = []
    album.cover_source = None
    album.cover_dest = None
    album.cover_copy = False

    if cover is not None and cover_name:
        album.cover_source = cover
        album.cover_dest = album.dest_dir / cover_name
        album.cover_copy = True
        used.add(cover_name)
        for image, digest in images:
            if digest == cover_digest:
                continue
            name = extra_image_name(image, used, len(used) + 1)
            album.images.append((image, album.dest_dir / name))
    else:
        for image, _digest in images:
            name = extra_image_name(image, used, len(used) + 1)
            album.images.append((image, album.dest_dir / name))
        pictures = []
        for track in album.tracks:
            try:
                picture = core.extract_cover(track.source)
            except Exception:
                picture = None
            if picture is not None:
                pictures.append(picture)
        picture = choose_embedded_cover(pictures, cover_policy)
        if picture is not None:
            extension = ".png" if "png" in (picture.mime or "").lower() else ".jpg"
            album.cover_dest = album.dest_dir / ("cover" + extension)
            album.embedded_cover = picture
            album.cover_copy = True

    by_stem = {nfc(track.source.stem.casefold()): track for track in album.tracks}
    album.lyrics = []
    for lrc in album.raw_lyrics:
        target = by_stem.get(nfc(lrc.stem.casefold()))
        if target is None:
            number = number_from_filename(lrc.stem)
            if number is not None:
                matches = [track for track in album.tracks if track.track == number]
                if len(matches) == 1:
                    target = matches[0]
        if target is None and len(album.tracks) == 1 and len(album.raw_lyrics) == 1:
            target = album.tracks[0]
        if target is None or target.dest is None:
            album.warnings.append(f"Paroles non associées : {lrc.name}")
            continue
        if any(track is target for track, _src, _dst in album.lyrics):
            album.warnings.append(f"Plusieurs .lrc pour la même piste : {lrc.name}")
            continue
        album.lyrics.append((target, lrc, target.dest.with_suffix(".lrc")))

    album.booklets = []
    for index, pdf in enumerate(album.raw_pdfs, start=1):
        name = "booklet.pdf" if len(album.raw_pdfs) == 1 else f"booklet-{index:02d}.pdf"
        album.booklets.append((pdf, album.dest_dir / name))


# ---------------------------------------------------------------------------
# Planification et détection des collisions
# ---------------------------------------------------------------------------


def choose_action(track: Track, options: Options) -> tuple[str, str, bool]:
    ext = track.ext
    info = probe_media(track.source)
    track.duration = info["duration"]
    codec = info["codec"]
    track.codec = codec

    if ext in FLAC_CONVERT_EXTS:
        return ("convert", ".flac", False)
    if options.convert_lossy and ext != ".flac" and not core.is_lossless_codec(codec):
        return ("convert", ".flac", True)
    if ext in COPY_EXTS:
        if ext == ".flac":
            return ("copie", ext, False)
        if ext in {".m4a", ".m4b", ".mp4"}:
            if codec == "alac":
                return ("convert", ".flac", False) if options.alac_to_flac else ("conserve", ext, False)
            if codec == "aac":
                return ("conserve", ext, False)
            raise ImportFailure(EXIT_GENERAL, f"Codec {codec or 'inconnu'} non pris en charge dans {track.source.name}")
        if ext == ".oga":
            return ("conserve", ".ogg", False)
        return ("conserve", ext, False)
    if ext in LOSSY_CONVERT_EXTS:
        if options.convert_lossy:
            return ("convert", ".flac", True)
        raise ImportFailure(EXIT_GENERAL, f"Format lossy non converti automatiquement : {ext} ({track.source.name}). Utilise --convert-lossy-to-flac.")
    raise ImportFailure(EXIT_GENERAL, f"Format non pris en charge : {ext} ({track.source.name})")


def plan_tracks(albums: list[Album], layout: Layout, staging_work: Path, options: Options) -> None:
    destinations: dict[Path, str] = {}
    archives: dict[Path, str] = {}
    for album in albums:
        if album.dest_dir in destinations:
            raise ImportFailure(EXIT_COLLISION, f"Deux albums produisent le même dossier : {album.dest_dir}")
        destinations[album.dest_dir] = album.label
        if album.archive_path in archives:
            raise ImportFailure(EXIT_COLLISION, f"Deux albums produisent la même archive : {album.archive_path}")
        archives[album.archive_path] = album.label

        for track in album.tracks:
            action, out_ext, lossy = choose_action(track, options)
            track.action = action
            track.out_ext = out_ext
            track.lossy_conversion = lossy
            target_dir = album.dest_dir / f"CD{track.disc}" if album.multidisc else album.dest_dir
            track.dest = target_dir / safe_filename(track.track, track.title, out_ext)
            track.work = staging_work / track.dest.relative_to(layout.music)
        album.tracks.sort(key=lambda item: (item.disc, item.track))
        attach_assets(album, options.cover_policy)


def work_for(destination: Path, staging_work: Path, layout: Layout) -> Path:
    return staging_work / destination.relative_to(layout.music)


def same_content(path: Path, size: int, digest: str) -> bool:
    try:
        return path.stat().st_size == size and sha256_file(path) == digest
    except OSError:
        return False


def preflight(albums: list[Album], layout: Layout, options: Options) -> None:
    destinations: dict[Path, Track] = {}
    for album in albums:
        existing_numbers: dict[tuple[int, int], Path] = {}
        if album.dest_dir.is_dir():
            for existing_path in walk_files(album.dest_dir):
                if existing_path.suffix.lower() not in AUDIO_EXTS:
                    continue
                try:
                    existing_tags = core.read_tags(existing_path)
                except Exception:
                    continue
                number, _ = parse_pair(tag_value(existing_tags, "tracknumber"))
                disc, _ = parse_pair(tag_value(existing_tags, "discnumber"))
                if number:
                    existing_numbers[(disc or 1, number)] = existing_path
        for track in album.tracks:
            if track.dest is None:
                raise ImportFailure(EXIT_GENERAL, f"Destination manquante pour {track.source.name}")
            previous = destinations.get(track.dest)
            if previous is not None:
                if sha256_file(previous.source) == sha256_file(track.source):
                    track.already = True
                    track.action = "doublon"
                    track.warnings.append(f"Doublon interne de {previous.source.name}")
                    continue
                if audio_pcm_sha(previous.source) == audio_pcm_sha(track.source):
                    track.already = True
                    track.action = "doublon"
                    track.warnings.append(f"Doublon interne de {previous.source.name}")
                    continue
                raise ImportFailure(EXIT_COLLISION, f"Deux pistes produisent la même destination : {track.dest}")
            existing = find_equivalent_path(track.dest)
            if existing is not None and existing.is_file():
                if audio_pcm_sha(existing) == audio_pcm_sha(track.source):
                    track.dest = existing
                    track.already = True
                    track.action = "déjà"
                    continue
                raise ImportFailure(EXIT_COLLISION, f"Un fichier différent existe déjà : {existing}")

            previous_number = existing_numbers.get((track.disc, track.track))
            if previous_number is not None and previous_number != track.dest:
                raise ImportFailure(
                    EXIT_COLLISION,
                    f"Numéro de piste déjà utilisé dans la bibliothèque : "
                    f"CD{track.disc} piste {track.track:02d} "
                    f"({previous_number.name} / {track.source.name}). "
                    "Nettoie ou renumérote l'album existant avant de réimporter.",
                )
            destinations[track.dest] = track

        pending_images: list[tuple[Path, Path]] = []
        for source, dest in album.images:
            existing = find_equivalent_path(dest)
            if existing is not None and existing.is_file():
                if same_content(existing, source.stat().st_size, sha256_file(source)):
                    continue
                raise ImportFailure(EXIT_COLLISION, f"Une image différente existe déjà : {existing}")
            pending_images.append((source, dest))
        album.images = pending_images

        pending_lyrics: list[tuple[Track, Path, Path]] = []
        for track, source, dest in album.lyrics:
            existing = find_equivalent_path(dest)
            if existing is not None and existing.is_file():
                if same_content(existing, source.stat().st_size, sha256_file(source)):
                    continue
                raise ImportFailure(EXIT_COLLISION, f"Un fichier de paroles différent existe déjà : {existing}")
            pending_lyrics.append((track, source, dest))
        album.lyrics = pending_lyrics

        pending_booklets: list[tuple[Path, Path]] = []
        for source, dest in album.booklets:
            existing = find_equivalent_path(dest)
            if existing is not None and existing.is_file():
                if same_content(existing, source.stat().st_size, sha256_file(source)):
                    continue
                raise ImportFailure(EXIT_COLLISION, f"Un PDF différent existe déjà : {existing}")
            pending_booklets.append((source, dest))
        album.booklets = pending_booklets

        if album.cover_source is not None and album.cover_dest is not None:
            existing_cover = find_equivalent_path(album.cover_dest)
            if existing_cover is not None and existing_cover.is_file():
                if same_content(existing_cover, album.cover_source.stat().st_size, sha256_file(album.cover_source)):
                    album.cover_copy = False
                else:
                    raise ImportFailure(EXIT_COLLISION, f"Une pochette différente existe déjà : {existing_cover}")
            else:
                album.cover_copy = True
        elif album.embedded_cover is not None and album.cover_dest is not None:
            album.cover_copy = not album.cover_dest.exists()
        else:
            album.cover_copy = False

        album.changed = bool(
            any(not track.already for track in album.tracks)
            or album.images
            or album.lyrics
            or album.booklets
            or (album.cover_copy and album.cover_dest is not None)
        )

        if album.archive_path.exists() and not album.changed:
            if not archive_matches(album.archive_path, album.dest_dir):
                raise ImportFailure(EXIT_ARCHIVE, f"Archive existante incohérente avec Music : {album.archive_path}")


# ---------------------------------------------------------------------------
# Tags des fichiers copiés
# ---------------------------------------------------------------------------


def _set_vorbis_tags(audio, track: Track) -> None:
    audio["artist"] = [track.artist]
    audio["albumartist"] = [track.album_artist]
    audio["album"] = [track.album]
    audio["title"] = [track.title]
    audio["tracknumber"] = [f"{track.track:02d}"]
    if track.track_total:
        audio["tracktotal"] = [str(track.track_total)]
    audio["discnumber"] = [str(track.disc)]
    if track.disc_total:
        audio["disctotal"] = [str(track.disc_total)]
    for key in core.TAGS_A_CONSERVER:
        if key in core.TAGS_COMMUNS or key in core.TAGS_PAROLES:
            continue
        value = tag_value(track.tags, key)
        if value:
            audio[key] = [value]


def write_tags(destination: Path, track: Track) -> None:
    ext = destination.suffix.lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC
            audio = FLAC(destination)
            _set_vorbis_tags(audio, track)
            audio.save()
        elif ext == ".opus":
            from mutagen.oggopus import OggOpus
            audio = OggOpus(destination)
            _set_vorbis_tags(audio, track)
            audio.save()
        elif ext in {".ogg", ".oga"}:
            from mutagen.oggvorbis import OggVorbis
            audio = OggVorbis(destination)
            _set_vorbis_tags(audio, track)
            audio.save()
        elif ext == ".mp3":
            from mutagen.easyid3 import EasyID3
            from mutagen.mp3 import MP3
            audio = MP3(destination)
            if audio.tags is None:
                audio.add_tags()
            easy = EasyID3(destination)
            easy["title"] = track.title
            easy["artist"] = track.artist
            easy["albumartist"] = track.album_artist
            easy["album"] = track.album
            easy["tracknumber"] = f"{track.track}/{track.track_total}" if track.track_total else str(track.track)
            easy["discnumber"] = f"{track.disc}/{track.disc_total}" if track.disc_total else str(track.disc)
            for key in ("date", "genre", "composer", "copyright", "isrc", "organization", "barcode"):
                value = tag_value(track.tags, key)
                if value:
                    easy[key] = value
            easy.save()
        elif ext in {".m4a", ".m4b", ".mp4"}:
            from mutagen.mp4 import MP4
            audio = MP4(destination)
            audio["\xa9nam"] = [track.title]
            audio["\xa9ART"] = [track.artist]
            audio["aART"] = [track.album_artist]
            audio["\xa9alb"] = [track.album]
            audio["trkn"] = [(track.track, track.track_total or 0)]
            audio["disk"] = [(track.disc, track.disc_total or 0)]
            for atom, key in (("\xa9day", "date"), ("\xa9gen", "genre"), ("\xa9wrt", "composer"), ("cprt", "copyright")):
                value = tag_value(track.tags, key)
                if value:
                    audio[atom] = [value]
            audio.save()
        # .aac brut : pas de conteneur de tags exploitable
        core.prune_file_tags(destination)
    except Exception as exc:
        raise ImportFailure(EXIT_GENERAL, f"Impossible d'écrire les tags de {destination.name} : {exc}") from exc


def finalize_flac(path: Path, track: Track) -> None:
    from mutagen.flac import FLAC
    try:
        audio = FLAC(path)
        audio["tracknumber"] = [f"{track.track:02d}"]
        if track.track_total:
            audio["tracktotal"] = [str(track.track_total)]
        audio["discnumber"] = [str(track.disc)]
        if track.disc_total:
            audio["disctotal"] = [str(track.disc_total)]
        audio.save()
    except Exception as exc:
        raise ImportFailure(EXIT_GENERAL, f"Impossible de finaliser les tags FLAC de {path.name} : {exc}") from exc


# ---------------------------------------------------------------------------
# Bibliothèque temporaire
# ---------------------------------------------------------------------------


def build_work(albums: list[Album], layout: Layout, staging_work: Path, options: Options) -> None:
    for album in albums:
        for track in album.tracks:
            if track.already or track.work is None:
                continue
            track.work.parent.mkdir(parents=True, exist_ok=True)
            if track.action == "convert":
                core.convert_audio(track.source, track.work, track.tags, track.meta(), verbose=False)
                finalize_flac(track.work, track)
            else:
                shutil.copy2(track.source, track.work)
                write_tags(track.work, track)
            os.chmod(track.work, 0o644)

        if album.cover_copy and album.cover_dest is not None:
            destination = work_for(album.cover_dest, staging_work, layout)
            destination.parent.mkdir(parents=True, exist_ok=True)
            if album.cover_source is not None:
                shutil.copy2(album.cover_source, destination)
            elif album.embedded_cover is not None:
                destination.write_bytes(album.embedded_cover.data)  # type: ignore[attr-defined]
            os.chmod(destination, 0o644)
            album.changed = True

        for source, dest in album.images:
            destination = work_for(dest, staging_work, layout)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            os.chmod(destination, 0o644)

        for _track, source, dest in album.lyrics:
            destination = work_for(dest, staging_work, layout)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            os.chmod(destination, 0o644)

        for source, dest in album.booklets:
            destination = work_for(dest, staging_work, layout)
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            os.chmod(destination, 0o644)


EXPECTED_CODECS = {
    ".flac": {"flac"}, ".opus": {"opus"}, ".mp3": {"mp3"},
    ".ogg": {"vorbis", "opus"}, ".oga": {"vorbis", "opus"},
    ".m4a": {"aac", "alac"}, ".m4b": {"aac", "alac"}, ".mp4": {"aac", "alac"},
    ".aac": {"aac"},
}


def validate_work(albums: list[Album]) -> None:
    for album in albums:
        for track in album.tracks:
            if track.already or track.work is None:
                continue
            info = validate_audio(track.work, track.duration)
            expected = EXPECTED_CODECS.get(track.out_ext)
            if expected and info["codec"] not in expected:
                raise ImportFailure(EXIT_AUDIO, f"Codec inattendu pour {track.work.name} : {info['codec']}")


# ---------------------------------------------------------------------------
# Installation et archives
# ---------------------------------------------------------------------------


def ensure_directory(path: Path, created: set[Path]) -> None:
    missing: list[Path] = []
    current = path
    while not current.exists():
        missing.append(current)
        if current.parent == current:
            break
        current = current.parent
    path.mkdir(parents=True, exist_ok=True)
    created.update(missing)


def atomic_move(source: Path, destination: Path) -> None:
    """Déplace un fichier, y compris entre deux systèmes de fichiers (EXDEV)."""
    try:
        os.replace(source, destination)
        return
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
    temporary = destination.parent / f".{destination.name}.{os.getpid()}.part"
    try:
        shutil.copy2(source, temporary)
        os.replace(temporary, destination)
        source.unlink()
    finally:
        temporary.unlink(missing_ok=True)


def install_work(layout: Layout, staging_work: Path) -> tuple[list[Path], set[Path]]:
    installed: list[Path] = []
    created: set[Path] = set()
    work_files = [path for path in walk_files(staging_work) if path.is_file()]

    for work in work_files:
        destination = layout.music / work.relative_to(staging_work)
        if destination.exists():
            if same_content(destination, work.stat().st_size, sha256_file(work)):
                work.unlink()
                continue
            raise ImportFailure(EXIT_COLLISION, f"Un fichier différent est apparu dans Music : {destination}")

    try:
        for work in work_files:
            if not work.exists():
                continue
            destination = layout.music / work.relative_to(staging_work)
            ensure_directory(destination.parent, created)
            atomic_move(work, destination)
            os.chmod(destination, 0o644)
            installed.append(destination)
    except Exception:
        rollback_installed(installed, created)
        raise
    return installed, created


def rollback_installed(installed: list[Path], created: set[Path]) -> None:
    for path in reversed(installed):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    for directory in sorted(created, key=lambda item: len(item.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass


def expected_archive_entries(album_dir: Path) -> dict[str, tuple[int, str]]:
    entries: dict[str, tuple[int, str]] = {}
    root_name = album_dir.name
    for path in walk_files(album_dir):
        if not path.is_file():
            continue
        relative_name = path.relative_to(album_dir).as_posix()
        entries[f"{root_name}/{relative_name}"] = (path.stat().st_size, sha256_file(path))
    return entries


def archive_matches(archive: Path, album_dir: Path) -> bool:
    if not archive.is_file() or not album_dir.is_dir():
        return False
    try:
        expected = expected_archive_entries(album_dir)
        with zipfile.ZipFile(archive, "r") as zf:
            if zf.testzip() is not None:
                return False
            names = [name for name in zf.namelist() if not name.endswith("/")]
            if set(names) != set(expected):
                return False
            for name, (size, digest) in expected.items():
                info = zf.getinfo(name)
                if info.file_size != size:
                    return False
                hasher = hashlib.sha256()
                with zf.open(name) as handle:
                    while True:
                        chunk = handle.read(1024 * 1024)
                        if not chunk:
                            break
                        hasher.update(chunk)
                if hasher.hexdigest() != digest:
                    return False
        return True
    except (OSError, zipfile.BadZipFile, KeyError):
        return False


def build_archive(album: Album, temporary: Path) -> None:
    if not album.dest_dir.is_dir():
        raise ImportFailure(EXIT_ARCHIVE, f"Dossier album introuvable : {album.dest_dir}")
    files = [path for path in walk_files(album.dest_dir) if path.is_file()]
    if not files:
        raise ImportFailure(EXIT_ARCHIVE, f"Aucun fichier à archiver dans {album.dest_dir}")
    temporary.parent.mkdir(parents=True, exist_ok=True)
    temporary.unlink(missing_ok=True)
    root_name = album.dest_dir.name
    try:
        with zipfile.ZipFile(temporary, "w", compression=ZIP_COMPRESSION, allowZip64=True) as zf:
            for path in sorted(files, key=lambda item: item.as_posix()):
                arcname = f"{root_name}/{path.relative_to(album.dest_dir).as_posix()}"
                zf.write(path, arcname)
        with zipfile.ZipFile(temporary, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                raise ImportFailure(EXIT_ARCHIVE, f"ZIP temporaire corrompu : {bad}")
        if not archive_matches(temporary, album.dest_dir):
            raise ImportFailure(EXIT_ARCHIVE, f"Contenu du ZIP temporaire incohérent : {temporary}")
        os.chmod(temporary, 0o644)
    except ImportFailure:
        temporary.unlink(missing_ok=True)
        raise
    except Exception as exc:
        temporary.unlink(missing_ok=True)
        raise ImportFailure(EXIT_ARCHIVE, f"Création du ZIP impossible : {exc}") from exc


def prepare_archives(albums: list[Album], force: bool = False) -> list[ArchiveRecord]:
    records: list[ArchiveRecord] = []
    try:
        for album in albums:
            final = album.archive_path
            if final.exists() and archive_matches(final, album.dest_dir) and not force:
                records.append(ArchiveRecord(album=album, final=final, action="unchanged"))
                continue
            if final.exists() and not force and not album.changed:
                raise ImportFailure(EXIT_ARCHIVE, f"Archive existante différente et album inchangé : {final}")
            action = "replace" if final.exists() else "create"
            temporary = final.with_name(final.name + ".tmp")
            build_archive(album, temporary)
            records.append(ArchiveRecord(album=album, final=final, tmp=temporary, action=action))
        return records
    except Exception:
        for record in records:
            if record.tmp is not None:
                record.tmp.unlink(missing_ok=True)
        raise


def commit_archives(records: list[ArchiveRecord]) -> None:
    committed: list[ArchiveRecord] = []
    try:
        for record in records:
            if record.tmp is None:
                continue
            if record.final.exists():
                backup = record.final.with_name(record.final.name + ".bak")
                backup.unlink(missing_ok=True)
                os.replace(record.final, backup)
                record.backup = backup
            os.replace(record.tmp, record.final)
            record.tmp = None
            record.committed = True
            committed.append(record)
    except Exception as exc:
        restore_archives(committed)
        for record in records:
            if record.tmp is not None:
                record.tmp.unlink(missing_ok=True)
        raise ImportFailure(EXIT_ARCHIVE, f"Publication des ZIP impossible : {exc}") from exc


def restore_archives(records: list[ArchiveRecord]) -> None:
    for record in reversed(records):
        if record.committed:
            try:
                record.final.unlink(missing_ok=True)
            except OSError:
                pass
        if record.backup is not None and record.backup.exists():
            try:
                os.replace(record.backup, record.final)
            except OSError:
                pass
        if record.tmp is not None:
            record.tmp.unlink(missing_ok=True)
    for record in records:
        if record.backup is not None:
            record.backup.unlink(missing_ok=True)


def finalize_archives(records: list[ArchiveRecord]) -> None:
    for record in records:
        if record.backup is not None:
            record.backup.unlink(missing_ok=True)


def verify_final(albums: list[Album], installed: list[Path], records: list[ArchiveRecord]) -> None:
    for path in installed:
        if not path.is_file() or path.stat().st_size == 0:
            raise ImportFailure(EXIT_AUDIO, f"Fichier installé manquant ou vide : {path}")
    for album in albums:
        if not album.dest_dir.is_dir():
            raise ImportFailure(EXIT_ARCHIVE, f"Dossier album absent : {album.dest_dir}")
        if not album.archive_path.is_file():
            raise ImportFailure(EXIT_ARCHIVE, f"Archive absente : {album.archive_path}")
    for record in records:
        if not archive_matches(record.final, record.album.dest_dir):
            raise ImportFailure(EXIT_ARCHIVE, f"Vérification finale du ZIP échouée : {record.final}")


# ---------------------------------------------------------------------------
# ZIP : validation et extraction
# ---------------------------------------------------------------------------


def validate_zip(path: Path, layout: Layout) -> int:
    if not zipfile.is_zipfile(path):
        raise ImportFailure(EXIT_INVALID_ZIP, f"Ce n'est pas un ZIP valide : {path.name}")
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ENTRIES:
                raise ImportFailure(EXIT_INVALID_ZIP, f"Trop d'entrées dans le ZIP ({len(infos)} > {MAX_ENTRIES})")
            total = 0
            for info in infos:
                name = info.filename
                if info.flag_bits & 0x1:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Entrée chiffrée refusée : {name}")
                if any(ord(ch) < 32 for ch in name) or "\\" in name:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Nom d'entrée interdit : {name!r}")
                if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Chemin absolu refusé : {name}")
                parts = PurePosixPath(name).parts
                if any(part == ".." for part in parts):
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Chemin ../ refusé : {name}")
                mode = (info.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Lien symbolique refusé : {name}")
                if info.is_dir():
                    continue
                if info.file_size > MAX_SINGLE_FILE:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Fichier trop volumineux : {name} ({human_size(info.file_size)})")
                total += info.file_size
                if total > MAX_TOTAL_UNCOMPRESSED:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Archive décompressée trop volumineuse (> {human_size(MAX_TOTAL_UNCOMPRESSED)})")
                if info.file_size > 100 * 1024**2 and info.compress_size > 0 and info.file_size / info.compress_size > MAX_COMPRESSION_RATIO:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Ratio de compression suspect pour {name}")
            free = shutil.disk_usage(layout.root).free
            if free < total + MIN_FREE_SPACE:
                raise ImportFailure(EXIT_GENERAL, f"Espace disque insuffisant : {human_size(free)} libres, {human_size(total + MIN_FREE_SPACE)} nécessaires")
            for info in infos:
                if info.is_dir():
                    continue
                try:
                    with zf.open(info, "r") as handle:
                        while handle.read(1024 * 1024):
                            pass
                except (zlib.error, zipfile.BadZipFile, OSError, RuntimeError, EOFError) as exc:
                    raise ImportFailure(
                        EXIT_INVALID_ZIP,
                        f"Archive corrompue : {info.filename} ({exc})",
                    )
            return total
    except ImportFailure:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
        raise ImportFailure(EXIT_INVALID_ZIP, f"ZIP illisible : {exc}") from exc


def extract_zip(path: Path, extract_dir: Path, total: int) -> None:
    extract_dir.mkdir(parents=True, exist_ok=True)
    written_total = 0
    try:
        with zipfile.ZipFile(path, "r") as zf:
            for info in zf.infolist():
                name = info.filename
                parts = PurePosixPath(name.replace("\\", "/")).parts
                if not parts or parts[0] == "__MACOSX" or any(part.startswith("._") for part in parts):
                    continue
                target = extract_dir.joinpath(*parts)
                if not is_within(target, extract_dir):
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Chemin hors staging : {name}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Entrée dupliquée dans le ZIP : {name}")
                written = 0
                with zf.open(info, "r") as source, target.open("wb") as destination:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        written_total += len(chunk)
                        if written > info.file_size or written_total > total + 1024:
                            raise ImportFailure(EXIT_INVALID_ZIP, f"Taille d'extraction incohérente : {name}")
                        destination.write(chunk)
                if written != info.file_size:
                    raise ImportFailure(EXIT_INVALID_ZIP, f"Extraction incomplète : {name}")
                os.chmod(target, 0o644)
    except ImportFailure:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, zlib.error) as exc:
        raise ImportFailure(EXIT_INVALID_ZIP, f"Extraction impossible : {exc}") from exc


def make_staging(layout: Layout, name: str, parent: Path | None = None) -> Path:
    base = parent or layout.staging
    base.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    token = os.urandom(3).hex()
    job = base / f"job-{stamp}-{token}"
    job.mkdir(parents=True, exist_ok=False)
    for child in ("extracted", "work", "output", "rollback", "manifests"):
        (job / child).mkdir()
    return job


def discover_tracks(root: Path) -> list[Track]:
    tracks = [read_track(path) for path in walk_files(root) if path.suffix.lower() in AUDIO_EXTS]
    if not tracks:
        raise ImportFailure(EXIT_GENERAL, "Aucun fichier audio détecté")
    return tracks


# ---------------------------------------------------------------------------
# Pipeline commun
# ---------------------------------------------------------------------------


def print_step(number: int, total: int, label: str, status: str) -> None:
    dots = "." * max(3, 48 - len(label))
    print(f"[{number}/{total}] {label}{dots} {status}")


def inspect_plan(albums: list[Album], layout: Layout) -> None:
    print("\nPrévisions :")
    labels = {"copie": "COPIE", "conserve": "CONSERVE", "convert": "CONVERTIT",
              "déjà": "DÉJÀ LÀ", "doublon": "DOUBLON"}
    for album in albums:
        for track in album.tracks:
            label = labels.get(track.action, track.action.upper())
            print(f"  [{label:<9}] {track.source.name} -> {relative(track.dest, layout.root) if track.dest else '?'}")
        if album.cover_source is not None:
            print(f"  [POCHETTE] {album.cover_source.name} -> {relative(album.cover_dest, layout.root) if album.cover_dest else '?'}")
        for _track, source, dest in album.lyrics:
            print(f"  [PAROLES]  {source.name} -> {relative(dest, layout.root)}")
        print(f"  [ARCHIVE]  {relative(album.dest_dir, layout.root)}/ -> {relative(album.archive_path, layout.root)}")
    total = sum(len(album.tracks) for album in albums)
    conversions = sum(1 for album in albums for track in album.tracks if track.action == "convert")
    lossy = sum(1 for album in albums for track in album.tracks if track.lossy_conversion)
    print("\nRésumé :")
    print(f"  {total} piste(s)")
    print(f"  {conversions} conversion(s) lossless")
    print(f"  {lossy} conversion(s) lossy")
    print("  0 erreur")
    print("\nAucun fichier n'a été modifié (--dry-run).")


def import_tracks(
    tracks: list[Track],
    source_root: Path,
    layout: Layout,
    options: Options,
    staging: Path,
    outcome: Outcome,
    tx: Transaction,
    assets: list[Path] | None = None,
) -> None:
    outcome.tracks = tracks
    albums, issues = analyze_albums(tracks, source_root, layout)
    if issues:
        raise ImportFailure(EXIT_AMBIGUOUS, " | ".join(issues))
    if not albums:
        raise ImportFailure(EXIT_AMBIGUOUS, "Aucun album exploitable")
    outcome.albums = albums
    assign_assets(albums, collect_assets(source_root) if assets is None else assets)
    print_step(3, 7, "Analyse des pistes", f"{len(tracks)} trouvée(s)")

    staging_work = staging / "work"
    plan_tracks(albums, layout, staging_work, options)
    preflight(albums, layout, options)
    print_step(4, 7, "Normalisation des métadonnées", "OK")

    if options.dry_run:
        inspect_plan(albums, layout)
        return

    build_work(albums, layout, staging_work, options)
    validate_work(albums)
    print_step(5, 7, "Création de la bibliothèque", "OK")

    installed, created = install_work(layout, staging_work)
    tx.installed.extend(installed)
    tx.created_dirs.update(created)

    records = prepare_archives(albums)
    tx.archives = records
    commit_archives(records)
    print_step(6, 7, "Création du ZIP propre", "OK")

    verify_final(albums, installed, records)
    print_step(7, 7, "Vérification finale", "OK")

    for album in albums:
        if album.archive_path.is_file():
            outcome.archives.append(album.archive_path)


# ---------------------------------------------------------------------------
# Console et rapports
# ---------------------------------------------------------------------------

BOX_WIDTH = 70


def print_box(title: str, lines: Iterable[str] = ()) -> None:
    print("┌" + "─" * BOX_WIDTH + "┐")
    print("│ " + title.ljust(BOX_WIDTH - 2)[: BOX_WIDTH - 2] + " │")
    for line in lines:
        print("│ " + str(line)[: BOX_WIDTH - 2].ljust(BOX_WIDTH - 2) + " │")
    print("└" + "─" * BOX_WIDTH + "┘")


def print_error_block(path: Path, errors: list[str], report: Path | None, decision: str) -> None:
    print_box("IMPORT INCOMPLET", [f"Source : {path.name}"])
    for error in errors:
        print(f"[ERREUR] {error}")
    print(f"[INFO]   {decision}")
    if report is not None:
        print(f"[INFO]   Rapport : {report}")


def outcome_summary(outcome: Outcome, layout: Layout) -> None:
    print("\n" + "─" * (BOX_WIDTH + 2))
    for album in outcome.albums:
        print(f"Album       : {album.label}")
        print(f"Destination : {relative(album.dest_dir, layout.root)}/")
        print(f"Archive     : {relative(album.archive_path, layout.root)}")
    copies = sum(1 for track in outcome.tracks if track.action == "copie")
    conserved = [track for track in outcome.tracks if track.action == "conserve"]
    converted_lossless = sum(1 for track in outcome.tracks if track.action == "convert" and not track.lossy_conversion)
    converted_lossy = sum(1 for track in outcome.tracks if track.action == "convert" and track.lossy_conversion)
    already = sum(1 for track in outcome.tracks if track.action in {"déjà", "doublon"})
    covers = sum(1 for album in outcome.albums if album.cover_copy)
    lyrics = sum(len(album.lyrics) for album in outcome.albums)
    print("\nRésultat :")
    print(f"  {copies:>3} FLAC copiés sans réencodage")
    for codec, count in sorted(Counter(track.codec.upper() or track.out_ext.upper().lstrip(".") for track in conserved).items()):
        print(f"  {count:>3} {codec} conservé(s)")
    print(f"  {converted_lossless:>3} conversions lossless")
    if converted_lossy:
        print(f"  {converted_lossy:>3} conversions lossy")
    print(f"  {already:>3} fichier(s) déjà présent(s)")
    print(f"  {covers:>3} pochette(s) copiée(s)")
    print(f"  {lyrics:>3} fichier(s) de paroles copié(s)")
    print(f"  {len(outcome.errors):>3} erreur(s)")
    print("    0 collision(s)")
    if outcome.decision:
        print(f"\n{outcome.decision}")
    if outcome.report_path is not None:
        print(f"Rapport     : {relative(outcome.report_path, layout.root)}")


def report_path_for(layout: Layout, input_path: Path) -> Path:
    layout.logs.mkdir(parents=True, exist_ok=True)
    stem = safe_component(input_path.stem, "import")
    candidate = layout.logs / f"{stem}.log"
    if candidate.exists():
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        candidate = layout.logs / f"{stem}-{stamp}.log"
        counter = 2
        while candidate.exists():
            candidate = layout.logs / f"{stem}-{stamp}-{counter}.log"
            counter += 1
    return candidate


def tags_line(tags: dict[str, str]) -> str:
    keys = ("albumartist", "artist", "album", "title", "tracknumber", "tracktotal",
            "discnumber", "disctotal", "date", "genre")
    parts = [f"{key}={tags.get(key, '')}" for key in keys if tags.get(key)]
    return "; ".join(parts) if parts else "(aucun)"


def report_text(outcome: Outcome, input_path: Path, kind: str) -> str:
    lines: list[str] = [
        "RAPPORT D'IMPORT MUSICAL",
        "=" * 72,
        f"Date            : {outcome.started}",
        f"Entrée          : {input_path}",
        f"Type            : {kind}",
        f"SHA-256 entrée  : {outcome.input_sha256 or '(non calculé)'}",
        f"Code de sortie  : {outcome.code}",
        f"Décision        : {outcome.decision or '(à déterminer)'}",
        "",
        "PISTES",
        "-" * 72,
    ]
    if not outcome.tracks:
        lines.append("(aucune piste lue)")
    for track in outcome.tracks:
        after = {**track.tags, "albumartist": track.album_artist, "artist": track.artist,
                 "album": track.album, "title": track.title,
                 "tracknumber": str(track.track), "discnumber": str(track.disc)}
        lines.extend([
            f"- {track.source}",
            f"  action      : {track.action or '?'}",
            f"  destination : {track.dest or '?'}",
            f"  avant       : {tags_line(track.raw_tags)}",
            f"  après       : {tags_line(after)}",
        ])
        for warning in track.warnings:
            lines.append(f"  avertissement: {warning}")
    lines.extend(["", "ALBUMS", "-" * 72])
    if not outcome.albums:
        lines.append("(aucun album installé)")
    for album in outcome.albums:
        lines.extend([
            f"- {album.label}",
            f"  source      : {album.source_root}",
            f"  destination : {album.dest_dir}",
            f"  archive     : {album.archive_path}",
            f"  pochette    : {album.cover_dest or '(intégrée ou absente)'}",
        ])
        for source, destination in album.images:
            lines.append(f"  image       : {source.name} -> {destination.name}")
        for _track, source, destination in album.lyrics:
            lines.append(f"  paroles     : {source.name} -> {destination.name}")
        for source, destination in album.booklets:
            lines.append(f"  PDF         : {source.name} -> {destination.name}")
        for warning in album.warnings:
            lines.append(f"  avertissement: {warning}")
    lines.extend(["", "ARCHIVES", "-" * 72])
    if not outcome.archives:
        lines.append("(aucune archive créée)")
    for archive in outcome.archives:
        lines.append(f"- {archive}")
    lines.extend(["", "ERREURS ET AVERTISSEMENTS", "-" * 72])
    for error in outcome.errors:
        lines.append(f"[ERREUR] {error}")
    for warning in outcome.warnings:
        lines.append(f"[AVERTISSEMENT] {warning}")
    if not outcome.errors and not outcome.warnings:
        lines.append("(aucun)")
    lines.extend(["", "FIN DU RAPPORT"])
    return "\n".join(lines) + "\n"


def write_report(outcome: Outcome, layout: Layout, input_path: Path, kind: str, force: bool = False) -> Path | None:
    if outcome.report_path is not None and not force:
        return outcome.report_path
    path = outcome.report_path or report_path_for(layout, input_path)
    try:
        path.write_text(report_text(outcome, input_path, kind), encoding="utf-8")
        outcome.report_path = path
        return path
    except OSError as exc:
        print(f"[ERREUR] Impossible d'écrire le rapport {path} : {exc}")
        return None


def move_to_quarantine(path: Path, layout: Layout) -> Path | None:
    if not path.exists():
        return None
    layout.quarantine.mkdir(parents=True, exist_ok=True)
    target = layout.quarantine / path.name
    if target.exists():
        suffix = sha256_file(path)[:8]
        target = layout.quarantine / f"{path.stem}-{suffix}{path.suffix}"
        counter = 2
        while target.exists():
            target = layout.quarantine / f"{path.stem}-{suffix}-{counter}{path.suffix}"
            counter += 1
    try:
        shutil.move(str(path), str(target))
        return target
    except OSError as exc:
        print(f"[ERREUR] Déplacement vers la quarantaine impossible : {exc}")
        return None


def finalize_input(
    outcome: Outcome,
    tx: Transaction,
    input_path: Path,
    kind: str,
    layout: Layout,
    options: Options,
    staging: Path | None,
) -> None:
    if outcome.success:
        finalize_archives(tx.archives)
        if options.dry_run:
            outcome.decision = "Simulation : aucun fichier modifié."
        elif options.cleanup_input and kind == "zip":
            outcome.decision = "ZIP d'entrée supprimé après vérification complète."
            # Le rapport doit exister avant la suppression du ZIP.
            preliminary = write_report(outcome, layout, input_path, kind)
            if preliminary is None:
                outcome.code = EXIT_GENERAL
                outcome.errors.append("Rapport non écrit : ZIP d'entrée conservé")
                outcome.decision = "ZIP d'entrée conservé (rapport non écrit)"
            else:
                try:
                    current = sha256_file(input_path)
                    if current != outcome.input_sha256:
                        outcome.code = EXIT_GENERAL
                        outcome.errors.append("Le ZIP d'entrée a changé pendant le traitement : non supprimé")
                        outcome.decision = "ZIP d'entrée conservé (empreinte modifiée)"
                    else:
                        input_path.unlink()
                except OSError as exc:
                    outcome.code = EXIT_GENERAL
                    outcome.errors.append(f"Suppression du ZIP d'entrée impossible : {exc}")
                    outcome.decision = "ZIP d'entrée conservé (suppression impossible)"
                write_report(outcome, layout, input_path, kind, force=True)
        elif kind == "zip":
            outcome.decision = "ZIP d'entrée conservé en attente de décision finale."
        else:
            outcome.decision = "Source directe conservée (la suppression est réservée aux ZIP d'entrée)."
    else:
        if options.dry_run:
            outcome.decision = "Simulation : import en erreur, aucun fichier déplacé."
        elif options.quarantine_errors and kind == "zip" and input_path.exists():
            moved = move_to_quarantine(input_path, layout)
            if moved is not None:
                outcome.decision = f"ZIP d'entrée déplacé vers quarantine/input : {moved}"
            else:
                outcome.decision = "ZIP d'entrée conservé dans le dossier d'entrée (déplacement impossible)"
        else:
            if kind == "zip":
                outcome.decision = "ZIP d'entrée conservé dans le dossier d'entrée (aucune suppression destructive)."
            else:
                outcome.decision = "Source directe conservée dans Entree."

    if staging is not None and options.keep_staging and not outcome.success:
        outcome.warnings.append(f"Staging conservé : {staging}")

    if not options.dry_run and outcome.report_path is None:
        report = write_report(outcome, layout, input_path, kind)
        if report is None and outcome.code == EXIT_OK:
            outcome.code = EXIT_GENERAL
            outcome.errors.append("Rapport non écrit")
    if staging is not None:
        if options.keep_staging and not outcome.success:
            pass
        else:
            shutil.rmtree(staging, ignore_errors=True)


def process_zip(path: Path, layout: Layout, options: Options) -> Outcome:
    outcome = Outcome(input_path=path, kind="zip",
                      started=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    tx = Transaction()
    staging: Path | None = None
    try:
        print_box("IMPORT MUSICAL", [f"Source : {path.name}", "État   : traitement"])
        outcome.input_sha256 = sha256_file(path)
        total = validate_zip(path, layout)
        print_step(1, 7, "Vérification du ZIP", "OK")
        staging = make_staging(layout, path.stem)
        outcome.staging = staging
        extract_dir = staging / "extracted"
        extract_zip(path, extract_dir, total)
        print_step(2, 7, "Extraction sécurisée", "OK")
        tracks = [read_track(item) for item in walk_files(extract_dir) if item.suffix.lower() in AUDIO_EXTS]
        if not tracks:
            raise ImportFailure(EXIT_GENERAL, "Aucun fichier audio détecté dans le ZIP")
        apply_folder_fallback(tracks, extract_dir)
        import_tracks(tracks, extract_dir, layout, options, staging, outcome, tx)
        outcome.code = EXIT_OK
    except ImportFailure as exc:
        outcome.code = exc.code
        outcome.errors.append(exc.message)
    except Exception as exc:
        outcome.code = EXIT_GENERAL
        outcome.errors.append(f"Erreur inattendue : {exc}")
    finally:
        if not outcome.success:
            restore_archives(tx.archives)
            rollback_installed(tx.installed, tx.created_dirs)
        finalize_input(outcome, tx, path, "zip", layout, options, staging)
    if outcome.success:
        outcome_summary(outcome, layout)
    else:
        print_error_block(path, outcome.errors, outcome.report_path, outcome.decision)
    return outcome


def process_direct(path: Path, layout: Layout, options: Options) -> Outcome:
    kind = "folder" if path.is_dir() else "audio"
    outcome = Outcome(input_path=path, kind=kind,
                      started=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    tx = Transaction()
    staging: Path | None = None
    try:
        print_box("IMPORT MUSICAL", [f"Source : {path.name}", f"Type   : {kind}"])
        if path.is_file():
            outcome.input_sha256 = sha256_file(path)
        print_step(1, 7, "Vérification de la source", "OK")
        staging = make_staging(layout, path.name)
        outcome.staging = staging
        source_root = path if path.is_dir() else path.parent
        tracks = discover_tracks(source_root) if path.is_dir() else [read_track(path)]
        if path.is_dir():
            apply_folder_fallback(tracks, source_root)
        print_step(2, 7, "Préparation", "OK")
        import_tracks(
            tracks, source_root, layout, options, staging, outcome, tx,
            assets=None if path.is_dir() else [],
        )
        outcome.code = EXIT_OK
    except ImportFailure as exc:
        outcome.code = exc.code
        outcome.errors.append(exc.message)
    except Exception as exc:
        outcome.code = EXIT_GENERAL
        outcome.errors.append(f"Erreur inattendue : {exc}")
    finally:
        if not outcome.success:
            restore_archives(tx.archives)
            rollback_installed(tx.installed, tx.created_dirs)
        finalize_input(outcome, tx, path, kind, layout, options, staging)
    if outcome.success:
        outcome_summary(outcome, layout)
    else:
        print_error_block(path, outcome.errors, outcome.report_path, outcome.decision)
    return outcome


def process_direct_group(paths: list[Path], layout: Layout, options: Options) -> Outcome:
    """Traite plusieurs fichiers audio isolés comme un seul lot d'albums."""
    if not paths:
        raise ValueError("lot audio vide")
    source_root = paths[0].parent
    outcome = Outcome(input_path=source_root, kind="folder",
                      started=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    tx = Transaction()
    staging: Path | None = None
    try:
        print_box("IMPORT MUSICAL", [
            f"Source : {source_root.name}",
            f"Type   : {len(paths)} fichier(s) audio",
        ])
        print_step(1, 7, "Vérification de la source", "OK")
        staging = make_staging(layout, f"lot-{source_root.name}")
        outcome.staging = staging
        tracks = [read_track(path) for path in paths]
        apply_folder_fallback(tracks, source_root)
        print_step(2, 7, "Préparation", "OK")
        import_tracks(tracks, source_root, layout, options, staging, outcome, tx, assets=[])
        outcome.code = EXIT_OK
    except ImportFailure as exc:
        outcome.code = exc.code
        outcome.errors.append(exc.message)
    except Exception as exc:
        outcome.code = EXIT_GENERAL
        outcome.errors.append(f"Erreur inattendue : {exc}")
    finally:
        if not outcome.success:
            restore_archives(tx.archives)
            rollback_installed(tx.installed, tx.created_dirs)
        finalize_input(outcome, tx, source_root, "folder", layout, options, staging)
    if outcome.success:
        outcome_summary(outcome, layout)
    else:
        print_error_block(source_root, outcome.errors, outcome.report_path, outcome.decision)
    return outcome


# ---------------------------------------------------------------------------
# Maintenance
# ---------------------------------------------------------------------------


def music_album_dirs(layout: Layout) -> list[tuple[str, Path]]:
    result: list[tuple[str, Path]] = []
    if not layout.music.is_dir():
        return result
    for artist_dir in sorted(layout.music.iterdir(), key=lambda item: item.name.lower()):
        if not artist_dir.is_dir() or artist_dir.name.startswith("."):
            continue
        for album_dir in sorted(artist_dir.iterdir(), key=lambda item: item.name.lower()):
            if not album_dir.is_dir() or album_dir.name.startswith("."):
                continue
            if any(path.suffix.lower() in AUDIO_EXTS for path in walk_files(album_dir)):
                result.append((artist_dir.name, album_dir))
    return result


def make_album_for_dir(layout: Layout, artist_name: str, album_dir: Path) -> Album:
    multidisc = any(
        child.is_dir() and re.match(r"^CD[0-9]+$", child.name, re.I)
        for child in album_dir.iterdir()
    )
    return Album(
        album_artist=artist_name,
        album=album_dir.name,
        tracks=[],
        source_root=album_dir,
        dest_dir=album_dir,
        archive_path=layout.archive / archive_filename(artist_name, album_dir.name),
        multidisc=multidisc,
    )


def _select_albums(
    albums: list[tuple[str, Path]], album_path: Path | None
) -> list[tuple[str, Path]]:
    if album_path is None:
        return albums
    target = album_path.expanduser().resolve()
    return [(artist, path) for artist, path in albums if path.resolve() == target]


def rebuild_archives(
    layout: Layout, options: Options, album_path: Path | None = None
) -> int:
    albums = _select_albums(music_album_dirs(layout), album_path)
    if not albums:
        print("Aucun album audio trouvé dans Music.")
        return EXIT_GENERAL if album_path is not None else EXIT_OK
    print_box("RECONSTRUCTION DES ARCHIVES", [f"Albums : {len(albums)}"])
    errors = 0
    for artist_name, album_dir in albums:
        album = make_album_for_dir(layout, artist_name, album_dir)
        if options.dry_run:
            action = "à jour" if archive_matches(album.archive_path, album_dir) else "à reconstruire"
            print(f"[ARCHIVE] {relative(album.archive_path, layout.root)} ({action})")
            continue
        records: list[ArchiveRecord] = []
        try:
            records = prepare_archives([album], force=True)
            commit_archives(records)
            if not archive_matches(album.archive_path, album_dir):
                raise ImportFailure(EXIT_ARCHIVE, f"Vérification échouée : {album.archive_path}")
            finalize_archives(records)
            print(f"[OK] {relative(album.archive_path, layout.root)}")
        except ImportFailure as exc:
            restore_archives(records)
            errors += 1
            print(f"[ERREUR] {album.label} : {exc.message}")
        except Exception as exc:
            restore_archives(records)
            errors += 1
            print(f"[ERREUR] {album.label} : {exc}")
    if options.dry_run:
        print("\nSimulation : aucune archive modifiée.")
    return EXIT_ARCHIVE if errors else EXIT_OK


def verify_archives(
    layout: Layout, options: Options, album_path: Path | None = None
) -> int:
    albums = _select_albums(music_album_dirs(layout), album_path)
    if not albums:
        print("Aucun album audio trouvé dans Music.")
        return EXIT_GENERAL if album_path is not None else EXIT_OK
    print_box("VÉRIFICATION MUSIC / ARCHIVE", [f"Albums : {len(albums)}"])
    missing: list[Path] = []
    mismatched: list[Path] = []
    for artist_name, album_dir in albums:
        archive = layout.archive / archive_filename(artist_name, album_dir.name)
        if not archive.is_file():
            missing.append(archive)
            print(f"[MANQUANT] {relative(archive, layout.root)}")
        elif archive_matches(archive, album_dir):
            if options.verbose:
                print(f"[OK] {relative(archive, layout.root)}")
        else:
            mismatched.append(archive)
            print(f"[DIFFÉRENT] {relative(archive, layout.root)}")
    print("\nRésumé :")
    print(f"  {len(albums) - len(missing) - len(mismatched)} archive(s) conforme(s)")
    print(f"  {len(missing)} manquante(s)")
    print(f"  {len(mismatched)} différente(s)")
    return EXIT_ARCHIVE if missing or mismatched else EXIT_OK


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_layout(root: Path) -> Layout:
    root = root.expanduser().resolve()
    return Layout(
        root=root,
        entree=root / "Entree",
        music=root / "Music",
        archive=root / "Archive",
        quarantine=root / "A_verifier",
        logs=root / "Logs",
        staging=root / ".staging",
    )


def ensure_layout(layout: Layout, options: Options, maintenance: bool) -> None:
    if options.dry_run:
        if not layout.root.is_dir():
            raise ImportFailure(EXIT_GENERAL, f"Racine inexistante : {layout.root}")
        if not maintenance and not layout.entree.is_dir():
            raise ImportFailure(EXIT_GENERAL, f"Dossier d'entrée inexistant : {layout.entree}")
        return
    for directory in (layout.entree, layout.music, layout.archive,
                      layout.quarantine, layout.logs, layout.staging):
        directory.mkdir(parents=True, exist_ok=True)


def discover_inputs(layout: Layout) -> list[tuple[str, Path]]:
    inputs: list[tuple[str, Path]] = []
    if not layout.entree.is_dir():
        return inputs
    for entry in sorted(layout.entree.iterdir(), key=lambda item: item.name.lower()):
        if entry.name.startswith("."):
            continue
        if entry.is_dir():
            inputs.append(("folder", entry))
        elif entry.suffix.lower() == ".zip":
            inputs.append(("zip", entry))
        elif entry.suffix.lower() in AUDIO_EXTS:
            inputs.append(("audio", entry))
        else:
            print(f"[INFO] Entrée ignorée (ni ZIP, ni dossier, ni audio) : {entry.name}")
    return inputs


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Importe des ZIP musicaux vers Music et Archive.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT,
                        help="racine Musique (défaut : ../Musique)")
    parser.add_argument("--dry-run", action="store_true",
                        help="simulation complète, aucune modification")
    parser.add_argument("--cleanup-input", action="store_true",
                        help="supprime le ZIP d'entrée après validation complète")
    parser.add_argument("--quarantine-errors", action="store_true",
                        help="déplace les ZIP en erreur vers A_verifier")
    parser.add_argument("--rebuild-archives", action="store_true",
                        help="recrée les ZIP propres depuis Music")
    parser.add_argument("--album-path", type=Path, default=None,
                        help="limiter --rebuild-archives/--verify-archives à cet album")
    parser.add_argument("--verify-archives", action="store_true",
                        help="vérifie la correspondance Music / Archive")
    parser.add_argument("--convert-lossy-to-flac", action="store_true",
                        help="autorise explicitement la conversion lossy -> FLAC")
    parser.add_argument("--alac-to-flac", action="store_true",
                        help="convertit l'ALAC en FLAC au lieu de le copier")
    parser.add_argument("--keep-staging", action="store_true",
                        help="conserve .staging en cas d'erreur")
    parser.add_argument("--cover-policy", choices=("majority", "first", "largest", "none"),
                        default="majority", help="choix de la pochette intégrée")
    parser.add_argument("--verbose", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    layout = build_layout(args.root)
    options = Options(
        dry_run=args.dry_run,
        cleanup_input=args.cleanup_input,
        quarantine_errors=args.quarantine_errors,
        convert_lossy=args.convert_lossy_to_flac,
        alac_to_flac=args.alac_to_flac,
        keep_staging=args.keep_staging,
        verbose=args.verbose,
        cover_policy=args.cover_policy,
    )
    if args.rebuild_archives and args.verify_archives:
        print("❌ --rebuild-archives et --verify-archives sont incompatibles.")
        return EXIT_GENERAL
    try:
        ensure_layout(layout, options, maintenance=args.rebuild_archives or args.verify_archives)
    except ImportFailure as exc:
        print(f"❌ {exc.message}")
        return exc.code
    if args.verify_archives:
        return verify_archives(layout, options, album_path=args.album_path)
    if args.rebuild_archives:
        return rebuild_archives(layout, options, album_path=args.album_path)

    inputs = discover_inputs(layout)
    if not inputs:
        print(f"Aucune entrée à traiter dans {layout.entree}.")
        return EXIT_OK
    if options.dry_run:
        print_box("SIMULATION — AUCUN FICHIER NE SERA MODIFIÉ")

    codes: list[int] = []
    started = time.monotonic()
    for kind, path in inputs:
        outcome = process_zip(path, layout, options) if kind == "zip" else process_direct(path, layout, options)
        codes.append(outcome.code)

    elapsed = time.monotonic() - started
    success = sum(1 for code in codes if code == 0)
    print("\n" + "═" * (BOX_WIDTH + 2))
    print(f"Import(s) réussi(s) : {success}/{len(codes)}  |  durée : {elapsed:.1f} s")
    failures = [code for code in codes if code != 0]
    if not failures:
        return EXIT_OK
    unique = sorted(set(failures))
    return unique[0] if len(unique) == 1 else EXIT_GENERAL


if __name__ == "__main__":
    sys.exit(main())
