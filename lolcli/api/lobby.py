"""Lobbies, queueing, roles, ready check."""
from __future__ import annotations

import re

from ..lcu import LCU, LCUError

# Shortcut -> candidate queue ids, first one that's joinable wins (ids move
# between patches/events). Anything else is matched against queue names.
QUEUE_ALIASES: dict[str, list[int]] = {
    "draft": [400], "normal": [400], "blind": [430], "ranked": [420], "solo": [420], "soloq": [420],
    "flex": [440], "aram": [450], "mayhem": [2400], "swift": [480], "swiftplay": [480],
    "quickplay": [490, 480], "arena": [1700, 1710, 1750], "urf": [900, 1900], "arurf": [900],
    "intro": [870], "beginner": [880], "intermediate": [890],
    "tft": [1090], "tftranked": [1100], "doubleup": [1160],
    "customblind": [3100], "customdraft": [3110], "customaram": [3200],
}

PLAYABLE = ("play", "tft", "custom", "tutorial")


def kind(q: dict) -> str:
    """What sort of queue this is, from the user's point of view."""
    if q.get("queueAvailability") != "Available":
        return "unavailable"
    desc = q.get("description") or q.get("name") or ""
    if q.get("isCustom"):
        return "custom" if q.get("isVisible") and desc else "hidden"
    if not desc:
        return "hidden"
    if "CLASH" in (q.get("type") or ""):
        return "clash"
    if "TUTORIAL" in (q.get("type") or ""):
        return "tutorial"
    if q.get("gameMode") == "TFT":
        return "tft"  # TFT queues are flagged invisible because TFT has its own tab
    return "play" if q.get("isVisible") else "hidden"


def label(q: dict) -> str:
    text = q.get("description") or q.get("name") or q.get("shortName") or f"queue {q['id']}"
    if q.get("gameMode") == "TFT" and "tft" not in text.lower():
        text = f"TFT {text}"
    return text


async def queues(lcu: LCU, available_only: bool = True) -> list[dict]:
    qs = await lcu.get("/lol-game-queues/v1/queues")
    if available_only:
        qs = [q for q in qs if q.get("queueAvailability") == "Available"]
    return sorted(qs, key=lambda q: q["id"])


def _check_joinable(q: dict) -> dict:
    k = kind(q)
    if k in PLAYABLE:
        return q
    if k == "clash":
        raise ValueError(f"{label(q)} ({q['id']}) needs a registered Clash team - do that in the client.")
    if k == "unavailable":
        raise ValueError(f"{label(q)} ({q['id']}) isn't open right now.")
    raise ValueError(f"Queue {q['id']} is an internal/hidden queue the client doesn't let players join. "
                     "See `queues` for the ones you can.")


async def resolve_queue(lcu: LCU, arg: str, joinable: bool = True) -> dict:
    qs = await queues(lcu, available_only=False)
    by_id = {q["id"]: q for q in qs}
    a = arg.strip().lower()
    if a.isdigit():
        q = by_id.get(int(a))
        if not q:
            raise ValueError(f"Queue {a} doesn't exist on this patch. See `queues`.")
        return _check_joinable(q) if joinable else q
    key = a.replace(" ", "").replace("-", "")
    if key in QUEUE_ALIASES:
        for qid in QUEUE_ALIASES[key]:
            if qid in by_id and kind(by_id[qid]) in PLAYABLE:
                return by_id[qid]
        raise ValueError(f"No '{arg}' queue is open right now. See `queues`.")
    ok = [q for q in qs if kind(q) in PLAYABLE]
    exact = [q for q in ok if label(q).lower() == a]
    hits = exact or [q for q in ok if a in label(q).lower()]
    hits.sort(key=lambda q: (kind(q) == "custom", q["id"]))  # prefer real queues over customs
    if not hits:
        raise ValueError(f"No open queue matches '{arg}'. See `queues`.")
    return hits[0]


async def get(lcu: LCU) -> dict | None:
    return await lcu.get("/lol-lobby/v2/lobby", allow_404=True)


async def create(lcu: LCU, queue_id: int) -> dict:
    return await lcu.post("/lol-lobby/v2/lobby", {"queueId": queue_id})


def safe_lobby_name(name: str) -> str:
    """The client rejects punctuation such as apostrophes (INVALID_LOBBY_NAME)."""
    clean = re.sub(r"[^A-Za-z0-9 ]", "", name)
    return re.sub(r" +", " ", clean).strip()[:30] or "Custom Game"


async def create_custom(lcu: LCU, q: dict, name: str, password: str = "") -> dict:
    """Custom-game lobby built from a custom queue's own settings."""
    name = safe_lobby_name(name)
    body = {
        "isCustom": True,
        "customGameLobby": {
            "lobbyName": name,
            "lobbyPassword": password,
            "configuration": {
                "gameMode": q.get("gameMode"),
                "gameMutator": q.get("assetMutator") or "",
                "gameServerRegion": "",
                "mapId": q.get("mapId"),
                "mutators": {"id": (q.get("gameTypeConfig") or {}).get("id")},
                "spectatorPolicy": "AllAllowed",
                "teamSize": q.get("numPlayersPerTeam", 5),
            },
        },
    }
    try:
        return await lcu.post("/lol-lobby/v2/lobby", body)
    except LCUError:
        # newer clients may also want the custom queue id
        return await lcu.post("/lol-lobby/v2/lobby", {**body, "queueId": q["id"]})


async def create_practice_tool(lcu: LCU, name: str = "Practice Tool", team_size: int = 1) -> dict:
    """Practice Tool lobby, built from the client's own Practice Tool custom queue."""
    qs = [q for q in await queues(lcu) if q.get("gameMode") == "PRACTICETOOL" and kind(q) == "custom"]
    if not qs:
        raise ValueError("The client isn't offering a Practice Tool queue right now.")
    return await create_custom(lcu, dict(qs[0], numPlayersPerTeam=team_size), name)


async def start_custom(lcu: LCU) -> None:
    await lcu.post("/lol-lobby/v1/lobby/custom/start-champ-select")


async def leave(lcu: LCU) -> None:
    await lcu.delete("/lol-lobby/v2/lobby")


async def set_positions(lcu: LCU, first: str, second: str) -> None:
    await lcu.put("/lol-lobby/v2/lobby/members/localMember/position-preferences",
                  {"firstPreference": first, "secondPreference": second})


async def player_slots(lcu: LCU) -> list[dict]:
    lob = await get(lcu) or {}
    return list((lob.get("localMember") or {}).get("playerSlots") or [])


async def set_player_slots(lcu: LCU, slots: list[dict]) -> None:
    """Swiftplay-style champion/role preselection before queueing (experimental)."""
    await lcu.put("/lol-lobby/v1/lobby/members/localMember/player-slots", slots)


async def search_start(lcu: LCU) -> None:
    await lcu.post("/lol-lobby/v2/lobby/matchmaking/search")


async def search_stop(lcu: LCU) -> None:
    await lcu.delete("/lol-lobby/v2/lobby/matchmaking/search")


async def search_state(lcu: LCU) -> dict | None:
    return await lcu.get("/lol-matchmaking/v1/search", allow_404=True)


async def accept(lcu: LCU) -> None:
    await lcu.post("/lol-matchmaking/v1/ready-check/accept")


async def decline(lcu: LCU) -> None:
    await lcu.post("/lol-matchmaking/v1/ready-check/decline")
