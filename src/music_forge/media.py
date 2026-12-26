#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Trie, nettoie et convertit une bibliothèque musicale.

Dépose tes albums extraits dans  Musique/Musique Extraite/  puis lance :

    python3 -m music_forge.media --dry-run             # simulation, aucune écriture
    python3 -m music_forge.media                       # bibliothèque FLAC (lossless)
    python3 -m music_forge.media --format opus         # bibliothèque Opus (normale)

Deux profils de sortie sont disponibles :

  --format flac   lossless, destination  Musique/Music/
  --format opus   normal,   destination  Musique/Music Opus/

Le script :
  - lit les tags (FLAC, Opus, Ogg, MP3, M4A/AAC/ALAC, WAV, AIFF, APE, WavPack, WMA…) ;
  - range dans  <destination>/<Album Artist>/<Album>/<NN - Titre>.<ext> ;
  - copie les fichiers déjà au format cible (aucun réencodage), en corrigeant les tags ;
  - convertit les autres formats avec des paramètres cohérents ;
  - copie pochettes et paroles .lrc (renommées comme le morceau) ;
  - ne supprime jamais la source, sauf avec --move.

Profil FLAC (lossless) :
  - source lossy (opus, mp3, aac…)  -> FLAC 16 bits, fréquence d'origine,
    dither triangulaire ;
  - source lossless (wav, alac…)    -> FLAC 24 bits maximum, fréquence d'origine ;
  - aucun upsampling ; au-delà de 192 kHz, redescend vers 176,4/192 kHz ;
  - compression FLAC niveau 8.

Profil Opus (normal) :
  - tout est converti en Opus 160 kbps VBR, 48 kHz, stéréo (downmix du multicanal) ;
  - les .opus déjà présents sont copiés sans réencodage ;
  - idéal pour un serveur musical sur mobile ou pour économiser la place.

Dans les deux cas : tags et pochette intégrée conservés.

Attention : convertir un format lossy vers FLAC ne restaure PAS la qualité
d'origine. Le FLAC est simplement plus gros (souvent 5 à 10 fois).

Options utiles :
    --format flac|opus           choisit le profil de sortie
    --source DIR / --dest DIR    force les dossiers
    --dry-run                    affiche ce qui serait fait, sans écrire
    --move                       supprime la source après un tri réussi
    --no-convert                 copie seulement les fichiers déjà au format cible
    --verbose                    affiche aussi les fichiers déjà présents
    --check                      vérifie Python, mutagen, ffmpeg et les dossiers

