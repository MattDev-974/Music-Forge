from __future__ import annotations

from pathlib import Path

from music_forge.remote import (
    RemoteSettings,
    delete_album_command,
    remote_scan_command,
    rsync_command,
    scan_command,
    ssh_base,
)


def make_remote(**kwargs) -> RemoteSettings:
    values = {
        "host": "monserveur",
        "user": "sync",
        "path": "/music",
        "port": 2222,
        "ssh_key": "~/.ssh/music-forge-sync",
    }
    values.update(kwargs)
    return RemoteSettings(**values)


def test_ssh_base_uses_key_and_port() -> None:
    command = ssh_base(make_remote())
    assert command[0] == "ssh"
    assert "-p" in command
    assert "2222" in command
    assert "-i" in command
    assert str(Path("~/.ssh/music-forge-sync").expanduser()) in command


def test_rsync_command() -> None:
    remote = make_remote()
    command = rsync_command(
        remote,
        Path("/local/music"),
        destination="sync@monserveur:/music/Artiste/Album/",
        dry_run=True,
        delete=True,
        bwlimit="10M",
    )
    assert command[0] == "rsync"
    assert "--dry-run" in command
    assert "--delete" in command
    assert "--bwlimit" in command
    assert "10M" in command
    assert command[-1] == "sync@monserveur:/music/Artiste/Album/"


def test_scan_commands() -> None:
    remote = make_remote()
    scan = scan_command(remote)
    assert scan is not None
    assert scan[-1] == "scan"
    assert scan_command(make_remote(scan_mode="none")) is None
    listing = remote_scan_command(remote)
    assert listing[-1].startswith("find /music")


def test_delete_album_command_is_safe() -> None:
    command = delete_album_command(make_remote(), "Artiste/Album")
    assert command[-1].startswith("delete-album ")
    encoded = command[-1].removeprefix("delete-album ")
    import base64

    assert base64.b64decode(encoded).decode() == "Artiste/Album"
