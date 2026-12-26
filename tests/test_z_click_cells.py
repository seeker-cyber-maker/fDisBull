"""Check both mouse edges in a real DOS program on native and doubled displays."""
import os
from struct import unpack

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from rust_dos_mouse_grid import mouse_grid


@pytest.mark.parametrize('mode,grid,units', [
    (3, [80, 25], (8, 8)), (0x13, [320, 200], (2, 1)), (0x12, [640, 480], (1, 1)),
], ids=['text', 'mode13h', 'mode12h'])
@pytest.mark.parametrize('native', [False, True], ids=['ordinary', 'fork'])
@pytest.mark.parametrize('real', [True, False], ids=['real', 'v86'])
def test_button_placement_matches_dosbox_in_the_dos_driver(tmp_path, mode, grid, units, native, real):
    dos = os.environ.get('FDISBULL_DOSBOX')
    rust = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN')
    if not (dos and rust):
        pytest.skip('requires DOSBox-X and the selected Rust-DOS debugger')
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    cols, rows = grid
    targets = [(0, 0), (cols - 1, rows - 1), (cols // 2, rows // 2)]
    route = []
    for (x, y), button in zip(targets, ('left', 'right', 'middle'), strict=True):
        route.append(dict(verb='session-click', params=dict(x=x, y=y, cell_grid=grid,
                                                            button=button, placement='dosbox')))
        route.append(dict(verb='run', params=dict(guest_ms=175, fast_forward=False)))
    for backend, exe, options in [
        ('dosbox', dos, {}),
        ('rust-dos', rust, dict(deterministic=True, native_extensions=native, real_mode=real)),
    ]:
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'MGRID.COM'
        program.write_bytes(mouse_grid(mode))
        db = root / 'grid.fdb'
        with Project.create(db, program, image='com') as project:
            project.analyze(max_instructions=256)
        with ZController.open(db, exe, game, actions, root=root,
                              debugger_options=dict(backend=backend, **options)) as ctl:
            def invoke(verb, **params):
                reply = ctl.handle(dict(verb=verb, params=params))
                assert reply['ok'], reply
                return reply['result']

            def observe():
                return unpack('<23H', bytes.fromhex(ctl.ctx.d.memory('1000:0102', length=46)['hex']))

            assert invoke('run', guest_ms=250, fast_forward=False)['outcome'] == 'guest_time'
            before = observe()
            assert before[:3] == (0xffff, 3, 0) and before[5:] == (0,) * 18
            if backend == 'dosbox':
                invoke('capture-action', name='corners', steps=route)
                recipe = ctl.recipes_path.read_bytes()
            result = invoke('corners')
            assert ctl.recipes_path.read_bytes() == recipe
            assert result['transition_verified'] is False
            assert len(result['steps']) == 6
            after = observe()
            assert after[:3] == before[:3]
            for i, (x, y) in enumerate(targets):
                click, advance = result['steps'][2*i:2*i + 2]
                assert click['placement'] == 'dosbox'
                assert click['button'] == route[2*i]['params']['button']
                assert advance['outcome'] == 'guest_time'
                assert after[5 + 6*i:11 + 6*i] == (1, units[0] * x, units[1] * y) * 2
            if backend == 'dosbox':
                observed = after[5:]
            else:
                assert observed == after[5:]
