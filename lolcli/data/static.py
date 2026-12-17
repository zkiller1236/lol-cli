"""Static game data served by the client itself (champions, spells, runes, queues)."""
from __future__ import annotations

import re

from rapidfuzz import fuzz, process

from ..lcu import LCU

ASSETS = "/lol-game-data/assets/v1"

SPELL_ALIASES = {
    "tp": "teleport", "flash": "flash", "f": "flash", "ignite": "ignite", "ign": "ignite",
    "exh": "exhaust", "exhaust": "exhaust", "heal": "heal", "barrier": "barrier",
    "cleanse": "cleanse", "ghost": "ghost", "smite": "smite", "snowball": "mark",
    "mark": "mark", "clarity": "clarity",
}

# Common nicknames (normalised) -> normalised champion name.
CHAMP_NICKNAMES = {
    "mf": "missfortune", "tf": "twistedfate", "j4": "jarvaniv", "jarvan": "jarvaniv",
    "asol": "aurelionsol", "yi": "masteryi", "mundo": "drmundo", "nunu": "nunuwillump",
    "tk": "tahmkench", "tahm": "tahmkench", "gp": "gangplank", "lb": "leblanc", "ez": "ezreal",
    "cait": "caitlyn", "heimer": "heimerdinger", "fiddle": "fiddlesticks", "kha": "khazix",
    "k6": "khazix", "rek": "reksai", "vel": "velkoz", "cho": "chogath", "naut": "nautilus",
    "blitz": "blitzcrank", "malph": "malphite", "morde": "mordekaiser", "trynd": "tryndamere",
    "xin": "xinzhao", "lee": "leesin", "ww": "warwick", "renata": "renataglasc", "kog": "kogmaw",
    "cass": "cassiopeia", "voli": "volibear", "noc": "nocturne", "panth": "pantheon",
    "sej": "sejuani", "liss": "lissandra", "ori": "orianna", "kass": "kassadin", "mord": "mordekaiser",
    "aatrox": "aatrox", "wu": "wukong", "mumu": "amumu", "kat": "katarina", "ali": "alistar",
    "seraph": "seraphine", "bel": "belveth", "belveth": "belveth", "ksante": "ksante",
    "trist": "tristana", "sera": "seraphine", "zil": "zilean", "shaco": "shaco", "eve": "evelynn",
}

POSITIONS = {
    "top": "TOP", "toplane": "TOP", "jungle": "JUNGLE", "jg": "JUNGLE", "jgl": "JUNGLE", "jungler": "JUNGLE", "jung": "JUNGLE",
    "mid": "MIDDLE", "middle": "MIDDLE", "midlane": "MIDDLE", "bot": "BOTTOM", "bottom": "BOTTOM",
    "adc": "BOTTOM", "ad": "BOTTOM", "carry": "BOTTOM", "marksman": "BOTTOM",
    "sup": "UTILITY", "supp": "UTILITY", "support": "UTILITY", "utility": "UTILITY",
    "fill": "FILL", "any": "FILL", "none": "UNSELECTED", "unselected": "UNSELECTED",
}
LANE_WORD = {"TOP": "top", "JUNGLE": "jungle", "MIDDLE": "mid", "BOTTOM": "bot", "UTILITY": "support"}

POSITION_LABEL = {"TOP": "Top", "JUNGLE": "Jungle", "MIDDLE": "Mid", "BOTTOM": "Bot",
                  "UTILITY": "Support", "FILL": "Fill", "UNSELECTED": "-", "": "-"}


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def position(arg: str) -> str:
    p = POSITIONS.get(arg.lower())
    if not p:
        raise ValueError(f"Unknown position '{arg}'. Use top/jungle/mid/bot/support/fill.")
    return p


