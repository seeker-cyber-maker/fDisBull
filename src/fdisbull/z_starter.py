"""Shared starter harness for z-controller: launch, wait, act, check, save, read.

A game's trusted actions.py needs two lines:

    from fdisbull.z_starter import starter
    ACTIONS = starter('management')

Every reply carries `next`: one request to send, what to expect, and what to do
otherwise. The stage is worked out from recorded results, so it survives a
restart. Records live in starter.json, screens/ and the controller's own
actions.z.json, all inside the private workspace. Nothing here knows a game.

A screen is a recognised place: a stable rectangle of pixels, or words on a DOS
text screen. A match says the picture looks the same, not what the game means.
"""

import base64
from functools import wraps
import json
from pathlib import Path
import re
import time

from .z_starter_kinds import KINDS, Kind


FORMAT = 'fdisbull-starter-1'
STAGES = ('look', 'ready', 'start', 'control', 'save', 'read', 'kind', 'relaunch', 'play')
STRIKES = 3
SLICE_MS = 100
FILL = 'FILL'


# --- records -----------------------------------------------------------------

def _load(ctx):
    game_dir = getattr(ctx.d, 'game_dir', None)
    if game_dir is not None and ctx.root.is_relative_to(Path(game_dir).resolve()):
        raise ValueError('the workspace is inside the game folder, which breaks restore; '
                         'start again with --root outside it')
    path = ctx.root / 'starter.json'
    if not path.exists():
        return {'format': FORMAT, 'goal': '', 'notes': [], 'screens': {}, 'ready': None,
                'points': {}, 'fields': {}, 'failures': {}, 'parked': {}}
    book = json.loads(path.read_text())
    if book.get('format') != FORMAT:
        raise ValueError(f'{path} is not a {FORMAT} file')
    return book


def _save(ctx, book):
    path = ctx.root / 'starter.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.new')
    temporary.write_text(json.dumps(book, indent=2) + '\n')
    temporary.replace(path)


def _controls(ctx, book):
    """Named inputs whose before and after screens are both known."""
    from .z_capture import read_recipes
    return {name: recipe for name, recipe in read_recipes(ctx._controller.recipes_path).items()
            if recipe['entry'] in book['screens'] and recipe['next_state'] in book['screens']}


def _name(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9_-]{0,39}', value):
        raise ValueError('name must be lowercase letters, digits, - or _, starting with a letter')
    return value


# --- the paused guest ----------------------------------------------------------

def _ram(session, address, length):
    data = b''
    while len(data) < length:
        count = min(65536, length - len(data))
        if getattr(session, 'backend_name', None) == 'rust-dos':
            reply = session.memory({'space': 'linear', 'offset': hex(address + len(data))}, length=count)
        else:
            from .z_dos import read_linear
            reply = read_linear(session, address + len(data), count)
        part = base64.b64decode(reply['data_base64'], validate=True)
        if len(part) != count:
            raise ValueError('the backend returned a short memory read')
        data += part
    return data


def _text(session):
    """Words on a standard DOS text screen, or None in graphics modes."""
    try:
        mode, columns = _ram(session, 0x449, 2)
        page = int.from_bytes(_ram(session, 0x44E, 2), 'little')
        if mode not in (0, 1, 2, 3, 7) or columns not in (40, 80):
            return None
        cells = _ram(session, (0xB0000 if mode == 7 else 0xB8000) + page, columns * 25 * 2)
    except Exception:
        return None  # Low memory can be unmapped while a DOS extender runs.
    words = bytes(byte or 32 for byte in cells[::2]).decode('cp437')
    return '\n'.join(words[row:row + columns].rstrip() for row in range(0, len(words), columns))


def _shot(ctx):
    """One in-memory picture and its text. Does not run the guest or store a file."""
    from PIL import Image
    frame = ctx.d.frame_rgba(encoding='png')
    image = Image.frombytes('RGBA', (frame.width, frame.height), bytes(frame.pixels)).convert('RGB')
    return {'image': image, 'text': _text(ctx.d)}


def _difference(first, second, box=None):
    """Mean RGB error on 0..255 and the changed rectangle."""
    from PIL import ImageChops, ImageStat
    if first.size != second.size:
        return 255.0, [0, 0, *second.size]
    if box:
        first, second = first.crop(box), second.crop(box)
    delta = ImageChops.difference(first, second)
    changed = delta.getbbox()
    if changed and box:
        changed = (changed[0] + box[0], changed[1] + box[1], changed[2] + box[0], changed[3] + box[1])
    return sum(ImageStat.Stat(delta).mean) / 3, list(changed) if changed else None


