# Conteneur music-sync

Conteneur SSH/rsync dédié à la synchronisation de la bibliothèque vers
Navidrome. Il partage le volume musique avec Navidrome et déclenche le scan via
l’API Subsonic.

## 1. Clé SSH

Sur la machine locale :

```bash
ssh-keygen -t ed25519 -f ~/.ssh/music-forge-sync -N ""
cat ~/.ssh/music-forge-sync.pub
```

Collez la clé publique dans `docker/music-sync/authorized_keys` sur le serveur
(une seule ligne).

## 2. Mot de passe Navidrome

Le compte doit être administrateur pour `startScan`.

```bash
printf '%s' 'mot-de-passe-admin' > docker/music-sync/navidrome_password.txt
chmod 600 docker/music-sync/navidrome_password.txt
```

Ne commitez jamais ce fichier.

## 3. Compose

Ajoutez le service `music-sync` au compose qui contient déjà Navidrome, puis :

```bash
SYNC_UID=1000 SYNC_GID=1000 MUSIC_PATH=/srv/navidrome/music \
ARCHIVE_PATH=/srv/navidrome/archive NAVIDROME_USER=admin \
docker compose up -d --build music-sync
```

Le conteneur écoute sur `2222`. Publiez ce port uniquement sur le LAN ou via
VPN/Tailscale.

## 4. Test

```bash
ssh -p 2222 -i ~/.ssh/music-forge-sync sync@monserveur \
  "find /music -mindepth 1 -maxdepth 1 -type d"
```

Le shell interactif est désactivé. Seules les commandes `rsync`, `find /music`,
`find /archive`, `scan`, `delete-album`, `lock` et `unlock` sont autorisées par
`music-sync-shell`.

## Sécurité

- Clé SSH dédiée, sans passphrase interactive (ou via ssh-agent).
- Port `2222` à réserver au LAN ou au VPN/Tailscale.
- Le wrapper refuse les métacaractères et les commandes `find` destructrices.
- Pour un durcissement supplémentaire, remplacer l’autorisation `rsync --server`
  par `rrsync` limité à `/music`.
- Le mot de passe Navidrome ne doit jamais être commité.

## 5. Configuration Music Forge

```toml
[remote]
enabled = true
host = "monserveur"
user = "sync"
port = 2222
path = "/music"
archive_path = "/archive"
ssh_key = "~/.ssh/music-forge-sync"
delete = false
scan_mode = "container"
```

Puis :

```bash
music-forge --remote-scan
music-forge --sync --dry-run
music-forge --sync
```
