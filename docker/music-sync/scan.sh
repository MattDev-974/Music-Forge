#!/bin/sh
set -eu

url="${NAVIDROME_URL:-http://navidrome:4533}"
url="${url%/}"
user="${NAVIDROME_USER:-admin}"
client="${NAVIDROME_CLIENT:-music-forge}"

if [ -n "${NAVIDROME_PASSWORD_FILE:-}" ] && [ -f "$NAVIDROME_PASSWORD_FILE" ]; then
  password="$(cat "$NAVIDROME_PASSWORD_FILE")"
else
  password="${NAVIDROME_PASSWORD:-}"
fi
if [ -z "$password" ]; then
  echo "NAVIDROME_PASSWORD ou NAVIDROME_PASSWORD_FILE est requis." >&2
  exit 1
fi

salt="$(head -c 8 /dev/urandom | od -An -tx1 | tr -d ' \n')"
token="$(printf '%s%s' "$password" "$salt" | md5sum | awk '{print $1}')"

request() {
  endpoint="$1"
  curl -fsS --get "$url/rest/$endpoint" \
    --data-urlencode "u=$user" \
    --data-urlencode "t=$token" \
    --data-urlencode "s=$salt" \
    --data-urlencode "v=1.16.1" \
    --data-urlencode "c=$client" \
    --data-urlencode "f=json"
}

echo "Déclenchement du scan Navidrome..."
request startScan | jq -c '.subsonic-response.scanStatus // .'

i=0
while [ "$i" -lt 60 ]; do
  sleep 2
  status="$(request getScanStatus | jq -r '.subsonic-response.scanStatus.scanning // "false"')"
  if [ "$status" = "false" ]; then
    echo "Scan terminé."
    exit 0
  fi
  i=$((i + 1))
done

echo "Scan toujours en cours après 120 s ; vérifiez Navidrome." >&2
exit 0