def _matches(ctx, screen, shot):
    if 'text' in screen:
        return shot['text'] is not None and screen['text'] in shot['text']
    from PIL import Image
    with Image.open(ctx.root / screen['reference']) as stored:
        reference = stored.convert('RGB')
    if reference.size != shot['image'].size:
        return False
    return _difference(reference, shot['image'], screen['box'])[0] <= screen['max_mean_error']


def _screens(ctx, book, shot):
    return [name for name, screen in book['screens'].items() if _matches(ctx, screen, shot)]


def _known(book, *names):
    for name in names:
        if name is not None and name not in book['screens']:
            raise ValueError(f'unknown screen {name!r}; known screens: {sorted(book["screens"])}')


def _advance(ctx, guest_ms):
    ctx.state['starter_advanced'] = True
    result = ctx.run(guest_ms=guest_ms, timeout_ms=30000)
    if result.get('outcome') != 'guest_time':
        raise RuntimeError(f'the game stopped early: {result.get("outcome")}. '
                           'A breakpoint, a program exit or a slow host can cause this')


def _export(ctx, label):
    return ctx.frame(output=f'evidence/{label}-{time.monotonic_ns()}.png')['path']


def _wait_for(ctx, book, names, guest_ms):
    """Run until one named screen matches twice in a row; never on a fixed delay."""
    previous, used = set(), 0
    while True:
        shot = _shot(ctx)
        current = {name for name in names if _matches(ctx, book['screens'][name], shot)}
        for name in names:
            if name in current & previous:
                return name, shot
        if used >= guest_ms:
            raise RuntimeError(f'none of {list(names)} appeared within {used} ms of game time. '
                               f'Picture: {_export(ctx, "wait-missed")}')
        previous = current
        _advance(ctx, SLICE_MS)
        used += SLICE_MS


def _settle(ctx, guest_ms):
    """Run until the picture holds still for three samples, or the budget ends."""
    last, same, moving, used = _shot(ctx), 0, None, 0
    while used < guest_ms:
        _advance(ctx, SLICE_MS)
        used += SLICE_MS
        shot = _shot(ctx)
        changed = _difference(last['image'], shot['image'])[1]
        last = shot
        blank = shot['image'].getcolors(1) is not None
        same = 0 if changed or blank else same + 1
        moving = changed or moving
        if same == 3:
            return shot, True, None, used
    return last, False, moving, used


def _moved_on(ctx, book, name, shot):
    """Whether a known screen or number differs from the save point."""
    point, saved = book['points'][name], ctx.state.get('starter_points', {}).get(name)
    then = _screens(ctx, book, saved) if saved else point['screens']
    values = {key: row['value'] for key, row in _fields(ctx, book).items() if key in point['fields']}
    return values != point['fields'] or set(then) != set(_screens(ctx, book, shot))


def _fields(ctx, book):
    rows = {}
    for name, item in book['fields'].items():
        value = int.from_bytes(_ram(ctx.d, item['address'], item['size']), 'little', signed=item['signed'])
        if item['run'] != ctx.d.run_id:
            trust = 'not checked since this launch'
        else:
            trust = 'confirmed' if len(item['matched']) > 1 else 'one match only'
        rows[name] = {'value': value, 'trust': trust}
    return rows


# --- what to do next -------------------------------------------------------------

def _step(stage, do, verb, params, see, if_not):
    return {'stage': stage, 'do': do, 'send': {'verb': verb, 'params': params},
            'you_should_see': see, 'if_not': if_not}


