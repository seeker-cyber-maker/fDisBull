"""Use a shared grid to replay a click on both DOS debuggers."""
from hashlib import sha256
import os
from struct import unpack

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


# PRESS.COM resets the mouse in mode 13h. Starting at 0102h it records
# six words, one count and the last CX, DX for each edge of button 0.
# Poll INT 33h functions 5 and 6 continuously. On release, paint the
# top left pixel red. The loop keeps counting after the first click.
PRESS = bytes.fromhex(
    'eb0c 0000 0000 0000 0000 0000 0000 b81300 cd10 31c0 cd33 b800a0 8ec0 '
    '31db b80500 cd33 85db 740c 011e0201 890e0401 89160601 '
    '31db b80600 cd33 85db 74de 011e0801 890e0a01 89160c01 26c606000004 ebca')


def step(verb, **params):
    return {'verb': verb, 'params': params}


@pytest.mark.parametrize('native', [False, True], ids=['ordinary', 'fork'])
@pytest.mark.parametrize('real', [True, False], ids=['real', 'v86'])
def test_click_on_paused_frame_and_replay_from_slot(tmp_path, native, real):
    dos = os.environ.get('FDISBULL_DOSBOX')
    rust = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN')
    if not (dos and rust):
        pytest.skip('requires DOSBox-X and the selected Rust-DOS debugger')
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    bounds = dict(box=[0, 0, 320, 200], comparison='mode13h-rgb6')
    route = [step('session-click', x=3, y=4, cell_grid=[16, 10]),
             step('expect-frame', reference='before.png', **bounds),
             step('run', guest_ms=250, fast_forward=False)]
    for backend, exe, options in [
        ('dosbox', dos, {}),
        ('rust-dos', rust, dict(deterministic=True, native_extensions=native, real_mode=real)),
    ]:
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'PRESS.COM'
        program.write_bytes(PRESS)
        db = root / 'case.fdb'
        with Project.create(db, program, image='com') as project:
            project.analyze()
        with ZController.open(db, exe, game, actions, root=root,
                              debugger_options=dict(backend=backend, **options)) as controller:
            def invoke(verb, **params):
                reply = controller.handle(step(verb, **params))
                assert reply['ok'], reply
                return reply['result']

            def edges():
                data = controller.ctx.d.memory('1000:0102', length=12)['hex']
                return unpack('<6H', bytes.fromhex(data))

            assert invoke('run', guest_ms=250, fast_forward=False)['outcome'] == 'guest_time'
            invoke('frame', output='before.png')
            if backend == 'dosbox':
                invoke('capture-action', name='select', steps=route)
                recipe = controller.recipes_path.read_bytes()
            assert controller.recipes_path.read_bytes() == recipe
            invoke('session-save', slot='start')
            for attempt in range(2):
                if attempt:
                    invoke('session-restore', slot='start')
                    assert invoke('run', guest_ms=100, fast_forward=False)['outcome'] == 'guest_time'
                assert edges() == (0,) * 6
                result = invoke('select')
                assert result['transition_verified'] is False
                click, before, ran = result['steps']
                assert click['frame_phase'] == 'before_queued_click'
                shot = click['frame']
                assert shot['hooks'] is False and shot['sha256'] == before['frame_sha256']
                assert before['matched'] and before['different_pixels'] == 0
                original = root / f'click-{attempt}.png'
                controller.ctx.p.debug_export(shot['artifact'], original)
                assert sha256(original.read_bytes()).hexdigest() == shot['sha256']
                w, h = shot['width'], shot['height']
                assert (click['x'], click['y']) == (3 * (w // 16) + w // 32, 4 * (h // 10) + h // 20)
                assert click['cell'] == dict(column=3, row=4, columns=16, rows=10, width=w // 16, height=h // 10)
                if backend == 'dosbox':
                    assert click['click']['accepted'] and click['click']['delivery'] == 'queued'
                else:
                    assert click['click']['held'] and not click['click']['delivered']
                    assert controller.ctx.d.input_result(click['click']['op'])['delivered']
                assert ran['outcome'] == 'guest_time'
                # The mode 13h DOS driver uses a 640×200 mouse range.
                assert edges() == (1, 140, 90, 1, 140, 90)
                if backend == 'dosbox' and not attempt:
                    after = invoke('frame', output='after.png')['path']
                assert invoke('expect-frame', reference=after, **bounds)['matched']
                failed = controller.handle(step('expect-frame', reference='before.png', **bounds))
                assert not failed['ok']
                change = failed['frame_expectation']
                assert change['different_pixels'] == 1
                assert change['first_difference']['cell'] == [0, 0]
            assert controller.recipes_path.read_bytes() == recipe
    assert actions.read_text() == 'ACTIONS = {}\n'
