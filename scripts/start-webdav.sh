#!/usr/bin/env sh
set -eu

INBOX="${INBOX:-/srv/music/Inbox}"
ADDR="${WEBDAV_ADDR:-:8080}"
USER="${WEBDAV_USER:?WEBDAV_USER est requis}"
PASS="${WEBDAV_PASS:?WEBDAV_PASS est requis}"

exec rclone serve webdav "$INBOX" --addr "$ADDR" --user "$USER" --pass "$PASS"
