"""Every user command, shared by `lol <command>` and the TUI command bar.

A command is `async def f(ctx, args) -> str | rich renderable | None`.
Every action here is explicit and user-triggered: nothing loops, nothing
accepts or queues on its own.
"""
from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import aliases as user_aliases
from . import render
from .api import champselect as cs
from .api import gameflow, honor, lobby, market, perks, social, store
from .data.static import POSITION_LABEL, POSITIONS, Static, position
from .lcu import LCU, ClientNotRunning, LCUError


class UsageError(Exception):
    pass


@dataclass
class Ctx:
    lcu: LCU
    static: Static
    in_tui: bool = False


@dataclass
class Command:
    name: str
    func: Callable[[Ctx, list[str]], Awaitable[object]]
    usage: str
    help: str
    group: str
    aliases: tuple[str, ...] = field(default_factory=tuple)


REGISTRY: dict[str, Command] = {}
ALIASES: dict[str, str] = {}


def command(name: str, usage: str = "", help: str = "", group: str = "General", aliases=()):
    def deco(fn):
        REGISTRY[name] = Command(name, fn, usage, help, group, tuple(aliases))
        for a in aliases:
            ALIASES[a] = name
        return fn
    return deco


def take_flag(args: list[str], *names: str) -> bool:
    hit = False
    for n in names:
        while n in args:
            args.remove(n)
            hit = True
    return hit


def take_opt(args: list[str], name: str, greedy: bool = False) -> str | None:
    """Remove `name value` from args. greedy: value runs until the next --option."""
    if name not in args:
        return None
    i = args.index(name)
    j = i + 1
    if greedy:
        while j < len(args) and not args[j].startswith("--"):
            j += 1
    else:
        j = min(i + 2, len(args))
    if j == i + 1:
        raise UsageError(f"{name} needs a value")
    val = " ".join(args[i + 1:j])
    del args[i:j]
    return val


def need(args: list[str], n: int, usage: str) -> None:
    if len(args) < n:
        raise UsageError(f"usage: {usage}")


async def dispatch(ctx: Ctx, argv: list[str], _depth: int = 0):
    if not argv:
        return await cmd_help(ctx, [])
    user = user_aliases.load()
    word = argv[0].lower()
    if word in user and word not in REGISTRY and word not in ALIASES:
        if _depth > 5:
            raise UsageError(f"Alias '{word}' loops back on itself.")
        return await dispatch(ctx, shlex.split(user[word]) + list(argv[1:]), _depth + 1)
    name = ALIASES.get(word, word)
    cmd = REGISTRY.get(name)
    if not cmd:
        from . import smart
        return await smart.handle(ctx, list(argv))
    return await cmd.func(ctx, list(argv[1:]))


# --------------------------------------------------------------------- general
@command("help", "help [command]", "List commands", aliases=("?",))
async def cmd_help(ctx: Ctx, args: list[str]):
    if args:
        c = REGISTRY.get(ALIASES.get(args[0], args[0]))
        if not c:
            raise UsageError(f"Unknown command '{args[0]}'")
        al = f"  (aliases: {', '.join(c.aliases)})" if c.aliases else ""
        return f"{c.usage or c.name}\n  {c.help}{al}"
    t = Table(show_header=False, box=None, pad_edge=False)
    t.add_column(style="bold cyan", max_width=46)
    t.add_column(ratio=1)
    groups: dict[str, list[Command]] = {}
    for c in REGISTRY.values():
        groups.setdefault(c.group, []).append(c)
    for g, cmds in sorted(groups.items(), key=lambda kv: kv[0] == "Debug"):
        t.add_row(Text(g, style="bold underline"), "")
        for c in cmds:
            t.add_row(Text("  " + (c.usage or c.name)), Text(c.help))
    t.add_row(Text("Shortcuts (no command needed)", style="bold underline"), "")
    for usage, text in (
        ("  mid top / middle, support", "Lobby: set your lanes"),
        ("  lux mid morde top / lux, mf", "Swiftplay-style lobby: champion (+lane) per slot"),
        ("  ahri  (again: ahri)", "Champ select: hover for your ban/pick; same name again locks it in"),
        ("  top", "Champ select: ask whoever is top to swap lanes"),
        ("  accept / decline", "Champ select: answer incoming trade/lane/pick-order requests"),
    ):
        t.add_row(Text(usage), Text(text))
    return t


@command("status", "status", "Who you are, client phase, wallet", aliases=("st",))
async def cmd_status(ctx: Ctx, args):
    me = await gameflow.me(ctx.lcu)
    ph = await gameflow.phase(ctx.lcu)
    w = await store.wallet(ctx.lcu)
    name = f"{me.get('gameName')}#{me.get('tagLine')}" if me.get("gameName") else me.get("displayName")
    out = Text()
    out.append(f"{name}", style="bold")
    out.append(f"  lvl {me.get('summonerLevel')}   ")
    out.append(render.phase_text(ph), style="cyan")
    out.append(f"   BE {w['be'] if w['be'] is not None else '?'}   RP {w['rp'] if w['rp'] is not None else '?'}")
    return out


@command("tui", "tui", "Live full-screen view with a command bar (run from your shell)")
async def cmd_tui(ctx: Ctx, args):
    return "Run `lol tui` from your shell."


@command("watch", "watch", "Print events and ring the bell on match found / your turn (notify only)")
async def cmd_watch(ctx: Ctx, args):
    return "Run `lol watch` from your shell."


@command("copy", "copy [last|all|view]",
         "TUI: copy last output / whole log / live view (or drag-select + Ctrl+C, F4 = last)")
async def cmd_copy(ctx: Ctx, args):
    return "Copying works inside `lol tui`; in a normal terminal just select the text."


@command("alias", "alias [add <name> <command...> | rm <name>]",
         "Your own shortcuts, e.g. `alias add g queue start` then just `g`")
async def cmd_alias(ctx: Ctx, args):
    user = user_aliases.load()
    sub = args[0].lower() if args else "list"
    if sub == "list":
        t = Table(title="Aliases", title_justify="left")
        t.add_column("alias", style="bold cyan")
        t.add_column("runs")
        for k, v in user.items():
            t.add_row(k, v)
        if not user:
            t.add_row(Text("(none yet)", style="dim"), Text("alias add <name> <command...>", style="dim"))
        builtin = ", ".join(f"{a}={c}" for a, c in sorted(ALIASES.items()))
        return Group(t, Text(f"Built-in: {builtin}", style="dim"))
    if sub in ("add", "set"):
        need(args, 3, "alias add <name> <command...>")
        name = args[1].lower()
        if name in REGISTRY or name in ALIASES:
            raise UsageError(f"'{name}' is already a command - pick another name.")
        if name in POSITIONS:
            raise UsageError(f"'{name}' is a lane shortcut - pick another name.")
        try:
            ctx.static._resolve(name, await ctx.static.base_champions(), fuzzy=False)
            raise UsageError(f"'{name}' would hide a champion name - pick another name.")
        except ValueError:
            pass
        if not re.fullmatch(r"[a-z0-9_\-!?.]+", name):
            raise UsageError("Alias names are one word (letters, digits, - _ ! ? .).")
        expansion = " ".join(args[2:])
        first = shlex.split(expansion)[0].lower()
        if first not in REGISTRY and first not in ALIASES and first not in user:
            note = "  (it doesn't start with a command, so it'll be read as a shortcut like `mid top`)"
        else:
            note = ""
        user[name] = expansion
        user_aliases.save(user)
        return f"`{name}` now runs `{expansion}`.{note}"
    if sub in ("rm", "remove", "del", "delete"):
        need(args, 2, "alias rm <name>")
        name = args[1].lower()
        if name not in user:
            raise UsageError(f"No alias '{name}'.")
        del user[name]
        user_aliases.save(user)
        return f"Removed alias `{name}`."
    raise UsageError("usage: alias [add <name> <command...> | rm <name>]")


@command("custom", "custom [<mode or id>] [--name N] [--password P]",
         "Custom games: list them, or make one (`custom draft`, `custom aram`, `custom 3100`)",
         group="Lobby & queue")
async def cmd_custom(ctx: Ctx, args):
    if not args:
        return await cmd_queues(ctx, ["custom"])
    name = take_opt(args, "--name", greedy=True)
    password = take_opt(args, "--password") or ""
    want = " ".join(args).lower()
    if want in ("practice", "pt", "practicetool"):
        return await cmd_lobby(ctx, ["practice"])
    qs = [q for q in await lobby.queues(ctx.lcu) if lobby.kind(q) == "custom"]
    if want.isdigit():
        q = next((q for q in qs if q["id"] == int(want)), None)
        if not q:
            raise UsageError(f"{want} isn't an open custom-game queue. `custom` lists them.")
    else:
        # word match against custom queue names; "draft" etc. prefer Summoner's Rift
        words = want.replace("blind", "blind pick").replace("draft", "draft pick").split()
        hits = [q for q in qs if all(w in lobby.label(q).lower() for w in words)]
        if not hits and want in ("aram", "ha", "howling"):
            hits = [q for q in qs if q.get("gameMode") == "ARAM"]
        if not hits:
            raise UsageError(f"No custom game matches '{want}'. `custom` lists them.")
        hits.sort(key=lambda q: (not lobby.label(q).startswith("SR"), q["id"]))
        q = hits[0]
    extra = (["--name", name] if name else []) + (["--password", password] if password else [])
    return await cmd_lobby(ctx, [str(q["id"])] + extra)


