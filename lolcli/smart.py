"""Context-aware input: anything that isn't a command is read by where you are.

    Lobby with lane select:   "mid", "mid top", "middle, support"   -> roles
    Swiftplay-style lobby:    "lux, mordekaiser", "lux morde", "lux mid morde top"
                              -> champion (and lane) for each slot
    Champ select:             "ahri"  -> hover it for your current ban/pick (never locks)
                              "ahri"  in ARAM with Ahri on the bench -> take her
                              "top"   -> ask whoever is top to swap lanes with you
"""
from __future__ import annotations

import re

from .api import champselect as cs
from .api import gameflow, lobby
from .data.static import LANE_WORD, POSITION_LABEL, POSITIONS, Static


class NotUnderstood(Exception):
    pass


async def parse(st: Static, words: list[str]) -> list[tuple[str, object]]:
    """Split free text into ("lane", POS) and ("champ", id) items, in order.

    Champion names may span several words ("lee sin", "miss fortune"); commas
    are optional separators. Raises NotUnderstood if a word isn't either.
    """
    champs = await st.base_champions()
    tokens: list[str | None] = []
    for chunk in re.split(r"[,;/]+", " ".join(words)):
        tokens += [t for t in chunk.split() if t] + [None]  # None = hard separator
    items: list[tuple[str, object]] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t is None:
            i += 1
            continue
        if t.lower() in POSITIONS:
            items.append(("lane", POSITIONS[t.lower()]))
            i += 1
            continue
        # longest run of words (up to a separator / lane word) that names one champion
        end = i
        while end < len(tokens) and tokens[end] is not None and tokens[end].lower() not in POSITIONS:
            end += 1
        single_err = None
        for j in range(min(end, i + 4), i, -1):
            phrase = " ".join(tokens[i:j])
            try:
                cid = Static._resolve(phrase, champs, fuzzy=(j - i == 1))
            except ValueError as e:
                if j == i + 1:
                    single_err = str(e)
                continue
            items.append(("champ", cid))
            i = j
            break
        else:
            raise NotUnderstood(t, single_err)
    return items


def _pairs(items: list[tuple[str, object]]) -> list[dict]:
    """Group into slots: a champion, optionally with a lane before or after it."""
    slots: list[dict] = []
    pending_lane = None
    for kind, val in items:
        if kind == "champ":
            slots.append({"champ": val, "lane": pending_lane})
            pending_lane = None
        else:
            if slots and slots[-1]["lane"] is None and pending_lane is None:
                slots[-1]["lane"] = val
            else:
                pending_lane = val
    return slots


DEFAULT_SPELLS = {"JUNGLE": (11, 4), "UTILITY": (4, 3), "BOTTOM": (4, 7), "TOP": (4, 12), "MIDDLE": (4, 14)}


