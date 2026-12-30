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
  ├── SSH/rsync direct vers le Pi
  └── synchronise via la TUI
```

Pas de NAS, pas de NFS, pas de `music-sync`, pas de fichier de config sur le
serveur.

## Serveur Raspberry Pi

### 1. Stockage

Sur le Pi :

```bash
sudo apt update
sudo apt install -y openssh-server
sudo mkdir -p /srv/music/{Inbox,Music,Archive,.music-forge}
sudo chown -R 1000:1000 /srv/music
```

### 2. Stack Portainer

Créer une stack avec [`docker/portainer-stack.yml`](docker/portainer-stack.yml)
et ces variables :

```text
MUSIC_ROOT=/srv/music
NAVIDROME_URL=http://192.168.1.50:4533
NAVIDROME_USER=admin
NAVIDROME_PASSWORD=mot-de-passe-admin
WEBDAV_USER=music
WEBDAV_PASS=mot-de-passe-webdav
```

`MUSIC_ROOT` est le dossier racine sur le Pi. Il contient `Inbox`, `Music`,
`Archive` et `.music-forge`.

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

### Accès SSH

```bash
sudo apt install -y rsync openssh-client
ssh-keygen -t ed25519 -f ~/.ssh/music-forge-pi -N ""
ssh-copy-id -i ~/.ssh/music-forge-pi.pub pi@192.168.1.50
```

Test :

```bash
ssh -i ~/.ssh/music-forge-pi pi@192.168.1.50   "find /srv/music/Music -maxdepth 1 -type d -print"
```

### Configurer la TUI

Lancer :

```bash
music-forge
```

Onglet **Configuration** :

- dossiers locaux ;
- **mode distant : SSH/rsync direct** ;
- hôte : `192.168.1.50` ;
- utilisateur : `pi` ;
- port : `22` ;
- clé SSH : `~/.ssh/music-forge-pi` ;
- chemin Music : `/srv/music/Music` ;
- chemin Archive : `/srv/music/Archive` ;
- URL Navidrome : `http://192.168.1.50:4533` ;
- utilisateur admin ;
- mot de passe admin ;
- **Enregistrer**.

Équivalent dans `config/settings.toml` :

```toml
[remote]
enabled = true
mode = "ssh"
host = "192.168.1.50"
user = "pi"
port = 22
path = "/srv/music/Music"
archive_path = "/srv/music/Archive"
ssh_key = "~/.ssh/music-forge-pi"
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