Les dossiers peuvent aussi être définis par les variables d'environnement
MUSIC_SOURCE, MUSIC_DEST (FLAC) et MUSIC_DEST_OPUS (Opus).
"""

from __future__ import annotations

import argparse
import base64
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import mutagen
from mutagen.flac import FLAC, Picture
from mutagen.id3 import ID3
from mutagen.mp4 import MP4, MP4Cover, MP4FreeForm
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis

from . import default_work_dir

# ---------------------------------------------------------------------------
# CONFIGURATION
# ---------------------------------------------------------------------------

# Dossiers par défaut : <racine>/Musique/... (le paquet est dans src/music_forge/).
# Peuvent être remplacés par MUSIC_SOURCE / MUSIC_DEST ou --source / --dest.
BASE_DIR = default_work_dir()
SOURCE_DIR = Path(
    os.environ.get("MUSIC_SOURCE") or (BASE_DIR / "Musique" / "Musique Extraite")
).expanduser()
DEST_DIR = Path(
    os.environ.get("MUSIC_DEST") or (BASE_DIR / "Musique" / "Music")
).expanduser()
DEST_DIR_OPUS = Path(
    os.environ.get("MUSIC_DEST_OPUS") or (DEST_DIR.parent / "Music Opus")
).expanduser()

# Profil de sortie par défaut : "flac" (lossless) ou "opus" (normal).
# Peut être changé avec --format ou en modifiant cette valeur.
PROFIL_SORTIE = "flac"
EXTENSION_SORTIE = ".flac"

# Force l'extraction du numéro de piste depuis le nom du fichier pour TOUS les albums.
# Passez-le à False si vous préférez utiliser la liste ciblée juste en dessous.
EXTRAIRE_PISTE_DEPUIS_FICHIER_GLOBAL = True

# Si la variable ci-dessus est False, le mode s'active UNIQUEMENT pour ces albums
# (insensible à la casse).
ALBUMS_FORCE_EXTRACTION_PISTE = [
    "Nom De L Album A Forcer",
    "Un Autre Album",
]

# Mode "Premier artiste uniquement" pour le dossier Album Artist.
# True  : le dossier album_artist (et le tag albumartist) ne garde que le premier
#         artiste trouvé (séparateurs "," et "&").
# False : séparation complète avec "; ".
MODE_PREMIER_ARTISTE_ALBUM = True

# Mentions parasites supprimées du nom d'album (regex, insensibles à la casse).
ALBUM_TEXTES_A_SUPPRIMER = [
    r"\[Explicit\]",
    r"\(Explicit\)",
    r"\[Deluxe\]",
    r"\(Deluxe\)",
    r"\[Clean\]",
    r"\(Clean\)",
    r"\[Edited\]",
    r"\(Edited\)",
]

# Suppression des tags de paroles dans les fichiers FLAC produits.
SUPPRIMER_TAGS_PAROLES = True
TAGS_PAROLES_A_SUPPRIMER = ["lyrics", "unsyncedlyrics"]

# Artistes/groupes contenant une virgule ou un "&" mais à NE PAS séparer.
EXCEPTIONS_SEPARATEURS = [
    "Tyler, The Creator",
    "Earth, Wind & Fire",
    "Crosby, Stills, Nash & Young",
    "Peter, Paul and Mary",
    "Panic! At The Disco",
    "Simon & Garfunkel",
    "Hall & Oates",
    # Ajoute ici tes propres duos/groupes permanents à ne pas séparer.
]

# Corrections de noms d'artistes (insensible à la casse).
CORRECTIONS_ARTISTES: dict[str, str] = {
    # "alias": "Nom corrigé",
}

# Formats reconnus.
EXTENSIONS_FLAC = {".flac"}
EXTENSIONS_CONVERSION = {
    ".opus",
    ".ogg",
    ".oga",
    ".mp3",
    ".m4a",
    ".m4b",
    ".mp4",
    ".aac",
    ".wav",
    ".aiff",
    ".aif",
    ".ape",
    ".wv",
    ".wma",
    ".mka",
    ".tta",
    ".mpc",
    ".dsf",
    ".dff",
}
EXTENSIONS_AUDIO = EXTENSIONS_FLAC | EXTENSIONS_CONVERSION

# Fichiers annexes copiés à côté des albums.
EXTENSIONS_ANNEXES = {
    ".lrc",
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
    ".txt",
    ".nfo",
    ".cue",
    ".log",
    ".pdf",
    ".accurip",
}
EXTENSIONS_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
NOMS_COUVERTURE = {"cover", "folder", "front", "album"}

# Dossiers techniques à ignorer (NAS, corbeilles, etc.).
DOSSIERS_IGNORES = {"@eadir", "#recycle", "$recycle.bin", "lost+found", ".stfolder"}

# Conversion vers le format de sortie (FLAC ou Opus).
CONVERTIR_FORMAT = True
FLAC_COMPRESSION_LEVEL = 8       # 0 (rapide) à 12 (plus petit, plus lent)
BIT_DEPTH_LOSSY = 16             # profondeur pour une source lossy
BIT_DEPTH_LOSSLESS_MAX = 24      # FLAC ne gère pas plus de 24 bits
FREQUENCE_MAX = 192_000          # pas d'upsampling ; au-delà on redescend
APPLIQUER_DITHER = True          # dither seulement float -> 16 bits
DOWNMIX_STEREO = False           # True = force 2 canaux pour le multicanal

# Profil Opus (normal) : 160 kbps VBR est transparent pour la plupart des
# musiques, 5 à 8 fois plus petit qu'un FLAC. Monte à 192k si tu veux
# une marge supplémentaire (les fichiers Opus existants ne sont pas réencodés).
OPUS_BITRATE = "160k"
OPUS_COMPLEXITY = 10             # 0 (rapide) à 10 (meilleure qualité)
OPUS_FRAME_DURATION = 20         # ms
OPUS_APPLICATION = "audio"       # "audio" ou "voip"

# Déplacer (supprimer la source) après succès. --move force True.
DEPLACER_SOURCE = False

# Reconnaître un fichier déjà trié par l'ancienne version du script alors que
# son nom a changé (ponctuation, artiste retiré du titre, espace avant
# l'extension, etc.). Évite de créer des doublons.
# Passe à False si tu préfères toujours recréer le nom « propre ».
RECONNAITRE_ANCIENS_NOMS = True

# ---------------------------------------------------------------------------
# Correspondance des tags entre formats
# ---------------------------------------------------------------------------

# Chaque champ logique liste les noms possibles : Vorbis/FLAC, ID3, MP4, ASF, APE.
TAG_ALIASES = {
    "title": ("title", "TIT2", "\xa9nam", "wm/title", "Title"),
    "artist": ("artist", "TPE1", "\xa9ART", "wm/author", "Author", "Artist"),
    "album": ("album", "TALB", "\xa9alb", "wm/albumtitle", "Album"),
    "albumartist": (
        "albumartist",
        "album_artist",
        "album artist",
        "TPE2",
        "aART",
        "wm/albumartist",
        "Album Artist",
    ),
    "tracknumber": (
        "tracknumber",
        "track",
        "TRCK",
        "trkn",
        "wm/tracknumber",
        "Track",
    ),
    "discnumber": (
        "discnumber",
        "disc",
        "TPOS",
        "disk",
        "wm/partofset",
        "Disc",
    ),
    "date": ("date", "year", "TDRC", "TYER", "\xa9day", "wm/year", "Year"),
    "genre": ("genre", "TCON", "\xa9gen", "wm/genre", "Genre"),
    "composer": ("composer", "TCOM", "\xa9wrt", "wm/composer", "Composer"),
    "copyright": ("copyright", "TCOP", "cprt", "Copyright"),
    "isrc": ("isrc", "TSRC", "----:com.apple.iTunes:ISRC", "wm/isrc", "ISRC"),
    "label": (
        "label",
        "organization",
        "TPUB",
        "----:com.apple.iTunes:LABEL",
        "wm/publisher",
        "Label",
    ),
    "barcode": (
        "barcode",
        "TXXX:BARCODE",
        "----:com.apple.iTunes:BARCODE",
        "Barcode",
    ),
    "lyrics": (
        "lyrics",
        "unsyncedlyrics",
        "USLT",
        "\xa9lyr",
        "wm/lyrics",
        "Lyrics",
    ),
    "comment": ("comment", "COMM", "\xa9cmt", "Description", "Comment"),
}

# Tags logiques conservés dans les fichiers produits.
# Peut être remplacé par la section [tags] de config/settings.toml.
TAGS_A_CONSERVER = (
    "title",
    "artist",
    "album",
    "albumartist",
    "tracknumber",
    "tracktotal",
    "discnumber",
    "disctotal",
    "date",
    "genre",
    "composer",
)

# Tags déjà écrits par set_common_tags / finalize_flac.
TAGS_COMMUNS = {
    "title",
    "artist",
    "album",
    "albumartist",
    "tracknumber",
    "tracktotal",
    "discnumber",
    "disctotal",
    "composer",
}

# Tags techniques toujours conservés.
TAGS_POCHETTE = {"metadata_block_picture", "coverart", "coverartmime"}
TAGS_PAROLES = {"lyrics", "unsyncedlyrics"}

# Correspondance des tags logiques vers les clés de chaque format.
VORBIS_TAG_ALIASES = {
    "albumartist": {"album_artist", "album artist"},
    "tracknumber": {"track"},
    "discnumber": {"disc"},
    "date": {"year"},
    "label": {"organization"},
    "lyrics": {"unsyncedlyrics"},
}
ID3_TAG_KEYS = {
    "title": {"TIT2"},
    "artist": {"TPE1"},
    "album": {"TALB"},
    "albumartist": {"TPE2"},
    "tracknumber": {"TRCK"},
    "tracktotal": {"TRCK", "TXXX:TRACKTOTAL"},
    "discnumber": {"TPOS"},
    "disctotal": {"TPOS", "TXXX:DISCTOTAL"},
    "date": {"TDRC", "TYER", "TDAT"},
    "genre": {"TCON"},
    "composer": {"TCOM"},
    "comment": {"COMM"},
    "lyrics": {"USLT", "SYLT"},
    "copyright": {"TCOP"},
    "isrc": {"TSRC"},
    "label": {"TPUB"},
    "barcode": {"TXXX:BARCODE"},
}
MP4_TAG_KEYS = {
    "title": {"\xa9nam"},
    "artist": {"\xa9ART"},
    "album": {"\xa9alb"},
    "albumartist": {"aART"},
    "tracknumber": {"trkn"},
    "tracktotal": {"trkn"},
    "discnumber": {"disk"},
    "disctotal": {"disk"},
    "date": {"\xa9day"},
    "genre": {"\xa9gen"},
    "composer": {"\xa9wrt"},
    "comment": {"\xa9cmt"},
    "lyrics": {"\xa9lyr"},
    "copyright": {"cprt"},
    "isrc": {"----:com.apple.iTunes:ISRC"},
    "label": {"----:com.apple.iTunes:LABEL"},
    "barcode": {"----:com.apple.iTunes:BARCODE"},
}

# Codecs considérés comme lossless (ffprobe).
CODECS_LOSSLESS = {
    "flac",
    "alac",
    "ape",
    "wavpack",
    "tta",
    "mlp",
    "truehd",
    "wmalossless",
}


# ---------------------------------------------------------------------------
# Petites fonctions de nettoyage
# ---------------------------------------------------------------------------


def clean_tag_text(text) -> str:
    """Normalise en NFC et retire les caractères de contrôle, sans toucher aux espaces."""
    if text is None:
        return ""
    text = unicodedata.normalize("NFC", str(text))
    text = "".join(ch for ch in text if ch >= " " and ch != "\x7f")
    return text.strip()


def sanitize_name(name) -> str:
    """Rend une chaîne utilisable comme nom de dossier/fichier (sans la toucher ailleurs)."""
    name = clean_tag_text(name)
    name = re.sub(r'[\\/*?:"<>|]', "", name)
    name = name.strip(" .")
    return name


def truncate_utf8(text: str, max_bytes: int) -> str:
    """Tronque proprement une chaîne pour respecter la limite d'un nom de fichier."""
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", "ignore").rstrip(" .")


