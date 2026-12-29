# -*- coding: utf-8 -*-
"""Verrou simple et atomique pour un seul importateur à la fois."""

from __future__ import annotations

import json
import os
import shutil
import socket
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


def _owner() -> dict[str, object]:
    return {
        "host": socket.gethostname(),
        "pid": os.getpid(),
        "time": time.time(),
    }


def _acquire(lock_dir: Path) -> bool:
    try:
        lock_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        return False
    try:
        (lock_dir / "owner.json").write_text(
            json.dumps(_owner(), ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass
    return True


@contextmanager
def library_lock(
    root: Path,
    name: str = ".music-forge.lock",
    stale_seconds: int = 6 * 3600,
) -> Iterator[bool]:
    lock_dir = root / name
    acquired = _acquire(lock_dir)
    if not acquired:
        try:
            age = time.time() - lock_dir.stat().st_mtime
        except OSError:
            age = 0.0
        if age > stale_seconds:
            shutil.rmtree(lock_dir, ignore_errors=True)
            acquired = _acquire(lock_dir)
    if not acquired:
        yield False
        return
    try:
        yield True
    finally:
        shutil.rmtree(lock_dir, ignore_errors=True)


def lock_owner(root: Path, name: str = ".music-forge.lock") -> dict[str, object] | None:
    try:
        return json.loads((root / name / "owner.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
