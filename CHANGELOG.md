# Changelog

## 1.6.1

- Correction : la synchronisation PC ↔ Pi se fait en **SSH/rsync direct**, sans
  NFS.
- `mode = "ssh"` dans `[remote]`, avec host/user/port/clé SSH.
- Le NFS reste disponible uniquement comme mode legacy.
- TUI Configuration : SSH direct par défaut.
- Portainer stack toujours sans NFS : worker + WebDAV, stockage sur le Pi.

## 1.6.0

- Setup simplifié : serveur uniquement en Docker/Portainer, stockage sur le Pi.
- Stack Portainer avec `music-forge-server` + WebDAV, sans NAS ni `music-sync`.
- Configuration du worker par variables d'environnement.
- Mode de synchronisation `nfs` : Music Forge synchronise via un dossier Pi
  monté en NFS.
- `music-forge` sans argument ouvre directement la TUI.
- Onglet Configuration dans la TUI : dossiers, NFS, Navidrome, mot de passe.
- Rafraîchissement Navidrome depuis la TUI (`n`) ou `--refresh-navidrome`.
- Suppression des distributions serveur autonomes et de la doc NAS/Docker
  obsolète.
- README simplifié.

## 1.5.2

- Distribution serveur autonome `MusicForge-server-linux-x86_64` et `arm64`.
- Guide serveur `docs/SERVER.md`, config worker et exemple systemd.
- README : récapitulatif des versions et des formats de distribution.

## 1.5.1

- Verrou distant partagé entre le PC et le worker via le conteneur `music-sync`.
- Empêche deux importateurs d'écrire simultanément sur la bibliothèque.
- Test CI du worker Docker (`--watch-once`) en plus du build de l'image.
- Correction du build ARM64 (binutils pour PyInstaller).

## 1.5.0

- Synchronisation bidirectionnelle PC ↔ serveur pour les albums et les archives :
  `--push`, `--pull`, `--sync`, `--conflict`.
- Mode worker `--watch` / `--watch-once` : surveillance de l'Inbox, déplacement
  vers `Traites`, scan Navidrome via l'API Subsonic, verrou partagé.
- Configuration `[navidrome]` pour le scan API.
- Image Docker `ghcr.io/mattdev-974/music-forge-server` multi-arch
  `amd64` / `arm64`, avec FFmpeg.
- Pile serveur Compose : worker + WebDAV (rclone) + SSH/rsync (`music-sync`).
- Téléphone : dépôt WebDAV dans `/Inbox`, sans SMB.
- Dossiers autonomes Linux `x86_64` et `arm64` dans les Releases.
- TUI : `U` push, `l` pull, `s` sync bidirectionnelle.

## 1.4.0

- Conteneur Docker `music-sync` (Alpine + OpenSSH + rsync) avec volume musique
  partagé et scan Navidrome via l'API Subsonic.
- Configuration `[remote]` optionnelle ; le mode local reste le défaut.
- `--remote-scan`, `--sync`, `--sync-album`, `--sync-delete`, `--bwlimit`.
- Onglets TUI « Bibliothèque distante » et « Transferts ».
- `u` envoie l'album local sélectionné, `U` les albums absents/obsolètes.
- Suppression distante par album avec double confirmation (`d` / `--remote-delete`).
- Statuts distants SQLite : inconnu, absent, à jour, obsolète.
- Historique SQLite des transferts.
- Diagnostic distant dans `--doctor`.

## 1.3.0

- Ajout de `music-forge --doctor` (configuration, FFmpeg, disque, index, TUI).
- Archivage et vérification d'un album précis :
  - CLI : `--rebuild-archives --album-path ...`
  - TUI : `a`/`v` pour l'album sélectionné, `A`/`V` pour tout.
- Test d'intégration réel avec FFmpeg dans la CI (import non-ZIP, pochette
  majoritaire, nettoyage des tags, archive).
- CI : tests unitaires Python 3.10 → 3.14 + job d'intégration FFmpeg.
- Documentation et CHANGELOG.

## 1.2.3

- Compatibilité Python 3.10 : fallback `tomli` pour la lecture TOML.
- CI GitHub Actions verte de Python 3.10 à 3.14.

## 1.2.2

- Correction du crash de la TUI (`run_action` entrait en collision avec Textual).
- Index SQLite rafraîchi après déplacement/suppression des ZIP.
- Archivage et vérification utilisables sans FFmpeg.
- Installateur moins sensible au cache de l'API GitHub.

## 1.2.1

- Correction du crash des raccourcis de la TUI.

## 1.2.0

- Interface texte Textual (`music-forge --ui`).
- Index SQLite : `--scan-library`, `--list-albums`, `--status`, `--deep`.
- Import non-ZIP : dossiers, multi-albums, fichiers isolés regroupés par album.
- Fallback Artiste/Album depuis l'arborescence.
- Pochette majoritaire extraite des fichiers audio (`--cover-policy`).

## 1.1.0

- Liste de tags à conserver configurable dans `[tags] keep`.
- Suppression des tags inutiles après conversion et copie.
- Pochettes et paroles conservées.

## 1.0.5

- Import initial de Navidrome Music Forge.
