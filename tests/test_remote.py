from __future__ import annotations

from pathlib import Path

from music_forge.remote import (
    RemoteInventory,
    RemoteSettings,
    delete_album_command,
    remote_archive_scan_command,
    remote_scan_command,
    rsync_pull,
    rsync_push,
    scan_command,
    ssh_base,
)


def make_remote(**kwargs) -> RemoteSettings:
    values = {
        "host": "monserveur",
        "user": "sync",
        "path": "/music",
        "archive_path": "/archive",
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


def test_rsync_push_and_pull(tmp_path: Path) -> None:
    remote = make_remote()
    local_album = tmp_path / "music" / "Artiste" / "Album"
    local_album.mkdir(parents=True)
    push = rsync_push(
        remote,
        local_album,
        "/music/Artiste/Album",
        dry_run=True,
        delete=True,
        bwlimit="10M",
    )
    assert push[0] == "rsync"
    assert "--dry-run" in push
    assert "--delete" in push
    assert "--bwlimit" in push
    assert "10M" in push
    assert push[-1] == "sync@monserveur:/music/Artiste/Album/"

    pull = rsync_pull(remote, "/music/Artiste/Album", local_album)
    assert pull[-2] == "sync@monserveur:/music/Artiste/Album/"
    assert pull[-1].endswith("/music/Artiste/Album/")


def test_scan_commands() -> None:
    remote = make_remote()
    scan = scan_command(remote)
    assert scan is not None
    assert scan[-1] == "scan"
    assert scan_command(make_remote(scan_mode="none")) is None
    listing = remote_scan_command(remote)
    assert listing[-1].startswith("find /music")
    archive_listing = remote_archive_scan_command(remote)
    assert archive_listing[-1].startswith("find /archive")


def test_inventory_dataclass() -> None:
    inventory = RemoteInventory(albums=["Artiste/Album"], archives=["Artiste - Album.zip"])
    assert inventory.albums == ["Artiste/Album"]
    assert inventory.archives == ["Artiste - Album.zip"]


def test_delete_album_command_is_safe() -> None:
    command = delete_album_command(make_remote(), "Artiste/Album")
    assert command[-1].startswith("delete-album ")
    encoded = command[-1].removeprefix("delete-album ")
    import base64

    assert base64.b64decode(encoded).decode() == "Artiste/Album"


def test_sync_bidirectional_pushes_and_pulls(tmp_path: Path, monkeypatch) -> None:
    import music_forge.remote as remote_mod
    from music_forge.library import db as library_db

    music = tmp_path / "music"
    archive = tmp_path / "archive"
    inputs = tmp_path / "input"
    for directory in (music, archive, inputs):
        directory.mkdir()
    local_album = music / "Artiste" / "LocalAlbum"
    local_album.mkdir(parents=True)
    (local_album / "01 - Local.flac").write_bytes(b"")
    (archive / "LocalAlbum.zip").write_bytes(b"zip")
    database = tmp_path / "library.db"
    library_db.scan(music, archive, inputs, database)

    remote = make_remote(scan_mode="none")
    inventory = RemoteInventory(
        albums=["Artiste/RemoteAlbum"],
        archives=["RemoteAlbum.zip"],
    )
    calls: list[list[str]] = []

    def fake_run(command: list[str], dry_run: bool = False) -> int:
        calls.append(command)
        return 0

    monkeypatch.setattr(remote_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(remote_mod, "_run", fake_run)
    monkeypatch.setattr(remote_mod, "rsync_differs", lambda *args, **kwargs: False)

    code = remote_mod.sync_bidirectional(
        music,
        archive,
        remote,
        inventory,
        database,
        mode="sync",
        conflict="skip",
        use_lock=False,
    )

    assert code == 0
    assert any("LocalAlbum" in " ".join(cmd) and cmd[0] == "rsync" for cmd in calls)
    assert any("RemoteAlbum" in " ".join(cmd) and cmd[0] == "rsync" for cmd in calls)
    assert any("LocalAlbum.zip" in " ".join(cmd) for cmd in calls)
    assert any("RemoteAlbum.zip" in " ".join(cmd) for cmd in calls)


def test_sync_conflict_skip_does_nothing(tmp_path: Path, monkeypatch) -> None:
    import music_forge.remote as remote_mod
    from music_forge.library import db as library_db

    music = tmp_path / "music"
    archive = tmp_path / "archive"
    inputs = tmp_path / "input"
    for directory in (music, archive, inputs):
        directory.mkdir()
    album = music / "Artiste" / "Album"
    album.mkdir(parents=True)
    (album / "01 - Titre.flac").write_bytes(b"")
    database = tmp_path / "library.db"
    library_db.scan(music, archive, inputs, database)
    remote = make_remote(scan_mode="none")
    inventory = RemoteInventory(albums=["Artiste/Album"], archives=[])
    calls: list[list[str]] = []

    monkeypatch.setattr(remote_mod.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(remote_mod, "_run", lambda command, dry_run=False: calls.append(command) or 0)
    monkeypatch.setattr(remote_mod, "rsync_differs", lambda *args, **kwargs: True)

    code = remote_mod.sync_bidirectional(
        music,
        archive,
        remote,
        inventory,
        database,
        mode="sync",
        conflict="skip",
        use_lock=False,
    )

    assert code == 0
    assert calls == []


def test_nfs_scan_lock_and_delete(tmp_path: Path) -> None:
    import music_forge.remote as remote_mod

    music = tmp_path / "pi" / "Music"
    archive = tmp_path / "pi" / "Archive"
    album = music / "Artiste" / "Album"
    album.mkdir(parents=True)
    archive.mkdir(parents=True)
    (archive / "Album.zip").write_bytes(b"zip")
    remote = RemoteSettings(mode="nfs", path=str(music), archive_path=str(archive))

    inventory = remote_mod.run_remote_scan(remote)
    assert inventory is not None
    assert inventory.albums == ["Artiste/Album"]
    assert inventory.archives == ["Album.zip"]

    with remote_mod.remote_lock(remote) as acquired:
        assert acquired is True
        assert (music / ".music-forge.lock").is_dir()
    assert not (music / ".music-forge.lock").exists()

    assert remote_mod.delete_album(remote, "Artiste/Album", assume_yes=True, use_lock=False) == 0
    assert not album.exists()


def test_ssh_mode_targets_host_paths(tmp_path: Path) -> None:
    remote = make_remote(
        mode="ssh",
        path="/srv/music/Music",
        archive_path="/srv/music/Archive",
        port=22,
    )
    local_album = tmp_path / "Album"
    local_album.mkdir()
    push = rsync_push(remote, local_album, "/srv/music/Music/Artiste/Album")
    assert push[-1] == "sync@monserveur:/srv/music/Music/Artiste/Album/"
    listing = remote_scan_command(remote)
    assert "/srv/music/Music" in listing[-1]
