#!/usr/bin/env bash
set -euo pipefail

REPO="${MUSIC_FORGE_REPO:-MattDev-974/Music-Forge}"
ROOT="${MUSIC_FORGE_HOME:-$HOME/.local/lib/music-forge}"
DATA="${MUSIC_FORGE_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/music-forge}"
BIN_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
VERSION=""
UNINSTALL=0
PURGE=0

usage() {
  cat <<'EOF'
Installe ou met à jour Music Forge depuis les Releases GitHub.

Usage :
  install.sh [options]

Options :
  --version TAG     Installer une version précise (ex. v1.0.5)
  --dir DIR         Dossier d'installation (défaut : ~/.local/lib/music-forge)
  --bin-dir DIR     Dossier de la commande music-forge (défaut : ~/.local/bin)
  --uninstall       Désinstaller l'application (conserve les données)
  --purge           Avec --uninstall, supprime aussi les données
  -h, --help        Afficher cette aide

Variables d'environnement :
  MUSIC_FORGE_REPO  Dépôt GitHub (défaut : MattDev-974/Music-Forge)
  MUSIC_FORGE_HOME  Dossier d'installation
  MUSIC_FORGE_DATA  Dossier des données (config, logs, quarantaine)
  XDG_BIN_HOME      Dossier des commandes utilisateur
EOF
}

fail() {
  echo "Erreur : $*" >&2
  exit 1
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --version)
      [ "$#" -ge 2 ] || fail "--version attend un tag"
      VERSION="$2"
      shift 2
      ;;
    --version=*)
      VERSION="${1#*=}"
      shift
      ;;
    --dir)
      [ "$#" -ge 2 ] || fail "--dir attend un chemin"
      ROOT="$2"
      shift 2
      ;;
    --dir=*)
      ROOT="${1#*=}"
      shift
      ;;
    --bin-dir)
      [ "$#" -ge 2 ] || fail "--bin-dir attend un chemin"
      BIN_DIR="$2"
      shift 2
      ;;
    --bin-dir=*)
      BIN_DIR="${1#*=}"
      shift
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --purge)
      PURGE=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      fail "option inconnue : $1"
      ;;
  esac
done

if [ "$UNINSTALL" = 1 ]; then
  rm -f "$BIN_DIR/music-forge" "$BIN_DIR/music-forge-update"
  rm -rf "$ROOT"
  if [ "$PURGE" = 1 ]; then
    rm -rf "$DATA"
    echo "Music Forge et ses données ont été supprimés."
  else
    echo "Music Forge a été désinstallé."
    echo "Données conservées dans : $DATA"
    echo "Utilisez --purge pour les supprimer."
  fi
  exit 0
fi

case "$(uname -s)" in
  Linux) ;;
  *) fail "seul Linux est pris en charge pour l'instant." ;;
esac

case "$(uname -m)" in
  x86_64|amd64) ARCH="x86_64" ;;
  aarch64|arm64) ARCH="arm64" ;;
  *) fail "architecture non prise en charge : $(uname -m). Utilisez l'installation depuis les sources." ;;
esac
ASSET_NAME="MusicForge-linux-${ARCH}.tar.gz"

for command in curl tar sha256sum; do
  command -v "$command" >/dev/null 2>&1 || fail "$command est requis."
done

if [ -n "$VERSION" ]; then
  api_url="https://api.github.com/repos/$REPO/releases/tags/$VERSION"
else
  api_url="https://api.github.com/repos/$REPO/releases/latest"
fi

release_json="$(curl -fsSL -H 'Cache-Control: no-cache' -H 'Pragma: no-cache' "$api_url")" \
  || fail "aucune Release trouvée pour $REPO."
tag="$(printf '%s\n' "$release_json" | sed -n 's/.*"tag_name": *"\([^"]*\)".*/\1/p' | head -n1)"
asset_url="$(printf '%s\n' "$release_json" | grep -oE "https://[^\"]*/$ASSET_NAME" | head -n1 || true)"

[ -n "$tag" ] || fail "tag de Release introuvable."
[ -n "$asset_url" ] || fail "archive $ASSET_NAME absente de la Release $tag."

tmp="$(mktemp -d)"
cleanup() {
  rm -rf "$tmp"
}
trap cleanup EXIT

echo "Téléchargement de Music Forge $tag..."
curl -fL --retry 3 -o "$tmp/$ASSET_NAME" "$asset_url"
curl -fL --retry 3 -o "$tmp/$ASSET_NAME.sha256" "$asset_url.sha256"
(cd "$tmp" && sha256sum -c "$ASSET_NAME.sha256")

was_installed=0
if [ -e "$ROOT/current/MusicForge" ]; then
  was_installed=1
fi

mkdir -p "$ROOT/versions" "$BIN_DIR" "$DATA"
install_dir="$ROOT/versions/$tag"
rm -rf "$install_dir"
mkdir -p "$install_dir"
tar -xzf "$tmp/$ASSET_NAME" -C "$install_dir" --strip-components=1

if [ -e "$ROOT/current" ] && [ ! -L "$ROOT/current" ]; then
  rm -rf "$ROOT/current"
fi
ln -sfn "$install_dir" "$ROOT/current"

cat > "$BIN_DIR/music-forge" <<EOF
#!/usr/bin/env sh
export MUSIC_FORGE_APP_DIR="\${MUSIC_FORGE_APP_DIR:-$DATA}"
exec "$ROOT/current/MusicForge" "\$@"
EOF
chmod 755 "$BIN_DIR/music-forge"

cat > "$BIN_DIR/music-forge-update" <<EOF
#!/usr/bin/env sh
set -e
curl -fsSL "https://github.com/$REPO/releases/latest/download/install.sh" | env MUSIC_FORGE_REPO="$REPO" MUSIC_FORGE_HOME="$ROOT" MUSIC_FORGE_DATA="$DATA" XDG_BIN_HOME="$BIN_DIR" bash
EOF
chmod 755 "$BIN_DIR/music-forge-update"

for old_dir in "$ROOT"/versions/*; do
  [ -e "$old_dir" ] || continue
  [ "$old_dir" = "$install_dir" ] && continue
  rm -rf "$old_dir"
done

if [ "$was_installed" = 1 ]; then
  echo "Music Forge $tag installé (mise à jour)."
else
  echo "Music Forge $tag installé."
fi
echo "Commande  : $BIN_DIR/music-forge"
echo "Mise à jour : $BIN_DIR/music-forge-update"
echo "Données   : $DATA"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) echo "Ajoutez $BIN_DIR au PATH pour lancer 'music-forge' directement." ;;
esac

missing=""
for tool in ffmpeg ffprobe; do
  command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
if [ -n "$missing" ]; then
  echo "Attention :$missing introuvable(s). Installez FFmpeg (ex. sudo apt install ffmpeg)."
fi

"$BIN_DIR/music-forge" --version
