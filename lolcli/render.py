"""Rich renderables shared by the one-shot CLI and the TUI."""
from __future__ import annotations

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from .api import champselect as cs
from .api.social import display_name
from .data.static import LANE_WORD, POSITION_LABEL, Static


SHORT_LANE = {"TOP": "TOP", "JUNGLE": "JG", "MIDDLE": "MID", "BOTTOM": "BOT", "UTILITY": "SUP",
              "FILL": "FILL", "UNSELECTED": "-", "": "-"}

MAPS = {11: "Summoner's Rift", 12: "Howling Abyss", 21: "Nexus Blitz", 22: "Convergence",
        30: "Rings of Wrath", 33: "Swarm"}


def _secs(ms: float | int | None) -> str:
    s = int((ms or 0))
    return f"{s // 60}:{s % 60:02d}"


def _member_name(m: dict) -> str:
    name = m.get("gameName") or m.get("summonerName") or "?"
    if m.get("gameTag") or m.get("tagLine"):
        name += f"#{m.get('gameTag') or m.get('tagLine')}"
    return name


_queue_names: dict[int, str] = {}


async def queue_name_of(st: Static | None, qid) -> str:
    """Human queue name (Swiftplay, Draft Pick, ...) for an id, cached."""
    if not st or not qid:
        return ""
    if qid not in _queue_names:
        from .api.lobby import label
        try:
            q = await st.lcu.get(f"/lol-game-queues/v1/queues/{qid}", allow_404=True) or {}
            _queue_names[qid] = label(q) if q.get("id") else ""
        except Exception:
            return ""
    return _queue_names[qid]