def clean_artist_tag(text) -> str:
    """Nettoyage du tag 'artist' : remplace TOUJOURS ',' et '&' par '; '."""
    text = clean_tag_text(text)
    if not text:
        return ""

    if text.lower() in CORRECTIONS_ARTISTES:
        return CORRECTIONS_ARTISTES[text.lower()]

    if "," in text or "&" in text:
        parts = re.split(r"\s*,\s*|\s*&\s*", text)
        parts = [p.strip() for p in parts if p.strip()]
        return "; ".join(parts)

    return text


def clean_string(text, only_first: bool = False) -> str:
    """Sépare les artistes multiples (',' '&' ';') avec '; '.

    only_first=True ne renvoie que le premier artiste (mode album artist).
    """
    text = clean_tag_text(text)
    if not text:
        return ""

    if text.lower() in CORRECTIONS_ARTISTES:
        return CORRECTIONS_ARTISTES[text.lower()]

    for exception in EXCEPTIONS_SEPARATEURS:
        if exception.lower() in text.lower():
            return text

    if "," in text or "&" in text or ";" in text:
        parts = re.split(r"\s*,\s*|\s*&\s*|\s*;\s*", text)
        parts = [p.strip() for p in parts if p.strip()]
        if not parts:
            return text
        if only_first:
            return parts[0]
        return "; ".join(parts)

    return text


