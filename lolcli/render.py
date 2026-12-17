"""Rich renderables shared by the one-shot CLI and the TUI."""
from __future__ import annotations

from rich.console import Group
from rich.table import Table
from rich.text import Text

from .api import champselect as cs
from .api.social import display_name
from .data.static import LANE_WORD, POSITION_LABEL, Static


def _secs(ms: float | int | None) -> str:
    s = int((ms or 0))
    return f"{s // 60}:{s % 60:02d}"


def _member_name(m: dict) -> str:
    name = m.get("gameName") or m.get("summonerName") or "?"
    if m.get("gameTag") or m.get("tagLine"):
        name += f"#{m.get('gameTag') or m.get('tagLine')}"
    return name


async def lobby(lob: dict, queue_name: str = "", st: Static | None = None,
                names: dict[str, str] | None = None):
    from .api.lobby import explain_restrictions

    gc = lob.get("gameConfig", {})
    me_id = (lob.get("localMember") or {}).get("summonerId")
    title = gc.get("customLobbyName") if gc.get("isCustom") else ""
    title = f"{title} - {queue_name}" if title else (queue_name or f"queue {gc.get('queueId')}")
    parts = []

    async def who(m: dict) -> Text:
        if m.get("isBot"):
            champ = await st.champ_name(m.get("botChampionId")) if st else f"#{m.get('botChampionId')}"
            diff = (m.get("botDifficulty") or "").upper().removeprefix("RS").lower()
            lane = POSITION_LABEL.get(m.get("botPosition") or "", "")
            return Text(f"Bot {champ} ({diff}{', ' + lane if lane and lane != '-' else ''})", style="cyan")
        label = (names or {}).get(m.get("puuid")) or _member_name(m)
        if label == "?" and m.get("puuid") == (lob.get("localMember") or {}).get("puuid"):
            label = "you"
        t = Text(label, style="bold green" if m.get("puuid") == (lob.get("localMember") or {}).get("puuid")
                 or m.get("summonerId") == me_id else "")
        if m.get("isLeader"):
            t.append("  leader", style="yellow")
        return t

    if gc.get("isCustom") and gc.get("numberOfTeamsInLobby", 2) >= 2:
        size = gc.get("maxTeamSize") or gc.get("numPlayersPerTeam") or 5
        parts.append(Text(f"Custom game: {title}", style="bold"))
        teams = Table(expand=False)
        teams.add_column("Team 1")
        teams.add_column("Team 2")
        t1, t2 = gc.get("customTeam100") or [], gc.get("customTeam200") or []
        for i in range(size):
            row = []
            for team in (t1, t2):
                row.append(await who(team[i]) if i < len(team) else Text("Empty", style="dim"))
            teams.add_row(*row)
        parts.append(teams)
    else:
        parts.append(Text(f"Lobby: {title}", style="bold"))
        t = Table(expand=False)
        t.add_column("Player")
        if gc.get("showPositionSelector"):
            t.add_column("Roles")
        for m in lob.get("members", []):
            row = [await who(m)]
            if gc.get("showPositionSelector"):
                row.append(f"{POSITION_LABEL.get(m.get('firstPositionPreference', ''), '-')} / "
                           f"{POSITION_LABEL.get(m.get('secondPositionPreference', ''), '-')}")
            t.add_row(*row)
        parts.append(t)

    if gc.get("showQuickPlaySlotSelection"):
        slots = (lob.get("localMember") or {}).get("playerSlots") or []
        line = Text("Your picks: ")
        for i, sl in enumerate(slots, 1):
            champ = (await st.champ_name(sl.get("championId")) if st else str(sl.get("championId"))) or "no champion"
            if i > 1:
                line.append("   ")
            line.append(f"{i}. {champ}", style="bold" if sl.get("championId") else "dim")
            line.append(f" ({POSITION_LABEL.get(sl.get('positionPreference') or '', '-')})")
        parts.append(line)
    pending = [i for i in lob.get("invitations", []) if i.get("state") == "Pending"]
    if pending:
        parts.append(Text("Invited: " + ", ".join(i.get("toSummonerName") or str(i.get("toSummonerId"))
                                                  for i in pending), style="dim"))
    reasons = explain_restrictions(lob, names)
    if reasons:
        verb = "start" if gc.get("isCustom") else "queue"
        for r in reasons:
            parts.append(Text(f"Can't {verb}: {r}", style="bold red"))
    else:
        parts.append(Text("Ready - `lobby start`" if gc.get("isCustom") else "Ready - `queue start` / F5",
                          style="green"))
    return Group(*parts)


def search(state: dict) -> Text:
    rc = state.get("readyCheck") or {}
    if rc.get("state") == "InProgress":
        resp = rc.get("playerResponse", "None")
        if resp == "None":
            return Text(f"MATCH FOUND - accept? ({int(rc.get('timer', 0))}s)  "
                        "[accept / decline, F2 / F3 in the TUI]", style="bold yellow")
        return Text(f"Match found - you {resp.lower()}. Waiting for others...", style="yellow")
    if state.get("searchState") == "Searching":
        return Text(f"In queue {_secs(state.get('timeInQueue'))}  "
                    f"(estimated {_secs(state.get('estimatedQueueTime'))})", style="cyan")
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
    elif s.get("benchEnabled") and not my_turn:
        t.append("ARAM: ", style="bold cyan")
        t.append("keep your champion, swap with one from the bench (number or name), or `reroll`.")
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
    if locked and ph != "FINALIZATION" and not s.get("benchEnabled"):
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
        return Group(head, Text("Bench is empty.", style="dim"))
    return Group(head, Text("Bench - type a number or name to swap:", style="bold magenta"), t)