async def lobby(lob: dict, queue_name: str = "", st: Static | None = None,
                names: dict[str, str] | None = None, searching: bool = False):
    from .api.lobby import explain_restrictions

    gc = lob.get("gameConfig", {})
    queue_name = queue_name or await queue_name_of(st, gc.get("queueId"))
    me_id = (lob.get("localMember") or {}).get("summonerId")
    title = gc.get("customLobbyName") if gc.get("isCustom") else ""
    title = f"{title} - {queue_name}" if title else (queue_name or f"queue {gc.get('queueId')}")
    parts = []

    async def who(m: dict, short: bool = False) -> Text:
        if m.get("isBot"):
            champ = await st.champ_name(m.get("botChampionId")) if st else f"#{m.get('botChampionId')}"
            diff = (m.get("botDifficulty") or "").upper().removeprefix("RS").lower()
            lane = POSITION_LABEL.get(m.get("botPosition") or "", "")
            return Text(f"Bot {champ} ({diff}{', ' + lane if lane and lane != '-' else ''})", style="cyan")
        label = (names or {}).get(m.get("puuid")) or _member_name(m)
        if short:
            label = label.split("#")[0]
        if label == "?" and m.get("puuid") == (lob.get("localMember") or {}).get("puuid"):
            label = "you"
        t = Text(label, style="bold green" if m.get("puuid") == (lob.get("localMember") or {}).get("puuid")
                 or m.get("summonerId") == me_id else "")
        if m.get("isLeader"):
            t.append(" ♛", style="yellow")
        return t

    map_name = MAPS.get(gc.get("mapId"), "")
    head = Text(justify="center")
    if map_name:
        head.append(map_name.upper(), style="bold")
        head.append("  ·  ", style="dim")
    head.append(title, style="bold cyan")
    parts.append(head)

    def empty(text: str) -> Panel:
        return Panel(Text(text, style="dim", justify="center"), border_style="grey30")

    if gc.get("isCustom") and gc.get("numberOfTeamsInLobby", 2) >= 2:
        size = gc.get("maxTeamSize") or gc.get("numPlayersPerTeam") or 5
        cols = Table.grid(expand=True, padding=(0, 1))
        cols.add_column(ratio=1)
        cols.add_column(ratio=1)
        teams = []
        my_pu = (lob.get("localMember") or {}).get("puuid")
        leader = (lob.get("localMember") or {}).get("isLeader")
        for num, color, team in (("1", "blue", gc.get("customTeam100") or []),
                                 ("2", "red", gc.get("customTeam200") or [])):
            on_it = any(m.get("puuid") == my_pu for m in team)
            t = Table(show_header=False, expand=True, border_style=color, show_lines=True,
                      title=f"TEAM {num}" + ("  (you)" if on_it else ""), title_style=f"bold {color}")
            t.add_column()
            for i in range(size):
                if i < len(team):
                    t.add_row(await who(team[i]))
                    continue
                hint = []
                if not on_it:
                    hint.append(f"`team {num}` to move here")
                if leader:
                    hint.append("`bot add" + ("" if num == "1" else " team2") + "`")
                t.add_row(Text("empty" + (f"  ({', '.join(hint)})" if hint else ""), style="dim"))
            teams.append(t)
        cols.add_row(*teams)
        parts.append(cols)
    else:
        size = gc.get("maxLobbySize") or 5
        members = list(lob.get("members", []))
        mine = [m for m in members if m.get("puuid") == (lob.get("localMember") or {}).get("puuid")]
        others = [m for m in members if m not in mine]
        # like the client: you in the middle, party around you, empty slots to invite
        slots: list[dict | None] = [None] * size
        mid = size // 2
        if mine:
            slots[mid] = mine[0]
        order = [i for k in range(1, size) for i in (mid - k, mid + k) if 0 <= i < size]
        for i, m in zip(order, others):
            slots[i] = m
        grid = Table.grid(expand=True, padding=(0, 1))
        for _ in range(size):
            grid.add_column(ratio=1)
        cards = []
        for m in slots:
            if not m:
                cards.append(empty("+\ninvite"))
                continue
            body = Text(justify="center")
            body.append_text(await who(m, short=True))
            if gc.get("showPositionSelector"):
                f = SHORT_LANE.get(m.get("firstPositionPreference", ""), "-")
                sc = SHORT_LANE.get(m.get("secondPositionPreference", ""), "-")
                body.append(f"\n{f} / {sc}", style="cyan")
            is_me = m in mine
            if m.get("ready") and not m.get("isLeader") and not searching:
                body.append("\n✔ ready", style="bold green")
            cards.append(Panel(body, border_style="green" if is_me else "blue"))
        grid.add_row(*cards)
        parts.append(grid)

    prio = [p.upper() for p in lob.get("scarcePositions") or []]
    if prio:
        banner = Text(justify="center")
        banner.append(" PRIORITY ROLE ", style="bold black on yellow")
        banner.append("  " + " · ".join(POSITION_LABEL.get(p, p.title()) for p in prio), style="bold yellow")
        banner.append("   play one of these for a faster queue", style="dim")
        parts.append(banner)
    if gc.get("showQuickPlaySlotSelection"):
        slots = (lob.get("localMember") or {}).get("playerSlots") or []
        line = Text("Your picks: ")
        for i, sl in enumerate(slots, 1):
            champ = (await st.champ_name(sl.get("championId")) if st else str(sl.get("championId"))) or "no champion"
            if i > 1:
                line.append("   ")
            line.append(f"{i}. {champ}", style="bold" if sl.get("championId") else "dim")
            pos = (sl.get("positionPreference") or "").upper()
            line.append(f" ({POSITION_LABEL.get(pos, '-')}")
            if pos in prio:
                line.append(" ★ priority", style="bold yellow")
            line.append(")")
        if prio and not any((sl.get("positionPreference") or "").upper() in prio for sl in slots):
            word = LANE_WORD.get(prio[0], prio[0].lower())
            line.append(f"\nTip: none of your picks is a priority role - e.g. `<champ> {word}` "
                        f"(`prio` lists your {POSITION_LABEL.get(prio[0], prio[0].title())} champions)",
                        style="dim")
        parts.append(line)
    pending = [i for i in lob.get("invitations", []) if i.get("state") == "Pending"]
    if pending:
        parts.append(Text("Invited: " + ", ".join(i.get("toSummonerName") or str(i.get("toSummonerId"))
                                                  for i in pending), style="dim"))
    reasons = [] if searching else explain_restrictions(lob, names)
    if searching:
        pass   # the IN QUEUE bar above already says how to leave
    elif reasons:
        verb = "start" if gc.get("isCustom") else "queue"
        msg = Text("\n".join(f"Can't {verb}: {r}" for r in reasons), style="bold red", justify="center")
        parts.append(Panel(msg, border_style="red"))
    else:
        me_m = lob.get("localMember") or {}
        if gc.get("isCustom"):
            label = "START GAME  (`lobby start`)"
        elif not me_m.get("isLeader"):
            label = ("READY ✔  - waiting for the leader  (F5 / `ready` to unready)" if me_m.get("ready")
                     else "READY UP  (F5 / `ready`)")
        else:
            label = "FIND MATCH  (F5 / `queue start`)"
        btn = Text(label, style="bold green", justify="center")
        parts.append(Panel(btn, border_style="green"))
    return Group(*parts)