def clean_album_name(album) -> str:
    """Supprime les mentions parasites du nom d'album (ex: [Explicit], (Deluxe))."""
    cleaned = clean_tag_text(album)
    for pattern in ALBUM_TEXTES_A_SUPPRIMER:
        cleaned = re.sub(pattern, "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip(" -")
    return cleaned


def clean_title(title: str, *artists: str) -> str:
    """Retire un éventuel préfixe 'Artiste - ' ou '01 - ' du titre.

    Contrairement à l'ancienne version, on ne remplace plus l'artiste n'importe
    où dans le titre : un titre court n'est pas vidé si l'artiste contient ce
    mot.
    """
    title = clean_tag_text(title)
    for artist in artists:
        artist = clean_tag_text(artist)
        if not artist:
            continue
        pattern = rf"^{re.escape(artist)}\s*[-–—:]\s*"
        title = re.sub(pattern, "", title, flags=re.IGNORECASE)

    title = re.sub(r"^\d{1,2}\s*[-.):]\s*", "", title)
    return title.strip(" -–—")


def extract_track_from_filename(filename: str) -> str | None:
    """Récupère un numéro de piste en début de nom de fichier.

    Accepte « 01 - … », « 1. … », « 07 … » mais pas une année comme
    « 2026 - … » (3 chiffres ou plus).
    """
    stem = Path(filename).stem
    match = re.match(r"^(\d{1,2})\s*[-.):]\s*", stem)
    if not match:
        match = re.match(r"^(\d{1,2})\s+", stem)
    return match.group(1).zfill(2) if match else None


def normalize_number(raw) -> str:
    """Transforme '7', '07' ou '1/12' en '07' / '01'."""
    match = re.search(r"\d+", str(raw or ""))
    return match.group().zfill(2) if match else "00"


# ---------------------------------------------------------------------------
# Lecture des tags et des pochettes
# ---------------------------------------------------------------------------


def _tag_to_text(value) -> str:
    """Convertit une valeur mutagen (liste, tuple, MP4FreeForm…) en texte."""
    if isinstance(value, list):
        if not value:
            return ""
        value = value[0]
    if isinstance(value, tuple):
        return str(value[0]) if value else ""
    if isinstance(value, MP4FreeForm):
        try:
            return bytes(value).decode("utf-8", "replace").strip()
        except Exception:
            return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace").strip()
    return clean_tag_text(value)


def _lookup(tags, aliases, keys_by_lower) -> str:
    """Cherche un tag par ses différents noms, insensible à la casse."""
    for alias in aliases:
        try:
            if alias in tags:
                text = _tag_to_text(tags[alias])
                if text:
                    return text
        except (KeyError, TypeError, ValueError):
            pass
    for alias in aliases:
        key = keys_by_lower.get(alias.lower())
        if key is not None:
            try:
                text = _tag_to_text(tags[key])
                if text:
                    return text
            except (KeyError, TypeError, ValueError):
                pass
    return ""


def read_tags(path: Path) -> dict[str, str]:
    """Lit les tags communs, quel que soit le format source."""
    try:
        audio = mutagen.File(path)
    except Exception:
        return {}

    if audio is None or audio.tags is None:
        return {}

    try:
        keys_by_lower = {str(key).lower(): key for key in audio.tags.keys()}
    except Exception:
        return {}

    result = {}
    for field_name, aliases in TAG_ALIASES.items():
        value = _lookup(audio.tags, aliases, keys_by_lower)
        if value:
            result[field_name] = value
    return result


def extract_cover(path: Path) -> Picture | None:
    """Extrait la pochette intégrée (FLAC, Ogg, MP3, M4A, WAV/AIFF avec ID3)."""
    try:
        audio = mutagen.File(path)
    except Exception:
        return None

    if audio is None:
        return None

    # FLAC
    if isinstance(audio, FLAC) and audio.pictures:
        return audio.pictures[0]

    # Ogg Opus / Vorbis : bloc image en base64 dans les commentaires
    if isinstance(audio, (OggOpus, OggVorbis)):
        for encoded in audio.get("metadata_block_picture", []) or []:
            try:
                return Picture(base64.b64decode(encoded))
            except Exception:
                continue

    tags = getattr(audio, "tags", None)

    # MP3 / WAV / AIFF : APIC
    if isinstance(tags, ID3):
        for frame in tags.getall("APIC"):
            try:
                picture = Picture()
                picture.type = frame.type or 3
                picture.mime = frame.mime or "image/jpeg"
                picture.desc = frame.desc or ""
                picture.data = frame.data
                return picture
            except Exception:
                continue

    # MP4 / M4A
    if isinstance(audio, MP4) and tags is not None:
        covers = tags.get("covr") or []
        if covers:
            cover = covers[0]
            picture = Picture()
            picture.type = 3
            picture.mime = (
                "image/png"
                if getattr(cover, "imageformat", None) == MP4Cover.FORMAT_PNG
                else "image/jpeg"
            )
            picture.desc = ""
            picture.data = bytes(cover)
            return picture

    return None


# ---------------------------------------------------------------------------
# Construction des métadonnées de destination
# ---------------------------------------------------------------------------


def build_meta(path: Path, tags: dict[str, str]) -> dict[str, str]:
    """Calcule l'artiste, l'album, le titre et le numéro de piste définitifs."""
    filename_base = clean_tag_text(path.stem)

    album_artist_raw = tags.get("albumartist") or tags.get("artist") or "Artiste Inconnu"
    artist_raw = tags.get("artist") or album_artist_raw

    album_artist = clean_string(
        album_artist_raw, only_first=MODE_PREMIER_ARTISTE_ALBUM
    ) or "Artiste Inconnu"
    artist = clean_artist_tag(artist_raw) or album_artist

    composer_raw = tags.get("composer")
    composer = clean_artist_tag(composer_raw) if composer_raw else ""

    album = clean_album_name(tags.get("album") or "Album Inconnu") or "Album Inconnu"

    # Numéro de piste : d'abord le nom de fichier si le mode est activé.
    force_extraction = EXTRAIRE_PISTE_DEPUIS_FICHIER_GLOBAL or (
        album.lower() in [a.lower() for a in ALBUMS_FORCE_EXTRACTION_PISTE]
    )

    track = None
    if force_extraction:
        track = extract_track_from_filename(path.name)
    if track is None:
        track = normalize_number(tags.get("tracknumber"))

    title = clean_title(tags.get("title") or filename_base, artist_raw, album_artist_raw)
    if not title:
        title = clean_title(filename_base, artist_raw, album_artist_raw)
    if not title:
        title = "Titre Inconnu"

    disc = normalize_number(tags.get("discnumber")) if tags.get("discnumber") else ""

    return {
        "album_artist": clean_tag_text(album_artist),
        "artist": clean_tag_text(artist),
        "composer": clean_tag_text(composer),
        "album": clean_tag_text(album),
        "title": clean_tag_text(title),
        "track": track,
        "disc": disc,
        "folder_artist": sanitize_name(album_artist) or "Artiste Inconnu",
        "folder_album": sanitize_name(album) or "Album Inconnu",
    }


def make_filename(meta: dict[str, str]) -> str:
    """Construit un nom de fichier sûr et pas trop long."""
    title = sanitize_name(meta["title"]) or "Titre Inconnu"
    title = truncate_utf8(title, 200)
    return f"{meta['track']} - {title}{EXTENSION_SORTIE}"


# ---------------------------------------------------------------------------
# Conversion audio
# ---------------------------------------------------------------------------


class ConversionError(RuntimeError):
    """Erreur pendant ffmpeg/ffprobe."""


def _int_or_zero(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def probe_stream(path: Path) -> dict:
    """Retourne les caractéristiques du premier flux audio via ffprobe."""
    command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a:0",
        "-show_entries",
        "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False
        )
    except FileNotFoundError as exc:
        raise ConversionError("ffprobe est introuvable") from exc
    except subprocess.TimeoutExpired as exc:
        raise ConversionError("ffprobe a dépassé le temps imparti") from exc

    if result.returncode != 0:
        message = (result.stderr or "").strip().splitlines()
        raise ConversionError(
            "ffprobe a échoué : " + (message[-1] if message else "erreur inconnue")
        )

    try:
        streams = json.loads(result.stdout).get("streams") or []
    except json.JSONDecodeError as exc:
        raise ConversionError("réponse ffprobe illisible") from exc

    if not streams:
        raise ConversionError("aucun flux audio trouvé")
    return streams[0]


def is_lossless_codec(codec: str) -> bool:
    codec = (codec or "").lower()
    return (
        codec.startswith("pcm_")
        or codec.startswith("dsd_")
        or codec in CODECS_LOSSLESS
    )


def choose_flac_format(probe: dict) -> dict:
    """Choisit profondeur, fréquence et dither de façon cohérente."""
    codec = (probe.get("codec_name") or "").lower()
    lossless = is_lossless_codec(codec)

    source_rate = _int_or_zero(probe.get("sample_rate"))
    channels = _int_or_zero(probe.get("channels")) or 2

    if lossless:
        bit_depth = (
            _int_or_zero(probe.get("bits_per_raw_sample"))
            or _int_or_zero(probe.get("bits_per_sample"))
            or 16
        )
        bit_depth = 24 if bit_depth > 16 else 16
        bit_depth = min(bit_depth, BIT_DEPTH_LOSSLESS_MAX)
        if codec.startswith("dsd_"):
            # Le DSD est du 1 bit : on le convertit en PCM 24 bits.
            bit_depth = BIT_DEPTH_LOSSLESS_MAX
    else:
        bit_depth = BIT_DEPTH_LOSSY

    target_rate = source_rate
    if source_rate > FREQUENCE_MAX:
        # 176,4 kHz pour les sources 44,1/88,2/176,4/352,8 kHz,
        # 192 kHz pour les autres (48/96/192/384 kHz, DSD…).
        target_rate = 176_400 if source_rate % 44_100 == 0 else 192_000

    dither = APPLIQUER_DITHER and not lossless and bit_depth == 16

    return {
        "codec": codec,
        "lossless": lossless,
        "bit_depth": bit_depth,
        "source_rate": source_rate,
        "target_rate": target_rate,
        "channels": channels,
        "dither": dither,
    }


def build_flac_command(source: Path, temporary: Path, probe: dict) -> list[str]:
    """Construit la commande ffmpeg de conversion vers FLAC."""
    fmt = choose_flac_format(probe)

    command = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-map_metadata",
        "-1",
        "-c:a",
        "flac",
        "-compression_level",
        str(FLAC_COMPRESSION_LEVEL),
        "-sample_fmt",
        "s16" if fmt["bit_depth"] == 16 else "s32",
    ]

    filter_options = []
    if fmt["target_rate"] and fmt["target_rate"] != fmt["source_rate"]:
        filter_options.append(f"osr={fmt['target_rate']}")
    if fmt["dither"]:
        filter_options.append("dither_method=triangular_hp")
    if filter_options:
        command += ["-af", "aresample=" + ":".join(filter_options)]

    if DOWNMIX_STEREO and fmt["channels"] > 2:
        command += ["-ac", "2"]

    command += ["-f", "flac", str(temporary)]
    return command


