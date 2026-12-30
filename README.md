# Music Forge

**Music Forge** transforme des ZIP, dossiers ou fichiers audio en bibliothèque
musicale rangée, avec archives ZIP propres.

Deux modes :

- **local** : PC, CLI ou TUI ;
- **serveur Docker** : worker qui surveille un Inbox et met à jour Navidrome.

Le projet est sous licence **GPL-3.0-or-later**. `ffmpeg` et `ffprobe` sont
nécessaires.

## Installation client

```bash
curl -fsSL https://github.com/MattDev-974/Music-Forge/releases/latest/download/install.sh | bash
music-forge
```

`music-forge` sans argument ouvre directement la **TUI**.

Mise à jour :

```bash
music-forge-update
```

Désinstallation :

```bash
curl -fsSL https://github.com/MattDev-974/Music-Forge/releases/latest/download/install.sh | bash -s -- --uninstall
```

## Architecture simple

```text
Téléphone ──WebDAV──► Raspberry Pi /srv/music/Inbox
Raspberry Pi
  ├── music-forge-worker (Docker)
  │     ├── trie vers /srv/music/Music
  │     ├── archives vers /srv/music/Archive
  │     └── scan Navidrome via API
  ├── music-webdav (Docker)
  └── Navidrome

PC
  ├── copie locale
  ├── monte /srv/music en NFS
  └── synchronise via la TUI
```

Pas de NAS, pas de `music-sync`, pas de fichiers de config sur le serveur.

## Serveur Raspberry Pi

### 1. Stockage et NFS

Sur le Pi :

```bash
sudo apt update
sudo apt install -y nfs-kernel-server
sudo mkdir -p /srv/music/{Inbox,Music,Archive,.music-forge}
sudo chown -R 1000:1000 /srv/music
```

`/etc/exports` :

```text
/srv/music 192.168.1.20(rw,sync,no_subtree_check,all_squash,anonuid=1000,anongid=1000)
```

Remplace l’IP par celle du PC. Ajoute une ligne par PC. `all_squash` évite les
problèmes d’UID entre les PC.

```bash
sudo exportfs -ra
```

### 2. Stack Portainer

Créer une stack avec [`docker/portainer-stack.yml`](docker/portainer-stack.yml)
et ces variables :

```text
NAVIDROME_URL=http://192.168.1.50:4533
NAVIDROME_USER=admin
NAVIDROME_PASSWORD=mot-de-passe-admin
WEBDAV_USER=music
WEBDAV_PASS=mot-de-passe-webdav
```

La stack contient :

- `music-forge-worker` : traitement automatique de l’Inbox ;
- `music-webdav` : dépôt WebDAV pour le téléphone.

Pas de `settings.toml` : tout est configuré par les variables d’environnement.

### 3. Navidrome

Navidrome doit lire le même dossier :

```yaml
volumes:
  - /srv/music/Music:/music:ro
```

Redémarrer Navidrome après modification.

## Client PC

### Monter le Pi en NFS

```bash
sudo apt install -y nfs-common rsync
sudo mkdir -p /mnt/pi
sudo mount -t nfs 192.168.1.50:/srv/music /mnt/pi
```

Pour rendre le montage permanent, ajouter dans `/etc/fstab` :

```text
192.168.1.50:/srv/music /mnt/pi nfs rw,nofail 0 0
```

### Configurer la TUI

Lancer :

```bash
music-forge
```

Onglet **Configuration** :

- dossiers locaux ;
- **mode distant : NFS** ;
- chemin Music : `/mnt/pi/Music` ;
- chemin Archive : `/mnt/pi/Archive` ;
- URL Navidrome : `http://192.168.1.50:4533` ;
- utilisateur admin ;
- mot de passe admin ;
- **Enregistrer**.

Équivalent dans `config/settings.toml` :

```toml
[remote]
enabled = true
mode = "nfs"
path = "/mnt/pi/Music"
archive_path = "/mnt/pi/Archive"
delete = false

[navidrome]
url = "http://192.168.1.50:4533"
user = "admin"
password_file = "/home/moi/.local/share/music-forge/config/navidrome_password"
```

### Synchroniser

Dans la TUI :

- `u` : envoyer l’album sélectionné ;
- `U` : envoyer tous les albums/archives locales ;
- `l` : récupérer depuis le Pi ;
- `s` : synchronisation bidirectionnelle ;
- `y` : scanner le Pi ;
- `n` : rafraîchir Navidrome ;
- `d` : supprimer un album distant.

En CLI :

```bash
music-forge --remote-scan
music-forge --push --dry-run
music-forge --push
music-forge --pull
music-forge --sync
music-forge --refresh-navidrome
```

Les suppressions ne sont pas propagées par défaut. En cas de conflit, la TUI
ignore et la CLI demande.

## Téléphone

WebDAV :

```text
http://192.168.1.50:8080
```

- utilisateur : `WEBDAV_USER`
- mot de passe : `WEBDAV_PASS`

Dépose les ZIP/albums dans le dossier. Le worker les déplace vers `Traites` et
met à jour `Music`/`Archive`.

## Utilisation locale

```bash
music-forge                    # TUI
music-forge --ui               # TUI explicite
music-forge --dry-run          # simulation
music-forge --configure        # configurer les dossiers
music-forge --watch            # worker local
music-forge --watch-once
music-forge --scan-library
music-forge --list-albums
music-forge --status
music-forge --doctor
music-forge --version
```

## Formats et tags

- FLAC, Opus, Ogg/Vorbis, MP3, AAC/M4A : copiés sans réencodage ;
- ALAC : copié par défaut, converti en FLAC avec `--alac-to-flac` ;
- WAV/AIFF : convertis en FLAC ;
- APE/WavPack/TTA : convertis en FLAC ;
- WMA/MPC/DSD/MKA : refusés par défaut ;
- lossy → FLAC : `--convert-lossy-to-flac`.

Tags conservés par défaut :

```text
title, artist, album, albumartist,
tracknumber, tracktotal, discnumber, disctotal,
date, genre, composer
```

Modifiable dans `config/settings.toml` :

```toml
[tags]
keep = ["title", "artist", "album", "albumartist", "tracknumber", "date", "genre", "composer"]
```

## Développement

```bash
uv sync --extra dev
uv run ruff check .
uv run pytest
uv run music-forge --help
```

Build local :

```bash
./scripts/build.sh
```

Release :

```bash
./scripts/release.sh
```

La CI publique :

- tests Python 3.10 → 3.14 ;
- test d’intégration FFmpeg ;
- build Docker multi-arch ;
- archives Linux `x86_64` et `arm64` ;
- image `ghcr.io/mattdev-974/music-forge-server`.

## Licence

- Music Forge : GPL-3.0-or-later, voir [`LICENSE`](LICENSE).
- Dépendances : [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
- Historique : [`CHANGELOG.md`](CHANGELOG.md).