def search(state: dict):
    rc = state.get("readyCheck") or {}
    if rc.get("state") == "InProgress":
        resp = rc.get("playerResponse", "None")
        secs = int(rc.get("timer", 0))
        left = max(0, 12 - secs)
        bar = Text("█" * left + "░" * (12 - left), style="yellow")
        if resp == "None":
            body = Text(justify="center")
            body.append("MATCH FOUND\n\n", style="bold yellow")
            body.append(" ACCEPT ", style="bold black on green")
            body.append("  F2 / accept      ", style="dim")
            body.append(" DECLINE ", style="bold white on red")
            body.append("  F3 / decline\n\n", style="dim")
            body.append_text(bar)
            return Panel(body, border_style="yellow")
        return Panel(Text(f"Match found - you {resp.lower()}. Waiting for the others...", style="yellow",
                          justify="center"), border_style="yellow")
    if state.get("searchState") == "Searching":
        t = Text(justify="center")
        t.append("IN QUEUE  ", style="bold cyan")
        t.append(_secs(state.get("timeInQueue")), style="bold")
        t.append(f"   estimated {_secs(state.get('estimatedQueueTime'))}", style="dim")
        t.append("     F5 / `decline` to leave", style="dim")
        return Panel(t, border_style="cyan")
    if state.get("errors"):
        return Text("Queue blocked: " + "; ".join(e.get("message", "?") for e in state["errors"]),
                    style="red")
    return Text(f"Search: {state.get('searchState', 'idle')}")


PHASES = {
    None: "Idle - not in a lobby", "None": "Idle - not in a lobby", "Lobby": "In a lobby",
    "Matchmaking": "Searching for a match", "CheckedIntoTournament": "Checked into Clash",
    "ReadyCheck": "Match found - accept or decline!", "ChampSelect": "Champ select",
    "GameStart": "Game is starting", "InProgress": "In game", "Reconnect": "Game waiting - reconnect",
    "WaitingForStats": "Game over - loading stats", "PreEndOfGame": "Post-game - honor vote",
    "EndOfGame": "Post-game", "TerminatedInError": "Game ended with an error",
}


def phase_text(ph) -> str:
    return PHASES.get(ph, str(ph))


def _who(s: dict, cell: int, me: int) -> str:
    """'you', 'your Jungle', 'the enemy team'... for an actor cell."""
    if cell == me:
        return "you"
    for i, p in enumerate(s.get("myTeam") or []):
        if p.get("cellId") == cell:
            lane = POSITION_LABEL.get((p.get("assignedPosition") or "").upper(), "")
            return f"your {lane}" if lane and lane != "-" else (p.get("gameName") or f"ally {i + 1}")
    return "the enemy team"


