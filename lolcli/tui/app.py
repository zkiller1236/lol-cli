"""`lol tui`: a live view of the client plus a command bar.

The view follows the client's gameflow phase (home/lobby, queue, ready check,
champ select, in game). The command bar accepts every `lol` command.
Nothing here acts on its own; every action comes from a key or a command.
"""
from __future__ import annotations

import json
import os
import shlex
from pathlib import Path


from rich.console import Group
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, VerticalScroll
from textual.widget import Widget
from textual.suggester import Suggester
from textual.widgets import Footer, Input, Static

from .. import aliases as user_aliases
from .. import clipboard, render
from ..api import gameflow, honor, lobby, social, store
from ..commands import ALIASES, REGISTRY, Ctx, UsageError, dispatch
from ..data.static import Static as GameData
from ..lcu import LCU, ClientNotRunning, LCUError
from ..lcu.events import EventStream


ARG_WORDS = ["top", "jungle", "mid", "bot", "adc", "support", "fill", "start", "stop", "leave",
             "skip", "accept", "decline", "cancel", "list", "add", "remove", "rec", "use", "practice",
             "draft", "blind", "aram", "ranked", "flex", "swift", "arena", "status", "enemy", "topfrag",
             "none", "random", "easy", "medium", "intro", "spells", "--name", "--password", "--overwrite"]


def completions(app: "LolApp", value: str) -> tuple[str, list[str]]:
    """(text before the last word, candidates for the last word), best first."""
    head, _, tok = value.rpartition(" ")
    low = tok.lower()
    if not low:
        return head, []
    if head.strip():
        pool = list(app.word_pool) + ARG_WORDS
    else:
        pool = list(REGISTRY) + list(ALIASES) + list(user_aliases.load())
    seen, out = set(), []
    for cand in sorted(pool, key=lambda c: (len(c), c.lower())):
        k = cand.lower()
        if k.startswith(low) and k not in seen:
            seen.add(k)
            out.append(cand)
    return head, out


class TokenSuggester(Suggester):
    """Ghost text for the last word: command names first, then champion/friend names."""

    def __init__(self, app: "LolApp"):
        super().__init__(use_cache=False, case_sensitive=True)
        self.lol = app

    async def get_suggestion(self, value: str) -> str | None:
        if not value or value.endswith(" "):
            return None
        head, cands = completions(self.lol, value)
        tok = value.rpartition(" ")[2].lower()
        for cand in cands:
            if cand.lower() != tok:
                return (head + " " if head else "") + cand
        return None


class CommandInput(Input):
    BINDINGS = [Binding("up", "hist(-1)", show=False), Binding("down", "hist(1)", show=False),
                Binding("tab", "complete(1)", show=False, priority=True),
                Binding("shift+tab", "complete(-1)", show=False, priority=True)]

    def __init__(self, **kw):
        super().__init__(**kw)
        self.history: list[str] = []
        self.pos = 0
        self._cycle: tuple[str, list[str], int, str] | None = None   # head, cands, idx, value we set

    def action_hist(self, step: int) -> None:
        if not self.history:
            return
        self.pos = max(0, min(len(self.history), self.pos + step))
        self.value = self.history[self.pos] if self.pos < len(self.history) else ""
        self.cursor_position = len(self.value)

    def action_complete(self, step: int) -> None:
        """Tab: complete the last word; Tab again cycles the other matches (Shift+Tab back)."""
        if self._cycle and self.value == self._cycle[3]:
            head, cands, idx, _ = self._cycle
            idx = (idx + step) % len(cands)
        else:
            head, cands = completions(self.app, self.value)
            if not cands:
                self._cycle = None
                self.app.bell()
                return
            idx = 0 if step > 0 else len(cands) - 1
        new = (head + " " if head else "") + cands[idx] + " "
        self._cycle = (head, cands, idx, new) if len(cands) > 1 else None
        self.value = new
        self.cursor_position = len(new)


LAYOUT_FILE = Path(os.environ.get("APPDATA") or Path.home()) / "lol-cli" / "tui.json"
PANES = ("both", "view", "log")


class Divider(Widget):
    """Drag me to resize the live view and the log."""

    def render(self) -> str:
        return ""

    def on_mouse_down(self, event) -> None:
        self.capture_mouse()
        self.add_class("-drag")
        event.stop()

    def on_mouse_move(self, event) -> None:
        if self.has_class("-drag"):
            self.app.drag_divider(event.screen_x, event.screen_y)

    def on_mouse_up(self, event) -> None:
        if self.has_class("-drag"):
            self.release_mouse()
            self.remove_class("-drag")
            self.app.save_layout()


