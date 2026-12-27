#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ASSET="MusicForge-linux-x86_64.tar.gz"
LOCAL=0

usage() {
  cat <<'EOF'
Publie une nouvelle version de Music Forge.

Usage :
  scripts/release.sh [VERSION] [--local]

Par défaut, le script crée et pousse le tag vX.Y.Z ; GitHub Actions construit
et publie la Release.

Options :
  --local    Construit et publie la Release depuis la machine locale
  -h, --help Afficher cette aide
EOF
}

fail() {
  echo "Erreur : $*" >&2
  exit 1
}

for arg in "$@"; do
  case "$arg" in
    --local)
      LOCAL=1
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      if [ -n "${VERSION:-}" ]; then
        fail "argument inconnu : $arg"
      fi
      VERSION="$arg"
      ;;
  esac
done

if [ -n "${VERSION:-}" ]; then
  VERSION="${VERSION#v}"
else
  VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/music_forge/__init__.py | head -n1)"
fi
[ -n "$VERSION" ] || fail "version introuvable dans src/music_forge/__init__.py."

TAG="v$VERSION"

command -v git >/dev/null 2>&1 || fail "git est requis."
git rev-parse --verify "$TAG" >/dev/null 2>&1 && fail "le tag $TAG existe déjà."

if ! git diff --quiet || ! git diff --cached --quiet; then
  fail "le dépôt contient des modifications non commitées."
fi

if [ "$LOCAL" = 0 ]; then
  git tag "$TAG"
  git push origin "$TAG"
  echo "Tag $TAG poussé."
  echo "GitHub Actions va construire et publier la Release."
  echo "Suivi : https://github.com/${MUSIC_FORGE_REPO:-MattDev-974/Music-Forge}/actions"
  exit 0
fi

for command in gh uv; do
  command -v "$command" >/dev/null 2>&1 || fail "$command est requis pour --local."
done
gh release view "$TAG" >/dev/null 2>&1 && fail "la Release $TAG existe déjà."

echo "Build local de Music Forge $VERSION..."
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
