"""Friends, party invites, chat."""
from __future__ import annotations

import json
import re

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


_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "@": "a", "$": "s"})


def _loose(s: str) -> str:
    """Lowercase, no spaces/symbols, leetspeak undone: 'Ju5tCyan' -> 'justcyan'."""
    return re.sub(r"[^a-z]", "", norm(s).translate(_LEET))


async def find_friend(lcu: LCU, query: str) -> dict:
    """Exact Riot ID / name, then prefix, then substring (leetspeak-tolerant, online friends
    first), then fuzzy."""
    fs = await friends(lcu)
    q = norm(query.split("#")[0])
    online = lambda f: f.get("availability") not in (None, "", "offline")   # noqa: E731
    for f in fs:
        if norm(query) in (norm(display_name(f)), norm(f.get("gameName", ""))) or \
                q == norm(f.get("gameName", "")):
            return f
    lq = _loose(query.split("#")[0])
    for test in (lambda n: n.startswith(lq), lambda n: lq in n):
        hits = [f for f in fs if lq and test(_loose(f.get("gameName") or display_name(f)))]
        if len(hits) > 1 and any(online(f) for f in hits):
            hits = [f for f in hits if online(f)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            raise ValueError(f"'{query}' matches " + ", ".join(display_name(f) for f in hits) + ".")
    names = {i: _loose(f.get("gameName") or display_name(f)) for i, f in enumerate(fs)}
    best = process.extractOne(lq, names, scorer=fuzz.WRatio, score_cutoff=75)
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


_sender_cache: dict[int, str] = {}


async def invite_sender(lcu: LCU, inv: dict) -> str:
    """Name#TAG of who sent a party invite (invites only carry the summoner id now)."""
    sid = inv.get("fromSummonerId")
    if inv.get("fromSummonerName"):
        return inv["fromSummonerName"]
    if not sid:
        return "someone"
    if sid not in _sender_cache:
        name = ""
        for f in await friends(lcu):
            if f.get("summonerId") == sid:
                name = display_name(f)
                break
        if not name:
            try:
                s = await lcu.get(f"/lol-summoner/v1/summoners/{sid}", allow_404=True) or {}
                if s.get("gameName"):
                    name = f"{s['gameName']}#{s.get('tagLine', '')}".rstrip("#")
            except Exception:
                pass
        _sender_cache[sid] = name or f"summoner {sid}"
    return _sender_cache[sid]
