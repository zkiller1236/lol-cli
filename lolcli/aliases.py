"""User-defined command aliases, saved in %APPDATA%\\lol-cli\\aliases.json."""
from __future__ import annotations

import json
import os
from pathlib import Path

FILE = Path(os.environ.get("APPDATA") or Path.home()) / "lol-cli" / "aliases.json"


def load() -> dict[str, str]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
        return {str(k).lower(): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(aliases: dict[str, str]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(dict(sorted(aliases.items())), indent=2), encoding="utf-8")
