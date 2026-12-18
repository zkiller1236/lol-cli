"""The Riot Client's own local API (separate lockfile from League's)."""
from __future__ import annotations

import os
from pathlib import Path

import httpx

LOCKFILE = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Riot Games" / "Riot Client" / "Config" / "lockfile"


def _creds() -> tuple[int, str] | None:
    try:
        _name, _pid, port, password, _proto = LOCKFILE.read_text(encoding="utf-8").strip().split(":")
        return int(port), password
    except (OSError, ValueError):
        return None


def running() -> bool:
    return _creds() is not None


async def request(method: str, path: str, json_body=None):
    creds = _creds()
    if not creds:
        return None
    port, pw = creds
    async with httpx.AsyncClient(base_url=f"https://127.0.0.1:{port}", auth=("riot", pw),
                                 verify=False, timeout=10) as c:
        r = await c.request(method, path, json=json_body)
        r.raise_for_status()
        return r.json() if r.content else None


async def quit_client() -> bool:
    """Ask the Riot Client to quit. False if it isn't running / didn't answer."""
    try:
        await request("POST", "/riot-client-lifecycle/v1/quit")
        return True
    except (httpx.HTTPError, OSError):
        return False