@command("launch", "launch", "Start League through the Riot Client (log in there once)")
async def cmd_launch(ctx: Ctx, args):
    exe = gameflow.launch()
    return f"Started {exe}. Once you're logged in, run `lol ux hide` to drop the client window."


@command("close", "close [lol] [--force]",
         "Close League and the Riot Client (`close lol`: only League). Refuses in a game / matchmade champ select",
         aliases=("shutdown", "quit"))
async def cmd_close(ctx: Ctx, args):
    from .lcu import riotclient
    rest = list(args)
    force = take_flag(rest, "--force", "-f")
    lol_only = bool(rest) and rest[0].lower() in ("lol", "league", "client")
    out = []
    try:
        phase = await gameflow.phase(ctx.lcu)
    except ClientNotRunning:
        phase = None
    if phase is not None and not force:
        if phase in ("InProgress", "GameStart", "Reconnect"):
            raise UsageError("You're in a game - closing now would leave it. Add --force if you mean it.")
        if phase == "ChampSelect":
            s = await cs.session(ctx.lcu) or {}
            if not s.get("showQuitButton"):
                raise UsageError("You're in champ select of a matchmade game - closing is a dodge. "
                                 "Add --force if you mean it.")
        if phase == "ReadyCheck":
            raise UsageError("A match was found - `decline` it first (or add --force).")
    if phase is not None:
        if phase == "Matchmaking":
            out.append("Left the queue.")
        await ctx.lcu.post("/process-control/v1/process/quit")
        out.append("League client closed.")
    else:
        out.append("League client wasn't running.")
    if not lol_only:
        if riotclient.running() and await riotclient.quit_client():
            out.append("Riot Client closed.")
        elif not riotclient.running():
            out.append("Riot Client wasn't running.")
        else:
            out.append("Couldn't reach the Riot Client - close it from the tray.")
    out.append("`launch` starts everything again.")
    return " ".join(out)


@command("ux", "ux hide|show", "Close the client window (it keeps running; the TUI keeps it closed - F9) or bring it back")
async def cmd_ux(ctx: Ctx, args):
    need(args, 1, "ux hide|show")
    running = await gameflow.ux_running(ctx.lcu)
    if args[0] in ("hide", "off", "kill", "close"):
        keep = (" The TUI keeps it closed when the client tries to reopen it (ready check, "
                "champ select...)." if ctx.in_tui else
                " Note: the client reopens it by itself at the ready check / champ select - "
                "the TUI (`lol tui`, F9) keeps it closed.")
        if not running:
            return "The client window is already closed." + (keep if ctx.in_tui else "")
        await gameflow.hide_ux(ctx.lcu)
        return "Client window closed - the client keeps running in the background." + keep \
            + "  `ux show` brings it back."
    if running:
        await ctx.lcu.post("/riotclient/ux-show")
        return "Client window brought to the front."
    await gameflow.show_ux(ctx.lcu)
    return "Client window reopened."


@command("api", "api METHOD /path [json]", "Raw LCU request (debugging)", group="Debug")
async def cmd_api(ctx: Ctx, args):
    need(args, 2, "api METHOD /path [json]")
    body = json.loads(" ".join(args[2:])) if len(args) > 2 else None
    # Git Bash/MSYS rewrites "/lol-x" into "C:/Program Files/Git/lol-x" - undo that
    path = re.sub(r"^[A-Za-z]:[/\\].*?/Git(?=/)", "", args[1].replace("\\", "/"))
    res = await ctx.lcu.request(args[0].upper(), path, json_body=body)
    return json.dumps(res, indent=2, ensure_ascii=False) if res is not None else "(no content)"


# ---------------------------------------------------------------------- lobby
@command("queues", "queues [custom|all]",
         "Queues you can join now (`custom` for custom games, `all` for everything)",
         group="Lobby & queue")
async def cmd_queues(ctx: Ctx, args):
    mode = args[0].lower() if args else ""
    qs = await lobby.queues(ctx.lcu, available_only=True)
    if mode == "all":
        show = qs
    elif mode in ("custom", "customs"):
        show = [q for q in qs if lobby.kind(q) == "custom"]
    else:
        show = [q for q in qs if lobby.kind(q) in ("play", "tft")]
    t = Table(title="Custom games" if mode.startswith("custom") else "Queues", title_justify="left")
    for c in ("id", "name", "mode", "kind"):
        t.add_column(c)
    for q in show:
        k = lobby.kind(q)
        t.add_row(str(q["id"]), lobby.label(q), q.get("gameMode", ""),
                  Text(k, style="dim" if k not in lobby.PLAYABLE else ""))
    names = [k for k in ("draft", "ranked", "flex", "aram", "mayhem", "swift", "arena", "tft")
             if k in lobby.QUEUE_ALIASES]
    if mode.startswith("custom"):
        hint = "Make one: `custom draft`, `custom aram`, `custom 3100` (+ --name / --password)"
    else:
        hint = "`lobby <id|name>` - shortcuts: " + ", ".join(names) + "  ·  `custom` for custom games"
    return Group(t, Text(hint, style="dim"))


@command("lobby", "lobby [<queue> [--name N] [--password P] | practice [multi] | leave | start]",
         "Show the lobby, create one (queue id, name or shortcut; custom-game queues work too), "
         "Practice Tool, leave, or start a custom",
         group="Lobby & queue")
async def cmd_lobby(ctx: Ctx, args):
    if not args or args[0].lower() in ("status", "show", "info"):
        lob = await lobby.get(ctx.lcu)
        if not lob:
            return "Not in a lobby. `lobby <queue>` to make one (see `queues`)."
        qname = ""
        try:
            q = await lobby.resolve_queue(ctx.lcu, str(lob.get("gameConfig", {}).get("queueId")),
                                          joinable=False)
            qname = lobby.label(q)
        except ValueError:
            pass
        return await render.lobby(lob, qname, ctx.static, await lobby.member_names(ctx.lcu, lob),
                                  searching=(await _search(ctx)).get("searchState") == "Searching")
    sub = args[0].lower()
    if sub == "leave":
        await _lobby(ctx)
        await lobby.leave(ctx.lcu)
        return "Left the lobby."
    if sub in ("practice", "practicetool", "pt"):
        size = 5 if take_flag(args, "--multi", "multi") else 1
        await lobby.create_practice_tool(ctx.lcu, team_size=size)
        return ("Practice Tool lobby created" + (" (up to 5 per team)" if size > 1 else "") +
                ". `lobby start` to go to champ select.")
    if sub == "start":
        lob = await _lobby(ctx, leader=True)
        if not lob.get("gameConfig", {}).get("isCustom"):
            raise UsageError("This isn't a custom game - use `queue start` to find a match.")
        reasons = lobby.explain_restrictions(lob, await lobby.member_names(ctx.lcu, lob))
        if reasons:
            raise UsageError("Can't start: " + "; ".join(reasons))
        await lobby.start_custom(ctx.lcu)
        return "Starting champ select."
    name = take_opt(args, "--name", greedy=True)
    password = take_opt(args, "--password") or ""
    q = await lobby.resolve_queue(ctx.lcu, " ".join(args))
    try:
        if lobby.kind(q) == "custom":
            if not name:
                me = await gameflow.me(ctx.lcu)
                name = f"{me.get('gameName') or 'lolcli'} game"
            await lobby.create_custom(ctx.lcu, q, name, password)
            return (f"Custom lobby '{lobby.safe_lobby_name(name)}' created: {lobby.label(q)} ({q['id']})"
                    f"{' with a password' if password else ''}. `invite <friend>`, then `lobby start`.")
        await lobby.create(ctx.lcu, q["id"])
    except LCUError as e:
        reasons = {
            "INVALID_LOBBY_NAME": "the lobby name isn't allowed - try `--name <letters and numbers>`",
            "INVALID_PASSWORD": "the password isn't allowed",
        }
        why = reasons.get(e.message, "it may need a higher account level, a full premade, "
                                     "or not be open for you")
        raise UsageError(f"The client refused to make a {lobby.label(q)} ({q['id']}) lobby "
                         f"({e.message}): {why}.")
    hint = ("  Type your lanes, e.g. `mid top`." if q.get("showPositionSelector") else
            "  Type your picks, e.g. `lux mid yone top`." if q.get("showQuickPlaySlotSelection") else "")
    return f"Lobby created: {lobby.label(q)} ({q['id']}).{hint}"


# word -> difficulty codes in preference order (the client renames these between patches)
DIFFICULTIES = {
    "intro": ["RSINTRO", "INTRO"], "easy": ["RSBEGINNER", "EASY"], "beginner": ["RSBEGINNER", "EASY"],
    "medium": ["RSINTERMEDIATE", "MEDIUM"], "intermediate": ["RSINTERMEDIATE", "MEDIUM"],
    "hard": ["HARD", "RSDOOMBOTS", "RSINTERMEDIATE"],
}
DIFF_LABEL = {"RSINTRO": "intro", "INTRO": "intro", "RSBEGINNER": "beginner", "EASY": "easy",
              "RSINTERMEDIATE": "intermediate", "MEDIUM": "medium", "HARD": "hard", "RSDOOMBOTS": "doom"}


@command("leave", "leave", "Leave the lobby (stops the queue; in custom champ select: quit it)",
         group="Lobby & queue", aliases=("exit",))
