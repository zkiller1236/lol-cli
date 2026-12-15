"""Post-game honor ("commend").

The client's own post-game screen does exactly this: one POST per vote to
/lol-honor/v1/honor {recipientPuuid, honorType: "HEART"}, then POST /lol-honor/v1/ballot
to submit once the votes are used up (or skipped). The ballot lives at
/lol-honor-v2/v1/ballot and is only filled in for ~40s after a matchmade game
(honor is disabled in custom games, practice tool, TFT and Arena).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz, process

from ..data.static import POSITION_LABEL, POSITIONS, Static
from ..lcu import LCU, LCUError

HONOR_TYPE = "HEART"


@dataclass
class Candidate:
    puuid: str
    name: str
    champ_id: int
    champ: str
    role: str            # TOP / JUNGLE / MIDDLE / BOTTOM / UTILITY / ""
    enemy: bool
    bot: bool
    honored: bool
    kills: int | None = None
    deaths: int | None = None
    assists: int | None = None
    damage: int | None = None

    @property
    def kda_text(self) -> str:
        if self.kills is None:
            return ""
        return f"{self.kills}/{self.deaths}/{self.assists}"

    @property
    def kda(self) -> float:
        if self.kills is None:
            return -1.0
        return (self.kills + (self.assists or 0)) / max(1, self.deaths or 0)

    def label(self) -> str:
        bits = [self.champ]
        if self.role:
            bits.append(POSITION_LABEL.get(self.role, self.role.title()))
        side = "enemy" if self.enemy else ""
        return f"{self.name} ({', '.join(bits)}{', ' + side if side else ''})"


async def ballot(lcu: LCU) -> dict | None:
    """The open ballot, or None when there's nothing to vote on."""
    b = await lcu.get("/lol-honor-v2/v1/ballot", allow_404=True)
    if not isinstance(b, dict) or not (b.get("eligibleAllies") or b.get("eligibleOpponents")):
        return None
    return b


def votes_left(b: dict) -> int:
    return max(0, ((b.get("votePool") or {}).get("votes") or 0) - len(b.get("honoredPlayers") or []))


_eog_cache: dict[int, dict] = {}


async def _eog_players(lcu: LCU, game_id: int) -> dict[str, dict]:
    """puuid -> end-of-game player block (stats, riot id). {} if stats aren't in yet."""
    if game_id in _eog_cache:
        return _eog_cache[game_id]
    try:
        eog = await lcu.get("/lol-end-of-game/v1/eog-stats-block", allow_404=True)
    except LCUError:
        eog = None
    if not isinstance(eog, dict) or not eog.get("teams"):
        return {}
    out = {p.get("puuid"): p for t in eog["teams"] for p in t.get("players") or [] if p.get("puuid")}
    if out and (not eog.get("gameId") or eog.get("gameId") == game_id):
        _eog_cache.clear()
        _eog_cache[game_id] = out
    return out


def _stat(stats: dict, *keys) -> int | None:
    for k in keys:
        if k in stats:
            try:
                return int(stats[k])
            except (TypeError, ValueError):
                pass
    return None


async def candidates(lcu: LCU, static: Static, b: dict) -> list[Candidate]:
    eog = await _eog_players(lcu, b.get("gameId") or 0)
    honored = {h.get("recipientPuuid") for h in b.get("honoredPlayers") or []}
    out = []
    for enemy, key in ((False, "eligibleAllies"), (True, "eligibleOpponents")):
        for p in b.get(key) or []:
            pu = p.get("puuid", "")
            e = eog.get(pu, {})
            name = p.get("summonerName") or ""
            if e.get("riotIdGameName"):
                name = f"{e['riotIdGameName']}#{e.get('riotIdTagLine', '')}".rstrip("#")
            if not name and pu and not p.get("botPlayer"):
                try:
                    s = await lcu.get(f"/lol-summoner/v2/summoners/puuid/{pu}", allow_404=True) or {}
                    if s.get("gameName"):
                        name = f"{s['gameName']}#{s.get('tagLine', '')}".rstrip("#")
                except LCUError:
                    pass
            cid = p.get("championId") or e.get("championId") or 0
            champ = p.get("championName") or e.get("championName") or await static.champ_name(cid)
            role = (p.get("role") or e.get("detectedTeamPosition") or e.get("selectedPosition") or "").upper()
            role = "" if role in ("NONE", "INVALID", "UNSELECTED") else role
            st = e.get("stats") or {}
            out.append(Candidate(
                puuid=pu, name=name or ("Bot " + champ if p.get("botPlayer") else champ),
                champ_id=cid, champ=champ, role=role, enemy=enemy, bot=bool(p.get("botPlayer")),
                honored=pu in honored,
                kills=_stat(st, "CHAMPIONS_KILLED", "kills"),
                deaths=_stat(st, "NUM_DEATHS", "deaths"),
                assists=_stat(st, "ASSISTS", "assists"),
                damage=_stat(st, "TOTAL_DAMAGE_DEALT_TO_CHAMPIONS", "totalDamageDealtToChampions")))
    return out


