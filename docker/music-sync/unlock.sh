#!/bin/sh
set -eu

encoded="${1:-}"
owner="$(printf '%s' "$encoded" | base64 -d)"
lock_dir="/music/.music-forge.lock"

if [ ! -d "$lock_dir" ]; then
  exit 0
fi
current="$(cat "$lock_dir/owner" 2>/dev/null || true)"
if [ "$current" = "$owner" ]; then
  rm -rf "$lock_dir"
fi
