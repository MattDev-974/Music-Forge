# Serveur Music Forge : worker + WebDAV + sync

Pile prévue pour un Raspberry Pi qui exécute déjà Navidrome, avec le stockage
musique sur un NAS Debian exporté en NFS.

```text
Téléphone ──WebDAV:8080──► /srv/music/Inbox
PC ──SSH/rsync:2222──────► /srv/music/Music + /srv/music/Archive
Raspberry Pi
  music-forge-worker ──► trie Inbox → Music + Archive, scan Navidrome API
  rclone             ──► serveur WebDAV du dossier Inbox
```

## 1. NAS Debian

Créer et exporter en NFS :

```bash
sudo mkdir -p /srv/music/{Inbox,Music,Archive,.music-forge}
sudo chown -R 1000:1000 /srv/music
```

Exemple `/etc/exports` (adapter l’IP du Raspberry) :

```text
/srv/music 192.168.1.50(rw,sync,no_subtree_check,no_root_squash)
```

Puis :

```bash
sudo exportfs -ra
```

Sous-dossiers montés par le Compose :
- `/srv/music/Inbox`
- `/srv/music/Music`
- `/srv/music/Archive`
- `/srv/music/.music-forge`

## 2. Image Docker publiée

Une image multi-arch `amd64` / `arm64` est publiée à chaque release :

```bash
docker pull ghcr.io/mattdev-974/music-forge-server:v1.5.1
```

Dans `compose.server.example.yml`, vous pouvez remplacer le `build` du worker
par :

```yaml
image: ghcr.io/mattdev-974/music-forge-server:v1.5.1
```

Si le paquet GHCR est privé, connectez-vous d’abord :

```bash
echo "$GH_TOKEN" | docker login ghcr.io -u MattDev-974 --password-stdin
```

## 3. Raspberry Pi

```bash
cd /opt/music-forge
mkdir -p docker/music-forge-worker/config
cp docker/music-forge-worker/settings.example.toml \
   docker/music-forge-worker/config/settings.toml
printf '%s' 'mot-de-passe-admin-navidrome' \
   > docker/music-forge-worker/navidrome_password.txt
chmod 600 docker/music-forge-worker/navidrome_password.txt
```

Créer `docker/.env` :

```text
NAS_ADDR=192.168.1.10
APP_UID=1000
APP_GID=1000
WEBDAV_USER=music
WEBDAV_PASS=mot-de-passe-webdav
NAVIDROME_URL=http://192.168.1.50:4533
NAVIDROME_USER=admin
```

Adapter `config/settings.toml` si l’URL Navidrome change (mettre la même URL
`http://IP_DU_RASPBERRY:4533`), puis :

```bash
cd docker
docker compose -f compose.server.example.yml up -d --build
```

Le worker tourne en `--watch` sur `/srv/music/Inbox`. Les fichiers traités sont
déplacés dans `/srv/music/Inbox/Traites` (ou `Traites/Erreurs`).

## 4. Téléphone

WebDAV : `http://IP_DU_RASPBERRY:8080`
- utilisateur : `WEBDAV_USER`
- mot de passe : `WEBDAV_PASS`

iOS : Fichiers → Se connecter au serveur → WebDAV.
Android : application compatible WebDAV (Solid Explorer, Material Files, etc.).

Le port 8080 doit être réservé au LAN/VPN. Pour HTTPS, utiliser un reverse proxy
ou Tailscale.

## 5. PC

Configurer `[remote]` vers le conteneur `music-sync` :

```toml
[remote]
enabled = true
host = "IP_DU_RASPBERRY"
user = "sync"
port = 2222
path = "/music"
archive_path = "/archive"
ssh_key = "~/.ssh/music-forge-sync"
scan_mode = "container"
```

Puis :

```bash
music-forge --remote-scan
music-forge --push --dry-run
music-forge --sync
```

- `--push` : envoie le PC vers le serveur.
- `--pull` : récupère le serveur vers le PC.
- `--sync` : bidirectionnel, conflits demandés/ignorés.
- Les suppressions ne sont pas propagées par défaut.

## 6. Notes

- La base `library.db` du worker est sur `/srv/music/.music-forge`.
- Le scan Navidrome utilise l’API Subsonic ; le compte doit être admin.
- Les sauvegardes doivent couvrir le NAS, `/srv/music/.music-forge` et les
  données Navidrome.