async def _guide(s: dict, st: Static, me: int, ph: str, in_prog: list[dict], my_turn: list[dict]) -> Text:
    """One or two plain-language lines: what's happening and what you can type."""
    t = Text()
    mine = cs.my_player(s) or {}
    my_pick = next((a for a in cs.all_actions(s) if a.get("actorCellId") == me and a.get("type") == "pick"), None)
    locked = bool(my_pick and my_pick.get("completed")) or (mine.get("championId") and not my_pick)
    lane = POSITION_LABEL.get((mine.get("assignedPosition") or "").upper(), "")
    lane_word = LANE_WORD.get((mine.get("assignedPosition") or "").upper(), "")
    if lane and lane != "-":
        t.append(f"Your lane: {lane}.  ", style="bold")
    if my_turn and my_turn[0].get("type") == "ban" and ph != "PLANNING":
        t.append("YOUR BAN: ", style="bold black on yellow")
        t.append("type a champion to hover it, the same name again to ban it (`ban none` to skip).")
    elif my_turn and my_turn[0].get("type") == "pick" and s.get("allowSubsetChampionPicks"):
        t.append("YOUR PICK: ", style="bold black on yellow")
        t.append("choose one of your champion options below - type its number or name, "
                 "the same again to lock in.")
    elif cs.has_bench(s) and not my_turn:
        t.append("ARAM: ", style="bold cyan")
        t.append("keep your champion, or take one of the available champions below "
                 "(type its number or name)" + (", or `reroll`." if s.get("allowRerolling") else "."))
    elif my_turn and my_turn[0].get("type") == "pick":
        t.append("YOUR PICK: ", style="bold black on yellow")
        t.append("type a champion to hover it, the same name again to lock in"
                 + (f" (`{lane_word}` lists your {lane} champions)." if lane_word else "."))
    elif ph == "PLANNING":
        t.append("Planning: ", style="bold cyan")
        t.append("show your team what you want to play - type a champion"
                 + (f" (or `{lane_word}` to see your {lane} champions)" if lane_word else "")
                 + ". Bans start when the timer ends.")
    elif ph == "FINALIZATION":
        t.append("Everyone has picked. ", style="bold cyan")
        t.append("Final setup before the game starts: `runes rec`, `spells flash ignite`, `skin list`, "
                 "`trade <champ>`.")
    elif in_prog:
        kinds = {}
        for a in in_prog:
            kinds.setdefault(a.get("type"), []).append(_who(s, a.get("actorCellId"), me))
        bits = []
        for kind, who in kinds.items():
            who = list(dict.fromkeys(who))
            verb = {"ban": "banning", "pick": "picking"}.get(kind, kind)
            bits.append(f"{' and '.join(who)} {'is' if len(who) == 1 else 'are'} {verb}")
        t.append("Waiting: ", style="bold")
        t.append("; ".join(bits) + ".")
        if not locked:
            t.append("  You can already type a champion to show your pick.", style="dim")
    if locked and ph != "FINALIZATION" and not cs.has_bench(s):
        champ = await st.champ_name(mine.get("championId") or (my_pick or {}).get("championId"))
        t.append(f"\nYou're locked in as {champ}. ", style="green")
        t.append("Meanwhile: `runes rec`, `spells ...`, `skin list`.", style="dim")
    return t


