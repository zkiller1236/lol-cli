"""Dump the running client's API catalogue (functions + events) to endpoints.json.

Endpoint names drift between patches; use this to check what this patch offers:

    python tools/dump_endpoints.py            # writes endpoints.json, prints a summary
    python tools/dump_endpoints.py perks      # also print functions/events containing "perks"
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lolcli.lcu import LCU  # noqa: E402


async def main(filters: list[str]) -> None:
    lcu = LCU()
    try:
        data = await lcu.post("/help")
        try:
            full = await lcu.request("POST", "/help", params={"format": "Full"})
        except Exception:
            full = None
    finally:
        await lcu.close()
    out = Path(__file__).resolve().parents[1] / "endpoints.json"
    out.write_text(json.dumps({"help": data, "full": full}, indent=1), encoding="utf-8")
    fns, evs = data.get("functions", {}), data.get("events", {})
    print(f"{len(fns)} functions, {len(evs)} events -> {out}")
    for f in filters:
        f = f.lower()
        for name in sorted(fns):
            if f in name.lower():
                print("fn ", name)
        for name in sorted(evs):
            if f in name.lower():
                print("ev ", name)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
