"""Offline tests for the shared starter harness, on a small simulated game."""

import base64
from inspect import signature
import json
import re
from types import SimpleNamespace

from PIL import Image, ImageDraw
import pytest

from fdisbull.cli import invoke, main
from fdisbull.z_controller import ZController
from fdisbull.z_starter import CORE, STAGES, create_workspace, starter
from fdisbull.z_starter_kinds import KINDS

MONEY = 0x5000
GUIDE = 'references/starter-harness.md'


class Game:
    """Blank intro, then a title, a play screen and an options panel."""

    def __init__(self, folder, launch=1):
        self.run_id, self.game_dir, self.closed = f'run-{launch}', folder, False
        self.scene, self.clock, self.money, self.day = 'intro', 0, 500, 1
        self.queue, self.saved, self.ram_noise = [], {}, {}
        self.sent, self.outcome, self.can_save, self.ticker = [], 'guest_time', True, False
        self.words = None

    # Guest time is the only thing that makes input or drawing happen.
    def run(self, *, guest_ms, **_):
        if self.outcome != 'guest_time':
            return {'outcome': self.outcome}
        self.clock += guest_ms
        if self.scene == 'intro' and self.clock >= 1000:
            self.scene = 'title'
        for item in self.queue:
            self.react(item)
        self.queue = []
        return {'outcome': 'guest_time', 'guest_elapsed_ms': guest_ms}

    def react(self, item):
        route = {('title', 'enter'): 'play', ('play', (50, 50)): 'options', ('options', 'esc'): 'play'}
        self.scene = route.get((self.scene, item), self.scene)
        if item == 'b':
            self.money -= 120
        if item == 'right':
            self.day += 1
        if isinstance(item, str) and item.endswith('\n') and self.words:
            self.words = ['> ' + item.strip(), 'You see a lamp.', '>']

    def picture(self):
        image = Image.new('RGB', (320, 200))
        draw = ImageDraw.Draw(image)
        if self.scene != 'intro':
            colour = {'title': 'blue', 'play': 'green', 'options': 'green'}[self.scene]
            draw.rectangle((10, 10, 100, 30), fill=colour)
        if self.scene == 'options':
            draw.rectangle((150, 50, 250, 120), fill='red')
        if self.ticker:
            draw.rectangle((300, 190, 300 + self.clock // 100 % 10, 195), fill='white')
        return image

    def frame_rgba(self, *, encoding):
        image = self.picture().convert('RGBA')
        return SimpleNamespace(width=320, height=200, pixels=image.tobytes())

    def screenshot(self, name):
        return {'artifact': name, 'name': name, 'image': self.picture()}

    def call(self, method, params=None):
        assert method == 'memory.read'
        start, length = int(params['address']['offset'], 16), params['length']
        ram = bytearray(0xA0000 + 0x20000)
        ram[0x449:0x44B] = bytes((3 if self.words else 0x13, 80))
        ram[MONEY:MONEY + 2] = self.money.to_bytes(2, 'little')
        ram[0x6000:0x6002] = self.day.to_bytes(2, 'little')
        for address, value in self.ram_noise.items():
            ram[address:address + 2] = value.to_bytes(2, 'little')
        for row, line in enumerate(self.words or []):
            for column, letter in enumerate(line):
                ram[0xB8000 + (row * 80 + column) * 2] = ord(letter)
        return {'data_base64': base64.b64encode(ram[start:start + length]).decode()}

    def click(self, x, y, *, button):
        self.sent.append((x, y))
        self.queue.append((x, y))

    def keyboard_press(self, key, *, modifiers=()):
        self.sent.append(key)
        self.queue.append(key)

    keyboard_type = keyboard_press

    def keyboard_key_down(self, key):
        self.queue.append(key)
        return {'lease': 'one'}

    def keyboard_key_up(self, lease):
        self.sent.append('released')

    def save_state(self, name):
        if not self.can_save:
            raise RuntimeError('this backend cannot save')
        self.saved[name] = (self.scene, self.money, self.day)
        return {'artifact': name}

    def load_state(self, artifact):
        self.scene, self.money, self.day = self.saved[artifact]

    def close(self):
        self.closed = True


class Project:
    def __init__(self, game):
        self.game = game

    def debug_export(self, artifact, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.game.picture().save(path)

    def __exit__(self, *args):
        pass


class Harness:
    def __init__(self, folder, launch=1, kind='general', source=None):
        work = folder / 'work'
        if not (work / 'actions.py').exists():
            create_workspace(work, kind)
        if source:
            (work / 'actions.py').write_text(source)
        self.game = Game(folder / 'game', launch)
        self.controller = ZController(Project(self.game), self.game, work / 'actions.py', root=work)
        self.work = work

    def raw(self, verb, **params):
        reply = self.controller.handle({'verb': verb, 'params': params})
        json.dumps(reply)
        return reply

    def __call__(self, verb, **params):
        reply = self.raw(verb, **params)
        assert reply['ok'], reply
        return reply['result']

    def fails(self, verb, words, **params):
        reply = self.raw(verb, **params)
        assert not reply['ok'] and words in reply['error']['message'], reply
        return reply


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def to_play(h):
    h('look')
    h('learn-screen', name='title', box=[0, 0, 120, 40])
    h('set-ready', screen='title')
    h('start')
    h('key', key='enter')
    h('learn-screen', name='play', box=[0, 0, 120, 40])
    return h('name-control', name='begin')


def test_following_next_reaches_play_and_survives_a_relaunch(tmp_path):
    """Send only what `next` suggests, filling in FILL values, as a small model would."""
    h = Harness(tmp_path)
    fill = {
        ('learn-screen', 'look'): {'name': 'title', 'box': [0, 0, 120, 40]},
        ('set-ready', 'ready'): {'screen': 'title'},
        ('learn-screen', 'control'): {'name': 'play', 'box': [0, 0, 120, 40]},
        ('name-control', 'control'): {'name': 'begin'},
    }
    stages, step = [], h('status')['next']
    for _ in range(30):
        verb, params = step['send']['verb'], step['send']['params']
        if step['stage'] not in stages:
            stages.append(step['stage'])
        if step['stage'] == 'relaunch':
            break
        if verb == 'click':
            verb, params = 'key', {'key': 'enter'}  # This title has no buttons.
        elif verb == 'find-value':
            params = {'name': 'money', 'seen': h.game.money}
        elif (verb, step['stage']) in fill:
            params = fill[verb, step['stage']]
        result = h(verb, **params)
        if verb == 'find-value' and not result['confirmed']:
            h('key', key='b')
        elif verb == 'save-point':
            assert result['next']['send']['verb'] == 'click'  # Nothing leads out of play yet.
            h('click', x=50, y=50)
            h('learn-screen', name='options', box=[140, 40, 260, 130])
        step = h('status')['next']
    assert stages == ['look', 'ready', 'start', 'control', 'save', 'read', 'relaunch']
    h('close')
    again = Harness(tmp_path, launch=2)
    assert again('status')['stage'] == 'start'
    started = again('start')
    assert started['from_launch'] and started['ready']
    assert started['next']['stage'] == 'play'


def test_boot_waits_for_each_screen_instead_of_a_fixed_delay(tmp_path):
    h = Harness(tmp_path)
    to_play(h)
    h('set-ready', screen='play', boot=['begin'])
    h('close')
    again = Harness(tmp_path, launch=2)
    assert again('start') | {'next': None} == {'ready': True, 'screen': 'play', 'boot_used': ['begin'],
                                               'from_launch': True, 'next': None}
    assert again.game.sent == ['enter']
    assert again('start')['boot_used'] == []   # Already there: nothing is sent.
    assert again.game.sent == ['enter']


def test_named_control_checks_its_screen_before_sending(h):
    assert to_play(h) | {'next': None} == {'control': 'begin', 'from': 'title', 'to': 'play',
                                           'send': {'verb': 'begin'}, 'next': None}
    h.fails('begin', "not on screen 'title'")
    assert h.game.sent == ['enter']


def test_overlay_is_a_new_screen_even_when_the_old_one_still_matches(h):
    to_play(h)
    clicked = h('click', x=50, y=50)
    assert clicked['changed'] == [150, 50, 251, 121]
    assert clicked['screens_before'] == clicked['screens_now'] == ['play']
    h.fails('name-control', 'screen after that input has no name', name='open-options')
    h('learn-screen', name='options', box=[140, 40, 260, 130])
    named = h('name-control', name='open-options')
    assert (named['from'], named['to']) == ('play', 'options')
    h('key', key='esc')
    replayed = h('open-options')
    assert replayed['next']['stage'] == 'save' and 'next' not in replayed['steps'][0]
    assert h.game.scene == 'options'


def test_input_is_never_repeated_when_the_expected_screen_does_not_come(h):
    to_play(h)
    h('click', x=50, y=50)
    h('learn-screen', name='options', box=[140, 40, 260, 130])
    h('key', key='esc')
    h.game.sent.clear()
    reply = h.fails('click', 'sent once and not repeated', x=9, y=9, screen='play', expect='options', guest_ms=300)
    assert h.game.sent == [(9, 9)] and reply['next']['send']


def test_an_input_without_an_expected_screen_runs_the_game_only_briefly(h):
    to_play(h)
    h.game.ticker = True
    clock = h.game.clock
    assert h('click', x=9, y=9)['still'] is False
    assert h.game.clock - clock == 600


def test_a_fast_game_can_leave_a_screen_before_its_control_is_named(h):
    to_play(h)
    h('click', x=50, y=50)
    h('learn-screen', name='options', box=[140, 40, 260, 130], hold_ms=100)
    h.game.scene = 'play'
    assert h('name-control', name='open-options')['to'] == 'options'
    h.fails('learn-screen', 'hold_ms must be', name='other', box=[0, 0, 120, 40], hold_ms=0)


def test_look_rejects_blank_and_moving_pictures(h):
    assert h('look', guest_ms=500)['still'] is False      # The intro is blank.
    assert h('look')['still'] is True
    h.game.ticker = True
    moving = h('look', guest_ms=500)
    assert moving['still'] is False and moving['moving_area'][0] >= 300
    h.fails('learn-screen', 'box is not still', name='title', box=[290, 180, 320, 200])
    h.fails('learn-screen', 'one flat colour', name='title', box=[200, 150, 220, 170])
    assert h('learn-screen', name='title', box=[0, 0, 120, 40])['saved']
    h.fails('learn-screen', 'that screen exists', name='title', box=[0, 0, 120, 40])


def test_restore_is_only_proven_after_the_game_moved(h):
    to_play(h)
    h('save-point', name='base')
    assert h('restore-point', name='base')['proven'] is False
    h('click', x=50, y=50)
    assert h.game.scene == 'options'
    # The play screen still matches under the panel, and no field is known yet.
    result = h('restore-point', name='base')
    assert h.game.scene == 'play' and result['same_picture'] is True
    assert result['proven'] is False
    h('learn-field', name='money', seen=500, address=MONEY)
    h('save-point', name='rich')
    h('key', key='b')
    result = h('restore-point', name='rich')
    assert result['proven'] is True and result['fields'] == {'money': 500}


def test_leaving_to_an_overlay_proves_a_restore(h):
    to_play(h)
    h('save-point', name='base')
    h('click', x=50, y=50)
    step = h('learn-screen', name='options', box=[140, 40, 260, 130])['next']
    assert step['send'] == {'verb': 'restore-point', 'params': {'name': 'base'}}
    assert h('restore-point', name='base')['proven'] is True


def test_a_restore_that_does_nothing_is_an_error(h):
    to_play(h)
    h('learn-field', name='money', seen=500, address=MONEY)
    h('save-point', name='base')
    h('key', key='b')
    h.game.load_state = lambda artifact: None
    h.fails('restore-point', 'values differ after restore', name='base')


def test_find_value_narrows_and_confirms_with_two_numbers(h):
    to_play(h)
    h.game.ram_noise = {0x7000: 500, 0x7100: 500}
    first = h('find-value', name='money', seen=500)
    assert first['candidates'] == 3 and not first['confirmed']
    assert not h('find-value', name='money', seen=500)['confirmed']  # The same number again.
    h('key', key='b')
    found = h('find-value', name='money', seen=380)
    assert found['confirmed'] and found['addresses'] == [hex(MONEY)]
    assert h('read-state')['fields']['money'] == {'value': 380, 'trust': 'confirmed'}
    h.fails('find-value', 'was cleared', name='day', seen=31000)


def test_wrong_reading_is_refused_and_keeps_the_field(h):
    to_play(h)
    h('learn-field', name='money', seen='500', address=hex(MONEY))
    h.fails('learn-field', 'holds 500, but the screen shows 40', name='money', seen=40)
    assert h('read-state')['fields']['money']['trust'] == 'one match only'
    h.fails('learn-field', 'does not fit', name='big', seen=70000, address=MONEY)


def test_fields_are_not_trusted_after_a_relaunch(tmp_path):
    h = Harness(tmp_path)
    to_play(h)
    h('learn-field', name='money', seen=500, address=MONEY)
    h('close')
    again = Harness(tmp_path, launch=2)
    assert again('read-state')['fields']['money']['trust'] == 'not checked since this launch'
    again('learn-field', name='money', seen=500)
    assert again('read-state')['fields']['money']['trust'] == 'one match only'


def test_advance_reports_changes_and_releases_the_key(h):
    to_play(h)
    h('learn-field', name='day', seen=1, address=0x6000)
    moved = h('advance', guest_ms=200, hold='right')
    assert moved['fields']['day']['change'] == 1 and h.game.sent[-1] == 'released'
    h.game.outcome = 'breakpoint'
    h.fails('advance', 'stopped early: breakpoint', guest_ms=200, hold='right')
    assert h.game.sent.count('released') == 2


def test_three_failures_say_stop_and_park_moves_on(h):
    to_play(h)
    h.game.can_save = False
    for _ in range(2):
        assert h.fails('save-point', 'cannot save', name='base')['next']['send']['verb'] == 'save-point'
    step = h.fails('save-point', 'cannot save', name='base')['next']
    assert 'Stop repeating' in step['do'] and step['send']['verb'] == 'park'
    h.fails('park', 'replace the reason', **step['send']['params'])
    parked = h('park', stage='save', reason='save-point fails: backend cannot save')
    assert parked['next']['stage'] == 'read'
    assert h('status')['parked'] and h('park', stage='save', undo=True)['next']['stage'] == 'save'
    h.game.can_save = True
    h('save-point', name='base')
    assert 'save-point base' not in h('status')['failures']


def test_status_does_not_run_the_game_and_notes_persist(tmp_path):
    h = Harness(tmp_path)
    h('note', text='Map every building', goal=True)
    h('note', text='The mouse needs int33')
    clock = h.game.clock
    h('status')
    assert h.game.clock == clock
    h('close')
    status = Harness(tmp_path, launch=2)('status')
    assert status['goal'] == 'Map every building' and status['notes'] == ['The mouse needs int33']


def test_text_kind_reads_and_answers_a_prompt(tmp_path):
    h = Harness(tmp_path, kind='text')
    h.game.words = ['West of House', '>']
    h.game.scene = 'title'
    h('learn-screen', name='prompt', text='West of House')
    h.fails('learn-screen', 'not on a DOS text screen', name='cave', text='A dark cave')
    assert h('say', line='look')['new_lines'] == ['> look', 'You see a lamp.']
    h.game.words = None
    h.fails('read-text', 'not a DOS text screen')


@pytest.mark.parametrize('name', sorted(KINDS))
def test_every_kind_asks_for_its_own_fields(tmp_path, name):
    h = Harness(tmp_path, kind=name)
    actions = starter(name)
    assert set(CORE) <= set(actions)
    for stage in ('look', 'ready', 'start', 'control', 'save', 'read', 'relaunch'):
        h('park', stage=stage, reason='not needed in this test')
    step = h('status')['next']
    needs = KINDS[name].needs
    if needs:
        assert step['stage'] == 'kind' and step['send']['params']['name'] == next(iter(needs))
    else:
        assert step['stage'] == 'play' and step['do'] == KINDS[name].tip
    assert step['stage'] in STAGES


def test_own_kind_and_own_verbs_need_no_core_change(tmp_path):
    h = Harness(tmp_path, source='''
from fdisbull.z_starter import starter
from fdisbull.z_starter_kinds import Kind
def board(ctx):
    return {'cells': 9}
def check(ctx, book):
    if not book['notes']:
        return {'do': 'Write the rules down.', 'send': {'verb': 'note', 'params': {}}}
PUZZLE = Kind('puzzle', 'Undo is your friend.', actions={'board': {'handler': board}}, check=check)
ACTIONS = starter(PUZZLE, {'hint': {'handler': board}})
''')
    assert h('board') == h('hint') == {'cells': 9}
    for stage in ('look', 'ready', 'start', 'control', 'save', 'read'):
        reply = h('park', stage=stage, reason='not needed in this test')
    assert reply['next'] == {'stage': 'kind', 'do': 'Write the rules down.',
                             'send': {'verb': 'note', 'params': {}}}
    with pytest.raises(ValueError, match='already exists'):
        starter('general', {'look': {'handler': print}})
    with pytest.raises(ValueError, match='kind must be one of'):
        starter('racing')


def test_workspace_command_is_private_and_never_overwrites(tmp_path, capsys):
    folder = tmp_path / 'work'
    assert main(['z-starter', str(folder), '--kind', 'rts']) == 0
    result = json.loads(capsys.readouterr().out)['result']
    assert result['run'][:2] == ['fdisbull', 'z-controller']
    assert (folder / '.gitignore').read_text().splitlines()[-1] == '*'
    assert "starter('rts')" in (folder / 'actions.py').read_text()
    assert main(['z-starter', str(folder)]) == 1
    assert 'already exists' in capsys.readouterr().out
    assert main(['z-starter', str(tmp_path / 'other'), '--kind', 'racing']) == 1
    assert not (tmp_path / 'other').exists()


def test_workspace_inside_the_game_folder_is_refused(tmp_path):
    h = Harness(tmp_path)
    h.game.game_dir = tmp_path
    h.fails('look', 'inside the game folder')


def test_guide_examples_match_the_verbs():
    guide = invoke('agent-skill', {'reference': GUIDE})['files'][GUIDE]
    requests = [json.loads(line) for line in re.findall(r'\{"verb".*?\}(?=[`\n\'])', guide)]
    assert len(requests) >= 8
    actions = starter('general')
    for request in requests:
        if request['verb'] != 'new-game':  # Named by the example itself.
            signature(actions[request['verb']]['handler']).bind(None, **request.get('params', {}))
    for kind in KINDS:
        assert f'| `{kind}` |' in guide
    for stage in STAGES:
        assert f'\n| {stage} |' in guide