async def cmd_leave(ctx: Ctx, args):
    phase = await gameflow.phase(ctx.lcu)
    if phase == "ChampSelect":
        s = await cs.session(ctx.lcu) or {}
        if not s.get("showQuitButton"):
            raise UsageError("You're in champ select of a matchmade game - leaving now is a dodge "
                             "(penalty). Close the client (`ux show`, then quit) if you really mean it.")
        if cs.phase(s) == "GAME_STARTING":
            raise UsageError("Too late - the game is starting.")
        if s.get("isLegacyChampSelect") and s.get("isSpectating"):
            await ctx.lcu.post("/lol-lobby/v1/lobby/custom/cancel-champ-select")
        else:
            await ctx.lcu.post("/lol-lobby-team-builder/champ-select/v1/session/quit")
        warn = ("  (Final countdown: the game may still start.)" if cs.phase(s) == "FINALIZATION" else "")
        return "Left champ select." + warn
    if phase in ("InProgress", "GameStart", "Reconnect"):
        raise UsageError("You're in a game.")
    return await cmd_lobby(ctx, ["leave"])


@command("bot", "bot add [champ|random] [easy|medium] [team1|team2] [lane] | bot remove <champ> | bot list",
         "Custom games: add/remove bots", group="Lobby & queue")
async def cmd_bot(ctx: Ctx, args):
    sub = args[0].lower() if args else "list"
    rest = args[1:]
    bots = [b for b in await lobby.available_bots(ctx.lcu) if b.get("active", True)]
    if sub == "list":
        if not bots:
            return "No bots available (are you in a custom lobby with bots enabled?)."
        names = sorted([await ctx.static.champ_name(b["id"]) for b in bots])
        return f"{len(names)} bot champions: " + ", ".join(names)
    lob = await lobby.get(ctx.lcu)
    if not lob or not lob.get("gameConfig", {}).get("isCustom"):
        raise UsageError("Bots only work in custom games (`queues custom`, `lobby <id>`).")
    if sub == "add":
        team = "200"
        word = "medium"
        lane = None
        champ_q = []
        for a in rest:
            al = a.lower()
            if al in ("team1", "t1", "blue", "100"):
                team = "100"
            elif al in ("team2", "t2", "red", "200"):
                team = "200"
            elif al in DIFFICULTIES:
                word = al
            elif al in POSITIONS and POSITIONS[al] in lobby.BOT_LANES:
                lane = POSITIONS[al]
            else:
                champ_q.append(a)
        offered = {d for b in bots for d in b.get("botDifficulties") or []}
        diff = next((d for d in DIFFICULTIES[word] if d in offered), None)
        if diff is None:
            raise UsageError(f"No {word} bots here. Offered: "
                             + ", ".join(sorted(DIFF_LABEL.get(d, d.lower()) for d in offered)))
        pool = {b["id"] for b in bots if diff in (b.get("botDifficulties") or [])}
        if not champ_q or champ_q == ["random"]:
            import random
            taken = {m.get("botChampionId") for _, m in lobby.bots_in(lob)}
            champ = random.choice(sorted(pool - taken) or sorted(pool))
        else:
            champ = await ctx.static.champ_id(" ".join(champ_q), pool)
        lane = await lobby.add_bot(ctx.lcu, champ, diff, team, lane)
        return (f"Added {DIFF_LABEL.get(diff, diff.lower())} {await ctx.static.champ_name(champ)} bot "
                f"to team {1 if team == '100' else 2} ({POSITION_LABEL.get(lane, lane)}).")
    if sub in ("remove", "rm", "kick"):
        need(rest, 1, "bot remove <champion>")
        cid = await ctx.static.champ_id(" ".join(rest))
        target = next(((t, m) for t, m in lobby.bots_in(lob) if m.get("botChampionId") == cid), None)
        if not target:
            raise UsageError(f"No {await ctx.static.champ_name(cid)} bot in the lobby.")
        await lobby.remove_bot(ctx.lcu, *target)
        return f"Removed the {await ctx.static.champ_name(cid)} bot."
    raise UsageError("usage: bot add [champion] [difficulty] [team1|team2] | bot remove <champion> | bot list")


def _my_custom_team(lob: dict) -> str | None:
    gc = lob.get("gameConfig", {})
    pu = (lob.get("localMember") or {}).get("puuid")
    for team, key in (("100", "customTeam100"), ("200", "customTeam200")):
        if any(m.get("puuid") == pu for m in gc.get(key) or []):
            return team
    return None


@command("team", "team [1|2|spec]", "Custom games: move to team 1 / 2 / spectators (no argument: switch sides)",
         group="Lobby & queue", aliases=("switch", "side", "swapteam"))
async def cmd_team(ctx: Ctx, args):
    lob = await _lobby(ctx)
    gc = lob.get("gameConfig", {})
    if not gc.get("isCustom"):
        raise UsageError("Switching teams only works in custom games.")
    mine = _my_custom_team(lob)
    if args:
        team = {"1": "100", "2": "200", "blue": "100", "red": "200", "t1": "100", "t2": "200",
                "100": "100", "200": "200", "spec": "spectator", "spectate": "spectator",
                "spectator": "spectator", "spectators": "spectator"}.get(args[-1].lower())
        if not team:
            raise UsageError("usage: team 1|2|spec  (or just `team` to switch sides)")
        if team == "spectator":
            await lobby.switch_team(ctx.lcu, "spectator")
            return "Moved to spectators."
    else:
        team = "200" if mine == "100" else "100"
    label = "1" if team == "100" else "2"
    if team == mine:
        return f"You're already on team {label}."
    size = gc.get("maxTeamSize") or 5
    if len(gc.get(f"customTeam{team}") or []) >= size:
        raise UsageError(f"Team {label} is full.")
    await lobby.switch_team(ctx.lcu, team)
    return f"Moved to team {label}."


@command("roles", "roles <first> [second]", "Pre-queue position preferences (draft/ranked)",
         group="Lobby & queue", aliases=("role", "pos"))
async def cmd_roles(ctx: Ctx, args):
    need(args, 1, "roles <first> [second]")
    lob = await _lobby(ctx)
    if not lob.get("gameConfig", {}).get("showPositionSelector"):
        raise UsageError("This lobby has no lane selection.")
    first = position(args[0])
    second = position(args[1]) if len(args) > 1 else ("UNSELECTED" if first == "FILL" else "FILL")
    await lobby.set_positions(ctx.lcu, first, second)
    return f"Roles: {POSITION_LABEL[first]} / {POSITION_LABEL[second]}"


@command("slot", "slot <1|2> <champion> [role]",
         "Swiftplay-style champion slots (or just type `lux mid morde top`)",
         group="Lobby & queue")
async def cmd_slot(ctx: Ctx, args):
    need(args, 1, "slot <1|2> <champion> [role]  (or just type `lux mid yone top`)")
    from . import smart
    lob = await _lobby(ctx)
    if not lob.get("gameConfig", {}).get("showQuickPlaySlotSelection"):
        raise UsageError("This lobby has no champion slots (that's Swiftplay-style queues).")
    if not args[0].isdigit():
        return await smart.handle(ctx, list(args))
    need(args, 2, "slot <1|2> <champion> [role]")
    idx = int(args[0]) - 1
    slots = await lobby.player_slots(ctx.lcu)
    if not 0 <= idx < max(len(slots), 2):
        raise UsageError(f"Slots are 1-{max(len(slots), 2)}.")
    items = await smart.parse(ctx.static, args[1:])
    champs = [v for k, v in items if k == "champ"]
    lanes = [v for k, v in items if k == "lane"]
    if len(champs) != 1:
        raise UsageError("usage: slot <1|2> <champion> [role]")
    champ = champs[0]
    have = await store.champions_owned(ctx.lcu)
    info = have.get(champ, {})
    if not ((info.get("ownership") or {}).get("owned") or info.get("freeToPlay")):
        raise UsageError(f"You don't own {await ctx.static.champ_name(champ)} and it isn't free this week.")
    while len(slots) <= idx:
        slots.append({"championId": 0, "skinId": 0, "positionPreference": "UNSELECTED",
                      "perks": "", "spell1": 0, "spell2": 0})
    slot = dict(slots[idx], championId=champ, skinId=champ * 1000)
    if lanes:
        slot["positionPreference"] = lanes[0]
    slots[idx] = smart.fix_spells(slot)
    await lobby.set_player_slots(ctx.lcu, slots)
    return f"Slot {idx + 1}: {await ctx.static.champ_name(champ)} " \
           f"({POSITION_LABEL.get(slot.get('positionPreference', ''), '-')})"


@command("queue", "queue [start|stop]", "Start or stop matchmaking (no argument: show search state)",
         group="Lobby & queue", aliases=("q",))
async def cmd_queue(ctx: Ctx, args):
    sub = args[0].lower() if args else "status"
    if sub in ("start", "find", "go"):
        lob = await lobby.get(ctx.lcu)
        if not lob:
            raise UsageError("Make a lobby first (`lobby <queue>`).")
        if (await _search(ctx)).get("searchState") == "Searching":
            raise UsageError("Already searching. `decline` or `queue stop` to stop.")
        if not (lob.get("localMember") or {}).get("allowedStartActivity", True):
            raise UsageError("Only the party leader can start the queue.")
        if lob.get("gameConfig", {}).get("isCustom"):
            raise UsageError("This is a custom game - it doesn't queue. Fill the teams "
                             "(`bot add`, `invite`) and use `lobby start`.")
        reasons = lobby.explain_restrictions(lob, await lobby.member_names(ctx.lcu, lob))
        if reasons:
            raise UsageError("Can't queue: " + "; ".join(reasons))
        try:
            await lobby.search_start(ctx.lcu)
        except LCUError as e:
            lob = await lobby.get(ctx.lcu) or {}
            reasons = lobby.explain_restrictions(lob)
            state = await ctx.lcu.get("/lol-lobby/v2/lobby/matchmaking/search-state", allow_404=True) or {}
            pen = (state.get("lowPriorityData") or {}).get("penaltyTimeRemaining") or 0
            if pen:
                reasons.append(f"low-priority queue penalty: {int(pen)}s left")
            raise UsageError(f"Can't queue ({e.message})" + (": " + "; ".join(reasons) if reasons else "."))
        return "Searching. When a match pops, run `accept` (or press F2 in the TUI)."
    if sub in ("stop", "cancel", "leave"):
        if (await _search(ctx)).get("searchState") != "Searching":
            raise UsageError("You're not in queue.")
        await lobby.search_stop(ctx.lcu)
        return "Stopped searching."
    st = await _search(ctx)
    return render.search(st) if st.get("searchState") == "Searching" or st.get("readyCheck") \
        else "Not searching."