# ------------------------------------------------------------------ selection
def _squash(s: str) -> str:
    return re.sub(r"[\s_\-'.]+", "", s.lower())


# squashed keyword -> (description, sort key; highest wins)
STAT_PICKS = {
    **{k: ("most kills", lambda c: (c.kills, c.damage or 0, -(c.deaths or 0)))
       for k in ("topfrag", "frag", "fragger", "topfragger", "mostkills", "kills", "carry", "mvp", "best")},
    **{k: ("most damage", lambda c: (c.damage or 0, c.kills or 0))
       for k in ("dmg", "damage", "mostdamage", "mostdmg", "topdmg", "topdamage")},
    **{k: ("best KDA", lambda c: (c.kda, c.kills or 0))
       for k in ("kda", "bestkda", "topkda")},
    **{k: ("most assists", lambda c: (c.assists or 0, c.kills or 0))
       for k in ("assists", "mostassists", "topassists")},
}
ENEMY_WORDS = {"enemy", "enemies", "opp", "opponent", "them", "their", "red", "vs"}
ALLY_WORDS = {"ally", "allies", "team", "teammate", "mate", "our", "my", "blue"}


class NoMatch(ValueError):
    pass


def select(cands: list[Candidate], words: list[str], base_champs: dict[int, dict]) -> Candidate:
    """Resolve 'top frag', 'top', 'enemy jungle', 'lux', a nickname or a list number."""
    words = [w for w in " ".join(words).replace(",", " ").split() if w]
    side = None
    while words and words[0].lower() in ENEMY_WORDS | ALLY_WORDS:
        side = "enemy" if words.pop(0).lower() in ENEMY_WORDS else "ally"
    if not words:
        raise NoMatch("Who? A nickname, champion, lane, or `top frag`.")
    raw = " ".join(words)
    q = _squash(raw)

    def pool(prefer_allies=True):
        if side == "enemy":
            return [c for c in cands if c.enemy]
        if side == "ally" or prefer_allies:
            allies = [c for c in cands if not c.enemy]
            return allies if (allies or side == "ally") else list(cands)
        return list(cands)

    # list number (as shown by `honor`)
    if q.isdigit():
        i = int(q)
        if 1 <= i <= len(cands):
            return cands[i - 1]
        raise NoMatch(f"Pick 1-{len(cands)} (`honor` lists them).")

    # stat superlatives: top frag, most damage, best kda...
    if q in STAT_PICKS:
        what, key = STAT_PICKS[q]
        ps = [c for c in pool() if c.kills is not None]
        if not ps:
            raise NoMatch("End-of-game stats aren't loaded yet - use a name, champion or lane.")
        return max(ps, key=key)

    # exact nickname (with or without #tag)
    for c in cands:
        if q in (_squash(c.name), _squash(c.name.split("#")[0])):
            if side == "enemy" and not c.enemy or side == "ally" and c.enemy:
                continue
            return c

    # lane
    pos = POSITIONS.get(raw.lower()) or POSITIONS.get(q)
    if pos and pos not in ("FILL", "UNSELECTED"):
        hits = [c for c in pool() if c.role == pos]
        if len(hits) == 1:
            return hits[0]
        if not hits:
            where = "enemy team" if side == "enemy" else "your team"
            raise NoMatch(f"Nobody on {where} played {POSITION_LABEL.get(pos, pos)}"
                          + ("" if side else " (`honor enemy <lane>` for the other team)") + ".")
        raise NoMatch(f"Several players were {POSITION_LABEL.get(pos, pos)} - use a name or champion.")

    # champion, resolved only against champions in this game
    in_game = {}
    for c in pool(prefer_allies=False):
        info = base_champs.get(c.champ_id) or {"name": c.champ, "alias": ""}
        in_game[c.champ_id] = {"name": info.get("name", c.champ), "alias": info.get("alias", "")}
    try:
        cid = Static._resolve(raw, in_game, fuzzy=False)
        hits = [c for c in pool(prefer_allies=False) if c.champ_id == cid]
        if hits:
            return hits[0]
    except ValueError as e:
        if "ambiguous" in str(e):
            raise NoMatch(str(e)) from None

    # partial / fuzzy nickname
    ps = pool(prefer_allies=False)
    part = [c for c in ps if _squash(c.name.split("#")[0]).startswith(q)] or \
           [c for c in ps if q in _squash(c.name)]
    if len(part) == 1:
        return part[0]
    if len(part) > 1:
        raise NoMatch(f"'{raw}' matches " + ", ".join(c.name for c in part) + ".")
    names = {i: _squash(c.name.split("#")[0]) for i, c in enumerate(ps)}
    best = process.extractOne(q, names, scorer=fuzz.ratio, score_cutoff=75)
    if best:
        return ps[best[2]]
    raise NoMatch(f"Nobody matches '{raw}'. `honor` lists who you can honor.")


async def vote(lcu: LCU, puuid: str) -> None:
    await lcu.post("/lol-honor/v1/honor", {"recipientPuuid": puuid, "honorType": HONOR_TYPE})


async def submit(lcu: LCU) -> None:
    await lcu.post("/lol-honor/v1/ballot")
