from __future__ import annotations

import time
from pathlib import Path

from music_forge import cli, watch
from music_forge.lock import library_lock
from music_forge.navidrome import NavidromeSettings


def _settings(tmp_path: Path) -> cli.Settings:
    for name in ("input", "music", "archive"):
        (tmp_path / name).mkdir(exist_ok=True)
    return cli.Settings(tmp_path / "input", tmp_path / "music", tmp_path / "archive")


def test_mailbox_signature_and_move(tmp_path: Path) -> None:
    entry = tmp_path / "input" / "album.zip"
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b"PK")
    first = watch.mailbox_signature(entry)
    entry.write_bytes(b"PK123")
    second = watch.mailbox_signature(entry)
    assert first != second

    moved = watch.move_to_traites(entry, tmp_path / "input")
    assert moved is not None
    assert moved.parent.name == "Traites"
    assert not entry.exists()

    second_entry = tmp_path / "input" / "album.zip"
    second_entry.write_bytes(b"PK")
    moved2 = watch.move_to_traites(second_entry, tmp_path / "input")
    assert moved2 is not None
    assert moved2 != moved


def test_stability_requires_two_polls(tmp_path: Path) -> None:
    entry = tmp_path / "input" / "album.zip"
    entry.parent.mkdir(parents=True)
    entry.write_bytes(b"PK")
    pending: dict[Path, tuple[tuple[int, int, int], float]] = {}
    entries = [("zip", entry)]
    assert watch._stable(entries, pending, stability=0.0) == []
    time.sleep(0.01)
    assert watch._stable(entries, pending, stability=0.0) == entries


def test_lock_acquire_release_and_stale(tmp_path: Path) -> None:
    with library_lock(tmp_path, ".test.lock") as acquired:
        assert acquired is True
        assert (tmp_path / ".test.lock").is_dir()
        with library_lock(tmp_path, ".test.lock") as second:
            assert second is False
    assert not (tmp_path / ".test.lock").exists()

    stale = tmp_path / ".test.lock"
    stale.mkdir()
    old = time.time() - 1000
    import os

    os.utime(stale, (old, old))
    with library_lock(tmp_path, ".test.lock", stale_seconds=10) as acquired:
        assert acquired is True


def test_watch_once_empty_inbox(tmp_path: Path, monkeypatch) -> None:
    settings = _settings(tmp_path)
    monkeypatch.setattr(cli, "ensure_tools", lambda app_dir: {})
    assert watch.watch_loop(settings, tmp_path, once=True, stability=0) == 0


def test_navidrome_password(tmp_path: Path, monkeypatch) -> None:
    secret = tmp_path / "password.txt"
    secret.write_text("secret\n", encoding="utf-8")
    settings = NavidromeSettings(url="http://navidrome:4533", user="admin", password_file=str(secret))
    assert settings.password() == "secret"
    monkeypatch.setenv("NAVIDROME_PASSWORD", "env-secret")
    env_settings = NavidromeSettings(url="http://navidrome:4533", user="admin")
    assert env_settings.password() == "env-secret"
