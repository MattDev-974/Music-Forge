# Music Forge

**Music Forge** transforme automatiquement des ZIP, dossiers ou fichiers audio
bruts en :

1. une bibliothèque décompressée et rangée pour un serveur musical
   (compatible Navidrome, Jellyfin, Plex, etc.) ;
2. des archives ZIP propres.

Le projet est distribué sous licence **GPL-3.0-or-later**. Il utilise
`ffmpeg` et `ffprobe`, qui doivent être installés sur la machine.

## Prérequis

- Python **3.10 ou plus récent** (installation depuis les sources), ou une
  version autonome fournie dans les Releases GitHub ;
- `ffmpeg` et `ffprobe` disponibles dans le `PATH`.

Installation de FFmpeg :

```bash
# Debian / Ubuntu
sudo apt install ffmpeg

# Fedora
sudo dnf install ffmpeg

# Arch Linux
sudo pacman -S ffmpeg
```

## Installation

### Installation rapide (Linux x86_64)

```bash
curl -fsSL https://github.com/MattDev-974/Music-Forge/releases/latest/download/install.sh | bash
```

Le script télécharge la dernière Release, vérifie son empreinte SHA256, installe
la commande `music-forge` dans `~/.local/bin` et conserve les données dans
`~/.local/share/music-forge`.

- **Mise à jour** : lancez `music-forge-update` (ou relancez la même commande).
- **Désinstallation** : ajoutez `--uninstall` (les données sont conservées) :

```bash
curl -fsSL https://github.com/MattDev-974/Music-Forge/releases/latest/download/install.sh | bash -s -- --uninstall
```

Ajoutez `--purge` pour supprimer aussi la configuration et les journaux.

### Installation manuelle (version autonome)