async def handle(ctx, argv: list[str]):
    """Interpret free text by client state. Returns output or raises NotUnderstood/ValueError."""
    from .commands import UsageError, _pick_or_ban  # local import: commands imports us

    # a bare number in champ select picks from the offered champions / ARAM bench
    if len(argv) == 1 and argv[0].isdigit() and int(argv[0]) <= 10 \
            and await gameflow.phase(ctx.lcu) == "ChampSelect":
        s = await cs.session(ctx.lcu) or {}
        kind, ids = await cs.options(ctx.lcu, s)
        if ids:
            i = int(argv[0]) - 1
            if not 0 <= i < len(ids):
                raise UsageError(f"Pick 1-{len(ids)}.")
            if kind == "bench":
                await cs.bench_swap(ctx.lcu, ids[i])
                return f"Took {await ctx.static.champ_name(ids[i])} from the available champions."
            return await _pick_or_ban(ctx, "pick", str(ids[i]), lock=False, lock_if_same=True)

    try:
        items = await parse(ctx.static, argv)
    except NotUnderstood as e:
        word, why = e.args[0], (e.args[1] if len(e.args) > 1 else None)
        if why and "ambiguous" in why:
            raise UsageError(why)
        raise UsageError(f"'{word}' isn't a command, lane or champion. Try `help`.")
    if not items:
        raise UsageError("Try `help`.")
    lanes = [v for k, v in items if k == "lane"]
    champs = [v for k, v in items if k == "champ"]
    phase = await gameflow.phase(ctx.lcu)

    # ---------------------------------------------------------- champ select
    if phase == "ChampSelect":
        s = await cs.session(ctx.lcu) or {}
        if len(champs) == 1 and not lanes:
            cid = champs[0]
            bench = cs.bench_ids(s)
            if cid in bench:
                await cs.bench_swap(ctx.lcu, cid)
                return f"Took {await ctx.static.champ_name(cid)} from the available champions."
            if cs.has_bench(s) and not cs.my_action(s, "pick", in_progress_only=True):
                mine = (cs.my_player(s) or {}).get("championId")
                if cid == mine:
                    return f"You already have {await ctx.static.champ_name(cid)}."
                names = ", ".join([f"{i}. {await ctx.static.champ_name(c)}" for i, c in enumerate(bench, 1)])
                raise UsageError(f"{await ctx.static.champ_name(cid)} isn't available. "
                                 + (f"Available: {names}" if names else "No available champions right now."))
            # PLANNING is for declaring your pick; bans only open in BAN_PICK
            banning = cs.my_action(s, "ban", in_progress_only=True) and cs.phase(s) != "PLANNING"
            kind_, offered = await cs.options(ctx.lcu, s)
            if kind_ == "choice" and not banning and cid not in offered:
                names = ", ".join([await ctx.static.champ_name(c) for c in offered])
                raise UsageError(f"{await ctx.static.champ_name(cid)} isn't one of your options: {names}.")
            kind = "ban" if banning else "pick"
            # first time hovers; the same champion again locks it in
            return await _pick_or_ban(ctx, kind, str(cid), lock=False, lock_if_same=True)
        if len(lanes) == 1 and not champs:
            pick = cs.my_action(s, "pick")
            if pick and not pick.get("completed"):
                return await lane_pool(ctx, lanes[0], s)
            return await request_lane_swap(ctx, s, lanes[0])
        raise UsageError("In champ select: type a champion to hover it, or a lane to list your "
                         "champions for it (`lane <lane>` asks a teammate to swap).")

    lob = await lobby.get(ctx.lcu)
    if not lob:
        raise UsageError("Not in a lobby or champ select. Make one with `lobby <queue>`.")
    gc = lob.get("gameConfig", {})

    # ------------------------------------------------- swiftplay-style slots
    if gc.get("showQuickPlaySlotSelection"):
        slots = await lobby.player_slots(ctx.lcu)
        if champs:
            from .api import store
            have = await store.champions_owned(ctx.lcu)
            for cid in champs:
                info = have.get(cid, {})
                if not ((info.get("ownership") or {}).get("owned") or info.get("freeToPlay")):
                    raise UsageError(f"You don't own {await ctx.static.champ_name(cid)} "
                                     "and it isn't free this week.")
            wanted = _pairs(items)
            if len(wanted) > max(len(slots), 2):
                raise UsageError(f"This queue has {max(len(slots), 2)} champion slots.")
            for idx, w in enumerate(wanted):
                while len(slots) <= idx:
                    slots.append({"championId": 0, "skinId": 0, "positionPreference": "UNSELECTED",
                                  "perks": "", "spell1": 0, "spell2": 0})
                slot = dict(slots[idx])
                slot["championId"] = w["champ"]
                slot["skinId"] = w["champ"] * 1000
                if w["lane"]:
                    slot["positionPreference"] = w["lane"]
                slots[idx] = fix_spells(slot)
        else:
            for idx, lane in enumerate(lanes[:max(len(slots), 2)]):
                slots[idx] = fix_spells(dict(slots[idx], positionPreference=lane))
        await lobby.set_player_slots(ctx.lcu, slots)
        desc = []
        for i, sl in enumerate(slots, 1):
            name = await ctx.static.champ_name(sl.get("championId")) or "no champion"
            desc.append(f"slot {i}: {name} ({POSITION_LABEL.get(sl.get('positionPreference', ''), '-')})")
        return "; ".join(desc)

    # ------------------------------------------------------ lane-select lobby
    if gc.get("showPositionSelector"):
        if champs:
            raise UsageError("This queue picks champions in champ select - set lanes here (e.g. `mid top`).")
        first = lanes[0]
        second = lanes[1] if len(lanes) > 1 else ("UNSELECTED" if first == "FILL" else "FILL")
        await lobby.set_positions(ctx.lcu, first, second)
        return f"Roles: {POSITION_LABEL[first]} / {POSITION_LABEL[second]}"

    raise UsageError("This lobby has no lane or champion selection before the game.")


SMITE = 11


def fix_spells(slot: dict) -> dict:
    """Keep summoner spells legal for the slot's lane: jungle needs Smite, others can't have it."""
    lane = slot.get("positionPreference")
    spells = {slot.get("spell1"), slot.get("spell2")}
    if not slot.get("spell1") or not slot.get("spell2") \
            or (lane == "JUNGLE") != (SMITE in spells):
        slot["spell1"], slot["spell2"] = DEFAULT_SPELLS.get(lane, (4, 14))
    return slot


