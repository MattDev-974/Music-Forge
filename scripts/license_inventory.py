#!/usr/bin/env python3
"""Liste les bibliothèques partagées présentes dans un bundle PyInstaller."""

from __future__ import annotations

import argparse
from pathlib import Path

LIBRARY_SUFFIXES = (".so", ".dylib", ".dll")


def is_shared_library(path: Path) -> bool:
    return path.suffix in LIBRARY_SUFFIXES or ".so." in path.name


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", nargs="?", default="dist/MusicForge", type=Path)
    args = parser.parse_args()

    bundle = args.bundle
    if not bundle.is_dir():
        print(f"Bundle introuvable : {bundle}")
        return 1

    libraries = sorted(path for path in bundle.rglob("*") if path.is_file() and is_shared_library(path))
    print(f"{len(libraries)} bibliothèque(s) partagée(s) dans {bundle} :")
    for path in libraries:
        print(f"  {path.relative_to(bundle)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