async def champ_options(s: dict, st: Static, me: int):
    """Numbered champion offers (pick-from-N modes) or the ARAM bench; None if neither."""
    from . import smart
    kind, ids = await cs.options(st.lcu, s)
    if not kind:
        return None
    mine = cs.my_player(s) or {}
    my_pick = next((a for a in cs.all_actions(s) if a.get("actorCellId") == me and a.get("type") == "pick"), {})
    current = mine.get("championId") or my_pick.get("championId") or 0
    locked = bool(my_pick.get("completed"))
    positions = await smart.champ_positions(st.lcu)
    mastery = await smart.mastery(st.lcu)
    taken = cs.locked_ids(s, exclude_cell=me)
    prio = {b.get("championId") for b in s.get("benchChampions") or [] if b.get("isPriority")}

    t = Table(box=None, show_header=False, padding=(0, 2), pad_edge=False)
    for _ in range(5):
        t.add_column()
    for i, cid in enumerate(ids, 1):
        lanes = "/".join(POSITION_LABEL.get(x, x.title()) for x in positions.get(cid, [])[:2]) or "-"
        lvl = (mastery.get(cid) or {}).get("championLevel")
        note = Text()
        if cid == current:
            note = Text("locked in" if locked else "hovering", style="bold green" if locked else "yellow")
        elif cid in taken:
            note = Text("taken", style="dim")
        elif cid in prio:
            note = Text("priority", style="yellow")
        t.add_row(Text(str(i), style="bold cyan"), Text(await st.champ_name(cid), style="bold"),
                  Text(lanes, style="dim"), Text(f"M{lvl}" if lvl else "", style="cyan"), note)

    if kind == "choice":
        title = Text(f"Your champion options ({len(ids)})", style="bold magenta")
        hint = Text("Type a number or name to hover it, the same again to lock in.", style="dim") \
            if not locked else Text("")
        return Group(title, t, hint)
    # ARAM bench
    rerolls = s.get("rerollsRemaining") if s.get("allowRerolling") else 0
    head = Text("You have ", style="bold")
    head.append(await st.champ_name(current) if current else "-", style="bold green")
    head.append(f"   rerolls left: {rerolls}" + (" (`reroll`)" if rerolls else ""), style="")
    if not ids:
        return Group(head, Text("No available champions right now.", style="dim"))
    return Group(head, Text("Available champions - type a number or name to take one:",
                            style="bold magenta"), t)


class Adaptive:
    """Render *wide* when there's room, else *narrow* (teams side by side, center below)."""

    def __init__(self, wide, narrow, min_width: int):
        self.wide, self.narrow, self.min_width = wide, narrow, min_width

    def __rich_console__(self, console, options):
        yield self.wide if options.max_width >= self.min_width else self.narrow


PHASE_TITLE = {"PLANNING": "DECLARE YOUR CHAMPION", "BAN_PICK": "CHOOSE YOUR CHAMPION",
               "FINALIZATION": "FINALIZATION", "GAME_STARTING": "GAME STARTING"}


async def _ban_strip(st: Static, ids: list[int], slots: int, right: bool) -> Text:
    """[Yasuo] [Zed] [ - ] like the ban icons at the top of the client."""
    t = Text(justify="right" if right else "left")
    shown = [c for c in ids if c and c > 0] + [None] * max(0, slots - len([c for c in ids if c and c > 0]))
    for i, c in enumerate(shown):
        if i:
            t.append(" ")
        if c:
            t.append(f"[{await st.champ_name(c)}]", style="red strike")
        else:
            t.append("[·]", style="dim")
    return t


