"""Your Shop ("Night Market"): personal discounted skin offers, revealed one by one."""
from __future__ import annotations

from datetime import datetime, timezone

from ..lcu import LCU


async def status(lcu: LCU) -> dict | None:
    st = await lcu.get("/lol-yourshop/v1/status", allow_404=True)
    if not isinstance(st, dict) or not st.get("endTime"):
        return None
    try:
        end = datetime.fromisoformat(st["endTime"].replace("Z", "+00:00"))
        start = datetime.fromisoformat(st["startTime"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None
    now = datetime.now(timezone.utc)
    if not start <= now < end:
        return None
    return {**st, "end": end, "left": end - now}


async def offers(lcu: LCU) -> list[dict]:
    return await lcu.get("/lol-yourshop/v1/offers", allow_404=True) or []


async def reveal(lcu: LCU, offer_id: str) -> None:
    await lcu.post(f"/lol-yourshop/v1/offers/{offer_id}/reveal")


async def purchase(lcu: LCU, offer_id: str) -> dict:
    return await lcu.post(f"/lol-yourshop/v1/offers/{offer_id}/purchase") or {}
