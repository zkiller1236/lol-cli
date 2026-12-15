"""Live LCU events over the client's WAMP WebSocket."""
from __future__ import annotations

import asyncio
import json
import ssl
from typing import Awaitable, Callable

import websockets

from .connection import LCU, ClientNotRunning

Handler = Callable[[str, str, object], Awaitable[None] | None]


class EventStream:
    """Subscribes to OnJsonApiEvent and dispatches events by URI prefix.

    handler(event_type, uri, data): event_type is Create / Update / Delete.
    """

    def __init__(self, lcu: LCU):
        self.lcu = lcu
        self._handlers: list[tuple[str, bool, Handler]] = []
        self.on_status: Callable[[bool], Awaitable[None] | None] | None = None
        self.connected = False

    def on(self, uri: str, handler: Handler, prefix: bool = False) -> None:
        """Subscribe to one exact URI (or, with prefix=True, everything under it).

        Exact by default: "/lol-lobby/v2/lobby" must not also catch
        "/lol-lobby/v2/lobby/custom/available-bots".
        """
        self._handlers.append((uri, prefix, handler))

    async def _emit_status(self, up: bool) -> None:
        self.connected = up
        if self.on_status:
            r = self.on_status(up)
            if asyncio.iscoroutine(r):
                await r

    async def run(self) -> None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        while True:
            try:
                self.lcu.creds = None
                creds = await self.lcu.connect()
                async with websockets.connect(
                    f"wss://127.0.0.1:{creds.port}",
                    ssl=ctx,
                    additional_headers={"Authorization": creds.auth_header},
                    max_size=None,
                    ping_interval=None,
                ) as ws:
                    await ws.send(json.dumps([5, "OnJsonApiEvent"]))
                    await self._emit_status(True)
                    async for raw in ws:
                        if not raw:
                            continue
                        try:
                            msg = json.loads(raw)
                        except ValueError:
                            continue
                        if not (isinstance(msg, list) and len(msg) == 3 and msg[0] == 8):
                            continue
                        ev = msg[2]
                        uri = ev.get("uri", "")
                        for want, is_prefix, handler in self._handlers:
                            if uri == want or (is_prefix and uri.startswith(want)):
                                try:
                                    r = handler(ev.get("eventType", ""), uri, ev.get("data"))
                                    if asyncio.iscoroutine(r):
                                        await r
                                except Exception:  # a bad handler must not kill the stream
                                    pass
            except (ClientNotRunning, OSError, websockets.WebSocketException):
                pass
            if self.connected:
                await self._emit_status(False)
            await asyncio.sleep(3)
