#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ASSET="MusicForge-linux-x86_64.tar.gz"

fail() {
  echo "Erreur : $*" >&2
  exit 1
}

for command in git gh uv; do
  command -v "$command" >/dev/null 2>&1 || fail "$command est requis."
done

if [ -n "${1:-}" ]; then
  VERSION="${1#v}"
else
  VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/music_forge/__init__.py | head -n1)"
fi
[ -n "$VERSION" ] || fail "version introuvable dans src/music_forge/__init__.py."

TAG="v$VERSION"

git rev-parse --verify "$TAG" >/dev/null 2>&1 && fail "le tag $TAG existe déjà."
gh release view "$TAG" >/dev/null 2>&1 && fail "la Release $TAG existe déjà."

if ! git diff --quiet || ! git diff --cached --quiet; then
  fail "le dépôt contient des modifications non commitées."
fi

echo "Build de Music Forge $VERSION..."
uv sync --extra dev
./scripts/build.sh

rm -f "dist/$ASSET" "dist/$ASSET.sha256"
tar -czf "dist/$ASSET" -C dist MusicForge
(
  cd dist
  sha256sum "$ASSET" > "$ASSET.sha256"
)

git tag "$TAG"
git push origin "$TAG"

gh release create "$TAG" "dist/$ASSET" "dist/$ASSET.sha256" install.sh \
  --title "Music Forge $VERSION" \
  --notes "Music Forge $VERSION. Installation et mise à jour : voir le README."

echo "Release publiée : https://github.com/${MUSIC_FORGE_REPO:-MattDev-974/Music-Forge}/releases/tag/$TAG"