async def _player_row(s: dict, st: Static, p: dict, idx: int, me: int, in_prog: list[dict],
                      ally: bool, guess=None) -> tuple[Text, Text, str]:
    """Two lines for one team slot (champion / lane + player + spells) and its row style."""
    cell = p.get("cellId")
    cid = p.get("championId") or 0
    acting = next((a for a in in_prog if a.get("actorCellId") == cell), None)
    lane = POSITION_LABEL.get((p.get("assignedPosition") or "").upper(), "")
    lane = "" if lane == "-" else lane
    t = Text(justify="left" if ally else "right")
    if cid:
        t.append(await st.champ_name(cid), style="bold")
    elif acting and acting.get("championId"):
        t.append(await st.champ_name(acting["championId"]), style="italic yellow")
    elif p.get("championPickIntent"):
        t.append(await st.champ_name(p["championPickIntent"]), style="dim italic")
    else:
        t.append("—", style="dim")
    if acting:
        t.append("  " + ("banning..." if acting.get("type") == "ban" else "picking..."), style="bold yellow")
    t.append("\n")
    if lane:
        t.append(SHORT_LANE.get((p.get("assignedPosition") or "").upper(), lane.upper()) + "  ", style="cyan")
    elif guess:   # enemy lanes are hidden: our guess from the champion's usual lanes
        t.append(SHORT_LANE.get(guess.lane, guess.lane) + ("" if guess.sure else "?") + "  ",
                 style="magenta" if guess.sure else "dim magenta")
    # names only when the client provides them (ranked stays anonymous; never looked up)
    name = p.get("gameName") or (f"Player {idx + 1}" if ally else f"Enemy {idx + 1}")
    t.append(name + (" (you)" if cell == me else ""), style="bold green" if cell == me else "dim")
    spells = Text(justify="right" if ally else "left", style="dim")
    if p.get("spell1Id") or p.get("spell2Id"):   # stacked, like the client's spell icons
        spells.append(f"{await st.spell_name(p.get('spell1Id'))}\n{await st.spell_name(p.get('spell2Id'))}")
    style = "on grey15" if cell == me else ""
    return t, spells, style


async def _team(s: dict, st: Static, team: list[dict], me: int, in_prog: list[dict], ally: bool,
                guesses: dict | None = None) -> Table:
    from rich import box
    t = Table(box=box.ROUNDED, show_header=False, show_lines=True, expand=True, padding=(0, 1),
              title="YOUR TEAM" if ally else "ENEMY TEAM", title_style="bold blue" if ally else "bold red",
              title_justify="left" if ally else "right", border_style="blue" if ally else "red")
    rows = [await _player_row(s, st, p, i, me, in_prog, ally, (guesses or {}).get(p.get("cellId")))
            for i, p in enumerate(team)]
    has_spells = any(r[1].plain for r in rows)
    if not ally and has_spells:
        t.add_column(no_wrap=True)
    t.add_column(justify="left" if ally else "right", ratio=1)
    if ally and has_spells:
        t.add_column(no_wrap=True)
    for main, spells, style in rows:
        cells = [main] if not has_spells else ([main, spells] if ally else [spells, main])
        t.add_row(*cells, style=style)
    return t


async def _loadout(s: dict, st: Static, me: int) -> Text:
    """Bottom bar: your champion, spells, rune page, skin."""
    p = cs.my_player(s) or {}
    t = Text()
    pick = next((a for a in cs.all_actions(s) if a.get("actorCellId") == me and a.get("type") == "pick"), {})
    cid = p.get("championId") or pick.get("championId") or p.get("championPickIntent") or 0
    t.append("Champion ", style="dim")
    t.append(await st.champ_name(cid) if cid else "—", style="bold")
    t.append("   Spells ", style="dim")
    t.append(f"{await st.spell_name(p.get('spell1Id'))} · {await st.spell_name(p.get('spell2Id'))}")
    try:
        page = await st.lcu.get("/lol-perks/v1/currentpage", allow_404=True) or {}
        if page:
            ks = (page.get("selectedPerkIds") or [0])[0]
            t.append("   Runes ", style="dim")
            t.append(page.get("name", "?"))
            if ks:
                t.append(f" ({await st.perk_name(ks)})", style="dim")
    except Exception:
        pass
    skin = p.get("selectedSkinId") or 0
    if p.get("championId") and skin and skin % 1000:
        t.append("   Skin ", style="dim")
        t.append(f"#{skin % 1000}")
    return t


