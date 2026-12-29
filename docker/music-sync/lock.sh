#!/bin/sh
set -eu

encoded="${1:-}"
owner="$(printf '%s' "$encoded" | base64 -d)"
lock_dir="/music/.music-forge.lock"

if mkdir "$lock_dir" 2>/dev/null; then
  printf '%s\n' "$owner" > "$lock_dir/owner"
  echo "locked"
  exit 0
fi

# Verrou expiré après 6 h.
if [ -d "$lock_dir" ]; then
  age="$(($(date +%s) - $(stat -c %Y "$lock_dir" 2>/dev/null || echo 0)))"
  if [ "$age" -gt 21600 ]; then
    rm -rf "$lock_dir"
    if mkdir "$lock_dir" 2>/dev/null; then
      printf '%s\n' "$owner" > "$lock_dir/owner"
      echo "locked"
      exit 0
    fi
  fi
fi
echo "busy"
exit 1
