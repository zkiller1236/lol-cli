"""`lol` entry point: `lol <command> [args]`, `lol tui`, `lol watch`."""
from __future__ import annotations

import asyncio
import sys

from rich.console import Console

from .api import champselect as cs
from .commands import Ctx, UsageError, dispatch
from .data.static import Static
from .lcu import LCU, ClientNotRunning, LCUError
from .lcu.events import EventStream

console = Console(highlight=False)


async def _run(argv: list[str]) -> int:
    lcu = LCU()
    ctx = Ctx(lcu, Static(lcu))
    try:
        out = await dispatch(ctx, argv)
        if out is not None:
            console.print(out, markup=False, soft_wrap=True) if isinstance(out, str) else console.print(out)
        return 0
    except (UsageError, ValueError) as e:
        console.print(f"[yellow]{e}[/]")
        return 2
    except ClientNotRunning as e:
        console.print(f"[red]{e}[/]")
        return 3
    except LCUError as e:
        console.print(f"[red]{e}[/]")
        return 1
    finally:
        await lcu.close()


async def _watch() -> None:
    """Print what's happening, ringing the terminal bell when something needs you.

    Notify-only: it never accepts, picks or queues anything by itself.
    """
    lcu = LCU()
    events = EventStream(lcu)
    state = {"phase": None, "turn": None, "ready": False}

    def say(msg: str, bell: bool = False) -> None:
        console.print(msg)
        if bell:
            sys.stdout.write("\a")
            sys.stdout.flush()

    async def on_phase(_t, _u, data):
        if data != state["phase"]:
            state["phase"] = data
            say(f"[cyan]phase:[/] {data}")

    async def on_search(_t, _u, data):
        rc = (data or {}).get("readyCheck") or {}
        pending = rc.get("state") == "InProgress" and rc.get("playerResponse") == "None"
        if pending and not state["ready"]:
            say("[bold yellow]MATCH FOUND[/] - run `lol accept` (or `lol decline`)", bell=True)
        state["ready"] = pending

    async def on_cs(etype, _u, data):
        if etype == "Delete" or not isinstance(data, dict):
            state["turn"] = None
            return
        mine = [a for a in cs.all_actions(data)
                if a.get("isInProgress") and a.get("actorCellId") == cs.my_cell(data)]
        key = mine[0]["id"] if mine else None
        if key and key != state["turn"]:
            say(f"[bold black on yellow] YOUR {mine[0]['type'].upper()} [/] "
                f"{int(cs.time_left(data))}s - `lol {mine[0]['type']} <champion>`", bell=True)
        state["turn"] = key

    async def on_invites(_t, _u, data):
        for inv in data or []:
            if inv.get("state") == "Pending":
                say(f"[magenta]party invite[/] from {inv.get('fromSummonerName') or inv.get('fromSummonerId')}"
                    " - `lol invites accept`", bell=True)

    async def on_status(up: bool):
        say("[green]connected to client[/]" if up else "[red]client disconnected - waiting...[/]")

    events.on("/lol-gameflow/v1/gameflow-phase", on_phase)
    events.on("/lol-matchmaking/v1/search", on_search)
    events.on("/lol-champ-select/v1/session", on_cs)
    events.on("/lol-lobby/v2/received-invitations", on_invites)
    events.on_status = on_status
    say("watching (Ctrl+C to stop)")
    try:
        await events.run()
    finally:
        await lcu.close()


def main() -> None:
    argv = sys.argv[1:]
    if argv and argv[0] == "tui":
        from .tui.app import run_tui
        run_tui()
        return
    if argv and argv[0] == "watch":
        try:
            asyncio.run(_watch())
        except KeyboardInterrupt:
            pass
        return
    if argv and argv[0] in ("-h", "--help"):
        argv = ["help"]
    sys.exit(asyncio.run(_run(argv)))


if __name__ == "__main__":
    main()