def _next(ctx, book, kind):
    done = book['parked']
    ran = ctx.state.get('starter_ready')
    if not book['screens'] and 'look' not in done:
        if not ctx.state.get('starter_looked'):
            return _step('look', 'Let the game draw, then look at the picture.', 'look', {},
                         'A picture path, and still: true when nothing moves.',
                         'If still is false, send look again with a larger guest_ms.')
        return _step('look', 'Name this place by a part of the picture that never changes.',
                     'learn-screen',
                     {'name': FILL + ': short name such as title',
                      'box': FILL + ': [left, top, right, bottom] in picture pixels'},
                     'saved: true.', 'Choose a smaller box away from anything that moves. '
                     'On a text screen, give text instead of box.')
    if not book['ready'] and 'ready' not in done:
        return _step('ready', 'Say which screen means the game accepts input.', 'set-ready',
                     {'screen': FILL + ': one of ' + ', '.join(sorted(book['screens']))},
                     'ready is stored.', 'If you are still in an intro, press a key, look, and learn '
                     'the screen that follows.')
    if book['ready'] and not ran and 'start' not in done:
        return _step('start', 'Bring the game to its ready screen.', 'start', {},
                     'ready: true.', 'Open the picture in the error. If a new screen is in the way, '
                     'learn it, name the control that leaves it, and add that control to boot.')
    if not _controls(ctx, book) and 'control' not in done:
        pending = ctx.state.get('starter_input')
        if pending is None or not pending['changed']:
            return _step('control', 'Try one button.', 'click',
                         {'x': FILL + ': pixels from the left', 'y': FILL + ': pixels from the top'},
                         'changed is a rectangle.',
                         'If changed is null, send the same click with method int33, or use key.')
        now = _shot(ctx)
        if not any((_matches(ctx, item, now) or _matches(ctx, item, pending['after']))
                   and not _matches(ctx, item, pending['before']) for item in book['screens'].values()):
            return _step('control', 'The picture changed. Name the new place.', 'learn-screen',
                         {'name': FILL + ': short name for this new screen',
                          'box': FILL + f': [left, top, right, bottom] inside {pending["changed"]}'},
                         'saved: true.', 'Choose a box inside the changed rectangle that holds still. '
                         'If you are still in the same place, try another input.')
        return _step('control', 'Keep this input as a named control.', 'name-control',
                     {'name': FILL + ': verb and object, such as open-options'},
                     'control, from and to.', 'Send the input again from the first screen.')
    if not any(point['proven'] for point in book['points'].values()) and 'save' not in done:
        here = [name for name, point in book['points'].items() if point['run'] == ctx.d.run_id]
        if not here:
            return _step('save', 'Save this moment so you can return to it.', 'save-point',
                         {'name': 'base'}, 'saved: true.',
                         'If the backend cannot save, name the controls of the game\'s own save menu '
                         'and park this stage.')
        shot = _shot(ctx)
        if not _moved_on(ctx, book, here[-1], shot):
            usable = [name for name, recipe in _controls(ctx, book).items()
                      if _matches(ctx, book['screens'][recipe['entry']], shot)]
            do = 'Leave the saved moment, so that returning to it means something.'
            see, if_not = 'Another screen in screens_now.', 'Learn the screen you reached, or change a number you can read.'
            if usable:
                return _step('save', do, usable[0], {}, see, if_not)
            return _step('save', do, 'click', {'x': FILL + ': pixels from the left',
                                               'y': FILL + ': pixels from the top'}, see, if_not)
        return _step('save', 'Return to the saved moment.', 'restore-point', {'name': here[-1]},
                     'proven: true.', 'Read the error: it says which screen or number differs.')
    if (not any(len(item['matched']) > 1 for item in book['fields'].values())
            and 'read' not in done):
        tried = [(name, search['values'][-1]) for name, search in
                 ctx.state.get('starter_searches', {}).items() if name not in book['fields']]
        if tried:
            name, value = tried[-1]
            return _step('read', f'Play until {name} is no longer {value} on screen, then search again.',
                         'find-value', {'name': name, 'seen': FILL + ': the new number on screen'},
                         'Fewer candidates, then confirmed: true.',
                         'If the same few addresses stay, send learn-field with one of them.')
        return _step('read', 'Find a number you can see on screen.', 'find-value', {'name': FILL + ': such as money', 'seen': FILL + ': the number on screen'},
                     'Fewer candidates each time, then confirmed.',
                     'Try size 4 or 1. The game may store the number divided by 10 or 100.')
    if 'kind' not in done:
        for name, why in kind.needs.items():
            if len(book['fields'].get(name, {}).get('matched', ())) < 2:
                return _step('kind', f'For this kind of game ({kind.name}), find {name}: {why}.', 'find-value',
                             {'name': name, 'seen': FILL + ': the number on screen'},
                             'Fewer candidates each time, then confirmed.',
                             f'If the game never shows {name}, park the kind stage and say why.')
        extra = kind.check(ctx, book) if kind.check else None
        if extra:
            return {'stage': 'kind', **extra}
    if book['ready'] and not book['ready']['from_launch'] and 'relaunch' not in done:
        return _step('relaunch', 'Close, run the same z-controller command again, then send start.',
                     'close', {}, 'After the relaunch, start returns ready: true.',
                     'Add the control that is missing to boot with set-ready.')
    return _step('play', kind.tip, 'list', {}, 'Your named controls among the actions.',
                 'Learn the next screen and name the next control.')


