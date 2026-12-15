"""`lol tui`: a live view of the client plus a command bar.

The view follows the client's gameflow phase (home/lobby, queue, ready check,
champ select, in game). The command bar accepts every `lol` command.
Nothing here acts on its own; every action comes from a key or a command.
"""
from __future__ import annotations

import shlex


from rich.console import Group
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.suggester import Suggester
from textual.widgets import Footer, Input, RichLog, Static

from .. import render
from ..api import gameflow, lobby, social, store
from ..commands import ALIASES, REGISTRY, Ctx, UsageError, dispatch
from ..data.static import Static as GameData
from ..lcu import LCU, ClientNotRunning, LCUError
from ..lcu.events import EventStream


class TokenSuggester(Suggester):
    """Completes the last word: command names first, then champion/friend names."""

    def __init__(self, app: "LolApp"):
        super().__init__(use_cache=False, case_sensitive=True)
        self.lol = app

    async def get_suggestion(self, value: str) -> str | None:
        if not value or value.endswith(" "):
            return None
        head, _, tok = value.rpartition(" ")
        low = tok.lower()
        pool = (list(REGISTRY) + list(ALIASES)) if not head else self.lol.word_pool
        for cand in sorted(pool, key=len):
            if cand.lower().startswith(low) and cand.lower() != low:
                return (head + " " if head else "") + cand
        return None


class CommandInput(Input):
    BINDINGS = [Binding("up", "hist(-1)", show=False), Binding("down", "hist(1)", show=False)]

    def __init__(self, **kw):
        super().__init__(**kw)
        self.history: list[str] = []
        self.pos = 0

    def action_hist(self, step: int) -> None:
        if not self.history:
            return
        self.pos = max(0, min(len(self.history), self.pos + step))
        self.value = self.history[self.pos] if self.pos < len(self.history) else ""
        self.cursor_position = len(self.value)