def build_opus_command(source: Path, temporary: Path, probe: dict) -> list[str]:
    """Construit la commande ffmpeg de conversion vers Opus (profil normal)."""
    channels = _int_or_zero(probe.get("channels")) or 2

    command = [
        "ffmpeg",
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:a:0",
        "-vn",
        "-map_metadata",
        "-1",
        "-c:a",
        "libopus",
        "-b:a",
        OPUS_BITRATE,
        "-vbr",
        "on",
        "-compression_level",
        str(OPUS_COMPLEXITY),
        "-application",
        OPUS_APPLICATION,
        "-frame_duration",
        str(OPUS_FRAME_DURATION),
        "-ar",
        "48000",
    ]

    # Opus gère très bien le mono/stéréo ; on ne downmix que le multicanal.
    if channels > 2:
        command += ["-ac", "2"]

    command += ["-f", "opus", str(temporary)]
    return command


def set_common_tags(audio, meta: dict[str, str]) -> None:
    """Écrit les tags communs, quel que soit le conteneur de sortie."""
    audio["artist"] = [meta["artist"]]
    audio["albumartist"] = [meta["album_artist"]]
    audio["album"] = [meta["album"]]
    audio["title"] = [meta["title"]]
    audio["tracknumber"] = [meta["track"]]

    if meta["composer"]:
        audio["composer"] = [meta["composer"]]
    if meta.get("disc"):
        audio["discnumber"] = [meta["disc"]]


def write_converted_tags(
    audio,
    tags: dict[str, str],
    meta: dict[str, str],
    cover: Picture | None = None,
    source_name: str = "",
) -> None:
    """Écrit les tags corrigés et la pochette dans le fichier converti."""
    set_common_tags(audio, meta)

    for key in TAGS_A_CONSERVER:
        if key in TAGS_COMMUNS or key in TAGS_PAROLES:
            continue
        value = tags.get(key)
        if value:
            audio[key] = [value]

    if _keep_lyrics() and tags.get("lyrics"):
        audio["lyrics"] = [tags["lyrics"]]

    if cover is None:
        return

    try:
        if isinstance(audio, FLAC):
            audio.add_picture(cover)
        else:
            # Ogg Opus : la pochette est un bloc image en base64.
            audio["metadata_block_picture"] = [
                base64.b64encode(cover.write()).decode("ascii")
            ]
    except Exception as exc:
        name = source_name or "fichier source"
        print(f"   ⚠️ Pochette non copiée pour {name} : {exc}")


def run_ffmpeg(command: list[str]) -> None:
    """Exécute ffmpeg et remonte une erreur lisible en cas d'échec."""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=None, check=False
        )
    except FileNotFoundError as exc:
        raise ConversionError("ffmpeg est introuvable") from exc
    except OSError as exc:
        raise ConversionError(f"impossible de lancer ffmpeg : {exc}") from exc

    if result.returncode != 0:
        lines = [line for line in (result.stderr or "").splitlines() if line.strip()]
        detail = "\n".join(lines[-4:]) if lines else "erreur inconnue"
        raise ConversionError(detail)


def convert_audio(
    source: Path,
    destination: Path,
    tags: dict[str, str],
    meta: dict[str, str],
    verbose: bool = False,
) -> None:
    """Convertit source vers le profil de sortie, écrit tags et pochette, publie."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{destination.name}.{os.getpid()}.part"
    target_label = "FLAC" if EXTENSION_SORTIE == ".flac" else "Opus"

    try:
        probe = probe_stream(source)
        cover = extract_cover(source)

        if EXTENSION_SORTIE == ".flac":
            fmt = choose_flac_format(probe)
            command = build_flac_command(source, temporary, probe)
            if verbose:
                rate_khz = fmt["target_rate"] / 1000 if fmt["target_rate"] else 0
                print(
                    f"   ↳ {fmt['codec']} → FLAC {fmt['bit_depth']} bits / "
                    f"{rate_khz:g} kHz (compression {FLAC_COMPRESSION_LEVEL})"
                )
            run_ffmpeg(command)
            audio = FLAC(temporary)
        else:
            command = build_opus_command(source, temporary, probe)
            if verbose:
                print(
                    f"   ↳ {probe.get('codec_name', '?')} → Opus "
                    f"{OPUS_BITRATE} VBR / 48 kHz (complexité {OPUS_COMPLEXITY})"
                )
            run_ffmpeg(command)
            audio = OggOpus(temporary)

        if not temporary.exists() or temporary.stat().st_size == 0:
            raise ConversionError(f"ffmpeg n'a produit aucun fichier {target_label}")

        write_converted_tags(audio, tags, meta, cover, source.name)
        prune_vorbis_tags(audio)
        audio.save()
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def copy_flac(
    source: Path,
    destination: Path,
    meta: dict[str, str],
) -> None:
    """Copie un FLAC sans réencodage, puis corrige ses tags."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{destination.name}.{os.getpid()}.part"

    try:
        shutil.copy2(source, temporary)
        audio = FLAC(temporary)
        set_common_tags(audio, meta)
        remove_lyrics_tags(audio)
        prune_vorbis_tags(audio)
        audio.save()
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def copy_opus(
    source: Path,
    destination: Path,
    meta: dict[str, str],
) -> None:
    """Copie un Opus existant sans réencodage, puis corrige ses tags."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.parent / f".{destination.name}.{os.getpid()}.part"

    try:
        shutil.copy2(source, temporary)
        audio = OggOpus(temporary)
        set_common_tags(audio, meta)
        remove_lyrics_tags(audio)
        prune_vorbis_tags(audio)
        audio.save()
        os.replace(temporary, destination)
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def copy_audio(source: Path, destination: Path, meta: dict[str, str]) -> None:
    """Copie sans réencodage un fichier déjà au format de sortie."""
    if EXTENSION_SORTIE == ".flac":
        copy_flac(source, destination, meta)
    else:
        copy_opus(source, destination, meta)


def remove_lyrics_tags(audio) -> None:
    """Supprime les tags de paroles d'un fichier FLAC ou Opus (insensible à la casse)."""
    if not SUPPRIMER_TAGS_PAROLES:
        return
    targets = {tag.lower() for tag in TAGS_PAROLES_A_SUPPRIMER}
    for key in list(audio.keys()):
        if key.lower() in targets:
            del audio[key]