async def _lobby(ctx: Ctx, leader: bool = False) -> dict:
    lob = await lobby.get(ctx.lcu)
    if not lob:
        raise UsageError("You're not in a lobby.")
    if leader and not (lob.get("localMember") or {}).get("isLeader"):
        raise UsageError("Only the party leader can do that.")
    return lob


async def _search(ctx: Ctx) -> dict:
    """Matchmaking state ({} when not searching): searchState, readyCheck, ..."""
    return await lobby.search_state(ctx.lcu) or {}


def _ready_pending(st: dict) -> bool:
    rc = st.get("readyCheck") or {}
    return rc.get("state") == "InProgress" and rc.get("playerResponse", "None") == "None"


@command("find", "find", "Same as `queue start`", group="Lobby & queue")
async def cmd_find(ctx, args):
    return await cmd_queue(ctx, ["start"])


@command("cancel", "cancel", "Same as `queue stop`", group="Lobby & queue")
async def cmd_cancel(ctx, args):
    return await cmd_queue(ctx, ["stop"])


async def _respond_swaps(ctx: Ctx, accept: bool) -> str | None:
    """In champ select, accept/decline answers incoming trade / lane / pick-order requests."""
    s = await cs.session(ctx.lcu)
    if not s:
        return None
    done = []
    for key, url, label in (("trades", "champion-swaps", "champion trade"),
                            ("positionSwaps", "position-swaps", "lane swap"),
                            ("pickOrderSwaps", "pick-order-swaps", "pick-order swap")):
        for w in s.get(key) or []:
            if w.get("state") == "RECEIVED":
                await cs.swap_respond(ctx.lcu, url, w["id"], accept)
                done.append(label)
    if not done:
        raise UsageError("No incoming swap requests to answer.")
    return f"{'Accepted' if accept else 'Declined'}: " + ", ".join(done)


@command("accept", "accept", "Accept a found match, a party invite, or (in champ select) swap requests", group="Lobby & queue", aliases=("a",))
async def cmd_accept(ctx: Ctx, args):
    phase = await gameflow.phase(ctx.lcu)
    if phase == "ChampSelect":
        return await _respond_swaps(ctx, True)
    st = await _search(ctx)
    if _ready_pending(st):
        await lobby.accept(ctx.lcu)
        return "Accepted."
    if (st.get("readyCheck") or {}).get("playerResponse") == "Accepted":
        raise UsageError("You already accepted - waiting for the others.")
    if st.get("searchState") == "Searching":
        raise UsageError("No match found yet - still searching.")
    if await social.received_invites(ctx.lcu):
        return await cmd_invites(ctx, ["accept"])
    raise UsageError("Nothing to accept (no match found, no party invite).")


@command("decline", "decline", "Decline a found match; while searching: leave the queue; in champ select: decline swap requests", group="Lobby & queue")
async def cmd_decline(ctx: Ctx, args):
    phase = await gameflow.phase(ctx.lcu)
    if phase == "ChampSelect":
        return await _respond_swaps(ctx, False)
    st = await _search(ctx)
    if _ready_pending(st):
        await lobby.decline(ctx.lcu)
        return "Declined the match."
    if (st.get("readyCheck") or {}).get("state") == "InProgress":
        raise UsageError("You already answered this ready check.")
    if st.get("searchState") == "Searching":
        await lobby.search_stop(ctx.lcu)
        return "Stopped searching."
    if await social.received_invites(ctx.lcu):
        return await cmd_invites(ctx, ["decline"])
    raise UsageError("Nothing to decline (no queue, no party invite).")


@command("reconnect", "reconnect", "Reconnect to a running game", group="Lobby & queue")
async def cmd_reconnect(ctx: Ctx, args):
    if await gameflow.phase(ctx.lcu) != "Reconnect":
        raise UsageError("There's no game waiting for you to reconnect.")
    await gameflow.reconnect(ctx.lcu)
    return "Reconnecting."


@command("again", "again", "Play again (back to lobby after a game)", group="Lobby & queue",
         aliases=("playagain",))
async def cmd_again(ctx: Ctx, args):
    if await gameflow.phase(ctx.lcu) not in ("WaitingForStats", "PreEndOfGame", "EndOfGame"):
        raise UsageError("`again` works after a game ends.")
    await gameflow.play_again(ctx.lcu)
    return "Back to the lobby."


@command("honor", "honor [<name | champion | lane | top frag | #> | skip]",
         "Post-game: honor (commend) a player - e.g. `honor top frag`, `honor jg`, `honor lux`, `honor enemy mid`",
         group="Lobby & queue", aliases=("commend", "hon"))
async def cmd_honor(ctx: Ctx, args):
    b = await honor.ballot(ctx.lcu)
    if not b:
        phase = await gameflow.phase(ctx.lcu)
        if phase in ("WaitingForStats", "PreEndOfGame"):
            raise UsageError("The honor vote isn't open yet - try again in a moment.")
        if phase == "EndOfGame":
            raise UsageError("The honor vote is over for this game.")
        raise UsageError("Honor opens on the post-game screen after a matchmade game "
                         "(not customs, practice tool, Arena or TFT).")
    cands = await honor.candidates(ctx.lcu, ctx.static, b)
    left = honor.votes_left(b)
    if not args:
        return render.honor_ballot(cands, left)
    if args[0].lower() in ("skip", "done", "none", "submit", "finish"):
        if left <= 0 and b.get("honoredPlayers"):
            return "Already done - your honor vote was sent."
        await honor.submit(ctx.lcu)
        return "Honor ballot submitted." if b.get("honoredPlayers") else "Skipped honor."
    if left <= 0:
        raise UsageError("You've used your honor vote(s) for this game.")
    try:
        c = honor.select(cands, list(args), await ctx.static.base_champions())
    except honor.NoMatch as e:
        raise UsageError(str(e)) from None
    if c.honored:
        raise UsageError(f"You already honored {c.label()}.")
    await honor.vote(ctx.lcu, c.puuid)
    left -= 1
    extra = ""
    words = "".join(args).lower().replace(" ", "")
    if words in honor.STAT_PICKS or words.removeprefix("enemy") in honor.STAT_PICKS:
        extra = f" - {c.kda_text}" if c.kda_text else ""
    if left <= 0:
        await honor.submit(ctx.lcu)
        return f"Honored {c.label()}{extra}."
    return f"Honored {c.label()}{extra}. {left} vote{'s' if left != 1 else ''} left (`honor skip` to finish)."


@command("suggest", "suggest [lane]",
         "Champ select: guess each enemy's lane and suggest picks for you (comfort + team comp)",
         group="Champ select", aliases=("who", "recommend", "sug", "predict", "enemies", "counter"))
async def cmd_suggest(ctx: Ctx, args):
    from . import draft
    s = await cs.session(ctx.lcu)
    if not s:
        raise UsageError("Only in champ select (`champs <lane>` lists your champions any time).")
    if not draft.lanes_matter(s):
        raise UsageError("No lanes in this mode - nothing to predict." +
                         (" `bench` shows the available champions." if cs.has_bench(s) else ""))
    lane = None
    if args:
        lane = POSITIONS.get(args[0].lower())
        if lane not in draft.LANES:
            raise UsageError("Which lane? top, jungle, mid, bot or support.")
    guesses, picks, info = await draft.context(ctx.lcu, ctx.static, s, lane, limit=8)
    enemies = draft.enemy_champions(s)

    parts = []
    t = Table(title="Enemy lanes (guessed)", title_justify="left", show_header=False, box=None, padding=(0, 2))
    t.add_column(style="bold")
    t.add_column()
    t.add_column(style="dim")
    by_lane = {g.lane: (cell, g) for cell, g in guesses.items()}
    for ln in draft.LANES:
        if ln in by_lane:
            cell, g = by_lane[ln]
            cid, locked = enemies.get(cell, (0, False))
            t.add_row(POSITION_LABEL.get(ln, ln), await ctx.static.champ_name(cid) if cid else "?",
                      ("likely" if g.sure else "best guess") + ("" if locked else ", not locked"))
        else:
            t.add_row(POSITION_LABEL.get(ln, ln), Text("not picked yet", style="dim"), "")
    parts.append(t)
    parts.append(Text(""))
    if picks:
        parts.append(render.suggestions_text(picks, info))
    else:
        parts.append(Text(f"No champions to suggest for {info.get('label') or 'you'} "
                          "(none of yours fit, or they're banned/taken).", style="yellow"))
    need = info.get("need") or []
    if need:
        words = {"magic": "magic damage", "physical": "physical damage", "frontline": "a frontline",
                 "cc": "more crowd control"}
        parts.append(Text("Your team could use " + ", ".join(words[n] for n in need) + ".", style="cyan"))
    elif info.get("allies", 0) < 2:
        parts.append(Text("Few teammates have picked yet, so this is mostly your comfort picks.", style="dim"))
    parts.append(Text("Lanes are guessed from each champion's usual lanes (Smite = jungle). Picks weigh "
                      "your mastery, the lane and your team's needs - the client has no win-rate data. "
                      "`suggest <lane>` for another lane.", style="dim"))
    return Group(*parts)


