"""Champ select helpers: guess the enemy lanes and suggest picks.

Everything here uses data the client has offline - each champion's usual lanes
(/lol-perks/v1/recommended-champion-positions), its damage type and playstyle
ratings (/lol-game-data/assets/v1/champions/{id}.json) and your mastery. There is
no win-rate / matchup data in the client, so suggestions are about comfort and
team composition, not counter-pick statistics.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .api import champselect as cs
from .data.static import LANE_WORD, POSITION_LABEL

LANES = ["TOP", "JUNGLE", "MIDDLE", "BOTTOM", "UTILITY"]
SMITE = 11
_RANK_WEIGHT = [10, 6, 4, 2, 1]

_info: dict[int, dict] = {}


async def champ_info(lcu, cid: int) -> dict:
    """damage ('magic'/'physical'/'mixed'), ranged, roles, durability, cc, mobility, damage."""
    if cid not in _info:
        try:
            d = await lcu.get(f"/lol-game-data/assets/v1/champions/{cid}.json") or {}
        except Exception:
            d = {}
        tac = d.get("tacticalInfo") or {}
        ps = d.get("playstyleInfo") or {}
        _info[cid] = {
            "damage_type": {"kMagic": "magic", "kPhysical": "physical", "kMixed": "mixed"}.get(
                tac.get("damageType"), "mixed"),
            "ranged": tac.get("attackType") == "ranged",
            "roles": d.get("roles") or [],
            "durability": ps.get("durability") or 0,
            "cc": ps.get("crowdControl") or 0,
            "mobility": ps.get("mobility") or 0,
            "damage": ps.get("damage") or 0,
        }
    return _info[cid]


def lanes_matter(s: dict) -> bool:
    """Summoner's Rift style: someone on your team has a lane (not ARAM / Arena)."""
    return not cs.has_bench(s) and any((p.get("assignedPosition") or "").upper() in LANES
                                       for p in s.get("myTeam") or [])


def enemy_champions(s: dict) -> dict[int, tuple[int, bool]]:
    """enemy cellId -> (championId, locked) for enemies whose champion is visible."""
    out: dict[int, tuple[int, bool]] = {}
    for p in s.get("theirTeam") or []:
        if (p.get("championId") or 0) > 0:
            out[p["cellId"]] = (p["championId"], True)
    for a in cs.all_actions(s):
        if a.get("type") == "pick" and not a.get("isAllyAction") and (a.get("championId") or 0) > 0:
            cell = a.get("actorCellId")
            if cell not in out or (a.get("completed") and not out[cell][1]):
                out[cell] = (a["championId"], bool(a.get("completed")))
    return out


@dataclass
class LaneGuess:
    lane: str
    sure: bool          # its main lane, or Smite -> jungle


async def predict_enemy_lanes(lcu, s: dict, positions: dict[int, list[str]]) -> dict[int, LaneGuess]:
    """enemy cellId -> best guess of its lane: the lane assignment (one champion per lane)
    that fits each champion's usual lanes best; Smite means jungle."""
    if not lanes_matter(s):
        return {}
    enemies = enemy_champions(s)
    spells = {p.get("cellId"): {p.get("spell1Id"), p.get("spell2Id")} for p in s.get("theirTeam") or []}
    known = {p.get("cellId"): (p.get("assignedPosition") or "").upper()
             for p in s.get("theirTeam") or [] if (p.get("assignedPosition") or "").upper() in LANES}
    cells = [c for c in enemies if c not in known]
    free_lanes = [l for l in LANES if l not in known.values()]

    def score(cell: int, lane: str) -> float:
        cid = enemies[cell][0]
        pos = positions.get(cid) or []
        sc = _RANK_WEIGHT[pos.index(lane)] if lane in pos and pos.index(lane) < 5 else 0
        if SMITE in spells.get(cell, set()):
            sc += 30 if lane == "JUNGLE" else -10
        return sc

    best: tuple[float, tuple[str, ...]] = (-1e9, ())
    if cells:
        for perm in itertools.permutations(free_lanes, len(cells)):
            total = sum(score(c, l) for c, l in zip(cells, perm))
            if total > best[0]:
                best = (total, perm)
    out = {c: LaneGuess(l, True) for c, l in known.items()}
    for c, lane in zip(cells, best[1]):
        pos = positions.get(enemies[c][0]) or []
        # confident when it's the champion's main lane (or it has Smite and goes jungle)
        sure = pos[:1] == [lane] or (SMITE in spells.get(c, set()) and lane == "JUNGLE")
        out[c] = LaneGuess(lane, sure)
    return out


@dataclass
class Suggestion:
    cid: int
    name: str
    score: float
    reasons: list[str] = field(default_factory=list)


