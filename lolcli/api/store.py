"""Wallet, champion ownership, Blue Essence purchases."""
from __future__ import annotations

import json

import httpx

from ..lcu import LCU, LCUError
from . import gameflow


async def wallet(lcu: LCU) -> dict:
    """Returns {"be": int|None, "rp": int|None}."""
    try:
        w = await lcu.get("/lol-inventory/v1/wallet",
                          params={"currencyTypes": json.dumps(["lol_blue_essence", "RP"])})
        return {"be": w.get("lol_blue_essence"), "rp": w.get("RP")}
    except LCUError:
        w = await lcu.get("/lol-store/v1/wallet")
        return {"be": w.get("ip"), "rp": w.get("rp")}


async def champions_owned(lcu: LCU) -> dict[int, dict]:
    me = await gameflow.me(lcu)
    data = await lcu.get(f"/lol-champions/v1/inventories/{me['summonerId']}/champions-minimal")
    return {c["id"]: c for c in data if c["id"] > 0}


async def catalog(lcu: LCU, inventory_type: str = "CHAMPION") -> list[dict]:
    items = await lcu.get("/lol-store/v1/catalog") or []
    return [i for i in items if i.get("inventoryType") == inventory_type]


def be_price(item: dict) -> int | None:
    for p in item.get("prices", []):
        if p.get("currency") == "IP":
            return p.get("cost")
    return None


async def purchase_request(lcu: LCU, item: dict) -> tuple[str, dict]:
    """Build (url, body) for a Blue Essence purchase without sending it."""
    cost = be_price(item)
    if cost is None:
        raise ValueError("This item can't be bought with Blue Essence.")
    store_url = await lcu.get("/lol-store/v1/getStoreUrl")
    me = await gameflow.me(lcu)
    body = {
        "accountId": me["accountId"],
        "items": [{
            "inventoryType": item["inventoryType"],
            "itemId": item["itemId"],
            "ipCost": cost,
            "quantity": 1,
        }],
    }
    return f"{store_url.rstrip('/')}/storefront/v3/purchase?language=en_US", body


async def purchase(lcu: LCU, item: dict) -> dict:
    url, body = await purchase_request(lcu, item)
    token = (await lcu.get("/lol-rso-auth/v1/authorization/access-token"))["token"]
    async with httpx.AsyncClient(timeout=20) as http:
        r = await http.post(url, json=body, headers={"Authorization": f"Bearer {token}"})
    if r.status_code >= 400:
        raise LCUError(r.status_code, r.text[:300], "storefront/v3/purchase")
    return r.json() if r.content else {}