@command("champs", "champs [lane]",
         "Champions you can pick for a lane - no lane: the lane(s) you chose (champ select / lobby roles / Swiftplay picks)",
         group="Champ select", aliases=("pool", "mychamps", "canplay", "lanechamps"))
async def cmd_champs(ctx: Ctx, args):
    from . import smart
    s = await cs.session(ctx.lcu)
    if args:
        lane = POSITIONS.get(args[0].lower())
        if not lane or lane in ("FILL", "UNSELECTED"):
            raise UsageError("Which lane? top, jungle, mid, bot or support.")
        return await smart.lane_pool(ctx, lane, s)

    lanes: list[str] = []
    where = ""
    hint = None
    if s:
        lane = ((cs.my_player(s) or {}).get("assignedPosition") or "").upper()
        if lane:
            lanes, where = [lane], "your assigned lane"
    else:
        lob = await lobby.get(ctx.lcu)
        if lob:
            me = lob.get("localMember") or {}
            gc = lob.get("gameConfig") or {}
            if gc.get("showQuickPlaySlotSelection"):
                lanes = [(sl.get("positionPreference") or "").upper() for sl in me.get("playerSlots") or []]
                where = "your Swiftplay picks"
                hint = "`<champion> {word}` puts it in a pick slot (e.g. `lux {word}`)."
            elif gc.get("showPositionSelector"):
                lanes = [(me.get("firstPositionPreference") or "").upper(),
                         (me.get("secondPositionPreference") or "").upper()]
                where = "your roles"
                hint = "You pick in champ select (type the name there). Change lanes with `mid top` etc."
    lanes = list(dict.fromkeys(l for l in lanes if l and l not in ("FILL", "UNSELECTED", "NONE")))
    if not lanes:
        raise UsageError("No lane chosen yet - `champs mid` (or set roles first: `mid top`).")
    parts = []
    for lane in lanes:
        try:
            parts.append(await smart.lane_pool(ctx, lane, s, hint))
        except UsageError as e:
            parts.append(Text(str(e), style="yellow"))
        parts.append(Text(""))
    head = Text(f"Lanes from {where}: " + ", ".join(POSITION_LABEL.get(l, l.title()) for l in lanes), style="dim")
    return Group(head, *parts[:-1])


@command("ready", "ready [on|off]",
         "Party member: ready up (again or `off` to unready). Leader: starts the queue. F5 in the TUI",
         group="Lobby & queue", aliases=("r", "rdy"))
async def cmd_ready(ctx: Ctx, args, _unready: bool = False):
    lob = await _lobby(ctx)
    me = lob.get("localMember") or {}
    if (await _search(ctx)).get("searchState") == "Searching":
        raise UsageError("You're already in queue.")
    if me.get("isLeader"):
        # ready is a courtesy signal - the client lets the leader queue regardless
        return await cmd_queue(ctx, ["start"])
    word = (args[0].lower() if args else "")
    if word in ("off", "no", "0", "false", "unready") or _unready:
        want = False
    elif word in ("on", "yes", "1", "true"):
        want = True
    else:
        want = not me.get("ready")          # toggle, like the client's button
    if bool(me.get("ready")) == want:
        return "You're already ready." if want else "You're not ready."
    await lobby.set_ready(ctx.lcu, want)
    return "Ready - waiting for the leader to start." if want else "Not ready."


@command("unready", "unready", "Party member: take back your ready", group="Lobby & queue")
async def cmd_unready(ctx: Ctx, args):
    return await cmd_ready(ctx, ["off"])


@command("prio", "prio", "Priority (in-demand) roles in this lobby, and your champions for them",
         group="Lobby & queue", aliases=("priority", "priorityrole"))
async def cmd_prio(ctx: Ctx, args):
    from . import smart
    lob = await _lobby(ctx)
    prio = [p.upper() for p in lob.get("scarcePositions") or []]
    if not prio:
        raise UsageError("This lobby has no priority role right now (every role queues the same).")
    names = " · ".join(POSITION_LABEL.get(p, p.title()) for p in prio)
    pool = await smart.lane_pool(ctx, prio[0], None, "`<champion> {word}` puts it in a pick slot (e.g. `lux {word}`).")
    return Group(Text(f"Priority role: {names} - play one of these for a faster queue.", style="bold yellow"),
                 pool)


# ---------------------------------------------------------------- champ select
async def _session(ctx: Ctx) -> dict:
    s = await cs.session(ctx.lcu)
    if not s:
        raise UsageError("Not in champ select.")
    return s


@command("cs", "cs", "Show champ select (teams, bans, timer, whose turn)", group="Champ select")
async def cmd_cs(ctx: Ctx, args):
    return await render.champ_select(await _session(ctx), ctx.static)


async def _pick_or_ban(ctx: Ctx, kind: str, query: str, lock: bool, lock_if_same: bool = False) -> str:
    """Hover (and optionally lock) a ban/pick, then re-read champ select to confirm it happened.

    lock_if_same: typing the champion you're already hovering locks it in.
    """
    s = await _session(ctx)
    action = cs.my_action(s, kind)
    if not action:
        raise UsageError(f"You have no {kind} to make.")
    if kind == "ban" and cs.phase(s) == "PLANNING":
        raise UsageError("Bans open after the planning phase - for now you can declare your pick "
                         "(just type the champion).")
    champ = await ctx.static.champ_id(query)  # resolve the name first (never silently swap)
    name = await ctx.static.champ_name(champ)
    if champ in cs.banned_ids(s):
        raise UsageError(f"{name} is already banned.")
    if champ in cs.locked_ids(s, exclude_cell=cs.my_cell(s)):
        raise UsageError(f"{name} is already {'picked' if kind == 'pick' else 'locked in by someone'}.")
    pool = await (cs.bannable(ctx.lcu) if kind == "ban" else cs.pickable(ctx.lcu))
    if pool:
        champ = await ctx.static.champ_id(str(champ), pool)  # maps mode variants, rejects unavailable
    # typing the same champion again locks it - but only if the first hover was on
    # this turn (a pick declared during planning must not lock on the first try)
    if lock_if_same and action.get("isInProgress") and action.get("championId") == champ \
            and cs.hovered_this_turn(s, action["id"], champ):
        lock = True
    if action.get("championId") != champ or not lock:
        if action.get("championId") != champ:
            await cs.hover(ctx.lcu, action["id"], champ)
            after = cs.find_action(await _session(ctx), action["id"]) or {}
            if after.get("championId") != champ:
                raise UsageError(f"The client didn't accept {name} for your {kind} "
                                 f"(it may be banned, taken or not allowed here).")
        cs.remember_hover(s, action["id"], champ, bool(action.get("isInProgress")))
    if not lock:
        tail = "  Type it again, `lock` or F6 to lock in." if action.get("isInProgress") else \
               f"  (not your {kind} turn yet)"
        return f"Hovering {name} for your {kind}.{tail}"
    if not action.get("isInProgress"):
        return f"Hovering {name} - it's not your {kind} turn yet; lock in when it is."
    await cs.complete(ctx.lcu, action["id"], champ)
    after = cs.find_action(await _session(ctx), action["id"]) or {}
    if not after.get("completed") or after.get("championId") != champ:
        raise UsageError(f"The client didn't lock {name} in - check `cs`.")
    return f"{'Banned' if kind == 'ban' else 'Locked in'} {name}."


@command("hover", "hover <champion>", "Hover / declare a pick intent without locking",
         group="Champ select", aliases=("h",))
async def cmd_hover(ctx: Ctx, args):
    need(args, 1, "hover <champion>")
    return await _pick_or_ban(ctx, "pick", " ".join(args), lock=False)


@command("pick", "pick <champion>", "Hover and lock in a champion", group="Champ select",
         aliases=("p",))
async def cmd_pick(ctx: Ctx, args):
    need(args, 1, "pick <champion>")
    return await _pick_or_ban(ctx, "pick", " ".join(args), lock=True)


@command("ban", "ban <champion> | ban none", "Ban a champion (or skip with `none`)",
         group="Champ select", aliases=("b",))
async def cmd_ban(ctx: Ctx, args):
    need(args, 1, "ban <champion>")
    if args[0].lower() in ("none", "skip"):
        s = await _session(ctx)
        a = cs.my_action(s, "ban", in_progress_only=True)
        if not a:
            raise UsageError("It's not your ban turn.")
        await cs.complete(ctx.lcu, a["id"], -1)
        return "Skipped ban."
    return await _pick_or_ban(ctx, "ban", " ".join(args), lock=True)


