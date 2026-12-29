# Third-party licenses

Music Forge is distributed under the **GNU General Public License v3.0 or later**
(see `LICENSE`).

This file lists the main third-party components involved in building or running
the project. It is an inventory, not a replacement for the full license texts.

## Runtime dependencies

| Component | Role | License | Project |
| --- | --- | --- | --- |
| Mutagen | Reading and writing audio metadata/tags | GPL-2.0-or-later | https://mutagen.readthedocs.io/ |
| tomli | TOML parsing fallback on Python 3.10 | MIT | https://github.com/hukkin/tomli |
| Python (3.10+) | Language runtime | PSF-2.0 | https://www.python.org/ |
| Tcl/Tk (via tkinter) | Optional folder picker | BSD-style | https://www.tcl.tk/ |
| Textual | Terminal UI (`--ui`) | MIT | https://textual.textualize.io/ |
| Rich | Terminal rendering (Textual dependency) | MIT | https://rich.readthedocs.io/ |
| SQLite | Local library index | Public domain | https://sqlite.org/ |

## External tools (not bundled)

Music Forge calls `ffmpeg` and `ffprobe` as external programs. They are **not
included in this repository** and must be installed by the user (or provided by
the release package explicitly).

| Component | Role | License | Project |
| --- | --- | --- | --- |
| FFmpeg / ffprobe | Audio analysis and conversion | Depends on the build: LGPL-2.1-or-later by default, GPL-2.0-or-later or GPL-3.0-or-later with GPL components | https://ffmpeg.org/ |

If you redistribute an FFmpeg build, you must comply with the license of that
specific build (including source availability and license texts). Builds with
`--enable-gpl` and GPL codecs (x264, x265, xvid, etc.) are GPL; adding
`--enable-version3` makes them GPL-3.0-or-later.

## Build and development dependencies

| Component | Role | License | Project |
| --- | --- | --- | --- |
| PyInstaller | Standalone executable builds | GPL-2.0-or-later with a special exception allowing non-free outputs | https://pyinstaller.org/ |
| Hatchling | Python package build backend | MIT | https://hatch.pypa.io/ |
| pytest | Test runner | MIT | https://pytest.org/ |
| Ruff | Linter/formatter | MIT | https://docs.astral.sh/ruff/ |

## Container `music-sync` (optionnel)

Le conteneur fourni dans `docker/music-sync/` n'est pas embarqué dans
l'application. Il est construit à partir des composants Alpine suivants :

| Component | Role | License |
| --- | --- | --- |
| Alpine Linux | Base image | Licences libres selon paquets |
| OpenSSH | Serveur SSH | BSD |
| rsync | Transfert incrémental | GPL-3.0-or-later |
| curl | Appels API Navidrome | curl license |
| jq | Lecture des réponses JSON | MIT |
| netcat-openbsd | Healthcheck | BSD |

Le worker Docker et le service WebDAV optionnel utilisent en plus :

| Component | Role | License |
| --- | --- | --- |
| Python 3.13 (image Docker) | Runtime worker | PSF-2.0 |
| FFmpeg (paquet Debian) | Conversion/analyse | LGPL/GPL selon build |
| rclone | Serveur WebDAV pour le téléphone | MIT |

## Notes

- `mutagen` is imported directly by the application. As a GPL-2.0-or-later
  dependency, Music Forge is distributed under GPL-3.0-or-later to remain
  compatible with both Mutagen and GPLv3 FFmpeg builds.
- Generated PyInstaller bundles may include Python, Tcl/Tk, OpenSSL and other
  runtime libraries. Run `scripts/license_inventory.py` on a built bundle to
  list bundled shared libraries before publishing a release.