async def champ_select(s: dict, st: Static) -> Group:
    """Laid out like the client: bans + timer on top, your team left, enemy right,
    choices in the middle, your loadout at the bottom."""
    me = cs.my_cell(s)
    ph = cs.phase(s)
    acts = cs.all_actions(s)
    in_prog = [a for a in acts if a.get("isInProgress")]
    my_turn = [a for a in in_prog if a.get("actorCellId") == me]

    # ---- top bar: ally bans | timer + phase | enemy bans
    bans = s.get("bans") or {}
    ally_b = list(bans.get("myTeamBans") or [])
    enemy_b = list(bans.get("theirTeamBans") or [])
    if not [c for c in ally_b + enemy_b if c and c > 0]:   # some modes expose bans only via actions
        for a in acts:
            if a.get("type") == "ban" and a.get("completed") and (a.get("championId") or 0) > 0:
                (ally_b if a.get("isAllyAction") else enemy_b).append(a["championId"])
    ban_slots = sum(1 for a in acts if a.get("type") == "ban") // 2 or (5 if ally_b or enemy_b else 0)
    timer = Text(justify="center")
    timer.append(f"{int(cs.time_left(s))}", style="bold yellow" if my_turn else "bold")
    if my_turn and not (ph == "PLANNING" and my_turn[0].get("type") == "ban"):
        timer.append(f"\nYOUR {my_turn[0]['type'].upper()}", style="bold black on yellow")
    top = Table.grid(expand=True)
    top.add_column(ratio=3)
    top.add_column(ratio=2, justify="center")
    top.add_column(ratio=3, justify="right")
    top.add_row(await _ban_strip(st, ally_b, ban_slots, False) if ban_slots else Text(""),
                timer,
                await _ban_strip(st, enemy_b, ban_slots, True) if ban_slots else Text(""))

    # ---- columns
    guesses, picks, info = {}, [], {}
    try:
        from . import draft
        if draft.lanes_matter(s):
            guesses, picks, info = await draft.context(st.lcu, st, s, limit=4)
    except Exception:
        pass
    allies = await _team(s, st, s.get("myTeam") or [], me, in_prog, True)
    enemies = await _team(s, st, s.get("theirTeam") or [], me, in_prog, False, guesses)
    center = [await _guide(s, st, me, ph, in_prog, my_turn)]
    my_pick = next((a for a in acts if a.get("actorCellId") == me and a.get("type") == "pick"), None)
    if picks and my_pick and not my_pick.get("completed") and not s.get("allowSubsetChampionPicks"):
        center += [Text(""), suggestions_text(picks, info, compact=True)]
    opts = await champ_options(s, st, me)
    if opts is not None:
        center += [Text(""), opts]
    for key, label, cmd in (("trades", "Champion trade", "trade"),
                            ("pickOrderSwaps", "Pick-order swap", "swap"),
                            ("positionSwaps", "Lane swap", "lane")):
        for tr in s.get(key) or []:
            if tr.get("state") == "RECEIVED":
                who = _who(s, tr.get("cellId"), me)
                center += [Text(""), Text(f"{label} request from {who}:\n`{cmd} accept` / `{cmd} decline`",
                                          style="bold magenta")]
    middle = Panel(Group(*center), border_style="dim", padding=(0, 1))
    wide = Table.grid(expand=True, padding=(0, 1))
    wide.add_column(ratio=3)
    wide.add_column(ratio=4)
    wide.add_column(ratio=3)
    wide.add_row(allies, middle, enemies)
    teams = Table.grid(expand=True, padding=(0, 1))
    teams.add_column(ratio=1)
    teams.add_column(ratio=1)
    teams.add_row(allies, enemies)
    body = Adaptive(wide, Group(teams, middle), min_width=100)

    title = PHASE_TITLE.get(ph, "CHAMP SELECT")
    return Group(Panel(top, title=f"[bold]{title}[/]", border_style="yellow" if my_turn else "cyan"),
                 body,
                 Panel(await _loadout(s, st, me), border_style="dim"))


STATUS_TEXT = {"chat": ("Online", "green"), "away": ("Away", "yellow"), "dnd": ("Busy", "red"),
               "mobile": ("Mobile", "dim"), "offline": ("Offline", "dim")}