@command("lock", "lock", "Lock in whatever you're hovering", group="Champ select", aliases=("l",))
async def cmd_lock(ctx: Ctx, args):
    s = await _session(ctx)
    a = cs.my_action(s, "ban", True) or cs.my_action(s, "pick", True)
    if not a:
        raise UsageError("It's not your turn.")
    if not a.get("championId"):
        raise UsageError(f"Hover a champion first (`{'ban' if a['type'] == 'ban' else 'hover'} <name>`).")
    await cs.complete(ctx.lcu, a["id"], a["championId"])
    after = cs.find_action(await _session(ctx), a["id"]) or {}
    name = await ctx.static.champ_name(a["championId"])
    if not after.get("completed"):
        raise UsageError(f"The client didn't lock {name} in - check `cs`.")
    return f"{'Banned' if a['type'] == 'ban' else 'Locked in'} {name}."


@command("spells", "spells <spell1> <spell2>", "Set summoner spells (flash, ignite, tp, ...)",
         group="Champ select", aliases=("ss",))
async def cmd_spells(ctx: Ctx, args):
    need(args, 2, "spells <spell1> <spell2>")
    await _session(ctx)
    mode = await gameflow.game_mode(ctx.lcu)
    a = await ctx.static.spell_id(args[0], mode)
    b = await ctx.static.spell_id(args[1], mode)
    await cs.set_selection(ctx.lcu, spell1Id=a, spell2Id=b)
    return f"Spells: {await ctx.static.spell_name(a)} / {await ctx.static.spell_name(b)}"


@command("skin", "skin [list | <name or #>]", "List or pick a skin for your champion",
         group="Champ select")
async def cmd_skin(ctx: Ctx, args):
    await _session(ctx)
    skins = await cs.skins(ctx.lcu)
    flat = []
    for sk in skins:
        flat.append(sk)
        flat.extend(dict(c, name=f"  {c.get('name')}", isChroma=True) for c in sk.get("childSkins", []))
    if not skins:
        raise UsageError("Skins show up once you've locked in a champion.")
    usable = [sk for sk in flat if sk.get("unlocked") and not sk.get("disabled")]
    if len(usable) <= 1 and (not args or args[0] == "list"):
        return f"You only have the default {skins[0].get('name', 'skin')} skin for this champion."
    if not args or args[0] == "list":
        t = Table(title="Skins you can use", title_justify="left")
        t.add_column("#")
        t.add_column("Skin")
        for i, sk in enumerate(usable, 1):
            t.add_row(str(i), sk.get("name", ""))
        return t
    q = " ".join(args)
    if q.isdigit():
        if not 1 <= int(q) <= len(usable):
            raise UsageError(f"Pick a number from 1 to {len(usable)} (`skin list`).")
        pick = usable[int(q) - 1]
    else:
        ql = q.lower()
        hits = [sk for sk in usable if ql in sk.get("name", "").lower()]
        if not hits:
            raise UsageError(f"No skin you own matches '{q}'. `skin list` shows the ones you can use.")
        pick = hits[0]
    await cs.set_selection(ctx.lcu, selectedSkinId=pick["id"])
    return f"Skin: {pick.get('name', '').strip()}"


async def _swap_cmd(ctx: Ctx, args: list[str], kind: str, session_key: str, label: str):
    s = await _session(ctx)
    entries = s.get(session_key, [])
    team = {p["cellId"]: p for p in s.get("myTeam", [])}
    if not args or args[0] == "list":
        if not entries:
            return f"No {label}s possible right now."
        t = Table(title=f"{label}s", title_justify="left")
        for c in ("id", "with", "champion", "state"):
            t.add_column(c)
        for e in entries:
            p = team.get(e.get("cellId"), {})
            t.add_row(str(e["id"]), p.get("gameName") or f"cell {e.get('cellId')}",
                      await ctx.static.champ_name(p.get("championId")), e.get("state", ""))
        return t
    sub = args[0].lower()
    received = [e for e in entries if e.get("state") == "RECEIVED"]
    if sub in ("accept", "decline"):
        if not received:
            raise UsageError(f"No incoming {label} request.")
        await cs.swap_respond(ctx.lcu, kind, received[0]["id"], sub == "accept")
        return f"{label} {sub}ed."
    if sub == "cancel":
        sent = [e for e in entries if e.get("state") == "SENT"]
        if not sent:
            raise UsageError(f"No outgoing {label} request.")
        await cs.swap_cancel(ctx.lcu, kind, sent[0]["id"])
        return f"{label} request cancelled."
    # target by champion name or cell id
    target = None
    if sub.isdigit():
        target = next((e for e in entries if e.get("cellId") == int(sub) or e.get("id") == int(sub)), None)
    else:
        for e in entries:
            p = team.get(e.get("cellId"), {})
            if p.get("championId") and sub in (await ctx.static.champ_name(p["championId"])).lower():
                target = e
                break
    if not target:
        raise UsageError(f"Nobody matching '{sub}' to {label.lower()} with. Add `list` to see options.")
    await cs.swap_request(ctx.lcu, kind, target["id"])
    return f"{label} request sent."


@command("trade", "trade [<champ>|accept|decline|cancel]",
         "Champion trades with teammates (after picks)", group="Champ select")
async def cmd_trade(ctx: Ctx, args):
    return await _swap_cmd(ctx, args, "champion-swaps", "trades", "Trade")


@command("swap", "swap [<cell>|accept|decline|cancel]", "Pick-order swaps", group="Champ select")
async def cmd_swap(ctx: Ctx, args):
    return await _swap_cmd(ctx, args, "pick-order-swaps", "pickOrderSwaps", "Pick-order swap")


@command("lane", "lane [<lane>|<cell>|accept|decline|cancel]", "Ask a teammate to swap lanes (`lane mid`), or answer a request",
         group="Champ select")
async def cmd_lane(ctx: Ctx, args):
    if args and args[0].lower() in POSITIONS:
        from . import smart
        return await smart.request_lane_swap(ctx, await _session(ctx), POSITIONS[args[0].lower()])
    return await _swap_cmd(ctx, args, "position-swaps", "positionSwaps", "Lane swap")


@command("bench", "bench [<# | champion>]", "ARAM: show the available champions or take one (or just type its number/name)",
         group="Champ select", aliases=("available", "avail", "av"))
async def cmd_bench(ctx: Ctx, args):
    s = await _session(ctx)
    if not cs.has_bench(s):
        raise UsageError("This mode has no available champions to swap with.")
    bench = cs.bench_ids(s)
    if not args:
        return await render.champ_options(s, ctx.static, cs.my_cell(s))
    q = " ".join(args)
    if q.isdigit() and int(q) <= 10:
        if not 1 <= int(q) <= len(bench):
            raise UsageError(f"Pick 1-{len(bench)}." if bench else "No available champions right now.")
        champ = bench[int(q) - 1]
    else:
        champ = await ctx.static.champ_id(q)
        if champ not in bench:
            names = ", ".join([await ctx.static.champ_name(c) for c in bench]) or "none"
            raise UsageError(f"{await ctx.static.champ_name(champ)} isn't available. Available: {names}.")
    await cs.bench_swap(ctx.lcu, champ)
    return f"Took {await ctx.static.champ_name(champ)} from the available champions."


@command("reroll", "reroll", "ARAM: reroll your champion", group="Champ select")
async def cmd_reroll(ctx: Ctx, args):
    s = await _session(ctx)
    if not s.get("allowRerolling"):
        raise UsageError("This mode has no rerolls.")
    if not s.get("rerollsRemaining"):
        raise UsageError("No rerolls left.")
    await cs.reroll(ctx.lcu)
    return "Rerolled."


# ----------------------------------------------------------------------- runes
async def _resolve_page(ctx: Ctx, q: str) -> dict:
    ps = await perks.pages(ctx.lcu)
    if q.isdigit() and 1 <= int(q) <= len(ps):
        return ps[int(q) - 1]
    hits = [p for p in ps if q.lower() in p.get("name", "").lower()]
    if not hits:
        raise UsageError(f"No rune page matches '{q}'. `runes` to list them.")
    return hits[0]


@command("runes", "runes [use <page> | rec [champ] [role] [#] [spells]]",
         "List rune pages, switch page, or apply the client's recommended page (--overwrite <page> if slots are full)", group="Runes")
