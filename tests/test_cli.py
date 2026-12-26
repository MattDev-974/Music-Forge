from __future__ import annotations

from pathlib import Path

import pytest

from music_forge import cli


def test_version_exits_successfully(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0
    assert "MusicForge" in capsys.readouterr().out


def test_show_config_uses_app_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "settings.toml").write_text(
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
    monkeypatch.setenv("MUSIC_FORGE_APP_DIR", str(tmp_path))

    assert cli.main(["--show-config"]) == 0
    output = capsys.readouterr().out
    assert str(tmp_path / "music") in output
    assert str(tmp_path / "archive") in output