async def suggest(lcu, st, s: dict, lane: str | None, positions: dict[int, list[str]],
                  mastery: dict[int, dict], pickable: set[int] | None, owned: set[int],
                  limit: int = 5) -> tuple[list[Suggestion], dict]:
    """Rank the champions you can pick for *lane*. Returns (suggestions, context) where
    context says what the team needs and who you're likely laning against."""
    me = cs.my_cell(s)
    taken = cs.banned_ids(s) | cs.locked_ids(s, exclude_cell=me)
    pool = (pickable if pickable else owned) - taken
    base = await st.base_champions()

    # your team so far (locked or hovered by allies, not you)
    allies = []
    for p in s.get("myTeam") or []:
        if p.get("cellId") == me:
            continue
        cid = p.get("championId") or p.get("championPickIntent") or 0
        if cid > 0:
            allies.append(await champ_info(lcu, cid))
    magic = sum(1 for a in allies if a["damage_type"] == "magic") + \
        0.5 * sum(1 for a in allies if a["damage_type"] == "mixed")
    phys = sum(1 for a in allies if a["damage_type"] == "physical") + \
        0.5 * sum(1 for a in allies if a["damage_type"] == "mixed")
    frontline = any(a["durability"] >= 3 for a in allies)
    team_cc = sum(a["cc"] for a in allies)

    need = []
    if len(allies) >= 2 and phys >= magic + 2:
        need.append("magic")
    elif len(allies) >= 2 and magic >= phys + 2:
        need.append("physical")
    if len(allies) >= 2 and not frontline:
        need.append("frontline")
    if len(allies) >= 2 and team_cc < 2 * len(allies):
        need.append("cc")

    # who you're probably laning against
    opponent = None
    if lane:
        guesses = await predict_enemy_lanes(lcu, s, positions)
        enemies = enemy_champions(s)
        for cell, g in guesses.items():
            if g.lane == lane and cell in enemies:
                opponent = (enemies[cell][0], g.sure, await st.champ_name(enemies[cell][0]))
    opp = await champ_info(lcu, opponent[0]) if opponent else None

    out: list[Suggestion] = []
    for cid in pool:
        if cid not in base:
            continue
        pos = positions.get(cid) or []
        if lane and lane not in pos:
            continue
        info = await champ_info(lcu, cid)
        sc, why = 0.0, []
        if lane:
            sc += 3 if pos[:1] == [lane] else 1
        m = mastery.get(cid) or {}
        pts = m.get("championPoints") or 0
        if pts:
            sc += min(4.0, 1.5 + pts / 15000)   # any experience on it counts a lot
            why.append(f"M{m.get('championLevel', '?')}")
        if "magic" in need and info["damage_type"] in ("magic", "mixed"):
            sc += 2 if info["damage_type"] == "magic" else 1
            why.append("AP - team is mostly AD")
        if "physical" in need and info["damage_type"] in ("physical", "mixed"):
            sc += 2 if info["damage_type"] == "physical" else 1
            why.append("AD - team is mostly AP")
        if "frontline" in need and info["durability"] >= 3:
            sc += 1.5
            why.append("frontline")
        if "cc" in need and info["cc"] >= 3:
            sc += 1
            why.append("lots of CC")
        if opp and lane in ("TOP", "MIDDLE", "BOTTOM"):
            if info["ranged"] and not opp["ranged"]:
                sc += 0.5
                why.append("ranged vs melee")
            elif not info["ranged"] and opp["ranged"] and info["durability"] < 2 and info["mobility"] < 2:
                sc -= 0.5
        if lane and pos[:1] != [lane]:
            why.append(f"off-lane ({LANE_WORD.get(pos[0], pos[0].lower())} main)" if pos else "off-lane")
        out.append(Suggestion(cid, base[cid]["name"], sc, why))
    out.sort(key=lambda x: (-x.score, x.name))
    return out[:limit], {"need": need, "opponent": opponent, "allies": len(allies),
                         "lane": lane, "label": POSITION_LABEL.get(lane or "", "")}


# ---------------------------------------------------------------- for the views

_cache: dict = {"key": None, "val": None}


async def context(ctx_lcu, st, s: dict, lane: str | None = None, limit: int = 5):
    """(enemy lane guesses, suggestions, info) for a session; cached until picks/bans change."""
    from . import smart
    from .api import store
    me = cs.my_cell(s)
    mine = cs.my_player(s) or {}
    lane = lane or ((mine.get("assignedPosition") or "").upper() or None)
    if lane not in LANES:
        lane = None
    key = (s.get("gameId"), lane, limit,
           tuple(sorted(enemy_champions(s).items())),
           tuple((p.get("cellId"), p.get("championId"), p.get("championPickIntent"))
                 for p in s.get("myTeam") or [] if p.get("cellId") != me),
           tuple(sorted(cs.banned_ids(s))),
           tuple((p.get("cellId"), p.get("spell1Id"), p.get("spell2Id")) for p in s.get("theirTeam") or []))
    if _cache["key"] == key:
        return _cache["val"]
    positions = await smart.champ_positions(ctx_lcu)
    guesses = await predict_enemy_lanes(ctx_lcu, s, positions)
    owned_raw = await store.champions_owned(ctx_lcu)
    owned = {cid for cid, c in owned_raw.items()
             if (c.get("ownership") or {}).get("owned") or c.get("freeToPlay")}
    picks, info = await suggest(ctx_lcu, st, s, lane, positions, await smart.mastery(ctx_lcu),
                                await cs.pickable(ctx_lcu), owned, limit)
    _cache.update(key=key, val=(guesses, picks, info))
    return guesses, picks, info