async def request_lane_swap(ctx, s: dict, lane: str) -> str:
    from .commands import UsageError

    me = cs.my_player(s)
    if (me.get("assignedPosition") or "").upper() == lane:
        raise UsageError(f"You're already {POSITION_LABEL.get(lane, lane)}.")
    mate = next((p for p in s.get("myTeam", [])
                 if (p.get("assignedPosition") or "").upper() == lane), None)
    if not mate:
        raise UsageError(f"Nobody on your team is assigned {POSITION_LABEL.get(lane, lane)}.")
    swap = next((w for w in s.get("positionSwaps") or [] if w.get("cellId") == mate.get("cellId")), None)
    if not swap:
        raise UsageError("Lane swaps aren't possible with them right now.")
    if swap.get("state") == "RECEIVED":
        await cs.swap_respond(ctx.lcu, "position-swaps", swap["id"], True)
        return f"They'd already asked - accepted, you're now {POSITION_LABEL.get(lane, lane)}."
    await cs.swap_request(ctx.lcu, "position-swaps", swap["id"])
    return f"Asked to swap to {POSITION_LABEL.get(lane, lane)} (`lane cancel` to withdraw)."



_positions: dict[int, list[str]] = {}


async def champ_positions(lcu) -> dict[int, list[str]]:
    """championId -> the lanes the client recommends it for (first = main lane)."""
    if not _positions:
        data = await lcu.get("/lol-perks/v1/recommended-champion-positions") or {}
        for k, v in data.items():
            try:
                _positions[int(k)] = [x.upper() for x in (v or {}).get("recommendedPositions") or []]
            except (TypeError, ValueError):
                pass
    return _positions


async def lane_pool(ctx, lane: str, s: dict | None = None, hint: str | None = None):
    """Your champions recommended for *lane* that you can pick right now, best mastery first."""
    from rich.columns import Columns
    from rich.console import Group
    from rich.text import Text
    from .api import store
    from .commands import UsageError
    lane = lane.upper()
    if lane in ("FILL", "UNSELECTED", ""):
        raise UsageError("Pick a real lane: top, jungle, mid, bot or support.")
    label = POSITION_LABEL.get(lane, lane.title())
    owned = await store.champions_owned(ctx.lcu)
    avail = {cid for cid, c in owned.items()
             if (c.get("ownership") or {}).get("owned") or c.get("freeToPlay")}
    taken: set[int] = set()
    if s:
        pool = await cs.pickable(ctx.lcu)
        if pool:
            avail = set(pool)
        taken = cs.banned_ids(s) | cs.locked_ids(s, exclude_cell=cs.my_cell(s))
    positions = await champ_positions(ctx.lcu)
    base = await ctx.static.base_champions()
    mastery = await globals()["mastery"](ctx.lcu)

    main, other, gone = [], [], []
    for cid in avail:
        if cid not in base or lane not in positions.get(cid, []):
            continue
        entry = (-(mastery.get(cid, {}).get("championPoints") or 0), base[cid]["name"], cid)
        if cid in taken:
            gone.append(entry)
        elif positions[cid][0] == lane:
            main.append(entry)
        else:
            other.append(entry)
    if not main and not other:
        raise UsageError(f"None of your champions are recommended for {label}"
                         + (" (or they're banned/taken)." if gone else "."))

    free = {cid for cid, c in owned.items()
            if c.get("freeToPlay") and not (c.get("ownership") or {}).get("owned")}

    def cols(entries):
        items = []
        for _, name, cid in sorted(entries):
            t = Text(name, style="bold" if mastery.get(cid) else "")
            lvl = mastery.get(cid, {}).get("championLevel")
            if lvl:
                t.append(f" M{lvl}", style="cyan")
            if cid in free:
                t.append(" free", style="green")
            items.append(t)
        return Columns(items, padding=(0, 3))

    parts = [Text.assemble((f"Your {label} champions", "bold"),
                           (f"  ({len(main) + len(other)} available, most played first)", "dim"))]
    if main:
        parts += [Text(f"Main {label}", style="bold green"), cols(main)]
    if other:
        parts += [Text(f"Also {label}", style="bold yellow"), cols(other)]
    if gone:
        parts.append(Text("Banned/taken: " + ", ".join(n for _, n, _ in sorted(gone)), style="dim"))
    word = LANE_WORD.get(lane, lane.lower())
    if s:
        hint = ("Type a name to hover it, the same name again to lock in.  `lane " + word
                + "` asks a teammate to swap lanes.")
    elif hint is None:
        hint = (f"In champ select, type a name to hover it; in Swiftplay, `<champion> {word}` "
                "puts it in a pick slot.")
    if hint:
        parts.append(Text(hint.replace("{word}", word), style="dim"))
    return Group(*parts)


_mastery: tuple[float, dict[int, dict]] = (0.0, {})


async def mastery(lcu) -> dict[int, dict]:
    """championId -> mastery entry for you (cached for 2 minutes)."""
    import time
    global _mastery
    if time.monotonic() - _mastery[0] > 120:
        try:
            data = await lcu.get("/lol-champion-mastery/v1/local-player/champion-mastery") or []
            _mastery = (time.monotonic(), {m["championId"]: m for m in data if isinstance(m, dict)})
        except Exception:
            _mastery = (time.monotonic(), {})
    return _mastery[1]
