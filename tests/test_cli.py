from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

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


def _write_settings(tmp_path: Path, extra: str = "") -> None:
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
                extra,
            ]
        ),
        encoding="utf-8",
    )


def test_load_settings_default_keep_tags(tmp_path: Path) -> None:
    _write_settings(tmp_path)
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.keep_tags == cli.DEFAULT_KEEP_TAGS


def test_load_settings_custom_keep_tags(tmp_path: Path) -> None:
    _write_settings(tmp_path, '[tags]\nkeep = ["title", "comment"]')
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.keep_tags == ("title", "comment")


def test_save_settings_roundtrip_keep_tags(tmp_path: Path) -> None:
    settings = cli.Settings(
        tmp_path / "input",
        tmp_path / "music",
        tmp_path / "archive",
        keep_tags=("title", "comment"),
    )
    cli.save_settings(tmp_path, settings)
    loaded = cli.load_settings(tmp_path)
    assert loaded is not None
    assert loaded.keep_tags == ("title", "comment")


def test_group_audio_inputs_by_album(monkeypatch: pytest.MonkeyPatch) -> None:
    paths = [
        Path("/input/01 - A.flac"),
        Path("/input/02 - B.flac"),
        Path("/input/03 - C.flac"),
        Path("/input/04 - D.flac"),
    ]
    tracks = {
        paths[0]: SimpleNamespace(album="Album A", album_artist="Artiste", artist="Artiste"),
        paths[1]: SimpleNamespace(album="Album A", album_artist="Artiste", artist="Artiste"),
        paths[2]: SimpleNamespace(album="Album B", album_artist="Autre", artist="Autre"),
        paths[3]: SimpleNamespace(album="", album_artist="", artist=""),
    }
    monkeypatch.setattr(cli.engine, "read_track", lambda path: tracks[path])

    groups = cli.group_audio_inputs(paths)

    assert groups[0] == [paths[0], paths[1]]
    assert groups[1] == [paths[2]]
    assert groups[2] == [paths[3]]


def test_load_settings_remote(tmp_path: Path) -> None:
    _write_settings(
        tmp_path,
        '\n'.join(
            [
                "[remote]",
                "enabled = true",
                'host = "monserveur"',
                'user = "sync"',
                "port = 2222",
                'path = "/music"',
                'ssh_key = "~/.ssh/music-forge-sync"',
                "delete = false",
                'scan_mode = "container"',
            ]
        ),
    )
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.remote is not None
    assert settings.remote.host == "monserveur"
    assert settings.remote.user == "sync"
    assert settings.remote.port == 2222
    assert settings.remote.path == "/music"
    assert settings.remote.scan_mode == "container"


def test_save_settings_roundtrip_remote(tmp_path: Path) -> None:
    remote = cli.RemoteSettings(
        host="monserveur",
        user="sync",
        path="/music",
        port=2222,
        ssh_key="~/.ssh/music-forge-sync",
        delete=True,
        scan_mode="container",
    )
    settings = cli.Settings(
        tmp_path / "input",
        tmp_path / "music",
        tmp_path / "archive",
        remote=remote,
    )
    cli.save_settings(tmp_path, settings)
    loaded = cli.load_settings(tmp_path)
    assert loaded is not None
    assert loaded.remote == remote


def test_load_settings_navidrome(tmp_path: Path) -> None:
    _write_settings(
        tmp_path,
        '\n'.join(
            [
                "[navidrome]",
                'url = "http://navidrome:4533"',
                'user = "admin"',
                'password_file = "/run/secrets/navidrome_password"',
            ]
        ),
    )
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.navidrome is not None
    assert settings.navidrome.url == "http://navidrome:4533"
    assert settings.navidrome.user == "admin"
    assert settings.navidrome.password_file == "/run/secrets/navidrome_password"


def test_save_settings_roundtrip_navidrome(tmp_path: Path) -> None:
    nav = cli.NavidromeSettings(
        url="http://navidrome:4533",
        user="admin",
        password_file="/run/secrets/navidrome_password",
    )
    settings = cli.Settings(
        tmp_path / "input",
        tmp_path / "music",
        tmp_path / "archive",
        navidrome=nav,
    )
    cli.save_settings(tmp_path, settings)
    loaded = cli.load_settings(tmp_path)
    assert loaded is not None
    assert loaded.navidrome == nav


def test_settings_from_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("MUSIC_FORGE_INPUT_DIR", str(tmp_path / "input"))
    monkeypatch.setenv("MUSIC_FORGE_MUSIC_DIR", str(tmp_path / "music"))
    monkeypatch.setenv("MUSIC_FORGE_ARCHIVE_DIR", str(tmp_path / "archive"))
    monkeypatch.setenv("MUSIC_FORGE_NAVIDROME_URL", "http://pi:4533")
    monkeypatch.setenv("MUSIC_FORGE_NAVIDROME_USER", "admin")
    settings = cli.settings_from_env()
    assert settings is not None
    assert settings.input_dir == (tmp_path / "input").resolve()
    assert settings.navidrome is not None
    assert settings.navidrome.url == "http://pi:4533"


def test_load_settings_remote_ssh(tmp_path: Path) -> None:
    _write_settings(
        tmp_path,
        '\n'.join(
            [
                "[remote]",
                "enabled = true",
                'mode = "ssh"',
                'host = "192.168.1.50"',
                'user = "pi"',
                "port = 22",
                'path = "/srv/music/Music"',
                'archive_path = "/srv/music/Archive"',
                'ssh_key = "~/.ssh/music-forge-pi"',
                'scan_mode = "none"',
            ]
        ),
    )
    settings = cli.load_settings(tmp_path)
    assert settings is not None
    assert settings.remote is not None
    assert settings.remote.mode == "ssh"
    assert settings.remote.host == "192.168.1.50"
    assert settings.remote.path == "/srv/music/Music"
