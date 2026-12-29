# -*- coding: utf-8 -*-
"""Déclenchement du scan Navidrome via l'API Subsonic."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path


@dataclass
class NavidromeSettings:
    url: str
    user: str
    password_file: str | None = None
    client: str = "music-forge"

    def password(self) -> str | None:
        if self.password_file:
            try:
                return Path(self.password_file).expanduser().read_text(encoding="utf-8").rstrip("\n")
            except OSError:
                return None
        return os.environ.get("NAVIDROME_PASSWORD")


def _request(settings: NavidromeSettings, endpoint: str, timeout: int = 15) -> dict:
    password = settings.password()
    if not password:
        raise RuntimeError("mot de passe Navidrome introuvable")
    salt = secrets.token_hex(8)
    token = hashlib.md5((password + salt).encode("utf-8")).hexdigest()
    query = urllib.parse.urlencode(
        {
            "u": settings.user,
            "t": token,
            "s": salt,
            "v": "1.16.1",
            "c": settings.client,
            "f": "json",
        }
    )
    url = settings.url.rstrip("/") + f"/rest/{endpoint}?{query}"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def scan(settings: NavidromeSettings | None, timeout: int = 120) -> int:
    if settings is None:
        return 0
    try:
        response = _request(settings, "startScan")
        payload = response.get("subsonic-response", {})
        if payload.get("status") != "ok":
            print(f"[ERREUR] Navidrome : {payload.get('error', 'réponse invalide')}")
            return 1
        print("Scan Navidrome lancé.")
    except (RuntimeError, urllib.error.URLError, TimeoutError, ValueError) as exc:
        print(f"[ERREUR] Scan Navidrome impossible : {exc}")
        return 1

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(2)
        try:
            response = _request(settings, "getScanStatus")
            status = response.get("subsonic-response", {}).get("scanStatus", {})
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            print(f"[AVERTISSEMENT] Statut de scan illisible : {exc}")
            return 0
        if not status.get("scanning", False):
            print("Scan Navidrome terminé.")
            return 0
    print("[AVERTISSEMENT] Scan Navidrome toujours en cours après le délai.")
    return 0