async def cmd_runes(ctx: Ctx, args):
    sub = args[0].lower() if args else "list"
    if sub == "list":
        ps = await perks.pages(ctx.lcu)
        t = Table(title="Rune pages", title_justify="left")
        for c in ("#", "name", "primary", "secondary", "keystone", ""):
            t.add_column(c)
        for i, p in enumerate(ps, 1):
            ks = await ctx.static.perk_name(p["selectedPerkIds"][0]) if p.get("selectedPerkIds") else "-"
            flags = ("active " if p.get("current") or p.get("isActive") else "") + \
                    ("" if p.get("isEditable") else "preset")
            t.add_row(str(i), p.get("name", ""), await ctx.static.style_name(p.get("primaryStyleId", 0)),
                      await ctx.static.style_name(p.get("subStyleId", 0)), ks, flags)
        return t
    if sub == "use":
        need(args, 2, "runes use <page # or name>")
        p = await _resolve_page(ctx, " ".join(args[1:]))
        await perks.set_current(ctx.lcu, p["id"])
        return f"Active rune page: {p['name']}"
    if sub in ("rec", "recommend", "recommended", "auto"):
        rest = args[1:]
        overwrite = take_opt(rest, "--overwrite")
        with_spells = take_flag(rest, "spells", "--spells")
        choice = None
        champ = role = None
        for tok in rest:
            if tok.isdigit() and len(tok) == 1:
                choice = int(tok)
            elif tok.lower() in POSITIONS:
                role = POSITIONS[tok.lower()]
            elif tok.lower() != "list":
                champ = await ctx.static.champ_id(tok) if champ is None else champ
        s = await cs.session(ctx.lcu)
        if s:
            me = cs.my_player(s)
            hovering = (cs.my_action(s, "pick") or {}).get("championId")
            champ = champ or me.get("championId") or hovering or me.get("championPickIntent")
            role = role or (me.get("assignedPosition") or "").upper() or None
        if not champ:
            raise UsageError("Which champion? `runes rec <champion> [role]` (or hover/pick one first).")
        role = role or "NONE"
        cname = await ctx.static.champ_name(champ)
        recs = await perks.recommended(ctx.lcu, champ, role, await gameflow.map_id(ctx.lcu))
        if not recs:
            raise UsageError(f"The client has no recommended runes for {cname}.")
        if choice is None:
            from rich.columns import Columns

            def tag(x: str) -> str:   # kBurstDamage -> burst damage
                t = re.sub(r"(?<!^)(?=[A-Z])", " ", x.removeprefix("k")).lower()
                return {"damage per second": "DPS", "burst damage": "burst", "move speed": "speed"}.get(t, t)

            cards = []
            for i, r in enumerate(recs, 1):
                ids = [p["id"] if isinstance(p, dict) else p for p in r.get("perks", [])]
                prim = await ctx.static.style_name(r["primaryPerkStyleId"])
                sec = await ctx.static.style_name(r["secondaryPerkStyleId"])
                body = Text()
                body.append(prim.upper() + "\n", style="bold yellow")
                if ids:
                    body.append(" ◆ " + await ctx.static.perk_name(ids[0]) + "\n", style="bold")
                for x in ids[1:4]:
                    body.append(" · " + await ctx.static.perk_name(x) + "\n")
                body.append(sec.upper() + "\n", style="bold cyan")
                for x in ids[4:6]:
                    body.append(" · " + await ctx.static.perk_name(x) + "\n")
                shards = [await ctx.static.perk_name(x) for x in ids[6:9]]
                if shards:
                    short = {"Adaptive Force": "Adaptive", "Health Scaling": "Health+", "Attack Speed": "AS",
                             "Ability Haste": "Haste", "Move Speed": "Move", "Tenacity and Slow Resist": "Tenacity",
                             "Scaling Health": "Health+", "Scaling Bonus Health": "Health+"}
                    body.append(" ◇ " + "/".join(short.get(sh, sh) for sh in shards) + "\n", style="dim")
                tags = [tag(x) for x in (r.get("primaryRecommendationAttribute"),
                                         r.get("secondaryRecommendationAttribute")) if x]
                if tags:
                    body.append(", ".join(tags) + "\n", style="italic green")
                spells = " · ".join([await ctx.static.spell_name(x) for x in r.get("summonerSpellIds") or []])
                if spells:
                    body.append(spells, style="magenta")
                cards.append(Panel(body, title=f"[bold]{i}[/]  {await ctx.static.perk_name(ids[0]) if ids else ''}",
                                   title_align="left", subtitle=f"runes rec {i}", subtitle_align="right",
                                   border_style="yellow", width=32))
            head = Text(f"Recommended runes - {cname} {POSITION_LABEL.get(role, '')}".rstrip(), style="bold")
            return Group(head, Columns(cards, padding=(0, 1)),
                         Text("Apply with `runes rec <#>` (add `spells` to also set its summoner spells).",
                              style="dim"))
        if not 1 <= choice <= len(recs):
            raise UsageError(f"Pick 1-{len(recs)} (`runes rec` lists them).")
        rec = recs[choice - 1]
        page = perks.page_from_recommendation(
            rec, f"{perks.CLI_PREFIX}{cname} {POSITION_LABEL.get(role, '')}".strip())
        over_id = (await _resolve_page(ctx, overwrite))["id"] if overwrite else None
        await perks.write_page(ctx.lcu, page, over_id)
        ks = await ctx.static.perk_name(page["selectedPerkIds"][0])
        out = (f"Applied recommendation {choice} for {cname}: {ks} "
               f"({await ctx.static.style_name(page['primaryStyleId'])} / "
               f"{await ctx.static.style_name(page['subStyleId'])}) as '{page['name']}'.")
        if with_spells and rec.get("summonerSpellIds") and s:
            a_, b_ = rec["summonerSpellIds"][:2]
            await cs.set_selection(ctx.lcu, spell1Id=a_, spell2Id=b_)
            out += f" Spells: {await ctx.static.spell_name(a_)} / {await ctx.static.spell_name(b_)}."
        elif with_spells:
            out += " (Spells are set in champ select.)"
        return out
    raise UsageError("usage: runes [list | use <page> | rec [champion] [role] [#] [spells]]")


# ---------------------------------------------------------------------- social
@command("friends", "friends [all | <name> | join/invite/msg <name>]", "Online friends (everyone with `all`)", group="Social",
         aliases=("fl",))
async def cmd_friends(ctx: Ctx, args):
    if args:
        sub = args[0].lower()
        if sub in ("join", "invite", "inv", "msg", "w", "whisper", "chat"):
            target = {"inv": "invite", "w": "msg", "whisper": "msg"}.get(sub, sub)
            return await dispatch(ctx, [target] + list(args[1:]))
        if sub not in ("all", "-a", "--all"):
            # `friends <name>`: show just the matching friend
            try:
                f = await social.find_friend(ctx.lcu, " ".join(args))
            except ValueError as e:
                raise UsageError(str(e)) from None
            return render.friends_table([f], online_only=False)
        return render.friends_table(await social.friends(ctx.lcu), online_only=False)
    return render.friends_table(await social.friends(ctx.lcu), online_only=True)


@command("invite", "invite <friend> [friend ...]", "Invite friends to your lobby", group="Social",
         aliases=("inv",))
async def cmd_invite(ctx: Ctx, args):
    need(args, 1, "invite <friend>")
    if args[0].lower() in ("accept", "decline", "list", "yes", "no"):
        sub = {"yes": "accept", "no": "decline", "list": None}.get(args[0].lower(), args[0].lower())
        return await cmd_invites(ctx, ([sub] if sub else []) + list(args[1:]))
    lob = await lobby.get(ctx.lcu)
    if not lob:
        raise UsageError("Make a lobby first (`lobby <queue>`).")
    if not (lob.get("localMember") or {}).get("allowedInviteOthers", True):
        raise UsageError("The party leader hasn't let members invite.")
    done = []
    for q in args:
        f = await social.find_friend(ctx.lcu, q)
        await social.invite(ctx.lcu, f["summonerId"])
        done.append(social.display_name(f))
    return "Invited " + ", ".join(done)


@command("invites", "invites [accept|decline <#>]", "Party invites you received", group="Social")
async def cmd_invites(ctx: Ctx, args):
    invs = await social.received_invites(ctx.lcu)
    if not args:
        if not invs:
            return "No pending invites."
        t = Table(title="Invites", title_justify="left")
        for c in ("#", "from", "queue"):
            t.add_column(c)
        for i, inv in enumerate(invs, 1):
            t.add_row(str(i), await social.invite_sender(ctx.lcu, inv),
                      await render.queue_name_of(ctx.static, (inv.get("gameConfig") or {}).get("queueId"))
                      or str((inv.get("gameConfig") or {}).get("queueId", "")))
        return Group(t, Text("`accept` / `decline` (or `invites accept 2`)", style="dim"))
    sub = args[0].lower()
    if sub not in ("accept", "decline"):
        raise UsageError("usage: invites [accept|decline <#>]")
    if not invs:
        raise UsageError("No pending invites.")
    n = int(args[1]) - 1 if len(args) > 1 else 0
    if not 0 <= n < len(invs):
        raise UsageError(f"Pick 1-{len(invs)}.")
    await social.respond_invite(ctx.lcu, invs[n]["invitationId"], sub == "accept")
    who = await social.invite_sender(ctx.lcu, invs[n])
    return f"Joining {who}'s party." if sub == "accept" else f"Declined {who}'s invite."


@command("join", "join <friend>", "Join a friend's open party", group="Social")
async def cmd_join(ctx: Ctx, args):
    need(args, 1, "join <friend>")
    f = await social.find_friend(ctx.lcu, " ".join(args))
    pty = social.party_of(f)
    if not pty or not pty.get("partyId"):
        raise UsageError(f"{social.display_name(f)} isn't showing an open party. Ask them to invite you.")
    await social.join_party(ctx.lcu, pty["partyId"])
    return f"Joining {social.display_name(f)}'s party."


async def _member(ctx: Ctx, q: str) -> dict:
    lob = await _lobby(ctx, leader=True)
    ql = q.lower()
    for m in lob.get("members", []):
        if ql in (m.get("gameName") or m.get("summonerName") or "").lower():
            return m
    raise UsageError(f"Nobody in the lobby matches '{q}'.")


@command("kick", "kick <member>", "Kick someone from your lobby", group="Social")
async def cmd_kick(ctx: Ctx, args):
    need(args, 1, "kick <member>")
    m = await _member(ctx, " ".join(args))
    await social.kick(ctx.lcu, m["summonerId"])
    return f"Kicked {m.get('gameName') or m.get('summonerName')}."


@command("promote", "promote <member>", "Make someone party leader", group="Social")
async def cmd_promote(ctx: Ctx, args):
    need(args, 1, "promote <member>")
    m = await _member(ctx, " ".join(args))
    await social.promote(ctx.lcu, m["summonerId"])
    return f"Promoted {m.get('gameName') or m.get('summonerName')}."


@command("party", "party open|closed", "Let friends join without an invite (open) or not",
         group="Social")
