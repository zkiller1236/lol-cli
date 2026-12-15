"""Friends, party invites, chat."""
from __future__ import annotations

import json

from rapidfuzz import fuzz, process

from ..data.static import norm
from ..lcu import LCU

ONLINE = {"chat", "away", "dnd", "mobile"}


def display_name(f: dict) -> str:
    gn, tag = f.get("gameName"), f.get("gameTag") or f.get("tagLine")
    if gn:
        return f"{gn}#{tag}" if tag else gn
    return f.get("name") or f.get("summonerName") or "?"


async def friends(lcu: LCU) -> list[dict]:
    return await lcu.get("/lol-chat/v1/friends") or []


async def find_friend(lcu: LCU, query: str) -> dict:
    fs = await friends(lcu)
    q = norm(query)
    for f in fs:
        if q in (norm(display_name(f)), norm(f.get("gameName", ""))):
            return f
    names = {i: norm(f.get("gameName") or display_name(f)) for i, f in enumerate(fs)}
    best = process.extractOne(q, names, scorer=fuzz.WRatio, score_cutoff=70)
    if not best:
        raise ValueError(f"No friend matches '{query}'.")
    return fs[best[2]]


def party_of(friend: dict) -> dict | None:
    """Open-party info a friend broadcasts in their presence (if any)."""
    pty = (friend.get("lol") or {}).get("pty")
    if not pty:
        return None
    try:
        return json.loads(pty)
    except ValueError:
        return None


async def invite(lcu: LCU, summoner_id: int) -> None:
    await lcu.post("/lol-lobby/v2/lobby/invitations", [{"toSummonerId": summoner_id}])


async def received_invites(lcu: LCU) -> list[dict]:
    invs = await lcu.get("/lol-lobby/v2/received-invitations") or []
    return [i for i in invs if i.get("state") == "Pending"]


async def respond_invite(lcu: LCU, invitation_id: str, accept: bool) -> None:
    await lcu.post(f"/lol-lobby/v2/received-invitations/{invitation_id}/{'accept' if accept else 'decline'}")


async def join_party(lcu: LCU, party_id: str) -> None:
    await lcu.post(f"/lol-lobby/v2/party/{party_id}/join")


async def kick(lcu: LCU, summoner_id: int) -> None:
    await lcu.post(f"/lol-lobby/v2/lobby/members/{summoner_id}/kick")


async def promote(lcu: LCU, summoner_id: int) -> None:
    await lcu.post(f"/lol-lobby/v2/lobby/members/{summoner_id}/promote")


async def set_party_type(lcu: LCU, kind: str) -> None:
    await lcu.request("PUT", "/lol-lobby/v2/lobby/partyType", raw_body=json.dumps(kind))


async def conversations(lcu: LCU) -> list[dict]:
    return await lcu.get("/lol-chat/v1/conversations") or []


async def send_message(lcu: LCU, conversation_id: str, body: str) -> None:
    await lcu.post(f"/lol-chat/v1/conversations/{conversation_id}/messages",
                   {"body": body, "type": "chat"})


async def messages(lcu: LCU, conversation_id: str) -> list[dict]:
    return await lcu.get(f"/lol-chat/v1/conversations/{conversation_id}/messages") or []
