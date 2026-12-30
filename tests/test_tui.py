from __future__ import annotations

import asyncio
from pathlib import Path

from textual.widgets import Checkbox, Input, Select, TabbedContent

import music_forge.tui.app as tui_app
from music_forge import cli
from music_forge.library import db as library_db
from music_forge.remote import RemoteInventory
from music_forge.tui.app import ConfirmScreen, MusicForgeApp


def _setup_app_dir(tmp_path: Path) -> None:
    for name in ("music", "archive", "input", "bin"):
        (tmp_path / name).mkdir()
    for name in ("ffmpeg", "ffprobe"):
        script = tmp_path / "bin" / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(0o755)
    config = tmp_path / "config"
    config.mkdir()
    (config / "settings.toml").write_text(
        "\n".join(
            [
                "version = 1",
                "",
                "[paths]",
                f'input_dir = "{tmp_path / "input"}"',
                f'music_dir = "{tmp_path / "music"}"',
                f'archive_dir = "{tmp_path / "archive"}"',
                "",
            ]
        ),
        encoding="utf-8",
    )


def test_tui_mounts_without_config(tmp_path: Path) -> None:
    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#dashboard-text") is not None
            assert app.query_one("#albums-table") is not None
            assert app.query_one("#remote-table") is not None
            assert app.query_one("#transfers-table") is not None

    asyncio.run(run())


def test_tui_key_bindings_with_config(tmp_path: Path, monkeypatch) -> None:
    _setup_app_dir(tmp_path)
    monkeypatch.setenv("MUSIC_FORGE_APP_DIR", str(tmp_path))

    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()

            await pilot.press("a")
            for _ in range(20):
                await pilot.pause(0.05)
                if isinstance(app.screen, ConfirmScreen):
                    break
            assert isinstance(app.screen, ConfirmScreen)
            await pilot.press("n")
            await pilot.pause()
            assert not isinstance(app.screen, ConfirmScreen)

            await pilot.press("r")
            await pilot.pause(0.4)
            assert any("Scan" in line for line in app._log_history)

            await pilot.press("i")
            for _ in range(40):
                await pilot.pause(0.1)
                if any("Terminé (code 0)" in line for line in app._log_history):
                    break
            assert any("Terminé (code 0)" in line for line in app._log_history)

    asyncio.run(run())


def test_tui_remote_scan_updates_table(tmp_path: Path, monkeypatch) -> None:
    _setup_app_dir(tmp_path)
    config = tmp_path / "config" / "settings.toml"
    config.write_text(
        config.read_text(encoding="utf-8")
        + "\n[remote]\nenabled = true\nhost = \"monserveur\"\nuser = \"sync\"\n"
        + "port = 2222\npath = \"/music\"\nscan_mode = \"none\"\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("MUSIC_FORGE_APP_DIR", str(tmp_path))
    monkeypatch.setattr(
        tui_app,
        "run_remote_scan",
        lambda remote: RemoteInventory(albums=["Artiste/Album"], archives=[]),
    )

    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.action_remote_refresh()
            for _ in range(30):
                await pilot.pause(0.1)
                if app.query_one("#remote-table").row_count == 1:
                    break
            assert app.query_one("#remote-table").row_count == 1

    asyncio.run(run())


def test_tui_remote_delete_needs_double_confirmation(tmp_path: Path, monkeypatch) -> None:
    _setup_app_dir(tmp_path)
    config = tmp_path / "config" / "settings.toml"
    config.write_text(
        config.read_text(encoding="utf-8")
        + "\n[remote]\nenabled = true\nhost = \"monserveur\"\nuser = \"sync\"\n"
        + "port = 2222\npath = \"/music\"\nscan_mode = \"none\"\n",
        encoding="utf-8",
    )
    database = library_db.db_path(tmp_path)
    library_db.scan(
        tmp_path / "music",
        tmp_path / "archive",
        tmp_path / "input",
        database,
    )
    library_db.update_remote_scan(database, ["Artiste/Album"])
    monkeypatch.setenv("MUSIC_FORGE_APP_DIR", str(tmp_path))

    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one(TabbedContent).active = "remote"
            await pilot.pause()
            calls = []

            def fake_start(*args, **kwargs):
                calls.append((args, kwargs))

            monkeypatch.setattr(app, "_start_action", fake_start)
            app.action_delete_remote()
            assert calls
            assert calls[0][1]["confirm_count"] == 2

    asyncio.run(run())


def test_tui_saves_nfs_configuration(tmp_path: Path) -> None:
    _setup_app_dir(tmp_path)

    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            app.query_one("#cfg-remote-enabled", Checkbox).value = True
            app.query_one("#cfg-remote-mode", Select).value = "ssh"
            app.query_one("#cfg-remote-host", Input).value = "192.168.1.50"
            app.query_one("#cfg-remote-user", Input).value = "pi"
            app.query_one("#cfg-remote-port", Input).value = "22"
            app.query_one("#cfg-remote-key", Input).value = "~/.ssh/music-forge-pi"
            app.query_one("#cfg-remote-path", Input).value = "/srv/music/Music"
            app.query_one("#cfg-remote-archive", Input).value = "/srv/music/Archive"
            app.query_one("#cfg-navidrome-url", Input).value = "http://pi:4533"
            app.query_one("#cfg-navidrome-user", Input).value = "admin"
            app.query_one("#cfg-navidrome-password", Input).value = "secret"
            app.save_config()
            await pilot.pause()

    asyncio.run(run())
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.remote is not None
    assert settings.remote.mode == "ssh"
    assert settings.remote.host == "192.168.1.50"
    assert settings.remote.user == "pi"
    assert settings.remote.path == "/srv/music/Music"
    assert settings.navidrome is not None
    password_file = Path(settings.navidrome.password_file or "")
    assert password_file.is_file()
    assert password_file.read_text(encoding="utf-8") == "secret"