def _wrap(verb, handler, kind):
    """Attach the next step to every outcome and count repeated failures."""
    @wraps(handler)
    def run(ctx, **params):
        subject = params.get('name') or params.get('expect') or params.get('screen')
        key = f'{verb} {subject}' if isinstance(subject, str) else verb
        try:
            for name, value in params.items():
                if isinstance(value, str) and value.startswith(FILL):
                    raise ValueError(f'replace the {name} value with your own: {value}')
            result = handler(ctx, **params)
            book = _load(ctx)
            if book['failures'].pop(key, None):
                _save(ctx, book)
            if verb != 'close':
                result['next'] = _next(ctx, book, kind)
            return result
        except Exception as error:
            if hasattr(error, 'next_step'):
                raise  # A composed action already counted this failure.
            error.next_step = _after_failure(ctx, key, error, kind)
            raise
    return run


def _after_failure(ctx, key, error, kind):
    try:
        book = _load(ctx)
        count = book['failures'].get(key, {}).get('count', 0) + 1
        book['failures'][key] = {'count': count, 'last_error': str(error)[:300]}
        _save(ctx, book)
        step = _next(ctx, book, kind)
        if count >= STRIKES:
            return _step(step['stage'], f'{key} failed {count} times. Stop repeating it. Ask for help, '
                         'or set this stage aside. Do not loosen a check to make it pass.', 'park',
                         {'stage': step['stage'], 'reason': FILL + ': what you did, saw and expected'},
                         'The next stage.', 'Tell the user what is blocked.')
        return step
    except Exception as other:
        return {'stage': 'unknown', 'do': 'Read the error. The harness could not work out a next step.',
                'reason': str(other)[:300]}


# --- verbs -------------------------------------------------------------------------

def _status(kind):
    def status(ctx):
        book = _load(ctx)
        step = _next(ctx, book, kind)
        try:
            screens = _screens(ctx, book, _shot(ctx))
        except Exception as error:
            screens = f'no picture: {error}'
        unproven = [f'field {name}: one match only' for name, item in book['fields'].items()
                    if len(item['matched']) < 2]
        unproven += [f'save point {name}: never restored' for name, item in book['points'].items()
                     if not item['proven']]
        if book['ready'] and not book['ready']['from_launch']:
            unproven.append('start: never tested from a fresh launch')
        return {'stage': step['stage'], 'step': f'{STAGES.index(step["stage"]) + 1} of {len(STAGES)}',
                'kind': kind.name, 'goal': book['goal'], 'screens_now': screens,
                'controls': sorted(_controls(ctx, book)), 'fields': sorted(book['fields']),
                'save_points': sorted(book['points']), 'not_proven': unproven,
                'parked': book['parked'], 'failures': book['failures'], 'notes': book['notes'][-5:]}
    return status


def _look(ctx, guest_ms=3000, grid=20):
    book = _load(ctx)
    shot, still, moving, used = _settle(ctx, guest_ms)
    ctx.state['starter_looked'] = True
    frame = ctx.frame(output=f'evidence/look-{time.monotonic_ns()}.png', grid=grid)
    return {'picture': frame['path'], 'with_coordinates': frame['grid']['path'], 'size': list(shot['image'].size), 'still': still,
            'moving_area': moving, 'guest_ms': used, 'screens_now': _screens(ctx, book, shot),
            'text': shot['text']}


def _read_text(ctx):
    text = _text(ctx.d)
    if text is None:
        raise ValueError('this is not a DOS text screen; use look and read the picture')
    return {'lines': text.split('\n')}