class LolApp(App):
    TITLE = "lol-cli"
    CSS = """
    #top { height: 1; background: $boost; padding: 0 1; }
    #main { height: 1fr; layout: horizontal; }
    #main.stacked { layout: vertical; }
    #viewbox { border: round $primary; padding: 0 1; }
    #log { border: round $secondary; }
    Divider { width: 1; height: 1fr; background: $panel; }
    #main.stacked Divider { width: 1fr; height: 1; }
    Divider:hover, Divider.-drag { background: $accent; }
    #cmd { dock: bottom; }
    """
    BINDINGS = [
        Binding("f1", "run('help')", "help"),
        Binding("f2", "run('accept')", "accept"),
        Binding("f3", "run('decline')", "decline"),
        Binding("f4", "copy_last", "copy output"),
        Binding("f5", "toggle_queue", "find/ready/cancel"),
        Binding("f6", "run('lock')", "lock in"),
        Binding("f7", "run('cs')", "champ select"),
        Binding("f8", "run('friends')", "friends"),
        Binding("f9", "hide_ux", "close client window"),
        Binding("f10", "cycle_panes", "panes"),
        Binding("f12", "toggle_stacked", "side/stack"),
        Binding("alt+left", "nudge(-1)", show=False, priority=True),
        Binding("alt+right", "nudge(1)", show=False, priority=True),
        Binding("alt+up", "nudge(-1)", show=False, priority=True),
        Binding("alt+down", "nudge(1)", show=False, priority=True),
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
        self.last_output = ""
        self._dirty = True
        # split = size of the live view in cells (width side-by-side, height stacked); None = 60%
        self.layout_state = {"stacked": False, "split": None, "panes": "both"}
        try:
            self.layout_state.update(json.loads(LAYOUT_FILE.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass

    def compose(self) -> ComposeResult:
        yield Static(id="top")
        with Container(id="main"):
            with VerticalScroll(id="viewbox"):
                yield Static(id="view")
            yield Divider()
            yield VerticalScroll(id="log")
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
        self.events.on("/riotclient/ux-state/request", self._ev_ux_request)
        self.events.on_status = self._ev_status
        self.run_worker(self.events.run(), group="events", exit_on_error=False)
        self.set_interval(0.5, self._tick)
        self.set_interval(15, self._slow_refresh)
        self.set_interval(3, self._retry_missing)
        self.log_line(Text("Type `help` for commands. F2 accepts a match - "
                                                   "nothing is ever accepted for you.", style="dim"))
        self.query_one("#cmd", Input).focus()
        self.apply_layout()
        self._render_top()

    # --------------------------------------------------------------- layout
    def apply_layout(self) -> None:
        st = self.layout_state
        main = self.query_one("#main")
        view = self.query_one("#viewbox")
        log = self.query_one("#log")
        div = self.query_one(Divider)
        main.set_class(bool(st["stacked"]), "stacked")
        panes = st["panes"] if st["panes"] in PANES else "both"
        view.display = panes in ("both", "view")
        log.display = panes in ("both", "log")
        div.display = panes == "both"
        size = f"{st['split']}" if st["split"] and panes == "both" else ("3fr" if panes == "both" else "1fr")
        if st["stacked"]:
            view.styles.width, view.styles.height = "1fr", size
            log.styles.width, log.styles.height = "1fr", "2fr" if size == "3fr" else "1fr"
        else:
            view.styles.height, view.styles.width = "1fr", size
            log.styles.height, log.styles.width = "1fr", "2fr" if size == "3fr" else "1fr"

    def _clamp_split(self, n: int) -> int:
        region = self.query_one("#main").region
        total = region.height if self.layout_state["stacked"] else region.width
        lo = 4 if self.layout_state["stacked"] else 20
        return max(lo, min(total - lo, n))

    def drag_divider(self, screen_x: int, screen_y: int) -> None:
        region = self.query_one("#main").region
        n = (screen_y - region.y) if self.layout_state["stacked"] else (screen_x - region.x)
        self.layout_state["split"] = self._clamp_split(n)
        self.apply_layout()

    def save_layout(self) -> None:
        try:
            LAYOUT_FILE.parent.mkdir(parents=True, exist_ok=True)
            LAYOUT_FILE.write_text(json.dumps(self.layout_state), encoding="utf-8")
        except OSError:
            pass

    def action_nudge(self, direction: int) -> None:
        st = self.layout_state
        if st["panes"] != "both":
            return
        view = self.query_one("#viewbox").region
        current = st["split"] or (view.height if st["stacked"] else view.width)
        st["split"] = self._clamp_split(current + direction * (2 if st["stacked"] else 4))
        self.apply_layout()
        self.save_layout()

    def action_cycle_panes(self) -> None:
        st = self.layout_state
        st["panes"] = PANES[(PANES.index(st["panes"]) + 1) % len(PANES)] if st["panes"] in PANES else "both"
        self.apply_layout()
        self.save_layout()

    def action_toggle_stacked(self) -> None:
        self.layout_state["stacked"] = not self.layout_state["stacked"]
        self.layout_state["split"] = None  # sizes don't carry over between orientations
        self.apply_layout()
        self.save_layout()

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
        """Load everything; each piece on its own so one failure (e.g. the client still
        logging in right after connecting) doesn't leave the rest blank."""
        from ..api import champselect as cs

        async def load(attr, coro_fn):
            try:
                setattr(self, attr, await coro_fn())
                return True
            except (ClientNotRunning, LCUError):
                return False
            except Exception as e:   # never let a refresh kill the TUI
                self.log_line(Text(f"refresh {attr}: {e}", style="dim red"))
                return False

        if not getattr(self, "_ux_checked", False):
            # window already closed when we start -> keep it closed (F9 not needed again)
            try:
                if not await gameflow.ux_running(self.lcu):
                    self.ux_hidden = True
                self._ux_checked = True
            except (ClientNotRunning, LCUError):
                pass
        await load("me", lambda: gameflow.me(self.lcu))
        await load("phase", lambda: gameflow.phase(self.lcu))
        await load("lobby", lambda: lobby.get(self.lcu))
        await load("search", lambda: lobby.search_state(self.lcu))
        await load("session", lambda: cs.session(self.lcu))
        if not self.word_pool:
            try:
                champs = await self.gd.base_champions()
                self.word_pool = sorted({c["name"].replace(" ", "").replace("'", "").replace(".", "")
                                         for c in champs.values()})
            except (ClientNotRunning, LCUError):
                pass
        await self._slow_refresh()
        self._dirty = True

    async def _retry_missing(self) -> None:
        """Every few seconds: if the profile or phase never loaded, try again; keep the
        client window closed if you closed it."""
        if self.connected and (not self.me or self.phase in ("?", None, "")):
            await self._full_refresh()
        await self._keep_ux_closed()

    async def _keep_ux_closed(self, why: str = "") -> None:
        """The client reopens its window by itself (ready check, champ select, ...).
        After F9 / `ux hide` we close it again until `ux show`."""
        if not (self.connected and self.ux_hidden):
            return
        try:
            if not await gameflow.ux_running(self.lcu):
                return
            await gameflow.hide_ux(self.lcu)
            self.log_line(Text(f"The client reopened its window{why} - closed it again "
                               "(`ux show` to keep it open).", style="dim"))
        except (ClientNotRunning, LCUError):
            pass

    async def _ev_ux_request(self, _t, _u, data) -> None:
        if self.ux_hidden:
            import asyncio
            await asyncio.sleep(1.5)   # let it finish starting, then close it
            phase = render.phase_text(self.phase).lower()
            await self._keep_ux_closed(f" ({phase})" if self.phase not in ("?", None) else "")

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
        self.lobby = data if etype != "Delete" and isinstance(data, dict) else None
        self._dirty = True

    async def _ev_search(self, etype, _u, data):
        self.search = data if etype != "Delete" and isinstance(data, dict) else None
        self._dirty = True

    async def _ev_cs(self, etype, _u, data):
        from ..api import champselect as cs
        old = self.session
        self.session = data if etype != "Delete" and isinstance(data, dict) else None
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
            who = await social.invite_sender(self.lcu, i)
            self.log_line(Text(f"Party invite from {who} - `accept` / `decline`", style="bold magenta"))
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
        live = self.phase in ("ChampSelect", "Matchmaking", "ReadyCheck", "PreEndOfGame")
        if self._dirty or live:
            self._dirty = False
            try:
                self._render_top()
                await self._render_view()
            except Exception as e:  # never let a bad payload kill the TUI
                self.query_one("#view", Static).update(
                    Text(f"Display error: {type(e).__name__}: {e}\n(the TUI keeps running)", style="red"))

    def _render_top(self) -> None:
        t = Text()
        if self.me:
            t.append(f"{self.me.get('gameName')}#{self.me.get('tagLine')}", style="bold")
            t.append(f"  lvl {self.me.get('summonerLevel')}")
        t.append("   ")
        t.append(render.phase_text(self.phase) if self.connected else (self.phase or "?"),
                 style="bold cyan" if self.connected else "red")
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
                    parts.append(await render.lobby(self.lobby, "", self.gd, await lobby.member_names(self.lcu, self.lobby),
                                                    searching=(self.search or {}).get("searchState") == "Searching"))
            elif self.phase in ("InProgress", "GameStart", "Reconnect"):
                parts.append(Text("In game. GLHF.", style="bold green"))
                if self.phase == "Reconnect":
                    parts.append(Text("Game is waiting for you - `reconnect`.", style="yellow"))
            elif self.phase in ("WaitingForStats", "PreEndOfGame", "EndOfGame"):
                parts.append(Text("Game over. `again` to return to the lobby.", style="cyan"))
                b = await honor.ballot(self.lcu)
                if b:
                    parts.append(render.honor_ballot(await honor.candidates(self.lcu, self.gd, b),
                                                     honor.votes_left(b)))
            elif self.lobby:
                parts.append(await render.lobby(self.lobby, "", self.gd, await lobby.member_names(self.lcu, self.lobby)))
                gc = (self.lobby or {}).get("gameConfig") or {}
                me = (self.lobby or {}).get("localMember") or {}
                if gc.get("isCustom"):
                    hint = ("`lobby start` · " if me.get("isLeader") else "") + \
                        "`team 1` / `team 2` · `invite <friend>` · `leave`"
                elif not me.get("isLeader"):
                    hint = "F5 ready · type lanes (`mid top`) or picks · `leave`"
                else:
                    hint = "F5 find match · type lanes (`mid top`) or picks · `invite <friend>` · `leave`"
                parts.append(Text(hint, style="dim"))
                parts.append(render.friends_table(self.friends))
            else:
                parts.append(Text("Not in a lobby. `queues`, then `lobby <queue>` (e.g. `lobby draft`).",
                                  style="dim"))
                parts.append(render.friends_table(self.friends))
        except (ClientNotRunning, LCUError) as e:
            parts.append(Text(str(e), style="red"))
        view.update(Group(*parts))

    MAX_LOG = 400

    def log_line(self, renderable, is_output: bool = False) -> None:
        """Append to the log. Entries are Static widgets so the mouse can select them."""
        log = self.query_one("#log", VerticalScroll)
        at_end = log.scroll_y >= log.max_scroll_y - 1
        log.mount(Static(renderable, classes="entry"))
        entries = log.query(".entry")
        if len(entries) > self.MAX_LOG:
            entries.first().remove()
        if is_output:
            self.last_output = clipboard.to_plain(renderable)
        if at_end:
            log.scroll_end(animate=False)

    def copy_to_clipboard(self, text: str) -> None:
        """Used by Ctrl+C on a mouse selection too: set the Windows clipboard directly
        (works in every terminal), plus Textual's OSC 52 as a fallback."""
        if not clipboard.copy(text):
            super().copy_to_clipboard(text)
        else:
            self._clipboard = text

    def _copy(self, what: str) -> None:
        if what in ("", "last"):
            text = self.last_output
        elif what == "all":
            text = "\n".join(clipboard.to_plain(w.renderable if hasattr(w, "renderable") else w.content)
                             for w in self.query("#log .entry"))
        elif what == "view":
            v = self.query_one("#view", Static)
            text = clipboard.to_plain(v.renderable if hasattr(v, "renderable") else v.content)
        else:
            self.log_line(Text("usage: copy [last|all|view]", style="yellow"))
            return
        if not text:
            self.log_line(Text("Nothing to copy yet.", style="yellow"))
            return
        self.copy_to_clipboard(text)
        self.notify(f"Copied {len(text.splitlines())} line(s).", timeout=2)

    def action_copy_last(self) -> None:
        self._copy("last")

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
        if argv and argv[0] == "copy":
            self._copy(argv[1].lower() if len(argv) > 1 else "last")
            return
        if argv and argv[0] in ("tui", "watch"):
            self.log_line(Text("You're already in the live view.", style="yellow"))
            return
        try:
            out = await dispatch(self.ctx, argv)
            if out is not None:
                self.log_line(out, is_output=True)
            if argv and argv[0] == "ux" and len(argv) > 1:
                self.ux_hidden = argv[1] in ("hide", "off", "kill", "close")
        except (UsageError, ValueError) as e:
            self.log_line(Text(str(e), style="yellow"))
        except (ClientNotRunning, LCUError) as e:
            self.log_line(Text(str(e), style="red"))
        self._dirty = True

    async def action_toggle_queue(self) -> None:
        """F5: leave the queue if searching; party members ready/unready; the leader queues."""
        searching = (self.search or {}).get("searchState") == "Searching"
        me = (self.lobby or {}).get("localMember") or {}
        if searching:
            await self._execute("queue stop")
        elif self.lobby and not me.get("isLeader"):
            await self._execute("ready")
        else:
            await self._execute("queue start")

    async def action_hide_ux(self) -> None:
        """F9: close the client window and keep it closed (`ux show` brings it back)."""
        await self._execute("ux hide")


def run_tui() -> None:
    LolApp().run()