def _keep_lyrics() -> bool:
    """Les paroles sont conservées sauf si explicitement supprimées."""
    return not SUPPRIMER_TAGS_PAROLES or bool(set(TAGS_A_CONSERVER) & TAGS_PAROLES)


def vorbis_keep_keys() -> set[str]:
    """Clés Vorbis/FLAC autorisées."""
    keys = {str(tag).lower() for tag in TAGS_A_CONSERVER}
    for tag in TAGS_A_CONSERVER:
        keys.update(VORBIS_TAG_ALIASES.get(str(tag).lower(), set()))
    if _keep_lyrics():
        keys.update(TAGS_PAROLES)
    keys.update(TAGS_POCHETTE)
    return keys


def id3_keep_frames() -> set[str]:
    """Frames ID3 autorisées."""
    frames = {"APIC"}
    for tag in TAGS_A_CONSERVER:
        frames.update(ID3_TAG_KEYS.get(str(tag).lower(), set()))
    if _keep_lyrics():
        frames.update(ID3_TAG_KEYS["lyrics"])
    return frames


def mp4_keep_atoms() -> set[str]:
    """Atomes MP4 autorisés."""
    atoms = {"covr"}
    for tag in TAGS_A_CONSERVER:
        atoms.update(MP4_TAG_KEYS.get(str(tag).lower(), set()))
    if _keep_lyrics():
        atoms.update(MP4_TAG_KEYS["lyrics"])
    return atoms


def prune_vorbis_tags(audio) -> None:
    """Supprime les tags Vorbis/FLAC absents de la liste à conserver."""
    keep = vorbis_keep_keys()
    for key in list(audio.keys()):
        if str(key).lower() not in keep:
            del audio[key]


def prune_id3_tags(tags) -> None:
    """Supprime les frames ID3 absentes de la liste à conserver."""
    keep = id3_keep_frames()
    for key in list(tags.keys()):
        name = str(key)
        if name in keep or name.split(":", 1)[0] in keep:
            continue
        del tags[key]


def prune_mp4_tags(audio) -> None:
    """Supprime les atomes MP4 absents de la liste à conserver."""
    keep = mp4_keep_atoms()
    for key in list(audio.keys()):
        if key not in keep:
            del audio[key]


def prune_file_tags(path: Path) -> None:
    """Nettoie les tags d'un fichier produit, selon son conteneur."""
    ext = path.suffix.lower()
    try:
        if ext == ".flac":
            from mutagen.flac import FLAC

            audio = FLAC(path)
            prune_vorbis_tags(audio)
            audio.save()
        elif ext == ".opus":
            from mutagen.oggopus import OggOpus

            audio = OggOpus(path)
            prune_vorbis_tags(audio)
            audio.save()
        elif ext in {".ogg", ".oga"}:
            from mutagen.oggvorbis import OggVorbis

            audio = OggVorbis(path)
            prune_vorbis_tags(audio)
            audio.save()
        elif ext == ".mp3":
            from mutagen.id3 import ID3

            tags = ID3(path)
            prune_id3_tags(tags)
            tags.save(path)
        elif ext in {".m4a", ".m4b", ".mp4"}:
            from mutagen.mp4 import MP4

            audio = MP4(path)
            prune_mp4_tags(audio)
            audio.save()
    except Exception as exc:
        raise ConversionError(f"nettoyage des tags impossible pour {path.name} : {exc}") from exc


# ---------------------------------------------------------------------------
# Traitement des fichiers
# ---------------------------------------------------------------------------


@dataclass
class Stats:
    copies: int = 0
    convertis: int = 0
    ignores: int = 0
    erreurs: int = 0
    annexes: int = 0
    planifies: int = 0
    conflits: int = 0
    details_erreurs: list[str] = field(default_factory=list)


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def find_case_equivalent(path: Path) -> Path | None:
    """Retrouve un chemin existant à l'identique, même si sa forme Unicode diffère.

    Utile pour les anciens dossiers macOS/NAS en NFD (ILLIMITE + accent combiné)
    qui ne comparent pas égal à la forme NFC « ILLIMITÉ ». Cela évite de créer
    un doublon de dossier lors du premier passage.
    """
    if path.exists():
        return path

    parent = path.parent
    try:
        if not parent.is_dir():
            return None
        target = unicodedata.normalize("NFC", path.name)
        for entry in parent.iterdir():
            if unicodedata.normalize("NFC", entry.name) == target:
                return entry
    except OSError:
        return None
    return None