def _learn_screen(ctx, name, box=None, text=None, max_mean_error=0, hold_ms=500, replace=False):
    book = _load(ctx)
    _name(name)
    if name in book['screens'] and not replace:
        raise ValueError('that screen exists; pick another name, or replace:true if it was wrong')
    if (box is None) == (text is None):
        raise ValueError('give either box or text')
    if type(max_mean_error) not in (int, float) or not 0 <= max_mean_error <= 20:
        raise ValueError('max_mean_error must be 0..20')
    if type(hold_ms) is not int or not 100 <= hold_ms <= 5000:
        raise ValueError('hold_ms must be 100..5000')
    shot = _shot(ctx)
    if text is not None:
        if not isinstance(text, str) or len(text.strip()) < 3:
            raise ValueError('text needs at least three characters')
        screen = {'text': text}
        if not _matches(ctx, screen, shot):
            raise ValueError('those words are not on a DOS text screen now; use read-text')
    else:
        width, height = shot['image'].size
        if (not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box)
                or not 0 <= box[0] < box[2] <= width or not 0 <= box[1] < box[3] <= height):
            raise ValueError(f'box must be [left, top, right, bottom] inside {width}x{height}')
        if shot['image'].crop(box).getcolors(1) is not None:
            raise ValueError('that box is one flat colour, so it could match anywhere; include an edge')
        screen = {'reference': f'screens/{name}.png', 'box': box, 'max_mean_error': max_mean_error}
    for _ in range(0, hold_ms, SLICE_MS):
        _advance(ctx, SLICE_MS)
        later = _shot(ctx)
        if text is not None:
            if not _matches(ctx, screen, later):
                raise ValueError('those words went away while waiting; choose words that stay')
            continue
        error, moved = _difference(shot['image'], later['image'], box)
        if error > max_mean_error:
            raise ValueError(f'the box is not still: error {error:.2f}, moving area {moved}. '
                             'If a fast game moved on, return and use a shorter hold_ms')
    if text is None:
        (ctx.root / 'screens').mkdir(parents=True, exist_ok=True)
        shot['image'].save(ctx.root / screen['reference'])
    from PIL import Image
    twins = []
    for other, item in book['screens'].items():
        if other != name and text is None and 'reference' in item:
            with Image.open(ctx.root / item['reference']) as picture:
                if _matches(ctx, screen, {'image': picture.convert('RGB'), 'text': None}):
                    twins.append(other)
    book['screens'][name] = screen
    _save(ctx, book)
    return {'saved': True, 'screen': name, 'also_matches_screens': twins,
            'claim': 'This part looks the same. It does not prove the game accepts input.'}


def _set_ready(ctx, screen, boot=()):
    book = _load(ctx)
    _known(book, screen)
    controls = _controls(ctx, book)
    if not isinstance(boot, (list, tuple)) or any(name not in controls for name in boot):
        raise ValueError(f'boot must list named controls in order; known: {sorted(controls)}')
    book['ready'] = {'screen': screen, 'boot': list(boot), 'from_launch': False}
    _save(ctx, book)
    return {'ready': book['ready']}


def _start(ctx, guest_ms=60000):
    book = _load(ctx)
    if not book['ready']:
        raise ValueError('no ready screen yet; send set-ready first')
    fresh = not ctx.state.get('starter_advanced')
    goal, controls = book['ready']['screen'], _controls(ctx, book)
    used = []
    for name in book['ready']['boot']:
        if name not in controls:
            raise ValueError(f'boot control {name!r} no longer exists; send set-ready again')
        entry = controls[name]['entry']
        seen, _ = _wait_for(ctx, book, (entry, goal) if entry != goal else (goal,), guest_ms)
        if seen == goal:
            break
        ctx.invoke(name)
        used.append(name)
    _wait_for(ctx, book, (goal,), guest_ms)
    ctx.state['starter_ready'] = True
    if fresh:
        book = _load(ctx)
        book['ready']['from_launch'] = True
        _save(ctx, book)
    return {'ready': True, 'screen': goal, 'boot_used': used, 'from_launch': fresh}


def _input(ctx, verb, params, send, screen, expect, guest_ms):
    book = _load(ctx)
    _known(book, screen, expect)
    before = _shot(ctx)
    if screen and not _matches(ctx, book['screens'][screen], before):
        raise ValueError(f'not on screen {screen!r}, so nothing was sent; '
                         f'now on {_screens(ctx, book, before) or "an unknown screen"}')
    if expect and _matches(ctx, book['screens'][expect], before):
        raise ValueError(f'screen {expect!r} already matches, so it cannot show that the input worked')
    ctx.state['starter_input'] = None
    if guest_ms is None:
        # Without a screen to wait for, stay short: a real-time game plays on.
        guest_ms = 5000 if expect else 600
    send(before['image'].size)
    if expect:
        try:
            _, after = _wait_for(ctx, book, (expect,), guest_ms)
        except RuntimeError as error:
            raise RuntimeError(f'{error}. The input was sent once and not repeated; '
                               'it may have been too early') from None
        still = True
    else:
        after, still, _, _ = _settle(ctx, guest_ms)
    changed = _difference(before['image'], after['image'])[1]
    ctx.state['starter_input'] = {'verb': verb, 'params': params, 'before': before, 'after': after,
                                  'changed': changed}
    return {'sent': verb, 'changed': changed, 'still': still, 'picture': _export(ctx, verb),
            'screens_before': _screens(ctx, book, before), 'screens_now': _screens(ctx, book, after),
            'claim': 'A changed picture can also be animation. Check that it is the change you wanted.'}


