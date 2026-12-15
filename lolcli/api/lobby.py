"""Lobbies, queueing, roles, ready check."""
from __future__ import annotations

from ..lcu import LCU

# Short names people actually type → queue ids. Anything else is matched
# against the client's own queue list.
QUEUE_ALIASES = {
    "draft": 400, "normal": 400, "blind": 430, "ranked": 420, "solo": 420, "soloq": 420,
    "flex": 440, "aram": 450, "swift": 480, "swiftplay": 480, "quickplay": 490,
    "arena": 1700, "urf": 900, "arurf": 900, "intro": 870, "beginner": 880, "intermediate": 890,
}


async def queues(lcu: LCU, available_only: bool = True) -> list[dict]:
    qs = await lcu.get("/lol-game-queues/v1/queues")
    if available_only:
        qs = [q for q in qs if q.get("queueAvailability") == "Available"]
    return sorted(qs, key=lambda q: q["id"])


async def resolve_queue(lcu: LCU, arg: str) -> dict:
    qs = await queues(lcu, available_only=False)
    by_id = {q["id"]: q for q in qs}
    qid = int(arg) if arg.isdigit() else QUEUE_ALIASES.get(arg.lower())
    if qid is None:
        a = arg.lower()
        hits = [q for q in qs if q.get("queueAvailability") == "Available" and
                (a in (q.get("description") or "").lower() or a in (q.get("shortName") or "").lower()
                 or a in (q.get("name") or "").lower())]
        if not hits:
            raise ValueError(f"No available queue matches '{arg}'. See `lol queues`.")
        return hits[0]
    if qid not in by_id:
        raise ValueError(f"Queue {qid} doesn't exist on this patch. See `lol queues`.")
    if by_id[qid].get("queueAvailability") != "Available":
        raise ValueError(f"Queue {qid} ({by_id[qid].get('description')}) isn't available right now.")
    return by_id[qid]


async def get(lcu: LCU) -> dict | None:
    return await lcu.get("/lol-lobby/v2/lobby", allow_404=True)


async def create(lcu: LCU, queue_id: int) -> dict:
    return await lcu.post("/lol-lobby/v2/lobby", {"queueId": queue_id})


async def create_practice_tool(lcu: LCU, name: str = "lol-cli practice") -> dict:
    return await lcu.post("/lol-lobby/v2/lobby", {
        "isCustom": True,
        "customGameLobby": {
            "lobbyName": name,
            "lobbyPassword": "",
            "configuration": {
                "gameMode": "PRACTICETOOL", "gameMutator": "", "gameServerRegion": "",
                "mapId": 11, "mutators": {"id": 1}, "spectatorPolicy": "AllAllowed", "teamSize": 1,
            },
        },
    })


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
