#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

export SOURCE_DATE_EPOCH="${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || date +%s)}"
export PYTHONHASHSEED=0

if command -v uv >/dev/null 2>&1; then
  RUN=(uv run --extra dev)
else
  RUN=(python3 -m)
fi

if [[ "${RUN[1]}" == "-m" ]]; then
  "${RUN[@]}" PyInstaller \
    --noconfirm \
    --clean \
    --onedir \
    --name MusicForge \
    --paths src \
    --collect-all mutagen \
    --collect-all textual \
    --add-data "config/settings.example.toml:config" \
    packaging/entrypoint.py
else
  "${RUN[@]}" pyinstaller \
    --noconfirm \
    --clean \
    --onedir \
    --name MusicForge \
    --paths src \
    --collect-all mutagen \
    --collect-all textual \
    --add-data "config/settings.example.toml:config" \
    packaging/entrypoint.py
fi

cp LICENSE THIRD_PARTY_LICENSES.md README.md CHANGELOG.md dist/MusicForge/
mkdir -p dist/MusicForge/config dist/MusicForge/scripts
cp config/settings.example.toml dist/MusicForge/config/settings.example.toml
cp scripts/start-webdav.sh dist/MusicForge/scripts/start-webdav.sh

echo "Build terminé : dist/MusicForge/"
echo "FFmpeg n'est pas embarqué : installez ffmpeg/ffprobe dans le PATH."
