# lol-cli

Drive the League of Legends client from the terminal. The real client keeps
running (its window can be closed with `lol ux hide`); lol-cli talks to its
local LCU API, the same way Blitz/Porofessor do.

**Ground rules:** every action is one you trigger. There's no auto-accept, no
auto-queue, no lobby name reveal, and it never touches game files. The LCU API is unofficial: it's
use-at-your-own-risk, and endpoints can change with any patch.

## Install

```
git clone https://github.com/zkiller1236/lol-cli
pip install -e lol-cli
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

`decline` depends on state: while searching it leaves the queue (no penalty), on a
found match it declines the match (that one can give a queue penalty), in champ
select it declines swap requests. Commands check the client's state first and
explain instead of sending requests that would fail.

In a party, members press F5 or type `ready` (again or `unready` to take it
back); the leader's F5 / `ready` starts the queue. Lobby cards show who's ready.

Swiftplay shows the PRIORITY ROLE (the role the queue is short on, faster
queue) and stars your picks that use it; `prio` lists your champions for it.

In champ select, the view says what's happening and what you can type (your
ban/pick turn, who you're waiting for, final setup). Typing a lane while you
still have to pick (`mid`, `jg`, `sup`, ...) lists your champions for it, most
played first; `champs <lane>` does the same anytime, and `lane <lane>` asks a
teammate to swap lanes.

Modes that offer you 2-3 champions show them as a numbered list (lanes,
mastery, which one you're hovering): type `2` or the name, then again to lock
in. ARAM shows your champion, the bench numbered (`1` swaps with the first
bench slot) and your rerolls.

Night Market (Your Shop) when it's running: `market` (or `nm`) shows your six
offers as cards, hidden until you `market reveal <#|all>`, with the discount;
`market buy <#|name> --yes` buys with RP (checks your RP and ownership first).

After a game, `honor` (or `commend`) lists who you can honor; pick by nickname,
champion, lane or stat: `honor top frag`, `honor jg`, `honor lux`, `honor windboy`,
`honor enemy mid`, `honor dmg`, `honor kda`, `honor 3`; `honor skip` to pass.

Your own shortcuts (saved in %APPDATA%\lol-cli\aliases.json):

```
alias add go queue start   # then just: go
alias                      # list yours + built-ins
alias rm go
```

In a custom lobby: `team 1` / `team 2` / `team spec` (plain `team` switches sides).
`leave` also quits a custom game's champ select (like the client's Quit button);
in matchmade champ select it refuses, since that would be a dodge. In the TUI,
`exit` closes the TUI itself - use `leave`.

Custom games: `custom` (list), `custom draft`, `custom aram --name My Game --password x`,
`bot add lux easy team2 mid`, `bot remove lux`, `team 2`, `lobby start`.

Store: `lol store --affordable`, then `lol buy <champion>` shows a preview and
`lol buy <champion> --yes` actually buys (Blue Essence only).

Debug: `lol api GET /lol-gameflow/v1/session`, `python tools/dump_endpoints.py perks`.

## Enemy lanes and pick suggestions

In champ select on Summoner's Rift, each visible enemy champion gets a guessed
lane (`MID?` = best guess, no `?` = it's the champion's main lane, or it has
Smite and goes jungle). Before you lock in, the middle panel suggests a few picks
for your lane. `suggest` (also `who`, `recommend`) shows every enemy lane and up to 8
picks with the reasons; `suggest top` checks another lane.

Suggestions weigh your mastery, how well the champion fits the lane, what your
team still lacks (AP vs AD damage, a frontline, crowd control) and ranged vs
melee against your guessed lane opponent. It all uses the client's own data, and
the client has no win-rate or matchup statistics, so these aren't counter-picks
in the op.gg sense.

## Roadmap
- Rune page editor (build pages from scratch in the CLI)
- Per-champion presets (runes/spells/skin)
- Loot / Orange Essence crafting, full chat client
- Linux (Wine) client discovery

## Closing

`close` quits League and the Riot Client cleanly (their own quit calls, no
process killing); `quit` is the same. `close lol` quits only League. It refuses during a game, a
found match or matchmade champ select unless you add `--force`.

## Headless

`ux hide` (F9 in the TUI) closes the client window; the client keeps running.
The client reopens its window by itself at the ready check and in champ select;
the TUI closes it again until you type `ux show`. If the window is already
closed when the TUI starts, it stays closed.

## Use at your own risk

lol-cli only does what you tell it to: no auto-accept, no auto-queue, no hidden
information, no game file changes. Tools built on the client's local API
(Blitz, Porofessor, ...) are generally tolerated, but Riot gives no guarantee
for third-party tools. It is Windows-only for now.

## AI-assisted project

I used AI to create almost everything here. However, this does not mean that
the project is of poor quality. Almost every feature has been tested and proven
to work (except skins), many bugs were fixed, many features were added for QoL
and more. If you do find any problems, bugs or potential improvements, pull
requests and issues are always welcome.

## License

MIT - see [LICENSE](LICENSE).

lol-cli isn't endorsed by Riot Games and doesn't reflect the views or opinions
of Riot Games or anyone officially involved in producing or managing Riot Games
properties. Riot Games, and all associated properties are trademarks or
registered trademarks of Riot Games, Inc.