def _click(ctx, x, y, button='left', method='direct', screen=None, expect=None, guest_ms=None):
    if method not in ('direct', 'int33'):
        raise ValueError('method must be direct or int33')
    if method == 'int33' and button != 'left':
        raise ValueError('int33 supports the left button only')

    def send(size):
        if type(x) is not int or type(y) is not int or not 0 <= x < size[0] or not 0 <= y < size[1]:
            raise ValueError(f'x and y must be whole pixels inside {size[0]}x{size[1]}')
        if method == 'int33':
            ctx.state['starter_advanced'] = True
            ctx.dos_click(x, y)
        else:
            ctx.d.click(x, y, button=button)
    return _input(ctx, 'click', {'x': x, 'y': y, 'button': button, 'method': method},
                  send, screen, expect, guest_ms)


def _key(ctx, key, modifiers=(), screen=None, expect=None, guest_ms=None):
    return _input(ctx, 'key', {'key': key, 'modifiers': list(modifiers)},
                  lambda size: ctx.d.keyboard_press(key, modifiers=modifiers), screen, expect, guest_ms)


def _type(ctx, text, enter=False, screen=None, expect=None, guest_ms=None):
    return _input(ctx, 'type', {'text': text, 'enter': enter},
                  lambda size: ctx.d.keyboard_type(text + ('\n' if enter else '')), screen, expect, guest_ms)


def _name_control(ctx, name, replace=False):
    book = _load(ctx)
    _name(name)
    last = ctx.state.get('starter_input')
    if last is None:
        raise ValueError('no input to name; send click, key or type first')
    now = _shot(ctx)
    came_from, arrived = [], []
    for screen, item in book['screens'].items():
        was, matches = _matches(ctx, item, last['before']), _matches(ctx, item, now)
        # A slow screen shows only now; a fast game can already have left it.
        matches = matches or _matches(ctx, item, last['after'])
        if was:
            came_from.append((matches, screen))  # A screen that went away identifies the start best.
        elif matches:
            arrived.append(screen)
    if not came_from:
        raise ValueError('the screen before that input has no name; go back, learn it, and repeat the input')
    if not arrived:
        raise ValueError(f'the screen after that input has no name; learn one inside {last["changed"]}')
    entry, target = min(came_from)[1], arrived[-1]
    ctx._controller._capture_action(
        name=name, entry=entry, next_state=target, replace=replace,
        steps=[{'verb': last['verb'], 'params': {**last['params'], 'screen': entry, 'expect': target}}],
        observation={'source': 'input sent and both screens recognised by the starter harness'})
    return {'control': name, 'from': entry, 'to': target, 'send': {'verb': name}}


def _save_point(ctx, name):
    book = _load(ctx)
    _name(name)
    if name in book['points'] and book['points'][name]['run'] == ctx.d.run_id:
        raise ValueError('that save point exists; use another name')
    shot = _shot(ctx)
    screens = _screens(ctx, book, shot)
    if not screens:
        raise ValueError('this screen has no name, so a return to it could not be checked; learn it first')
    stored = ctx.d.save_state(f'{name}.sav')
    book['points'][name] = {'artifact': stored['artifact'], 'run': ctx.d.run_id, 'screens': screens,
                            'fields': {key: row['value'] for key, row in _fields(ctx, book).items()},
                            'proven': False}
    _save(ctx, book)
    ctx.state.setdefault('starter_points', {})[name] = shot
    return {'saved': True, 'point': name, 'screens': screens,
            'limit': 'Files the game writes are not saved. Restore refuses if they changed.'}


def _restore_point(ctx, name):
    book = _load(ctx)
    if name not in book['points']:
        raise ValueError(f'unknown save point; known: {sorted(book["points"])}')
    point = book['points'][name]
    saved = ctx.state.get('starter_points', {}).get(name)
    # Without a known difference beforehand, a restore that did nothing looks right.
    left = _moved_on(ctx, book, name, _shot(ctx))
    ctx.d.load_state(point['artifact'])
    ctx.state['starter_input'] = None
    ctx.state['starter_advanced'] = True
    restored = {key: row['value'] for key, row in _fields(ctx, book).items() if key in point['fields']}
    if restored != point['fields']:
        raise RuntimeError(f'values differ after restore: saved {point["fields"]}, now {restored}')
    for screen in point['screens']:
        _wait_for(ctx, book, (screen,), 3000)
    if left and _moved_on(ctx, book, name, _shot(ctx)):
        raise RuntimeError('restore ran, but known screens or numbers still differ from the save point')
    if left:
        point['proven'] = True
        _save(ctx, book)
    return {'restored': name, 'screens': point['screens'], 'fields': restored, 'proven': point['proven'],
            'same_picture': None if saved is None else
            _difference(saved['image'], _shot(ctx)['image'])[1] is None}


