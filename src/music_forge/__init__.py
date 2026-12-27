# -*- coding: utf-8 -*-
"""Music Forge — transforme des ZIP musicaux en bibliothèque rangée."""

from pathlib import Path

__version__ = "1.3.0"


def default_work_dir() -> Path:
    """Racine de travail : dépôt source si présent, sinon répertoire courant."""
    candidate = Path(__file__).resolve().parents[2]
    if (candidate / "pyproject.toml").is_file():
        return candidate
    return Path.cwd()