class Static:
    def __init__(self, lcu: LCU):
        self.lcu = lcu
        self._champs: dict[int, dict] | None = None
        self._spells: list[dict] | None = None
        self._perks: dict[int, dict] | None = None
        self._styles: dict[int, dict] | None = None

    # ---- champions -------------------------------------------------------
    async def champions(self) -> dict[int, dict]:
        if self._champs is None:
            data = await self.lcu.get(f"{ASSETS}/champion-summary.json")
            self._champs = {c["id"]: c for c in data if c["id"] > 0}
        return self._champs

    async def base_champions(self) -> dict[int, dict]:
        """One entry per champion name (lowest id), hiding mode variants like Jade_Ahri."""
        if getattr(self, "_base", None) is None:
            by_name: dict[str, int] = {}
            for cid, c in sorted((await self.champions()).items()):
                by_name.setdefault(c["name"], cid)
            champs = await self.champions()
            self._base = {cid: champs[cid] for cid in by_name.values()}
        return self._base

    async def champ_name(self, cid: int | None) -> str:
        if not cid:
            return ""
        c = (await self.champions()).get(cid)
        return c["name"] if c else f"#{cid}"

    async def champ_id(self, query: str, pool: set[int] | None = None) -> int:
        """Fuzzy champion lookup, then (optionally) check it's in the allowed set.

        The name is always resolved against *all* champions first, so a
        champion you can't pick is an error, never silently swapped for
        a similar-looking one you can.
        """
        champs = await self.champions()
        cid = self._resolve(query, await self.base_champions())
        if pool is not None and cid not in pool:
            # mode variants (e.g. Jade_Ahri, id 60103) share the name; use the one this mode offers
            variant = [i for i in pool if i in champs and champs[i]["name"] == champs[cid]["name"]]
            if variant:
                return variant[0]
            raise ValueError(f"{champs[cid]['name']} isn't available right now "
                             "(not owned, banned, taken, or not in this mode).")
        return cid

    @staticmethod
    def _resolve(query: str, champs: dict[int, dict], fuzzy: bool = True) -> int:
        q = norm(query)
        if not q:
            raise ValueError("Which champion?")
        if q.isdigit() and int(q) in champs:
            return int(q)
        for cid, c in champs.items():
            if q in (norm(c["name"]), norm(c.get("alias", ""))):
                return cid
        nick = CHAMP_NICKNAMES.get(q)
        if nick:
            for cid, c in champs.items():
                if norm(c["name"]) == nick:
                    return cid
        prefix = [cid for cid, c in champs.items()
                  if norm(c["name"]).startswith(q) or norm(c.get("alias", "")).startswith(q)]
        if len(prefix) == 1:
            return prefix[0]
        if len(prefix) > 1:
            names = ", ".join(sorted(champs[c]["name"] for c in prefix))
            raise ValueError(f"'{query}' is ambiguous: {names}.")
        if not fuzzy:
            raise ValueError(f"No champion matches '{query}'.")
        names = {cid: norm(c["name"]) for cid, c in champs.items()}
        best = process.extractOne(q, names, scorer=fuzz.ratio, score_cutoff=80)
        if best:
            return best[2]
        raise ValueError(f"No champion matches '{query}'.")

    # ---- summoner spells -------------------------------------------------
    async def spells(self) -> list[dict]:
        if self._spells is None:
            self._spells = [s for s in await self.lcu.get(f"{ASSETS}/summoner-spells.json")
                            if s.get("id", 0) > 0]
        return self._spells

    async def spell_name(self, sid: int | None) -> str:
        for s in await self.spells():
            if s["id"] == sid:
                return s["name"]
        return "-" if not sid else f"#{sid}"

    async def spell_id(self, query: str, game_mode: str | None = None) -> int:
        q = SPELL_ALIASES.get(query.lower(), query.lower())
        spells = await self.spells()
        matches = [s for s in spells if norm(s["name"]) == norm(q)] or \
                  [s for s in spells if norm(s["name"]).startswith(norm(q))]
        if not matches:
            raise ValueError(f"No summoner spell matches '{query}'.")
        if game_mode:
            in_mode = [s for s in matches if game_mode in s.get("gameModes", [])]
            matches = in_mode or matches
        return matches[0]["id"]

    # ---- runes -----------------------------------------------------------
    async def perks(self) -> dict[int, dict]:
        if self._perks is None:
            self._perks = {p["id"]: p for p in await self.lcu.get(f"{ASSETS}/perks.json")}
        return self._perks

    async def styles(self) -> dict[int, dict]:
        if self._styles is None:
            data = await self.lcu.get(f"{ASSETS}/perkstyles.json")
            self._styles = {s["id"]: s for s in data.get("styles", [])}
        return self._styles

    async def perk_name(self, pid: int) -> str:
        p = (await self.perks()).get(pid)
        return p["name"] if p else ("-" if not pid or pid < 0 else f"#{pid}")

    async def style_name(self, sid: int) -> str:
        s = (await self.styles()).get(sid)
        return s["name"] if s else ("-" if not sid or sid < 0 else f"#{sid}")