def _number(value, label):
    if isinstance(value, str):
        value = int(value, 0)
    if type(value) is not int:
        raise ValueError(f'{label} must be a whole number')
    return value


def _encode(seen, size, signed):
    if size not in (1, 2, 4) or type(signed) is not bool:
        raise ValueError('size must be 1, 2 or 4 bytes, and signed true or false')
    try:
        return seen.to_bytes(size, 'little', signed=signed)
    except OverflowError:
        raise ValueError(f'{seen} does not fit in {size} bytes; change size or signed') from None


def _learn_field(ctx, name, seen, address=None, size=2, signed=False):
    book = _load(ctx)
    _name(name)
    seen = _number(seen, 'seen')
    old = book['fields'].get(name)
    if address is None:
        if old is None:
            raise ValueError('give an address, or use find-value to look for one')
        address, size, signed = old['address'], old['size'], old['signed']
    address = _number(address, 'address')
    expected = _encode(seen, size, signed)
    actual = _ram(ctx.d, address, size)
    if actual != expected:
        value = int.from_bytes(actual, 'little', signed=signed)
        raise ValueError(f'{hex(address)} holds {value}, but the screen shows {seen}; wrong address or size')
    same = old and (old['address'], old['size'], old['signed']) == (address, size, signed)
    matched = old['matched'] if same else []
    if seen not in matched:
        matched = matched + [seen]
    book['fields'][name] = {'address': address, 'size': size, 'signed': signed,
                            'matched': matched, 'run': ctx.d.run_id}
    _save(ctx, book)
    confirmed = len(matched) > 1
    return {'field': name, 'address': hex(address), 'matched': matched, 'confirmed': confirmed,
            'do': 'Use read-state.' if confirmed else
            'Change the number in the game, then send learn-field again with the new number.'}


def _find_value(ctx, name, seen, size=2, signed=False, start=0, length=655360, restart=False):
    _name(name)
    seen, start = _number(seen, 'seen'), _number(start, 'start')
    needle = _encode(seen, size, signed)
    searches = ctx.state.setdefault('starter_searches', {})
    search = searches.get(name)
    shape = [size, signed, start, length]
    if search and not restart and search['shape'] != shape:
        raise ValueError('size, signed, start or length changed; add restart:true to begin again')
    if not 1 <= length <= 16 * 1024 * 1024:
        raise ValueError('length must be 1..16777216')
    data = _ram(ctx.d, start, length)
    if search is None or restart:
        found, at = [], data.find(needle)
        while at >= 0:
            found.append(at)
            at = data.find(needle, at + 1)
        search = {'shape': shape, 'values': []}
    else:
        found = [at for at in search['found'] if data[at:at + size] == needle]
    if not found:
        searches.pop(name, None)
        raise ValueError(f'no address holds {seen} at size {size}; the search for {name} was cleared')
    search['found'] = found
    if seen not in search['values']:
        search['values'].append(seen)
    searches[name] = search
    result = {'name': name, 'candidates': len(found), 'numbers_tried': search['values'],
              'addresses': [hex(start + at) for at in found] if len(found) <= 16 else []}
    if len(found) == 1 and len(search['values']) > 1:
        book = _load(ctx)
        book['fields'][name] = {'address': start + found[0], 'size': size, 'signed': signed,
                                'matched': list(search['values']), 'run': ctx.d.run_id}
        _save(ctx, book)
        return result | {'confirmed': True, 'do': 'Use read-state.'}
    if len(search['values']) > 1 and len(found) <= 16:
        do = ('Change the number and repeat. If the same few stay, they may be copies: '
              'send learn-field with one address.')
    else:
        do = 'Change the number in the game, then send find-value again with the new number.'
    return result | {'confirmed': False, 'do': do}


def _read_state(ctx):
    book = _load(ctx)
    return {'fields': _fields(ctx, book), 'screens_now': _screens(ctx, book, _shot(ctx))}


def _advance_verb(ctx, guest_ms, hold=None):
    book = _load(ctx)
    before = _fields(ctx, book)
    lease = ctx.d.keyboard_key_down(hold)['lease'] if hold else None
    try:
        _advance(ctx, guest_ms)
    finally:
        if lease:
            ctx.d.keyboard_key_up(lease)
    if lease:
        _advance(ctx, 50)  # The release needs guest time to arrive.
    after = _fields(ctx, book)
    return {'guest_ms': guest_ms, 'held': hold, 'screens_now': _screens(ctx, book, _shot(ctx)),
            'fields': {name: {'before': before[name]['value'], 'after': row['value'],
                              'change': row['value'] - before[name]['value'], 'trust': row['trust']}
                       for name, row in after.items()}}