def comparison_key(text: str) -> str:
    """Clé de comparaison approximative : sans accents, casse ni ponctuation."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def normalized_key(text: str) -> str:
    """Clé de rapprochement des noms de fichiers (NFC + minuscules)."""
    return unicodedata.normalize("NFC", text.lower())


def find_legacy_destination(album_dir: Path, meta: dict[str, str]) -> Path | None:
    """Retrouve un ancien fichier du même album et de la même piste.

    L'ancienne version du script produisait parfois des noms différents
    (ponctuation, artiste supprimé du titre, espace avant l'extension…). Sans
    cette recherche, le nouveau script créerait un doublon au lieu de
    reconnaître le fichier déjà trié.
    """
    if not album_dir.is_dir():
        return None

    target_track = meta["track"]
    target_key = comparison_key(meta["title"])
    best: Path | None = None
    best_ratio = 0.0

    try:
        entries = list(album_dir.iterdir())
    except OSError:
        return None

    for entry in entries:
        if not entry.is_file() or entry.suffix.lower() != EXTENSION_SORTIE:
            continue

        track_match = re.match(r"^(\d{1,3})", entry.stem)
        if not track_match:
            continue
        if normalize_number(track_match.group(1)) != target_track:
            continue

        candidate_title = re.sub(r"^\d{1,3}\s*[-.):]?\s*", "", entry.stem)
        candidate_key = comparison_key(candidate_title)
        if not candidate_key:
            continue

        if target_key == candidate_key:
            return entry
        if target_key and candidate_key and (
            target_key in candidate_key or candidate_key in target_key
        ):
            ratio = 1.0
        else:
            ratio = difflib.SequenceMatcher(None, target_key, candidate_key).ratio()

        if ratio >= 0.65 and ratio > best_ratio:
            best = entry
            best_ratio = ratio

    return best


def resolve_album_directory(dest_root: Path, meta: dict[str, str]) -> Path:
    """Construit le dossier d'album en réutilisant une éventuelle forme NFD existante."""
    artist_dir = find_case_equivalent(dest_root / meta["folder_artist"])
    if artist_dir is None:
        artist_dir = dest_root / meta["folder_artist"]

    album_dir = find_case_equivalent(artist_dir / meta["folder_album"])
    if album_dir is None:
        album_dir = artist_dir / meta["folder_album"]
    return album_dir


def process_audio(
    source: Path,
    source_root: Path,
    args: argparse.Namespace,
    stats: Stats,
    seen_destinations: set[Path],
    folder_targets: dict[Path, set[Path]],
    renames: dict[tuple[Path, str], tuple[Path, str]],
) -> None:
    """Traite un fichier audio : calcule la destination, copie ou convertit."""
    extension = source.suffix.lower()
    if extension not in EXTENSIONS_AUDIO:
        return

    if extension != EXTENSION_SORTIE and (
        not CONVERTIR_FORMAT or args.no_convert
    ):
        stats.ignores += 1
        print(
            f"⚠️ [IGNORÉ] {source.name} : format différent de {EXTENSION_SORTIE} "
            "et conversion désactivée (--no-convert)"
        )
        return

    try:
        tags = read_tags(source)
        meta = build_meta(source, tags)

        album_dir = resolve_album_directory(Path(args.dest), meta)
        filename = make_filename(meta)
        destination = album_dir / filename

        # On reconnaît d'abord le fichier déjà trié, y compris s'il porte un
        # ancien nom produit par la version précédente du script (ou une forme
        # Unicode NFD). Cela évite les doublons lors des mises à jour.
        existing = find_case_equivalent(destination)
        if existing is not None and not existing.is_file():
            existing = None
        legacy_name = False
        if existing is None and RECONNAITRE_ANCIENS_NOMS:
            existing = find_legacy_destination(album_dir, meta)
            legacy_name = existing is not None

        if existing is not None:
            target_dir = existing.parent
            new_base = existing.stem
            # Le .lrc doit suivre le nom réel du fichier (ancien ou nouveau).
            folder_targets[source_root].add(target_dir)
            renames[(source_root, normalized_key(source.stem))] = (target_dir, new_base)

            if existing in seen_destinations:
                stats.conflits += 1
                print(
                    f"⚠️ [CONFLIT] {source.name} → "
                    f"{existing.relative_to(args.dest)} (déjà produit par une "
                    "autre source)"
                )
                return

            seen_destinations.add(existing)
            stats.ignores += 1
            if args.verbose or legacy_name:
                suffix = " (ancien nom)" if legacy_name else ""
                print(
                    f"⚠️ [DÉJÀ LÀ] {existing.relative_to(args.dest)}{suffix}"
                )
            return

        target_dir = album_dir
        new_base = Path(filename).stem
        folder_targets[source_root].add(target_dir)
        renames[(source_root, normalized_key(source.stem))] = (target_dir, new_base)

        if destination in seen_destinations:
            stats.conflits += 1
            print(
                f"⚠️ [CONFLIT] {source.name} → {destination.relative_to(args.dest)} "
                "(une autre source produit déjà ce nom)"
            )
            return

        seen_destinations.add(destination)

        if args.dry_run:
            stats.planifies += 1
            action = "CONVERSION" if extension != EXTENSION_SORTIE else "COPIE"
            print(
                f"🔎 [{action}] {source.relative_to(source_root)} → "
                f"{destination.relative_to(args.dest)}"
            )
            return

        if extension == EXTENSION_SORTIE:
            copy_audio(source, destination, meta)
            stats.copies += 1
            print(f"🎵 [COPIE] {destination.relative_to(args.dest)}")
        else:
            convert_audio(
                source,
                destination,
                tags,
                meta,
                verbose=args.verbose,
            )
            stats.convertis += 1
            print(
                f"🔄 [CONVERSION] {extension} → {destination.relative_to(args.dest)}"
            )

        if args.move and not is_relative_to(source, Path(args.dest)):
            try:
                source.unlink()
            except OSError as exc:
                print(f"   ⚠️ Source non supprimée ({source}) : {exc}")

    except Exception as exc:
        stats.erreurs += 1
        message = f"{source} : {exc}"
        stats.details_erreurs.append(message)
        print(f"❌ [ERREUR] {message}")


def copy_auxiliary(
    source: Path, destination: Path, args: argparse.Namespace, stats: Stats
) -> None:
    """Copie un fichier annexe (pochette, .lrc, texte) s'il n'existe pas déjà."""
    if find_case_equivalent(destination) is not None:
        return

    if args.dry_run:
        stats.planifies += 1
        print(f"🔎 [ANNEXE] {source.name} → {destination}")
        return

    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        stats.annexes += 1
    except Exception as exc:
        stats.erreurs += 1
        stats.details_erreurs.append(f"{source} : {exc}")
        print(f"❌ [ERREUR ANNEXE] {source.name} : {exc}")


def process_auxiliary(
    folder: Path,
    targets: set[Path],
    renames: dict[tuple[Path, str], tuple[Path, str]],
    args: argparse.Namespace,
    stats: Stats,
) -> None:
    """Copie pochettes, .lrc et fichiers texte d'un dossier source."""
    if not targets:
        return
    try:
        entries = sorted(folder.iterdir(), key=lambda item: item.name.lower())
    except OSError as exc:
        stats.erreurs += 1
        stats.details_erreurs.append(f"{folder} : {exc}")
        print(f"❌ [ERREUR] Impossible de lire {folder} : {exc}")
        return

    for entry in entries:
        if entry.is_dir() or entry.name.startswith("."):
            continue

        extension = entry.suffix.lower()
        if extension in EXTENSIONS_AUDIO or extension not in EXTENSIONS_ANNEXES:
            continue

        base = entry.stem
        is_cover = (
            extension in EXTENSIONS_IMAGES and base.lower() in NOMS_COUVERTURE
        )

        if is_cover:
            for target in sorted(targets):
                copy_auxiliary(
                    entry, target / f"cover{extension}", args, stats
                )
        elif extension == ".lrc":
            match = renames.get((folder, normalized_key(base)))
            if match is not None:
                target, new_base = match
                copy_auxiliary(
                    entry, target / f"{new_base}{extension}", args, stats
                )
            else:
                for target in sorted(targets):
                    copy_auxiliary(entry, target / entry.name, args, stats)
        else:
            for target in sorted(targets):
                copy_auxiliary(entry, target / entry.name, args, stats)


def check_environment(source: Path, dest: Path, output_format: str = "flac") -> int:
    """Affiche l'état de l'environnement et retourne un code de sortie."""
    print("🔧 Vérification de l'environnement")
    print(f"   Python  : {sys.version.split()[0]}")
    version = getattr(mutagen, "version", "?")
    if isinstance(version, (tuple, list)):
        version = ".".join(str(part) for part in version)
    print(f"   mutagen : {version}")
    print(f"   Profil  : {output_format} ({EXTENSION_SORTIE})")

    ok = True
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        print(f"   {tool:<7} : {path or 'INTROUVABLE'}")
        ok = ok and path is not None

    if output_format == "opus" and shutil.which("ffmpeg"):
        try:
            encoders = subprocess.run(
                ["ffmpeg", "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            ).stdout
            has_opus = "libopus" in encoders
            print(f"   libopus : {'ok' if has_opus else 'INTROUVABLE'}")
            ok = ok and has_opus
        except (OSError, subprocess.SubprocessError):
            ok = False

    for label, path in (("Source", source), ("Destination", dest)):
        exists = "ok" if path.exists() else "absente"
        print(f"   {label:<7} : {path} ({exists})")

    ok = ok and source.is_dir()

    if dest.exists():
        writable = os.access(dest, os.W_OK)
        print(f"   Écriture: {'ok' if writable else 'REFUSÉE'}")
        ok = ok and writable

    print("✅ Environnement prêt" if ok else "❌ Environnement incomplet")
    return 0 if ok else 1


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Trie, nettoie et convertit les musiques vers FLAC ou Opus.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--format",
        choices=("flac", "opus"),
        default=PROFIL_SORTIE,
        help="profil de sortie : flac (lossless) ou opus (normal)",
    )
    parser.add_argument("--source", type=Path, default=SOURCE_DIR, help="dossier source")
    parser.add_argument(
        "--dest",
        type=Path,
        default=None,
        help="dossier destination (défaut : Music pour FLAC, Music Opus pour Opus)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="simulation : aucune écriture, aucune conversion",
    )
    parser.add_argument(
        "--move",
        action="store_true",
        default=DEPLACER_SOURCE,
        help="supprime la source après un tri réussi (au lieu de copier)",
    )
    parser.add_argument(
        "--no-convert",
        action="store_true",
        help="copie seulement les fichiers déjà au format de sortie",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="affiche aussi les fichiers déjà présents et le détail ffmpeg",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="vérifie les dépendances et les dossiers puis quitte",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    global EXTENSION_SORTIE

    args = parse_args(argv)
    EXTENSION_SORTIE = ".flac" if args.format == "flac" else ".opus"

    if args.dest is None:
        args.dest = DEST_DIR if args.format == "flac" else DEST_DIR_OPUS

    args.source = args.source.expanduser().resolve()
    args.dest = args.dest.expanduser().resolve()

    if args.check:
        return check_environment(args.source, args.dest, args.format)

    if not args.source.is_dir():
        print(f"❌ Le dossier source n'existe pas : {args.source}")
        return 1
    if args.source == args.dest:
        print("❌ Le dossier source et le dossier destination sont identiques.")
        return 1
    if is_relative_to(args.source, args.dest):
        print("❌ Le dossier source ne doit pas être à l'intérieur de la destination.")
        return 1
    if is_relative_to(args.dest, args.source):
        print("❌ Le dossier destination ne doit pas être à l'intérieur de la source.")
        return 1

    if CONVERTIR_FORMAT and not args.no_convert:
        missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
        if missing:
            print(
                "❌ Outil(s) manquant(s) pour la conversion : "
                + ", ".join(missing)
                + ". Installe ffmpeg ou utilise --no-convert."
            )
            return 1

    if not args.dry_run:
        try:
            args.dest.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            print(f"❌ Impossible de créer {args.dest} : {exc}")
            return 1

    profil = (
        "FLAC (lossless)"
        if args.format == "flac"
        else f"Opus {OPUS_BITRATE} VBR (normal)"
    )
    print("🚀 Organisation de la bibliothèque musicale")
    print(f"   Profil      : {profil}")
    print(f"   Source      : {args.source}")
    print(f"   Destination : {args.dest}")
    if args.dry_run:
        print("   Mode        : SIMULATION (aucune écriture)")
    if args.move:
        print("   Source      : sera supprimée après succès (--move)")
        if args.format == "opus":
            print(
                "   ⚠️  --move en profil Opus supprimera aussi les FLAC source. "
                "Garde une sauvegarde avant de l'utiliser."
            )

    stats = Stats()
    started = time.monotonic()

    seen_destinations: set[Path] = set()
    folder_targets: dict[Path, set[Path]] = defaultdict(set)
    renames: dict[tuple[Path, str], tuple[Path, str]] = {}

    for root, directories, files in os.walk(args.source):
        directories[:] = sorted(
            directory
            for directory in directories
            if not directory.startswith(".") and directory.lower() not in DOSSIERS_IGNORES
        )
        source_root = Path(root)

        for name in sorted(files, key=str.lower):
            if name.startswith("."):
                continue
            path = source_root / name
            if path.suffix.lower() not in EXTENSIONS_AUDIO:
                continue
            process_audio(
                path,
                source_root,
                args,
                stats,
                seen_destinations,
                folder_targets,
                renames,
            )

    if folder_targets:
        print("\n📦 Traitement des fichiers annexes…")
        for folder in sorted(folder_targets, key=lambda item: str(item).lower()):
            process_auxiliary(
                folder, folder_targets[folder], renames, args, stats
            )

    elapsed = time.monotonic() - started
    print("\n✨ Terminé en {:.1f} s".format(elapsed))

    if args.dry_run:
        print(
            f"📊 Simulation : {stats.planifies} action(s) à faire, "
            f"{stats.ignores} déjà présent(s), {stats.conflits} conflit(s), "
            f"{stats.erreurs} erreur(s)"
        )
    else:
        print(
            f"📊 {stats.convertis} converti(s) | {stats.copies} copié(s) | "
            f"{stats.ignores} ignoré(s) | {stats.annexes} annexe(s) | "
            f"{stats.conflits} conflit(s) | {stats.erreurs} erreur(s)"
        )

    if stats.details_erreurs:
        print("\n❌ Détail des erreurs :")
        for detail in stats.details_erreurs:
            print(f"   - {detail}")
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
