from __future__ import annotations

import asyncio
from pathlib import Path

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
