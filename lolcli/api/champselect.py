"""Champion select: picks, bans, spells, skins, trades, bench."""
from __future__ import annotations

import time

from ..lcu import LCU

CS = "/lol-champ-select/v1"


async def session(lcu: LCU) -> dict | None:
    return await lcu.get(f"{CS}/session", allow_404=True)


def all_actions(s: dict) -> list[dict]:
    return [a for group in s.get("actions", []) for a in group]


def my_cell(s: dict) -> int:
    return s.get("localPlayerCellId", -1)


def my_player(s: dict) -> dict:
    for p in s.get("myTeam", []):
        if p.get("cellId") == my_cell(s):
            return p
    return {}


def my_action(s: dict, kind: str, in_progress_only: bool = False) -> dict | None:
    """My current action of a type ("pick" / "ban"). Prefers the one in progress."""
    mine = [a for a in all_actions(s)
            if a.get("actorCellId") == my_cell(s) and a.get("type") == kind and not a.get("completed")]
    for a in mine:
        if a.get("isInProgress"):
            return a
    if in_progress_only:
        return None
    return mine[0] if mine else None


def time_left(s: dict) -> float:
    t = s.get("timer") or {}
    left = t.get("adjustedTimeLeftInPhase", 0)
    now = t.get("internalNowInEpoch")
    if now:
        left -= time.time() * 1000 - now
    return max(0.0, left / 1000)


def phase(s: dict) -> str:
    return (s.get("timer") or {}).get("phase", "")


async def pickable(lcu: LCU) -> set[int]:
    return set(await lcu.get(f"{CS}/pickable-champion-ids") or [])


async def bannable(lcu: LCU) -> set[int]:
    return set(await lcu.get(f"{CS}/bannable-champion-ids") or [])


async def hover(lcu: LCU, action_id: int, champion_id: int) -> None:
    await lcu.patch(f"{CS}/session/actions/{action_id}", {"championId": champion_id})


async def complete(lcu: LCU, action_id: int) -> None:
    await lcu.post(f"{CS}/session/actions/{action_id}/complete")


async def set_selection(lcu: LCU, **fields) -> None:
    """spell1Id, spell2Id, selectedSkinId, wardSkinId ..."""
    await lcu.patch(f"{CS}/session/my-selection", fields)


async def skins(lcu: LCU) -> list[dict]:
    return await lcu.get(f"{CS}/skin-carousel-skins") or []


async def reroll(lcu: LCU) -> None:
    await lcu.post(f"{CS}/session/my-selection/reroll")


async def bench_swap(lcu: LCU, champion_id: int) -> None:
    await lcu.post(f"{CS}/session/bench/swap/{champion_id}")


# kind is the URL family: "champion-swaps" (trade champions), "pick-order-swaps",
# or "position-swaps" (trade assigned lanes)
async def swap_request(lcu: LCU, kind: str, swap_id: int) -> None:
    await lcu.post(f"{CS}/session/{kind}/{swap_id}/request")


async def swap_respond(lcu: LCU, kind: str, swap_id: int, accept: bool) -> None:
    await lcu.post(f"{CS}/session/{kind}/{swap_id}/{'accept' if accept else 'decline'}")


async def swap_cancel(lcu: LCU, kind: str, swap_id: int) -> None:
    await lcu.post(f"{CS}/session/{kind}/{swap_id}/cancel")


def banned_ids(s: dict) -> set[int]:
    b = s.get("bans") or {}
    ids = set(b.get("myTeamBans") or []) | set(b.get("theirTeamBans") or [])
    ids |= {a.get("championId") for a in all_actions(s)
            if a.get("type") == "ban" and a.get("completed")}
    return {i for i in ids if i}


def locked_ids(s: dict, exclude_cell: int | None = None) -> set[int]:
    """Champions already locked in by anyone (except exclude_cell)."""
    ids = {a.get("championId") for a in all_actions(s)
           if a.get("type") == "pick" and a.get("completed") and a.get("actorCellId") != exclude_cell}
    for p in (s.get("myTeam") or []) + (s.get("theirTeam") or []):
        if p.get("cellId") != exclude_cell and p.get("championId"):
            ids.add(p["championId"])
    return {i for i in ids if i}


def find_action(s: dict, action_id: int) -> dict | None:
    return next((a for a in all_actions(s) if a.get("id") == action_id), None)
