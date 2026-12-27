#!/bin/sh
set -eu

encoded="${1:-}"
rel="$(printf '%s' "$encoded" | base64 -d)"
case "$rel" in
  ""|/*|*..*) echo "Chemin invalide." >&2; exit 1 ;;
esac
case "$rel" in
  */*) ;;
  *) echo "Chemin invalide." >&2; exit 1 ;;
esac
case "$rel" in
  */*/*) echo "Chemin invalide." >&2; exit 1 ;;
esac

target="/music/$rel"
if [ -d "$target" ]; then
  rm -rf -- "$target"
  echo "Supprimé : $target"
fi
