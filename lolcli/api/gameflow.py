"""Client lifecycle: phase, summoner, launching, hiding the UI."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from ..lcu import LCU
from ..lcu.connection import RIOT_INSTALLS_JSON

DEFAULT_RIOT_CLIENT = r"C:\Riot Games\Riot Client\RiotClientServices.exe"


async def phase(lcu: LCU) -> str:
    return await lcu.get("/lol-gameflow/v1/gameflow-phase")


async def session(lcu: LCU) -> dict:
    return await lcu.get("/lol-gameflow/v1/session", allow_404=True) or {}


async def game_mode(lcu: LCU) -> str | None:
    s = await session(lcu)
    return (s.get("gameData", {}).get("queue", {}) or {}).get("gameMode") or s.get("map", {}).get("gameMode")


async def map_id(lcu: LCU) -> int:
    """Map of the lobby / champ select / game you're in. Idle -> Summoner's Rift
    (the gameflow session keeps the *last* game's map, e.g. ARAM, after it ends)."""
    s = await session(lcu) or {}
    if s.get("phase") in (None, "None", "EndOfGame", "PreEndOfGame", "WaitingForStats", "TerminatedInError"):
        return 11
    return (s.get("gameData", {}).get("queue", {}) or {}).get("mapId") or s.get("map", {}).get("id") or 11


async def me(lcu: LCU) -> dict:
    return await lcu.get("/lol-summoner/v1/current-summoner")


async def reconnect(lcu: LCU) -> None:
    await lcu.post("/lol-gameflow/v1/reconnect")


async def play_again(lcu: LCU) -> None:
    await lcu.post("/lol-lobby/v2/play-again")


# The client backend keeps running without its Chromium UI; these endpoints
# kill and relaunch only the UI process ("headless" mode).
async def ux_running(lcu: LCU) -> bool:
    """Is the client window (LeagueClientUx.exe) actually running? /riotclient/ux-state can
    say "Quit" while the window is open (e.g. after the Riot Client relaunches League)."""
    import asyncio
    import subprocess
    try:
        proc = await asyncio.create_subprocess_exec(
            "tasklist", "/FI", "IMAGENAME eq LeagueClientUx.exe", "/NH",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        out, _ = await proc.communicate()
        return b"LeagueClientUx.exe" in out
    except OSError:
        return await lcu.get("/riotclient/ux-state", allow_404=True) not in (None, "Quit")


async def hide_ux(lcu: LCU) -> None:
    await lcu.post("/riotclient/kill-ux")


async def show_ux(lcu: LCU) -> None:
    await lcu.post("/riotclient/launch-ux")


def riot_client_path() -> str:
    try:
        data = json.loads(RIOT_INSTALLS_JSON.read_text(encoding="utf-8"))
        for key in ("rc_live", "rc_default"):
            if data.get(key) and Path(data[key]).exists():
                return data[key]
    except (OSError, ValueError):
        pass
    return DEFAULT_RIOT_CLIENT


def launch() -> str:
    """Start League through the Riot Client (which handles login itself)."""
    exe = riot_client_path()
    subprocess.Popen(
        [exe, "--launch-product=league_of_legends", "--launch-patchline=live"],
        creationflags=getattr(subprocess, "DETACHED_PROCESS", 0),
        close_fds=True,
    )
    return exe
