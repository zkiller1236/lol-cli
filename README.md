# lol-cli

Drive the League of Legends client from the terminal. The real client keeps
running (its window can be closed with `lol ux hide`); lol-cli talks to its
local LCU API, the same way Blitz/Porofessor do.

**Ground rules:** every action is one you trigger. There's no auto-accept, no
auto-queue, no lobby name reveal, and it never touches game files. The LCU API is unofficial: it's
use-at-your-own-risk, and endpoints can change with any patch.

## Install

```
pip install -e E:\lol-cli
```

## Use

```
lol launch                 # start League via the Riot Client (log in there)
lol ux hide                # close the client window, backend keeps running
lol tui                    # live view + command bar (F2 accept, F5 find/cancel, F6 lock)
                           # drag the divider or Alt+arrows to resize, F10 hide a pane, F12 side-by-side/stacked
lol watch                  # notify-only event feed with terminal bell
lol help                   # all commands
```

Typical game:

```
lol lobby draft
lol roles mid top
lol invite SomeFriend
lol find
lol accept
lol ban yasuo
lol pick ahri
lol spells flash ignite
lol runes rec              # client's recommended page for your pick/role
lol skin list / lol skin 3
```

Store: `lol store --affordable`, then `lol buy <champion>` shows a preview and
`lol buy <champion> --yes` actually buys (Blue Essence only).

Debug: `lol api GET /lol-gameflow/v1/session`, `python tools/dump_endpoints.py perks`.

## Roadmap
- Rune page editor (build pages from scratch in the CLI)
- Per-champion presets (runes/spells/skin)
- Loot / Orange Essence crafting, full chat client
- Linux (Wine) client discovery
