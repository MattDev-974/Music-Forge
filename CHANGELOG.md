# Changelog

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
