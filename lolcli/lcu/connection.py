"""Locate the running League Client and talk to its local REST API."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import httpx

DEFAULT_INSTALL_DIRS = [
    r"E:\Riot Games\League of Legends",
    r"C:\Riot Games\League of Legends",
    r"D:\Riot Games\League of Legends",
]
RIOT_INSTALLS_JSON = Path(r"C:\ProgramData\Riot Games\RiotClientInstalls.json")

# Minimum gap between requests. Keeps us well clear of anything that could look
# like hammering the client.
MIN_REQUEST_GAP = 0.05


class ClientNotRunning(Exception):
    def __str__(self) -> str:
        return "League client is not running (start it with `lol launch`)."


class LCUError(Exception):
    def __init__(self, status: int, message: str, path: str = ""):
        super().__init__(f"{status} {message}")
        self.status = status
        self.message = message
        self.path = path

    def __str__(self) -> str:
        return f"LCU {self.status} on {self.path}: {self.message}"


@dataclass(frozen=True)
class Credentials:
    port: int
    password: str
    pid: int | None = None

    @property
    def base_url(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    @property
    def auth_header(self) -> str:
        token = base64.b64encode(f"riot:{self.password}".encode()).decode()
        return f"Basic {token}"


def install_dirs() -> list[Path]:
    dirs: list[Path] = []
    if env := os.environ.get("LOL_DIR"):
        dirs.append(Path(env))
    try:
        data = json.loads(RIOT_INSTALLS_JSON.read_text(encoding="utf-8"))
        for d in data.get("associated_client", {}):
            if "league" in d.lower():
                dirs.append(Path(d))
    except (OSError, ValueError):
        pass
    dirs += [Path(d) for d in DEFAULT_INSTALL_DIRS]
    seen, out = set(), []
    for d in dirs:
        key = str(d).lower().rstrip("\\/")
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _from_lockfile() -> Credentials | None:
    for d in install_dirs():
        lock = d / "lockfile"
        try:
            # lockfile: name:pid:port:password:protocol
            parts = lock.read_text(encoding="utf-8").strip().split(":")
        except OSError:
            continue
        if len(parts) >= 5:
            return Credentials(port=int(parts[2]), password=parts[3], pid=int(parts[1]))
    return None


def _from_process() -> Credentials | None:
    """Fallback: read --app-port / --remoting-auth-token from LeagueClientUx's command line."""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\").CommandLine"],
            capture_output=True, text=True, timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    port = re.search(r"--app-port=(\d+)", out)
    token = re.search(r"--remoting-auth-token=([\w-]+)", out)
    if port and token:
        return Credentials(port=int(port.group(1)), password=token.group(1))
    return None


def find_credentials() -> Credentials:
    creds = _from_lockfile() or _from_process()
    if not creds:
        raise ClientNotRunning()
    return creds


class LCU:
    """Async client for the League Client Update (LCU) API."""

    def __init__(self) -> None:
        self.creds: Credentials | None = None
        self._http: httpx.AsyncClient | None = None
        self._lock = asyncio.Lock()
        self._last = 0.0

    async def connect(self) -> Credentials:
        creds = find_credentials()
        if creds != self.creds or self._http is None:
            if self._http:
                await self._http.aclose()
            self.creds = creds
            self._http = httpx.AsyncClient(
                base_url=creds.base_url,
                headers={"Authorization": creds.auth_header, "Accept": "application/json"},
                verify=False,  # self-signed Riot cert on 127.0.0.1
                timeout=15,
            )
        return creds

    async def close(self) -> None:
        if self._http:
            await self._http.aclose()
            self._http = None

    async def request(self, method: str, path: str, *, json_body=None, params=None,
                      raw_body: str | None = None, allow_404: bool = False):
        if self._http is None:
            await self.connect()
        for attempt in (1, 2):
            async with self._lock:
                gap = MIN_REQUEST_GAP - (time.monotonic() - self._last)
                if gap > 0:
                    await asyncio.sleep(gap)
                self._last = time.monotonic()
            try:
                kwargs = {"params": params}
                if raw_body is not None:
                    kwargs["content"] = raw_body
                    kwargs["headers"] = {"Content-Type": "application/json"}
                elif json_body is not None:
                    kwargs["json"] = json_body
                resp = await self._http.request(method, path, **kwargs)
                break
            except (httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadError):
                if attempt == 2:
                    raise ClientNotRunning()
                # Client may have restarted on a new port: re-read credentials once.
                self.creds = None
                await self.connect()
        if resp.status_code == 404 and allow_404:
            return None
        if resp.status_code >= 400:
            try:
                body = resp.json()
                msg = body.get("message") or body.get("errorCode") or resp.text
            except ValueError:
                msg = resp.text
            raise LCUError(resp.status_code, str(msg), path)
        if not resp.content:
            return None
        try:
            return resp.json()
        except ValueError:
            return resp.text

    async def get(self, path, **kw):
        return await self.request("GET", path, **kw)

    async def post(self, path, body=None, **kw):
        return await self.request("POST", path, json_body=body, **kw)

    async def put(self, path, body=None, **kw):
        return await self.request("PUT", path, json_body=body, **kw)

    async def patch(self, path, body=None, **kw):
        return await self.request("PATCH", path, json_body=body, **kw)

    async def delete(self, path, **kw):
        return await self.request("DELETE", path, **kw)