Téléchargez l'archive correspondant à l'architecture (`x86_64` ou `arm64`) et
son fichier `.sha256` depuis les
[Releases](https://github.com/MattDev-974/Music-Forge/releases), vérifiez
l'archive, décompressez-la, puis lancez :

```bash
sha256sum -c MusicForge-linux-x86_64.tar.gz.sha256   # ou arm64
tar xzf MusicForge-linux-x86_64.tar.gz
cd MusicForge
./MusicForge
```

FFmpeg reste nécessaire et n'est pas inclus dans l'archive.

### Distribution serveur autonome

Pour un serveur Linux sans Docker, téléchargez l'archive serveur :

- `MusicForge-server-linux-x86_64.tar.gz`
- `MusicForge-server-linux-arm64.tar.gz`

```bash
sha256sum -c MusicForge-server-linux-arm64.tar.gz.sha256
tar xzf MusicForge-server-linux-arm64.tar.gz
cd MusicForge-server
cp config/settings.worker.example.toml config/settings.toml
./MusicForge --watch
```

Elle contient en plus `README-server.md`, la config worker exemple, le script
WebDAV et un exemple systemd. Guide détaillé :
[`docs/SERVER.md`](docs/SERVER.md).

### Récapitulatif des versions

| Version | Public | Mode |
|---|---|---|
| `MusicForge-linux-x86_64.tar.gz` | PC/serveur x86_64 | local + TUI + `--watch` |
| `MusicForge-linux-arm64.tar.gz` | Raspberry/serveur ARM64 | local + TUI + `--watch` |
| `MusicForge-server-linux-x86_64.tar.gz` | serveur x86_64 | worker + doc serveur |
| `MusicForge-server-linux-arm64.tar.gz` | Raspberry/serveur ARM64 | worker + doc serveur |
| `ghcr.io/mattdev-974/music-forge-server` | Docker amd64/arm64 | worker serveur |
| `pip install 'music-forge[tui]'` | Python | local + TUI |

### Depuis les sources (recommandé pour le développement)

Avec [uv](https://docs.astral.sh/uv/) :

```bash
git clone https://github.com/MattDev-974/Music-Forge.git
cd Music-Forge
uv sync --extra dev
uv run music-forge --help
```

Avec `pip` :

```bash
git clone https://github.com/MattDev-974/Music-Forge.git
cd Music-Forge
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[tui]'
music-forge --help
```

## Utilisation

```bash
music-forge                    # traitement normal
music-forge --ui               # interface texte interactive
music-forge --dry-run          # simulation, aucune modification
music-forge --configure        # modifier les trois dossiers
music-forge --show-config      # afficher la configuration
music-forge --scan-library     # mettre à jour l'index SQLite
music-forge --list-albums      # lister les albums indexés
music-forge --status           # résumé de la bibliothèque
music-forge --doctor           # diagnostic de l'installation
music-forge --watch            # surveiller l'Inbox (worker)
music-forge --watch-once       # traiter l'Inbox une fois
music-forge --keep-input       # conserver sans demander quoi faire
music-forge --delete-input     # supprimer après réussite, sans demander
music-forge --quarantine-errors
music-forge --rebuild-archives
music-forge --verify-archives
music-forge --cover-policy majority|first|largest|none
music-forge --version
music-forge --help
```

### Premier lancement

Au premier lancement, trois dossiers sont demandés avec le sélecteur du système
(ou une saisie texte si l'interface graphique est indisponible) :

1. dossier contenant les ZIP d'entrée ;
2. bibliothèque musicale de destination ;
3. dossier des archives ZIP propres.

Les choix sont enregistrés dans `config/settings.toml` :

- dans le dépôt, à la racine du projet ;
- pour une installation `pip`, dans
  `~/.local/share/music-forge/config/settings.toml` (ou `$XDG_DATA_HOME/music-forge`).

Le dossier de travail peut être forcé avec la variable
`MUSIC_FORGE_APP_DIR` (`NMF_APP_DIR` reste accepté pour compatibilité).

### Gestion des ZIP d'entrée

Après un traitement réussi, le programme demande ce qu'il faut faire des ZIP :

```text
[1] Déplacer vers Input/Traites (recommandé)
[2] Supprimer définitivement
[3] Laisser et marquer comme déjà traités
[4] Laisser sans marquer
```

Le choix par défaut est le déplacement vers `Traites/`, ce qui évite toute
suppression tout en retirant les ZIP de la file d'entrée. Le dossier `Traites/`
est ignoré aux lancements suivants.

Le choix `[3]` conserve les ZIP dans `Input/` et les inscrit dans
`config/processed_zips.tsv`.

En cas d'échec, le ZIP d'entrée n'est jamais déplacé ni supprimé.

### Sources non-ZIP

L’entrée peut contenir :

- des fichiers `.zip` ;
- un dossier d’album ;
- un dossier contenant plusieurs albums ;
- des fichiers audio isolés.

Les albums sont regroupés par tags. Si `ALBUM` ou `ALBUMARTIST` manque, Music
Forge déduit les valeurs depuis l’arborescence (`Artiste/Album`, `CD1`, etc.).

Si aucun `cover.png` n’est présent, les pochettes intégrées des pistes sont
comparées par empreinte : la pochette majoritaire est utilisée. En cas d’égalité,
la plus grande gagne. Politique modifiable avec `--cover-policy`.

### Interface texte

```bash
music-forge --ui
```

La TUI permet de :

- scanner la bibliothèque ;
- consulter les albums et les entrées ;
- importer les nouvelles entrées ;
- reconstruire les archives ;
- vérifier bibliothèque et archives ;
- suivre l’avancement dans le journal.

Raccourcis : `a` archive l’album sélectionné, `A` toutes les archives,
`v` vérifie l’album sélectionné, `V` toute la bibliothèque, `r` scanne,
`i` importe.

### Synchronisation distante (optionnelle)

Le mode local reste le comportement par défaut. Pour envoyer la bibliothèque
vers un serveur Navidrome, utilisez le conteneur `music-sync` fourni dans
[`docker/music-sync/`](docker/music-sync/README.md). Prérequis locaux :
`rsync`, `ssh` et une clé SSH dédiée.

Configuration minimale dans `config/settings.toml` :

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

Commandes :

```bash
music-forge --remote-scan          # inventaire musique + archives distantes
music-forge --push                 # PC → serveur
music-forge --pull                 # serveur → PC
music-forge --sync                 # bidirectionnel
music-forge --push --dry-run       # simulation
music-forge --sync --conflict ask  # conflits : demander/ignorer
music-forge --sync --bwlimit 10M   # limite de bande passante
music-forge --sync --sync-delete --yes  # miroir, confirmation explicite
music-forge --remote-delete "Artiste/Album"  # suppression distante, double confirmation
```

Dans la TUI :
- `y` scanne la bibliothèque distante ;
- `u` envoie l’album local sélectionné ;
- `U` envoie tous les albums/archives locaux ;
- `l` récupère tout depuis le serveur ;
- `s` synchronise dans les deux sens ;
- `d` supprime l’album distant sélectionné (double confirmation) ;
- `A`/`V` archivent/vérifient toute la bibliothèque.

L’upload n’est jamais automatique après un import : il reste une action
explicite.

### Serveur worker + WebDAV

Pour un serveur toujours allumé (Raspberry Pi + NAS NFS) avec dépôt WebDAV
depuis le téléphone et traitement automatique de l’Inbox :

- guide Docker : [`docker/music-forge-worker/README.md`](docker/music-forge-worker/README.md)
- guide dossier autonome : [`docs/SERVER.md`](docs/SERVER.md)
- pile Compose : [`docker/compose.server.example.yml`](docker/compose.server.example.yml)
- image Docker multi-arch : `ghcr.io/mattdev-974/music-forge-server`
- dossier autonome Linux `x86_64` et `arm64` dans les Releases.

Le worker peut aussi être lancé sans Docker :

```bash
music-forge --watch
```

### Diagnostic

```bash
music-forge --doctor
```

Vérifie la configuration, les dossiers, l’espace disque, FFmpeg/ffprobe,
l’index SQLite et la disponibilité de la TUI.

### Index de bibliothèque

`music-forge --scan-library` construit un index SQLite reconstructible dans
`library.db` (albums, pistes, archives, entrées). `--list-albums` et `--status`
affichent son contenu. `--scan-library --deep` vérifie le contenu réel des
archives.

## Organisation produite

```text
<music_dir>/<Album Artist>/<Album>/<NN - Titre>.<ext>
<music_dir>/<Album Artist>/<Album>/CD1/...
<archive_dir>/<Album Artist> - <Album>.zip
```

Le ZIP propre contient un dossier racine au nom de l'album et utilise la
compression `Stored` (les fichiers audio sont déjà compressés).

Les archives sont regroupées à la racine de `Archive/` sous la forme
`<nom du dossier artiste> - <nom du dossier album>.zip`, sans sous-dossier par
artiste. Le nom d'artiste utilisé est celui du dossier existant dans la
bibliothèque.

## Formats

- FLAC, Opus, Ogg/Vorbis, MP3, AAC/M4A : copiés sans réencodage ;
- ALAC : copié par défaut, converti en FLAC avec `--alac-to-flac` ;
- WAV/AIFF : convertis en FLAC sans changement de fréquence ;
- APE/WavPack/TTA : convertis en FLAC ;
- WMA/MPC/DSD/MKA : refusés par défaut ;
- conversion lossy → FLAC uniquement avec `--convert-lossy-to-flac`.

Les pochettes, PDF et fichiers `.lrc` sont conservés. Les albums multi-disques
utilisent `CD1`, `CD2`, etc.

### Tags conservés

Par défaut, seuls ces tags sont conservés dans les fichiers produits :

```text
title, artist, album, albumartist,
tracknumber, tracktotal, discnumber, disctotal,
date, genre, composer
```

Les autres tags (copyright, ISRC, label, barcode, commentaires techniques, etc.)
sont supprimés. Les pochettes et les paroles sont conservées.

La liste est modifiable dans `config/settings.toml` :

```toml
[tags]
keep = ["title", "artist", "album", "albumartist", "tracknumber", "date", "genre", "composer"]
```

Utilisez les noms de tags Vorbis/FLAC (`title`, `artist`, `albumartist`,
`tracknumber`, `discnumber`, `date`, `genre`, `composer`, `comment`,
`copyright`, `isrc`, `label`, `barcode`, etc.).

## Dossiers de travail

```text
config/settings.toml     configuration locale (ignorée par Git)
library.db               index SQLite reconstructible (ignoré par Git)
temp/                    traitements temporaires
logs/                    rapports (ignorés par Git)
quarantine/              ZIP en erreur (input/, reports/, recovery/)
```

## Développement

```bash
uv sync --extra dev
uv run ruff check .
uv run pytest
uv run music-forge --help
uv run music-forge --ui
```

Construction d'un exécutable Linux :

```bash
./scripts/build.sh
```

Le résultat est placé dans `dist/MusicForge/`. Le script utilise PyInstaller et
nécessite que `ffmpeg` soit installé sur la machine de build pour les tests,
mais ne l'embarque pas.

Publier une nouvelle version :

1. modifier `__version__` dans `src/music_forge/__init__.py` ;
2. commiter le changement ;
3. lancer :

```bash
./scripts/release.sh
```

Par défaut, le script crée et pousse le tag `vX.Y.Z` ; GitHub Actions construit
et publie la Release avec l'archive, le `.sha256` et `install.sh`. Pour publier
depuis la machine locale :

```bash
./scripts/release.sh --local
```

Les utilisateurs reçoivent la mise à jour en relançant `install.sh` ou
`music-forge-update`.

## Licence et composants tiers

- Music Forge : GPL-3.0-or-later, voir [`LICENSE`](LICENSE).
- Inventaire des dépendances et licences :
  [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
- Historique des versions : [`CHANGELOG.md`](CHANGELOG.md).

Les noms de fichiers musicaux, les rapports et la configuration locale ne sont
jamais versionnés.
