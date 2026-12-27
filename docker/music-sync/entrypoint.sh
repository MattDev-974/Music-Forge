#!/bin/sh
set -eu

mkdir -p /run/sshd /host_keys
chmod 700 /host_keys

for type in ed25519 rsa; do
  key="/host_keys/ssh_host_${type}_key"
  if [ ! -f "$key" ]; then
    ssh-keygen -q -t "$type" -N "" -f "$key"
  fi
done
chmod 600 /host_keys/ssh_host_*_key

mkdir -p /home/sync/.ssh
chown sync:sync /home/sync/.ssh
chmod 700 /home/sync/.ssh
if [ -f /config/authorized_keys ]; then
  cp /config/authorized_keys /home/sync/.ssh/authorized_keys
  chown sync:sync /home/sync/.ssh/authorized_keys
  chmod 600 /home/sync/.ssh/authorized_keys
else
  echo "AVERTISSEMENT : /config/authorized_keys absent ; SSH refusera les connexions." >&2
fi

exec /usr/sbin/sshd -D -e
