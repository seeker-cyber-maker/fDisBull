# Starter harness: launch, wait, act, check, save and read

Use this for a new DOS game instead of writing those parts again. It runs inside
`z-controller`. It knows no game: you teach it screens, controls and numbers, and
it keeps them for the next launch.

**The one habit:** send `status`, then do what `next` says. Every reply from these
verbs carries `next`: the request to send, what you should see, and what to do if
you don't.
Replace every value that starts with `FILL`.

## Set up once

You need a private copy of the game, a prepared debugger backend and a project
made with `fdisbull import`. Keep all of them outside Git.

```sh
fdisbull z-starter /private/work/mygame --kind management
```

| Kind | It asks for | It adds |
| --- | --- | --- |
| `general` | Nothing extra | Nothing |
| `text` | Nothing extra | `say`: type a line and get the new text |
| `adventure` | `x`, `y`, `room` | Nothing |
| `action` | `x`, `y` | Nothing |
| `rts` | `unit_type`, `unit_owner` | Nothing |
| `turn-based` | `turn` | Nothing |
| `management` | `money`, `date` | Nothing |

The command prints the `z-controller` command to run next. Keep the workspace
outside the game folder, because a changed game folder blocks restore.

`z-controller` reads one JSON request per line and must stay open. If your shell
tool closes its input after each command, use a pipe:

```sh
cd /private/work/mygame && mkfifo in
sleep 100000 > in &
fdisbull z-controller ../mygame.fdb --executable /path/to/backend \
  --game-dir /private/games/mygame --actions actions.py --root . < in > out.jsonl &
echo '{"verb":"status"}' > in; sleep 2; tail -n 1 out.jsonl
```

## The stages

| Stage | Do | You should see | If not |
| --- | --- | --- | --- |
| look | `look`, then `learn-screen` with a box that never changes | `still: true`, then `saved: true` | Use a larger `guest_ms`, or a smaller box |
| ready | `set-ready` with the screen that accepts input | `ready` is stored | Leave the intro first, then learn the next screen |
| start | `start` | `ready: true` | Open the picture named in the error |
| control | `click` or `key`, learn the new screen, then `name-control` | `from` and `to` | `changed: null`: try `method: "int33"`, or a key |
| save | `save-point`, leave that screen, then `restore-point` | `proven: true` | Use the game's own save menu and `park` this stage |
| read | `find-value`, change the number in the game, repeat | `confirmed: true` | Try `size` 1 or 4 |
| kind | The numbers this kind of game needs | Each one confirmed | `park` it and say why |
| relaunch | `close`, run the command again, then `start` | `from_launch: true` | Add the missing control to `boot` |
| play | Your own named controls | The screens you expect | Learn one more screen |

**Example.** All numbers here are invented.

```json
{"verb":"look"}
{"verb":"learn-screen","params":{"name":"title","box":[40,20,200,60]}}
{"verb":"set-ready","params":{"screen":"title"}}
{"verb":"click","params":{"x":160,"y":120}}
{"verb":"learn-screen","params":{"name":"map","box":[0,0,80,16]}}
{"verb":"name-control","params":{"name":"new-game"}}
{"verb":"new-game"}
```

The last line replays the click. It refuses to click if the title is not showing,
and it fails if the map does not appear.

If the game shows other screens before the title, name the controls that leave
them and list those in order: `{"verb":"set-ready","params":{"screen":"title","boot":["skip-logo"]}}`.
`start` waits for each control's screen before using it, so you never guess a delay.

**Fast games.** An action game plays on while you look and learn. After an input
with no `expect`, the game runs for at most 600 ms, and `learn-screen` runs it for
500 ms more. Lower them with `guest_ms` and `hold_ms`. Learn the pause screen first,
or make a save point and return to it. Check the picture before you name a screen:
it may already show "game over".

## Other verbs

| Verb | Use |
| --- | --- |
| `read-state` | Every named number, and whether it was checked since this launch |
| `advance` | Run for `guest_ms` and see what changed. Add `hold: "right"` to hold a key |
| `learn-field` | Name an address you already know, or check a number against the screen |
| `read-text` | Words on a DOS text screen |
| `note` | Keep a fact for later. Add `goal: true` for the goal |
| `park` | Set a blocked stage aside with a reason. `undo: true` brings it back |

## Rules to keep

- **An input is sent once.** If the expected screen does not come, look before
  sending it again. The game may have been busy.
- **Three failures mean stop.** Write what you did, saw and expected. Then ask for
  help or `park` the stage. Never loosen a check to make it pass.
- **A matching screen is a matching picture.** It does not prove what the game
  is doing. A number is confirmed only after two different values matched.
- **After a relaunch, check a number again** with `learn-field` before trusting it.
  Its address can move.

## Add what your game needs

Put your own verbs in `actions.py`. They are reloaded on every request and can
use the core through `ctx.invoke`:

```python
from fdisbull.z_starter import starter
from fdisbull.z_starter_kinds import Kind

def buy_shop(ctx, x, y):
    ctx.invoke('open-shops')
    return ctx.invoke('click', x=x, y=y, expect='map')

TOWN = Kind('town', 'Watch the bank balance.', needs={'money': 'bank balance'})
ACTIONS = starter(TOWN, {'buy-shop': {'handler': buy_shop}})
```

A `Kind` has a name, a tip, the numbers it needs, optional verbs, and an optional
`check(ctx, book)` that returns the next step, or `None` when it is satisfied.

## Limits

- The backend decides which games can launch and whether whole-machine saves work.
- `click` uses picture pixels. If a game scales the mouse, use `int33` or the
  game's own routines, as in [runtime navigation](runtime-navigation.md).
- `find-value` looks for whole numbers in the first 640 KB. Set `start` and
  `length` for extended memory. A position the game never prints needs a guess you
  can count, such as map tiles, or a verb of your own that compares two memory
  reads. The [memory search](desqview-and-memory-search.md) describes that method.
- The workspace holds pictures from the game. Its `.gitignore` keeps them out of Git.