def _note(ctx, text, goal=False):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500:
        raise ValueError('text must be 1..500 characters')
    book = _load(ctx)
    if goal:
        book['goal'] = text
    else:
        book['notes'].append(text)
    _save(ctx, book)
    return {'goal': book['goal'], 'notes': len(book['notes'])}


def _park(ctx, stage, reason='', undo=False):
    if stage not in STAGES[:-1]:
        raise ValueError(f'stage must be one of {STAGES[:-1]}')
    book = _load(ctx)
    if undo:
        book['parked'].pop(stage, None)
    elif not isinstance(reason, str) or len(reason.strip()) < 10:
        raise ValueError('reason must say what you did, saw and expected')
    else:
        book['parked'][stage] = reason
    _save(ctx, book)
    return {'parked': book['parked']}


CORE = {
    'status': (None, 'Where you are and what to send next', '', ''),
    'look': (_look, 'Run until the picture holds still, then save it with a grid', '', 'same screen'),
    'read-text': (_read_text, 'Read a DOS text screen', 'text mode', 'unchanged'),
    'learn-screen': (_learn_screen, 'Name this place by a still box or by words', 'screen visible', 'screen known'),
    'set-ready': (_set_ready, 'Choose the screen where input works, and controls that lead there', '', ''),
    'start': (_start, 'Bring a launched game to its ready screen', 'launched', 'ready screen'),
    'click': (_click, 'Click once and report what changed', '', 'reported in screens_now'),
    'key': (_key, 'Press one key and report what changed', '', 'reported in screens_now'),
    'type': (_type, 'Type text and report what changed', '', 'reported in screens_now'),
    'name-control': (_name_control, 'Keep the last input as a reusable verb', 'both screens known', 'unchanged'),
    'save-point': (_save_point, 'Save the whole machine', 'known screen', 'unchanged'),
    'restore-point': (_restore_point, 'Return to a save point and check it', '', 'saved screen'),
    'find-value': (_find_value, 'Search memory for a number shown on screen, then narrow', '', 'unchanged'),
    'learn-field': (_learn_field, 'Name an address, or check it against the screen', '', 'unchanged'),
    'read-state': (_read_state, 'Read every named field', '', 'unchanged'),
    'advance': (_advance_verb, 'Run for a set game time, optionally holding a key, and report changes', '', ''),
    'note': (_note, 'Keep a fact, or the goal with goal:true', '', 'unchanged'),
    'park': (_park, 'Set a blocked stage aside with a reason', '', 'unchanged'),
}


def starter(kind='general', extra=None):
    """Return ACTIONS for one game: the core, its kind's add-on and your own verbs."""
    if isinstance(kind, str):
        if kind not in KINDS:
            raise ValueError(f'kind must be one of {sorted(KINDS)}, or a Kind you define')
        kind = KINDS[kind]
    if not isinstance(kind, Kind):
        raise ValueError('kind must be a name or a Kind')
    actions = {verb: {'handler': _wrap(verb, handler or _status(kind), kind), 'description': description,
                      'entry': entry, 'next_state': after}
               for verb, (handler, description, entry, after) in CORE.items()}
    for source in (kind.actions, extra or {}):
        for verb, spec in source.items():
            if verb in actions:
                raise ValueError(f'action {verb!r} already exists')
            actions[verb] = spec
    return actions


def create_workspace(folder, kind='general'):
    """Write a new private workspace. Existing action files are never replaced."""
    if kind not in KINDS:
        raise ValueError(f'kind must be one of {sorted(KINDS)}')
    folder = Path(folder).expanduser().resolve()
    actions = folder / 'actions.py'
    if actions.exists():
        raise ValueError(f'{actions} already exists')
    folder.mkdir(parents=True, exist_ok=True)
    ignore = folder / '.gitignore'
    if not ignore.exists():
        ignore.write_text('# Pictures and saved states come from the game. Keep them out of Git.\n*\n')
    actions.write_text('from fdisbull.z_starter import starter\n\n'
                       '# Add your own verbs with starter(kind, {"verb": {"handler": function}}).\n'
                       f'ACTIONS = starter({kind!r})\n')
    return {'workspace': str(folder), 'actions': str(actions), 'kind': kind,
            'run': ['fdisbull', 'z-controller', 'PROJECT.fdb', '--executable', 'BACKEND',
                    '--game-dir', 'GAME_FOLDER', '--actions', str(actions), '--root', str(folder)],
            'then_send': {'verb': 'status'},
            'replace': 'PROJECT.fdb, BACKEND and GAME_FOLDER with your own paths'}
