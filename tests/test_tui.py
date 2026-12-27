from __future__ import annotations

import asyncio
from pathlib import Path

from music_forge.tui.app import MusicForgeApp


def test_tui_mounts_without_config(tmp_path: Path) -> None:
    async def run() -> None:
        app = MusicForgeApp(app_dir=tmp_path, auto_scan=False)
        async with app.run_test() as pilot:
            await pilot.pause()
            assert app.query_one("#dashboard-text") is not None
            assert app.query_one("#albums-table") is not None

    asyncio.run(run())
