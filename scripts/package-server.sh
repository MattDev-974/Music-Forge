#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

RAW_ARCH="${1:-$(uname -m)}"
case "$RAW_ARCH" in
  x86_64|amd64) ARCH="x86_64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) echo "Architecture non prise en charge : $RAW_ARCH" >&2; exit 1 ;;
esac

SRC="dist/MusicForge"
STAGE_ROOT="dist-server"
STAGE="$STAGE_ROOT/MusicForge-server"
ASSET="MusicForge-server-linux-${ARCH}.tar.gz"

[ -x "$SRC/MusicForge" ] || { echo "Build local absent : lancez scripts/build.sh" >&2; exit 1; }

rm -rf "$STAGE_ROOT"
mkdir -p "$STAGE/config" "$STAGE/scripts" "$STAGE/systemd"
cp -a "$SRC/." "$STAGE/"
cp docs/SERVER.md "$STAGE/README-server.md"
cp docker/music-forge-worker/settings.example.toml "$STAGE/config/settings.worker.example.toml"
cp packaging/systemd/music-forge.service.example "$STAGE/systemd/music-forge.service.example"
cp scripts/start-webdav.sh "$STAGE/scripts/start-webdav.sh"
cp LICENSE THIRD_PARTY_LICENSES.md CHANGELOG.md "$STAGE/"

rm -f "$ASSET" "${ASSET}.sha256"
tar -czf "$ASSET" -C "$STAGE_ROOT" MusicForge-server
sha256sum "$ASSET" > "${ASSET}.sha256"
echo "Archive serveur : $ASSET"
