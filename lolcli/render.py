"""Rich renderables shared by the one-shot CLI and the TUI."""
from __future__ import annotations

from rich.console import Group
from rich.table import Table
from rich.text import Text

from .api import champselect as cs
from .api.social import display_name
from .data.static import POSITION_LABEL, Static


def _secs(ms: float | int | None) -> str:
    s = int((ms or 0))
    return f"{s // 60}:{s % 60:02d}"


async def lobby(lob: dict, queue_name: str = "") -> Table:
    t = Table(title=f"Lobby - {queue_name or lob.get('gameConfig', {}).get('queueId')}",
              title_justify="left", expand=False)
    t.add_column("Player")
    t.add_column("Roles")
    t.add_column("")
    for m in lob.get("members", []):
        name = m.get("gameName") or m.get("summonerName") or "?"
        if m.get("gameTag") or m.get("tagLine"):
            name += f"#{m.get('gameTag') or m.get('tagLine')}"
        roles = ""
        if lob.get("gameConfig", {}).get("showPositionSelector"):
            roles = (f"{POSITION_LABEL.get(m.get('firstPositionPreference', ''), '-')} / "
                     f"{POSITION_LABEL.get(m.get('secondPositionPreference', ''), '-')}")
        flags = []
        if m.get("isLeader"):
            flags.append("leader")
        if m.get("summonerId") == (lob.get("localMember") or {}).get("summonerId"):
            flags.append("you")
        t.add_row(name, roles, ", ".join(flags))
    for inv in lob.get("invitations", []):
        if inv.get("state") == "Pending":
            t.add_row(Text(inv.get("toSummonerName") or str(inv.get("toSummonerId")), style="dim"),
                      "", Text("invited", style="dim"))
    return t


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


async def champ_select(s: dict, st: Static) -> Group:
    me = cs.my_cell(s)
    ph = cs.phase(s)
    acts = cs.all_actions(s)
    in_prog = [a for a in acts if a.get("isInProgress")]
    my_turn = [a for a in in_prog if a.get("actorCellId") == me]

    header = Text()
    header.append(f"{ph or 'CHAMP SELECT'}  {int(cs.time_left(s))}s", style="bold")
    if my_turn:
        header.append(f"   YOUR TURN: {my_turn[0]['type'].upper()}", style="bold black on yellow")
    elif in_prog:
        header.append("   waiting on " + ", ".join(
            f"cell {a['actorCellId']} ({a['type']})" for a in in_prog), style="dim")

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
    ally_bans = [await st.champ_name(c) for c in bans.get("myTeamBans", []) if c]
    enemy_bans = [await st.champ_name(c) for c in bans.get("theirTeamBans", []) if c]
    if not ally_bans and not enemy_bans:  # some modes only expose bans through actions
        for a in acts:
            if a.get("type") == "ban" and a.get("completed") and a.get("championId"):
                (ally_bans if a.get("isAllyAction") else enemy_bans).append(await st.champ_name(a["championId"]))
    ban_line = Text(f"Bans  you: {', '.join(ally_bans) or '-'}   them: {', '.join(enemy_bans) or '-'}")

    parts = [header, mine, theirs, ban_line]
    if s.get("benchEnabled"):
        bench = [await st.champ_name(b.get("championId")) for b in s.get("benchChampions", [])]
        parts.append(Text(f"Bench: {', '.join(bench) or '-'}   rerolls left: "
                          f"{(s.get('rerollsRemaining') if s.get('allowRerolling') else 0)}"))
    for kind, label in (("trades", "Trade"), ("pickOrderSwaps", "Pick-order swap")):
        for tr in s.get(kind, []):
            if tr.get("state") == "RECEIVED":
                parts.append(Text(f"{label} request from cell {tr.get('cellId')} "
                                  f"(id {tr.get('id')}) - `trade accept` / `trade decline`"
                                  if kind == "trades" else
                                  f"{label} request from cell {tr.get('cellId')} - `swap accept` / `swap decline`",
                                  style="bold magenta"))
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