async def champ_select(s: dict, st: Static) -> Group:
    me = cs.my_cell(s)
    ph = cs.phase(s)
    acts = cs.all_actions(s)
    in_prog = [a for a in acts if a.get("isInProgress")]
    my_turn = [a for a in in_prog if a.get("actorCellId") == me]

    phase_name = {"PLANNING": "Planning", "BAN_PICK": "Bans & picks",
                  "FINALIZATION": "Final setup", "GAME_STARTING": "Game starting"}.get(ph, ph or "Champ select")
    header = Text()
    header.append(f"Champ select - {phase_name}", style="bold")
    header.append(f"   {int(cs.time_left(s))}s left", style="bold yellow" if my_turn else "")
    guide = await _guide(s, st, me, ph, in_prog, my_turn)

    def team_table(title: str, team: list[dict], ally: bool) -> Table:
        t = Table(title=title, title_justify="left", expand=True)
        t.add_column("#", width=2)
        t.add_column("Player")
        t.add_column("Role")
        t.add_column("Champion")
        if ally:
            t.add_column("Spells")
        return t

    async def fill(t: Table, team: list[dict], ally: bool) -> None:
        for i, p in enumerate(team):
            cid = p.get("championId") or 0
            if cid:
                champ = Text(await st.champ_name(cid), style="bold")
            elif p.get("championPickIntent"):
                champ = Text(await st.champ_name(p["championPickIntent"]) + " (hover)", style="dim")
            else:
                hovering = next((a for a in in_prog if a.get("actorCellId") == p.get("cellId")
                                 and a.get("championId")), None)
                champ = Text(await st.champ_name(hovering["championId"]) + " ...", style="italic") \
                    if hovering else Text("-", style="dim")
            # Names are shown only when the client itself provides them (ranked
            # lobbies stay anonymous; we never look players up).
            name = p.get("gameName") or f"Player {i + 1}"
            if p.get("cellId") == me:
                name = Text(f"{name} (you)", style="bold green")
            row = [str(p.get("cellId", "")), name,
                   POSITION_LABEL.get(p.get("assignedPosition", "").upper(), "-"), champ]
            if ally:
                row.append(f"{await st.spell_name(p.get('spell1Id'))} / {await st.spell_name(p.get('spell2Id'))}")
            t.add_row(*row)

    mine = team_table("Your team", s.get("myTeam", []), True)
    await fill(mine, s.get("myTeam", []), True)
    theirs = team_table("Enemy team", s.get("theirTeam", []), False)
    await fill(theirs, s.get("theirTeam", []), False)

    bans = s.get("bans") or {}
    ally_bans = [await st.champ_name(c) for c in bans.get("myTeamBans", []) if c and c > 0]
    enemy_bans = [await st.champ_name(c) for c in bans.get("theirTeamBans", []) if c and c > 0]
    if not ally_bans and not enemy_bans:  # some modes only expose bans through actions
        for a in acts:
            if a.get("type") == "ban" and a.get("completed") and (a.get("championId") or 0) > 0:
                (ally_bans if a.get("isAllyAction") else enemy_bans).append(await st.champ_name(a["championId"]))
    ban_line = Text(f"Bans  you: {', '.join(ally_bans) or '-'}   them: {', '.join(enemy_bans) or '-'}")

    parts = [header, guide, mine, theirs, ban_line]
    opts = await champ_options(s, st, me)
    if opts is not None:
        parts.insert(2, opts)
    for key, label, cmd in (("trades", "Champion trade", "trade"),
                            ("pickOrderSwaps", "Pick-order swap", "swap"),
                            ("positionSwaps", "Lane swap", "lane")):
        for tr in s.get(key) or []:
            if tr.get("state") == "RECEIVED":
                parts.append(Text(f"{label} request from cell {tr.get('cellId')} - "
                                  f"`{cmd} accept` / `{cmd} decline`", style="bold magenta"))
    return Group(*parts)


def friends_table(fs: list[dict], online_only: bool = True) -> Table:
    order = {"chat": 0, "dnd": 1, "away": 2, "mobile": 3, "offline": 4}
    t = Table(title="Friends", title_justify="left")
    t.add_column("Name")
    t.add_column("Status")
    t.add_column("Activity")
    shown = [f for f in fs if not online_only or f.get("availability") in ("chat", "away", "dnd")]
    for f in sorted(shown, key=lambda f: (order.get(f.get("availability"), 9), display_name(f).lower())):
        lol = f.get("lol") or {}
        activity = lol.get("gameStatus", "") if f.get("productName", "League") else ""
        if f.get("product") and f.get("product") != "league_of_legends":
            activity = f.get("productName") or f.get("product")
        style = {"chat": "green", "away": "yellow", "dnd": "red"}.get(f.get("availability"), "dim")
        t.add_row(display_name(f), Text(f.get("availability", ""), style=style), activity)
    return t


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