ACTIVITY_TEXT = {"outOfGame": "In client", "hosting_NORMAL": "In a lobby", "hosting_RANKED_SOLO_5x5": "In a lobby",
                 "inQueue": "In queue", "championSelect": "Champ select", "inGame": "In game",
                 "spectating": "Spectating", "tutorial": "Tutorial"}


def friends_table(fs: list[dict], online_only: bool = True) -> Group:
    from .api.social import party_of
    order = {"chat": 0, "dnd": 1, "away": 2, "mobile": 3, "offline": 4}
    t = Table(title="Friends" + ("" if online_only else " (all)"), title_justify="left")
    t.add_column("Name")
    t.add_column("Status")
    t.add_column("Doing")
    shown = [f for f in fs if not online_only or f.get("availability") in ("chat", "away", "dnd")]
    for f in sorted(shown, key=lambda f: (order.get(f.get("availability"), 9), display_name(f).lower())):
        lol = f.get("lol") or {}
        gs = lol.get("gameStatus", "")
        activity = ACTIVITY_TEXT.get(gs) or ("In a lobby" if gs.startswith("hosting") else gs)
        if f.get("product") and f.get("product") != "league_of_legends":
            activity = f.get("productName") or f.get("product")
        if f.get("availability") in (None, "", "offline", "mobile"):
            activity = ""
        doing = Text(activity)
        if party_of(f) and (party_of(f) or {}).get("partyId"):
            doing.append("  open party - `join " + (f.get("gameName") or "") + "`", style="cyan")
        label, style = STATUS_TEXT.get(f.get("availability", ""), (f.get("availability", ""), "dim"))
        t.add_row(display_name(f), Text(label, style=style), doing)
    if not shown:
        t.add_row(Text("nobody online" if online_only else "no friends", style="dim"), "", "")
    return Group(t, Text("`friends all` · `invite <name>` · `join <name>` · `msg <name> <text>`", style="dim"))


def honor_ballot(cands, votes: int) -> Text:
    """Post-game honor list: numbered, allies then enemies, with K/D/A when known."""
    out = Text("Honor a player", style="bold")
    out.append(f"  ({votes} vote{'s' if votes != 1 else ''} left)\n" if votes else "  (no votes left)\n",
               style="dim")
    last_side = None
    for i, c in enumerate(cands, 1):
        if c.enemy != last_side:
            out.append(("Enemy team\n" if c.enemy else "Your team\n"), style="bold red" if c.enemy else "bold blue")
            last_side = c.enemy
        out.append(f" {i:>2}  ", style="bold cyan")
        out.append(f"{c.champ:<14}", style="bold")
        out.append(f"{POSITION_LABEL.get(c.role, c.role.title() if c.role else '-'):<8}")
        out.append(f"{c.kda_text:<10}", style="dim")
        out.append(c.name)
        if c.honored:
            out.append("  honored", style="bold green")
        out.append("\n")
    out.append("`honor <name | champ | lane | top frag | #>`, `honor skip` to finish", style="dim")
    return out


def suggestions_text(picks, info: dict, compact: bool = False) -> Text:
    """'Suggested: Lux (M3, AP - team is mostly AD) · Ahri · ...'"""
    t = Text()
    label = info.get("label") or ""
    t.append(f"Suggested {label + ' ' if label and label != '-' else ''}picks", style="bold")
    opp = info.get("opponent")
    if opp:
        t.append(f"  (vs {opp[2]}{'' if opp[1] else '?'})", style="dim")
    t.append(":\n" if not compact else ":  ")
    for i, p in enumerate(picks):
        if compact:
            if i:
                t.append(" · ", style="dim")
            t.append(p.name, style="bold green" if i == 0 else "green")
            if p.reasons:
                t.append(f" ({p.reasons[0]})", style="dim")
        else:
            t.append(f"  {i + 1}. ", style="dim")
            t.append(p.name, style="bold green")
            if p.reasons:
                t.append("  " + ", ".join(p.reasons), style="dim")
            t.append("\n")
    if compact:
        t.append("\n`suggest` explains why", style="dim")
    return t
