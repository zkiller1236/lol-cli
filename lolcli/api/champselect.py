"""Champion select: picks, bans, spells, skins, trades, bench."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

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


def _pool(ids) -> set[int] | None:
    """None = unrestricted. The client sends [-1] (e.g. in custom games) to mean "anything"."""
    ids = set(ids or [])
    if not ids or any(i <= 0 for i in ids):
        return None
    return ids


async def pickable(lcu: LCU) -> set[int] | None:
    return _pool(await lcu.get(f"{CS}/pickable-champion-ids"))


async def bannable(lcu: LCU) -> set[int] | None:
    return _pool(await lcu.get(f"{CS}/bannable-champion-ids"))


async def hover(lcu: LCU, action_id: int, champion_id: int) -> None:
    await lcu.patch(f"{CS}/session/actions/{action_id}", {"championId": champion_id})


async def complete(lcu: LCU, action_id: int, champion_id: int) -> None:
    """Lock in. POST .../complete answers 204 but does nothing on current patches;
    PATCH with completed:true is what actually locks."""
    await lcu.patch(f"{CS}/session/actions/{action_id}", {"championId": champion_id, "completed": True})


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


# ---- "type it again to lock": remember the last hover made *during your turn*.
# Each `lol` command is its own process, so this lives in a small temp file.
_HOVER_FILE = Path(tempfile.gettempdir()) / "lol-cli-last-hover.json"


def remember_hover(s: dict, action_id: int, champion_id: int, on_turn: bool) -> None:
    try:
        _HOVER_FILE.write_text(json.dumps({
            "game": s.get("gameId") or s.get("id"), "action": action_id,
            "champion": champion_id, "on_turn": on_turn, "at": time.time(),
        }), encoding="utf-8")
    except OSError:
        pass


def hovered_this_turn(s: dict, action_id: int, champion_id: int) -> bool:
    """True if you hovered this exact champion for this action while it was your turn."""
    try:
        h = json.loads(_HOVER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (h.get("game") == (s.get("gameId") or s.get("id")) and h.get("action") == action_id
            and h.get("champion") == champion_id and h.get("on_turn") is True
            and time.time() - h.get("at", 0) < 120)


async def subset(lcu: LCU) -> list[int]:
    """Champion options you must choose from (modes that offer 2-3 champions)."""
    data = await lcu.get("/lol-lobby-team-builder/champ-select/v1/subset-champion-list", allow_404=True)
    return [int(c) for c in data or [] if isinstance(c, int) and c > 0]


async def options(lcu: LCU, s: dict) -> tuple[str | None, list[int]]:
    """('choice', ids) when you pick from offered champions, ('bench', ids) for the
    ARAM bench, else (None, [])."""
    if s.get("allowSubsetChampionPicks"):
        ids = await subset(lcu)
        if ids:
            return "choice", ids
    if has_bench(s):
        return "bench", bench_ids(s)
    return None, []


def bench_ids(s: dict) -> list[int]:
    """ARAM 'Available champions' (the bench), in client order."""
    return [b.get("championId") for b in s.get("benchChampions") or [] if (b.get("championId") or 0) > 0]


def has_bench(s: dict) -> bool:
    return bool(s.get("benchEnabled") or bench_ids(s))
