# Music Forge Server — dossier autonome

Cette distribution est prévue pour un serveur Linux `x86_64` ou `arm64`, sans
Docker. Elle contient le même binaire que la version locale, mais avec une
configuration et une documentation orientées serveur.

## Prérequis

- `ffmpeg` et `ffprobe` dans le `PATH` ;
- un dossier `Inbox` accessible en écriture ;
- une bibliothèque musicale et un dossier d’archives ;
- `rclone` si vous voulez le dépôt WebDAV depuis le téléphone ;
- Navidrome accessible par HTTP pour le scan API.

## Configuration

Copier l’exemple :

```bash
cp config/settings.worker.example.toml config/settings.toml
```

Adapter :

```toml
[paths]
input_dir = "/srv/music/Inbox"
music_dir = "/srv/music/Music"
archive_dir = "/srv/music/Archive"

[navidrome]
url = "http://127.0.0.1:4533"
user = "admin"
password_file = "/etc/music-forge/navidrome_password"
```

Le mot de passe Navidrome doit être lisible uniquement par l’utilisateur du
service. Le compte doit être administrateur pour `startScan`.

## Lancement

```bash
./MusicForge --watch
```

Options utiles :

```bash
./MusicForge --watch-once
./MusicForge --watch-interval 60
./MusicForge --watch-stability 10
./MusicForge --doctor
```

Les fichiers traités sont déplacés dans `Inbox/Traites`, les erreurs dans
`Inbox/Traites/Erreurs`.

Le mode local reste disponible :

```bash
./MusicForge
./MusicForge --ui
```

## WebDAV téléphone

Avec `rclone` installé :

```bash
INBOX=/srv/music/Inbox \
WEBDAV_USER=music \
WEBDAV_PASS=mot-de-passe \
./scripts/start-webdav.sh
```

Accès téléphone : `http://IP_DU_SERVEUR:8080`.

## systemd

Exemple fourni : `systemd/music-forge.service.example`.

```bash
sudo cp systemd/music-forge.service.example /etc/systemd/system/music-forge.service
sudo systemctl daemon-reload
sudo systemctl enable --now music-forge
```

## Notes

- Le verrou `.music-forge.lock` est créé dans `music_dir` pendant un traitement.
- Ne lancez pas deux importateurs sur la même bibliothèque en même temps.
- Le dossier `Inbox` doit être stable avant traitement : le worker attend quelques
  secondes après le dernier changement.