class LolApp(App):
    TITLE = "lol-cli"
    CSS = """
    #top { height: 1; background: $boost; padding: 0 1; }
    #main { height: 1fr; }
    #viewbox { width: 3fr; border: round $primary; padding: 0 1; }
    #log { width: 2fr; border: round $secondary; }
    #cmd { dock: bottom; }
    """
    BINDINGS = [
        Binding("f1", "run('help')", "help"),
        Binding("f2", "run('accept')", "accept"),
        Binding("f3", "run('decline')", "decline"),
        Binding("f5", "toggle_queue", "find/cancel"),
        Binding("f6", "run('lock')", "lock in"),
        Binding("f7", "run('cs')", "champ select"),
        Binding("f8", "run('friends')", "friends"),
        Binding("f9", "toggle_ux", "client window"),
        Binding("ctrl+q", "quit", "quit"),
    ]

    def __init__(self):
        super().__init__()
        self.lcu = LCU()
        self.gd = GameData(self.lcu)
        self.ctx = Ctx(self.lcu, self.gd, in_tui=True)
        self.events = EventStream(self.lcu)
        self.phase = "?"
        self.connected = False
        self.me: dict = {}
        self.wallet: dict = {}
        self.lobby: dict | None = None
        self.search: dict | None = None
        self.session: dict | None = None
        self.friends: list[dict] = []
        self.invites: list[dict] = []
        self.word_pool: list[str] = []
        self.ux_hidden = False
        self._dirty = True

    def compose(self) -> ComposeResult:
        yield Static(id="top")
        with Horizontal(id="main"):
            with VerticalScroll(id="viewbox"):
                yield Static(id="view")
            yield RichLog(id="log", wrap=True, markup=False, highlight=False)
        yield CommandInput(id="cmd", placeholder="command (help, lobby draft, roles mid top, pick ahri, ...)  Tab/-> completes",
                           suggester=TokenSuggester(self))
        yield Footer()

    # ------------------------------------------------------------ lifecycle
    async def on_mount(self) -> None:
        self.events.on("/lol-gameflow/v1/gameflow-phase", self._ev_phase)
        self.events.on("/lol-lobby/v2/lobby", self._ev_lobby)
        self.events.on("/lol-matchmaking/v1/search", self._ev_search)
        self.events.on("/lol-champ-select/v1/session", self._ev_cs)
        self.events.on("/lol-lobby/v2/received-invitations", self._ev_invites)
        self.events.on("/lol-inventory/v1/wallet", self._ev_wallet)
        self.events.on_status = self._ev_status
        self.run_worker(self.events.run(), group="events", exit_on_error=False)
        self.set_interval(0.5, self._tick)
        self.set_interval(15, self._slow_refresh)
        self.query_one("#log", RichLog).write(Text("Type `help` for commands. F2 accepts a match - "
                                                   "nothing is ever accepted for you.", style="dim"))
        self.query_one("#cmd", Input).focus()
        self._render_top()

    async def on_unmount(self) -> None:
        await self.lcu.close()

    async def _ev_status(self, up: bool) -> None:
        self.connected = up
        if up:
            await self._full_refresh()
        else:
            self.phase = "client closed"
            self.log_line(Text("Client disconnected - waiting for it to come back...", style="red"))
        self._dirty = True

    async def _full_refresh(self) -> None:
        try:
            self.me = await gameflow.me(self.lcu)
            self.phase = await gameflow.phase(self.lcu)
            self.lobby = await lobby.get(self.lcu)
            self.search = await lobby.search_state(self.lcu)
            from ..api import champselect as cs
            self.session = await cs.session(self.lcu)
            await self._slow_refresh()
            champs = await self.gd.champions()
            self.word_pool = sorted({c["name"].replace(" ", "").replace("'", "").replace(".", "")
                                     for c in champs.values()})
        except (ClientNotRunning, LCUError):
            pass
        self._dirty = True

    async def _slow_refresh(self) -> None:
        if not self.connected:
            return
        try:
            self.wallet = await store.wallet(self.lcu)
            self.friends = await social.friends(self.lcu)
            self.invites = await social.received_invites(self.lcu)
            names = {(f.get("gameName") or "").replace(" ", "") for f in self.friends} - {""}
            champs = [w for w in self.word_pool if w not in names]
            self.word_pool = sorted(set(champs) | names)
        except (ClientNotRunning, LCUError):
            pass
        self._dirty = True

    # -------------------------------------------------------------- events
    async def _ev_phase(self, _t, _u, data):
        if data != self.phase:
            self.phase = data
            self.log_line(Text(f"phase -> {data}", style="cyan"))
            if data == "ReadyCheck":
                self.bell()
        self._dirty = True

    async def _ev_lobby(self, etype, _u, data):
        self.lobby = None if etype == "Delete" else data
        self._dirty = True

    async def _ev_search(self, etype, _u, data):
        self.search = None if etype == "Delete" else data
        self._dirty = True

    async def _ev_cs(self, etype, _u, data):
        from ..api import champselect as cs
        old = self.session
        self.session = None if etype == "Delete" else data
        if self.session:
            def my_turn(s):
                if not s:
                    return None
                return next((a["id"] for a in cs.all_actions(s)
                             if a.get("isInProgress") and a.get("actorCellId") == cs.my_cell(s)), None)
            now = my_turn(self.session)
            if now and now != my_turn(old):
                self.bell()
        self._dirty = True

    async def _ev_invites(self, _t, _u, data):
        new = [i for i in (data or []) if i.get("state") == "Pending"]
        if len(new) > len(self.invites):
            i = new[-1]
            self.log_line(Text(f"Party invite from {i.get('fromSummonerName') or i.get('fromSummonerId')}"
                               " - `invites accept`", style="magenta"))
            self.bell()
        self.invites = new
        self._dirty = True

    async def _ev_wallet(self, _t, _u, data):
        try:
            self.wallet = await store.wallet(self.lcu)
        except (ClientNotRunning, LCUError):
            pass
        self._dirty = True

    # ------------------------------------------------------------- render
    async def _tick(self) -> None:
        live = self.phase in ("ChampSelect", "Matchmaking", "ReadyCheck")
        if self._dirty or live:
            self._dirty = False
            self._render_top()
            await self._render_view()

    def _render_top(self) -> None:
        t = Text()
        if self.me:
            t.append(f"{self.me.get('gameName')}#{self.me.get('tagLine')}", style="bold")
            t.append(f"  lvl {self.me.get('summonerLevel')}")
        t.append("   ")
        t.append(self.phase or "?", style="bold cyan" if self.connected else "red")
        if self.wallet:
            t.append(f"   BE {self.wallet.get('be')}  RP {self.wallet.get('rp')}")
        if self.invites:
            t.append(f"   {len(self.invites)} invite(s)", style="magenta")
        if self.ux_hidden:
            t.append("   [client window hidden]", style="dim")
        self.query_one("#top", Static).update(t)

    async def _render_view(self) -> None:
        view = self.query_one("#view", Static)
        if not self.connected:
            view.update(Text("Waiting for the League client...\n\n"
                             "Run `launch` to start it (log in through the Riot Client).", style="yellow"))
            return
        parts = []
        try:
            if self.phase == "ChampSelect" and self.session:
                parts.append(await render.champ_select(self.session, self.gd))
            elif self.phase in ("Matchmaking", "ReadyCheck") and self.search:
                parts.append(render.search(self.search))
                if self.lobby:
                    parts.append(await render.lobby(self.lobby))
            elif self.phase in ("InProgress", "GameStart", "Reconnect"):
                parts.append(Text("In game. GLHF.", style="bold green"))
                if self.phase == "Reconnect":
                    parts.append(Text("Game is waiting for you - `reconnect`.", style="yellow"))
            elif self.phase in ("WaitingForStats", "PreEndOfGame", "EndOfGame"):
                parts.append(Text("Game over. `again` to return to the lobby.", style="cyan"))
            elif self.lobby:
                parts.append(await render.lobby(self.lobby))
                parts.append(Text("F5 find match · `roles mid top` · `invite <friend>` · `lobby leave`",
                                  style="dim"))
                parts.append(render.friends_table(self.friends))
            else:
                parts.append(Text("Not in a lobby. `queues`, then `lobby <queue>` (e.g. `lobby draft`).",
                                  style="dim"))
                parts.append(render.friends_table(self.friends))
        except (ClientNotRunning, LCUError) as e:
            parts.append(Text(str(e), style="red"))
        view.update(Group(*parts))

    def log_line(self, renderable) -> None:
        self.query_one("#log", RichLog).write(renderable)

    # ------------------------------------------------------------ commands
    async def on_input_submitted(self, event: Input.Submitted) -> None:
        line = event.value.strip()
        inp = self.query_one("#cmd", CommandInput)
        inp.value = ""
        if not line:
            return
        inp.history.append(line)
        inp.pos = len(inp.history)
        if line in ("quit", "exit"):
            self.exit()
            return
        await self._execute(line)

    async def action_run(self, line: str) -> None:
        await self._execute(line)

    async def _execute(self, line: str) -> None:
        self.log_line(Text(f"> {line}", style="bold"))
        try:
            argv = shlex.split(line)
        except ValueError as e:
            self.log_line(Text(str(e), style="yellow"))
            return
        if argv and argv[0] in ("tui", "watch"):
            self.log_line(Text("You're already in the live view.", style="yellow"))
            return
        try:
            out = await dispatch(self.ctx, argv)
            if out is not None:
                self.log_line(out)
            if argv and argv[0] == "ux" and len(argv) > 1:
                self.ux_hidden = argv[1] in ("hide", "off", "kill")
        except (UsageError, ValueError) as e:
            self.log_line(Text(str(e), style="yellow"))
        except (ClientNotRunning, LCUError) as e:
            self.log_line(Text(str(e), style="red"))
        self._dirty = True

    async def action_toggle_queue(self) -> None:
        searching = (self.search or {}).get("searchState") == "Searching"
        await self._execute("queue stop" if searching else "queue start")

    async def action_toggle_ux(self) -> None:
        await self._execute("ux show" if self.ux_hidden else "ux hide")


def run_tui() -> None:
    LolApp().run()
