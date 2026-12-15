"""Rune pages."""
from __future__ import annotations

from ..lcu import LCU, LCUError

P = "/lol-perks/v1"
CLI_PREFIX = "CLI "


async def pages(lcu: LCU) -> list[dict]:
    return await lcu.get(f"{P}/pages") or []


async def set_current(lcu: LCU, page_id: int) -> None:
    await lcu.put(f"{P}/currentpage", page_id)


async def recommended(lcu: LCU, champion_id: int, position: str, map_id: int) -> list[dict]:
    pos = position if position not in ("", "FILL", "UNSELECTED") else "NONE"
    last_err = None
    for p in (pos, pos.lower()):
        try:
            return await lcu.get(f"{P}/recommended-pages/champion/{champion_id}/position/{p}/map/{map_id}") or []
        except LCUError as e:
            last_err = e
    raise last_err  # type: ignore[misc]


async def write_page(lcu: LCU, page: dict, overwrite_id: int | None = None) -> dict:
    """Create a page, reusing an earlier lol-cli page or an explicitly chosen one when full."""
    existing = await pages(lcu)
    target = overwrite_id
    if target is None:
        for p in existing:
            if p.get("isEditable") and p.get("name", "").startswith(CLI_PREFIX):
                target = p["id"]
                break
    if target is not None:
        await lcu.put(f"{P}/pages/{target}", {**page, "id": target})
        await set_current(lcu, target)
        return {**page, "id": target}
    try:
        return await lcu.post(f"{P}/pages", page)
    except LCUError as e:
        raise LCUError(e.status, f"{e.message} - rune page slots are probably full; "
                       "pass --overwrite <page> to replace one.", e.path)


def page_from_recommendation(rec: dict, name: str) -> dict:
    return {
        "name": name[:25],
        "primaryStyleId": rec["primaryPerkStyleId"],
        "subStyleId": rec["secondaryPerkStyleId"],
        "selectedPerkIds": [p["id"] if isinstance(p, dict) else p for p in rec["perks"]],
        "current": True,
    }