async def cmd_party(ctx: Ctx, args):
    need(args, 1, "party open|closed")
    lob = await _lobby(ctx, leader=True)
    kind = "open" if args[0].lower() == "open" else "closed"
    if (lob.get("partyType") or "").lower() == kind:
        return f"Party is already {kind}."
    await social.set_party_type(ctx.lcu, kind)
    return f"Party is now {kind}."


@command("chat", "chat <message>", "Send to champ select / lobby chat", group="Social")
async def cmd_chat(ctx: Ctx, args):
    need(args, 1, "chat <message>")
    convs = await social.conversations(ctx.lcu)
    ph = await gameflow.phase(ctx.lcu)
    want = ["championSelect"] if ph == "ChampSelect" else ["customGame", "lobby", "party"]
    conv = next((c for c in convs if c.get("type") in want), None)
    if not conv:
        raise UsageError(f"No {'/'.join(want)} chat to send to.")
    await social.send_message(ctx.lcu, conv["id"], " ".join(args))
    return None


@command("msg", "msg <friend> <message>", "Whisper a friend", group="Social", aliases=("w",))
async def cmd_msg(ctx: Ctx, args):
    need(args, 2, "msg <friend> <message>")
    f = await social.find_friend(ctx.lcu, args[0])
    await social.send_message(ctx.lcu, f.get("pid") or f["id"], " ".join(args[1:]))
    return f"-> {social.display_name(f)}: {' '.join(args[1:])}"


# ----------------------------------------------------------------------- store
def _left(td) -> str:
    d, h = td.days, td.seconds // 3600
    return f"{d}d {h}h" if d else f"{h}h {td.seconds % 3600 // 60}m"


async def _market_pick(ctx: Ctx, offs: list[dict], q: str) -> dict:
    if q.isdigit():
        i = int(q) - 1
        if not 0 <= i < len(offs):
            raise UsageError(f"Pick 1-{len(offs)} (`market` shows them).")
        return offs[i]
    ql = q.lower()
    hits = [o for o in offs if o.get("revealed") and ql in (o.get("skinName") or "").lower()]
    if len(hits) == 1:
        return hits[0]
    raise UsageError(f"No revealed offer matches '{q}'." if not hits else
                     "That matches several: " + ", ".join(o["skinName"] for o in hits))


@command("market", "market [reveal <#|all> | buy <#|name> --yes]",
         "Night Market / Your Shop: your personal discounted skins (reveal them, buy with RP)",
         group="Store", aliases=("nightmarket", "nm", "yourshop", "ys"))
async def cmd_market(ctx: Ctx, args):
    st = await market.status(ctx.lcu)
    if not st:
        raise UsageError("Your Shop / Night Market isn't running right now.")
    offs = await market.offers(ctx.lcu)
    if not offs:
        raise UsageError("Your Shop is open but has no offers for you (yet).")
    sub = args[0].lower() if args else ""
    if sub == "reveal":
        need(args, 2, "market reveal <#|all>")
        targets = [o for o in offs if not o.get("revealed")] if args[1].lower() == "all" \
            else [await _market_pick(ctx, offs, args[1])]
        if not targets:
            return "Everything is already revealed."
        out = []
        for o in targets:
            if o.get("revealed"):
                out.append(f"#{offs.index(o) + 1} was already revealed: {o.get('skinName')}")
                continue
            await market.reveal(ctx.lcu, o["id"])
            out.append(f"#{offs.index(o) + 1}: {o.get('skinName')}  {o.get('originalPrice')} -> "
                       f"{o.get('discountPrice')} RP")
        return "\n".join(out)
    if sub == "buy":
        need(args, 2, "market buy <#|name> --yes")
        rest = list(args[1:])
        yes = take_flag(rest, "--yes", "-y")
        o = await _market_pick(ctx, offs, " ".join(rest))
        if not o.get("revealed"):
            raise UsageError(f"Reveal it first: `market reveal {offs.index(o) + 1}`.")
        if o.get("owned"):
            raise UsageError(f"You already own {o.get('skinName')}.")
        price = o.get("discountPrice") or 0
        rp = (await store.wallet(ctx.lcu)).get("rp") or 0
        if rp < price:
            raise UsageError(f"{o.get('skinName')} costs {price} RP - you have {rp} RP.")
        if not yes:
            return (f"{o.get('skinName')} for {price} RP (was {o.get('originalPrice')}). "
                    f"You have {rp} RP. Add --yes to buy.")
        await market.purchase(ctx.lcu, o["id"])
        return f"Bought {o.get('skinName')} for {price} RP."

    owned = await store.champions_owned(ctx.lcu)
    rp = (await store.wallet(ctx.lcu)).get("rp")
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in range(3):
        grid.add_column(ratio=1)
    cards = []
    for i, o in enumerate(offs, 1):
        body = Text(justify="center")
        if not o.get("revealed"):
            body.append("?\n", style="bold magenta")
            body.append(f"`market reveal {i}`", style="dim")
            border = "magenta"
        else:
            body.append((o.get("skinName") or "?") + "\n", style="bold")
            orig, disc = o.get("originalPrice") or 0, o.get("discountPrice") or 0
            pct = round(100 * (1 - disc / orig)) if orig else 0
            body.append(f"{orig}", style="dim strike")
            body.append(f" {disc} RP", style="bold yellow")
            body.append(f"  -{pct}%", style="bold green")
            if o.get("owned"):
                body.append("\nowned", style="green")
            elif not ((owned.get(o.get("championId")) or {}).get("ownership") or {}).get("owned"):
                body.append(f"\nneeds {await ctx.static.champ_name(o.get('championId'))}", style="red")
            border = "green" if o.get("owned") else "yellow"
        cards.append(Panel(body, title=f"#{i}", border_style=border))
    rows = [cards[i:i + 3] for i in range(0, len(cards), 3)]
    for r in rows:
        grid.add_row(*(r + [Text("")] * (3 - len(r))))
    head = Text(justify="center")
    head.append("YOUR SHOP", style="bold magenta")
    head.append(f"   ends in {_left(st['left'])}   ·   you have {rp if rp is not None else '?'} RP", style="dim")
    hidden = sum(1 for o in offs if not o.get("revealed"))
    hint = Text((f"`market reveal all` reveals the {hidden} hidden offer(s).  " if hidden else "")
                + "`market buy <#> --yes` to buy (RP).", style="dim")
    return Group(head, grid, hint)


@command("wallet", "wallet", "Blue Essence and RP balance", group="Store", aliases=("be",))
async def cmd_wallet(ctx: Ctx, args):
    w = await store.wallet(ctx.lcu)
    return f"Blue Essence: {w['be']}   RP: {w['rp']}"


@command("store", "store [search] [--affordable] [--all]",
         "Champions for sale with Blue Essence (unowned by default)", group="Store", aliases=("shop",))
async def cmd_store(ctx: Ctx, args):
    affordable = take_flag(args, "--affordable", "-a")
    show_all = take_flag(args, "--all")
    if args and args[0].lower() in ("champs", "champions"):
        args = args[1:]
    search = " ".join(args).lower()
    owned = await store.champions_owned(ctx.lcu)
    items = await store.catalog(ctx.lcu, "CHAMPION")
    be = (await store.wallet(ctx.lcu))["be"] or 0
    rows = []
    for it in items:
        price = store.be_price(it)
        if price is None:
            continue
        info = owned.get(it["itemId"], {})
        is_owned = (info.get("ownership") or {}).get("owned", False)
        if is_owned and not show_all:
            continue
        name = info.get("name") or await ctx.static.champ_name(it["itemId"])
        if search and search not in name.lower():
            continue
        if affordable and price > be:
            continue
        rows.append((price, name, is_owned, (info.get("freeToPlay"))))
    t = Table(title=f"Champions for Blue Essence (you have {be} BE)", title_justify="left")
    for c in ("champion", "BE", ""):
        t.add_column(c)
    for price, name, is_owned, f2p in sorted(rows):
        note = "owned" if is_owned else ("free this week" if f2p else "")
        t.add_row(name, Text(str(price), style="green" if price <= be else "red"), note)
    t.caption = "buy with `buy <champion>`"
    return t


@command("buy", "buy <champion> [--yes]",
         "Buy a champion with Blue Essence (shows a preview unless --yes)", group="Store")
async def cmd_buy(ctx: Ctx, args):
    confirmed = take_flag(args, "--yes", "-y", "yes")
    need(args, 1, "buy <champion> [--yes]")
    champ = await ctx.static.champ_id(" ".join(args))
    name = await ctx.static.champ_name(champ)
    owned = await store.champions_owned(ctx.lcu)
    if (owned.get(champ, {}).get("ownership") or {}).get("owned"):
        raise UsageError(f"You already own {name}.")
    item = next((i for i in await store.catalog(ctx.lcu, "CHAMPION") if i["itemId"] == champ), None)
    if not item:
        raise UsageError(f"{name} isn't in the store.")
    price = store.be_price(item)
    if price is None:
        raise UsageError(f"{name} can't be bought with Blue Essence.")
    be = (await store.wallet(ctx.lcu))["be"] or 0
    if price > be:
        raise UsageError(f"{name} costs {price} BE; you have {be}.")
    if not confirmed:
        return Text(f"{name} costs {price} BE (you have {be}, leaving {be - price}). "
                    f"Nothing bought. Run `buy {args[0]} --yes` to confirm.", style="yellow")
    await store.purchase(ctx.lcu, item)
    return Text(f"Bought {name} for {price} BE.", style="bold green")
