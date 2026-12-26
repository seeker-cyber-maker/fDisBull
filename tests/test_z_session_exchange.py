"""Play one saved keyboard and checkpoint route on both DOS emulators."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


# BANDS.COM keeps the last character, count and ready flag at 0102h.
# Paint a red stripe on green. Read keys through the BIOS and paint
# the middle twenty rows with the low four bits of each character.
BANDS = bytes.fromhex(
    'eb04 00000000 b81300 cd10 b800a0 8ec0 fc '
    '31ff b9007d b80202 f3ab bf004b b90032 b80404 f3ab c606040101 '
    'b401 cd16 74fa b400 cd16 a20201 240f 88c4 bf8070 b9800c f3ab fe060301 ebe1'
)


def op(verb, **params):
    return {'verb': verb, 'params': params}


def run_for_input():
    return op('run', guest_ms=165, fast_forward=False)


ROUTE = [
    op('session-status'), op('session-press', key='a'), op('session-keyboard'),
    run_for_input(), op('session-keyboard'), op('frame', output='first.png'),
    op('session-save', slot='A'), op('session-press', key='b'), run_for_input(),
    op('frame', output='second.png'), op('session-restore', slot='A'), run_for_input(),
    op('expect-frame', reference='first.png', box=[0, 0, 320, 200], comparison='mode13h-rgb6'),
    op('session-status'),
]


@pytest.mark.parametrize('native', [False, True], ids=['ordinary', 'fork'])
@pytest.mark.parametrize('real', [True, False], ids=['real', 'v86'])
def test_live_session_recipe_exchange(tmp_path, native, real):
    dos = os.environ.get('FDISBULL_DOSBOX')
    rust = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN')
    if not (dos and rust):
        pytest.skip('requires DOSBox-X and the selected Rust-DOS debugger')
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    identities = []
    for backend, exe, options in [
        ('dosbox', dos, {}),
        ('rust-dos', rust, dict(deterministic=True, native_extensions=native, real_mode=real)),
    ]:
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'BANDS.COM'
        program.write_bytes(BANDS)
        db = root / 'case.fdb'
        with Project.create(db, program, image='com') as p:
            p.analyze()
        with ZController.open(db, exe, game, actions, root=root,
                              debugger_options=dict(backend=backend, **options)) as controller:
            def invoke(verb, **params):
                reply = controller.handle(op(verb, **params))
                assert reply['ok'], reply.get('error')
                return reply['result']

            assert invoke('run', guest_ms=250, fast_forward=False)['outcome'] == 'guest_time'
            if backend == 'dosbox':
                invoke('capture-action', name='bands', steps=ROUTE)
                recipe = controller.recipes_path.read_bytes()
            assert not controller.handle(op('session-restore', slot='A'))['ok']
            result = invoke('bands')
            assert result['transition_verified'] is False
            assert controller.recipes_path.read_bytes() == recipe
            rows = result['steps']
            start, end = rows[0], rows[-1]
            assert start['slots'] == [] and end['slots'] == ['A']
            assert start['state'] == end['state'] == ('stopped' if backend == 'dosbox' else 'paused')
            for step, row in zip(ROUTE, rows, strict=True):
                if step['verb'].startswith('session-'):
                    assert row['run'] == controller.ctx.d.run_id and row['backend'] == backend
                if step['verb'] == 'run':
                    assert row['outcome'] == 'guest_time'
            assert rows[2]['keyboard']['pending_events'] > 0
            assert rows[4]['keyboard']['pending_events'] == 0
            saved, loaded = rows[6], rows[10]
            for key in ('slot', 'artifact', 'sha256'):
                assert saved[key] == loaded[key]
            assert loaded['disk_restore'] is False and loaded['authored_state_restored'] is False
            identities.append((start['run'], saved['artifact']))
            assert rows[12]['matched'] and rows[12]['different_pixels'] == 0
            assert controller.ctx.d.memory('1000:0102', length=3)['hex'] == '610101'
            retry = controller.handle(op('bands'))
            assert not retry['ok'] and 'slot' in retry['error']['message'].lower()
            assert invoke('session-keyboard')['keyboard']['pending_events'] == 0
            assert controller.ctx.d.memory('1000:0102', length=3)['hex'] == '610101'
            other = controller.handle(op('expect-frame', reference='second.png',
                                         box=[0, 0, 320, 200], comparison='mode13h-rgb6'))
            assert not other['ok']
            diff = other['frame_expectation']
            assert diff['different_pixels'] == 6400 and diff['first_difference']['cell'] == [0, 90]
    assert all(a != b for a, b in zip(*identities))
    assert actions.read_text() == 'ACTIONS = {}\n'
