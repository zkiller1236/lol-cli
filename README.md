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
lol mid top
lol invite SomeFriend
lol find
lol accept
lol ban yasuo
lol pick ahri
lol spells flash ignite
lol runes rec              # list the client's recommended pages for your pick/role
lol runes rec 2            # apply recommendation #2 (add `spells` for its summoner spells too)
lol skin list / lol skin 3
```

Shortcuts - type these without a command, they're read by where you are:

```
mid top                    # lobby with lane select: your two lanes
lux mid yone top           # Swiftplay-style lobby: champion + lane per slot ("lux, morde" works too)
ahri                       # champ select: hover for your ban/pick
ahri                       # ...same champion again locks it in (or `lock` / F6)
top                        # champ select: ask whoever is top to swap lanes
accept / decline           # champ select: answer trade / lane / pick-order requests
```

Nicknames work (mf, tf, j4, asol, morde, yi, mundo, ...).

Custom games: `queues custom`, `lobby 3100 --name My Game --password x`,
`bot add lux easy team2 mid`, `bot remove lux`, `team 2`, `lobby start`.

Store: `lol store --affordable`, then `lol buy <champion>` shows a preview and
`lol buy <champion> --yes` actually buys (Blue Essence only).

Debug: `lol api GET /lol-gameflow/v1/session`, `python tools/dump_endpoints.py perks`.

## Roadmap
- Rune page editor (build pages from scratch in the CLI)
- Per-champion presets (runes/spells/skin)
- Loot / Orange Essence crafting, full chat client
- Linux (Wine) client discovery
