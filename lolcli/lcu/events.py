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
        self._handlers: list[tuple[str, Handler]] = []
        self.on_status: Callable[[bool], Awaitable[None] | None] | None = None
        self.connected = False

    def on(self, uri_prefix: str, handler: Handler) -> None:
        self._handlers.append((uri_prefix, handler))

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
                        for prefix, handler in self._handlers:
                            if uri.startswith(prefix):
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
