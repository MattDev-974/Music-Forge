# Navidrome Music Forge

**Navidrome Music Forge** transforme automatiquement des ZIP musicaux bruts en :

1. une bibliothèque décompressée et rangée pour Navidrome ;
2. des archives ZIP propres.

L'application est **standalone** : Python, mutagen, ffmpeg et ffprobe sont
embarqués dans ce dossier. Aucun paquet Python n'est à installer.

## Lancement

Ouvrez un terminal dans ce dossier et lancez :

```bash
./NavidromeMusicForge
```

C'est le seul lanceur à utiliser. Les scripts internes (`app/`) ne doivent pas
être lancés directement.

## Premier lancement

Au premier lancement, trois dossiers sont demandés avec le sélecteur du système :

1. dossier contenant les ZIP d'entrée ;
2. bibliothèque musicale pour Navidrome ;
3. dossier des archives ZIP propres.

Les choix sont enregistrés dans :

```text
config/settings.toml
```

Le traitement démarre immédiatement après confirmation. Les lancements suivants
réutilisent la configuration sans reposer de questions.

## Commandes

```bash
./NavidromeMusicForge                    # traitement normal
./NavidromeMusicForge --dry-run          # simulation, aucune modification
./NavidromeMusicForge --configure        # modifier les trois dossiers
./NavidromeMusicForge --show-config      # afficher la configuration
./NavidromeMusicForge --keep-input       # conserver sans demander quoi faire
./NavidromeMusicForge --delete-input     # supprimer après réussite, sans demander
./NavidromeMusicForge --quarantine-errors
./NavidromeMusicForge --rebuild-archives
./NavidromeMusicForge --verify-archives
./NavidromeMusicForge --help
```

Après un traitement réussi, le programme demande **à la fin** ce qu'il faut
faire des ZIP d'entrée :

```text
[1] Déplacer vers Input/Traites (recommandé)
[2] Supprimer définitivement
[3] Laisser et marquer comme déjà traités
[4] Laisser sans marquer
```

Le choix par défaut est le déplacement vers `Traites/`, ce qui évite toute
suppression tout en retirant les ZIP de la file d'entrée. Le dossier
`Traites/` est ignoré aux lancements suivants.

Le choix `[3]` conserve les ZIP dans `Input/` et les inscrit dans :

```text
config/processed_zips.tsv
```

Un ZIP marqué n'est plus retraité tant que son nom, sa taille et sa date de
modification n'ont pas changé.

En cas d'échec, le ZIP d'entrée n'est jamais déplacé ni supprimé.

## Organisation produite

```text
<music_dir>/<Album Artist>/<Album>/<NN - Titre>.<ext>
<music_dir>/<Album Artist>/<Album>/CD1/...
<archive_dir>/<Album Artist> - <Album>.zip
```

Le ZIP propre contient un dossier racine au nom de l'album et utilise la
compression `Stored` (les fichiers audio sont déjà compressés).

Les archives sont regroupées à la racine de `Archive/` sous la forme
`<nom du dossier artiste> - <nom du dossier album>.zip`, sans sous-dossier
par artiste. Le nom d'artiste utilisé est celui du dossier existant dans
la bibliothèque.

## Formats

- FLAC, Opus, Ogg/Vorbis, MP3, AAC/M4A : copiés sans réencodage ;
- ALAC : copié par défaut, converti en FLAC avec `--alac-to-flac` ;
- WAV/AIFF : convertis en FLAC sans changement de fréquence ;
- APE/WavPack/TTA : convertis en FLAC ;
- WMA/MPC/DSD/MKA : refusés par défaut ;
- conversion lossy → FLAC uniquement avec `--convert-lossy-to-flac`.

Les tags principaux, pochettes, PDF et `.lrc` sont conservés et normalisés.
Les albums multi-disques utilisent `CD1`, `CD2`, etc.

## Dossiers internes

Tout reste dans le dossier de l'application :

```text
config/settings.toml     configuration
temp/                   traitements temporaires
logs/                   rapports
quarantine/             ZIP en erreur (input/, reports/, recovery/)
bin/ffmpeg, bin/ffprobe binaires embarqués
lib/                    bibliothèques nécessaires à ffmpeg
```

Le dossier peut être déplacé ou copié ; les chemins de musique configurés
restent externes.

## Notes

- Les anciens noms/Unicode NFD déjà présents dans la bibliothèque sont reconnus.
- Aucune collision n'écrase un fichier existant.
- Les rapports détaillés sont dans `logs/`.
- En cas de problème avec ffmpeg, vérifier `bin/ffmpeg` et `bin/ffprobe`.
