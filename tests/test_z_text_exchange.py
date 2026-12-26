"""Compare an original BIOS text greeting on DOSBox-X and Rust-DOS."""
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController


def teletype(message):
    # Page zero, BIOS INT 10h AH=0Eh for each character.
    return bytes.fromhex('bb0700') + b''.join(bytes([0xb8, ch, 0x0e, 0xcd, 0x10]) for ch in message)


# Poll BIOS keyboard status until a key is ready, then consume it.
WAIT_KEY = bytes.fromhex('b401 cd16 74fa b400 cd16')
HELLO = (
    bytes.fromhex('b80300 cd10')  # Standard 80x25 color text, clear screen.
    + teletype(b'HELLO?') + WAIT_KEY
    + teletype(b'\rHELLO!') + WAIT_KEY
    + bytes.fromhex('b8004c cd21')
)


@pytest.mark.parametrize('native', [False, True], ids=['ordinary', 'fork'])
@pytest.mark.parametrize('real', [True, False], ids=['real', 'v86'])
def test_live_text_exchange(tmp_path, native, real):
    dos = os.environ.get('FDISBULL_DOSBOX')
    rust = os.environ.get('FDISBULL_NATIVE_RUST_DOS_BIN' if native else 'RUST_DOS_BIN')
    if not (dos and rust):
        pytest.skip('requires DOSBox-X and the selected Rust-DOS debugger')
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    # Six glyphs on row zero. The cursor sits in column seven.
    region = dict(box=[0, 0, 48, 16], comparison='text80-rgb6')
    screen = dict(box=[0, 0, 640, 400], comparison='text80-rgb6', cursor_band=[6, 0, 13, 14])
    for backend, exe, options in [
        ('dosbox', dos, {}),
        ('rust-dos', rust, dict(deterministic=True, native_extensions=native, real_mode=real)),
    ]:
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'HELLO.COM'
        program.write_bytes(HELLO)
        db = root / 'case.fdb'
        with Project.create(db, program, image='com') as project:
            project.analyze()
        with ZController.open(db, exe, game, actions, root=root,
                              debugger_options=dict(backend=backend, **options)) as controller:
            def invoke(verb, **params):
                reply = controller.handle({'verb': verb, 'params': params})
                assert reply['ok'], reply
                return reply['result']

            assert invoke('run', guest_ms=250, fast_forward=False)['outcome'] == 'guest_time'
            if backend == 'dosbox':
                greeting = invoke('frame', output='greeting.png')['path']
            initial = invoke('expect-frame', reference=greeting, **region)
            assert initial['matched'] and initial['different_pixels'] == 0
            assert initial['logical_size'] == [640, 400] and initial['compared_pixels'] == 48 * 16
            assert initial['reference_cell_width'] == 9
            assert initial['frame_cell_width'] == (9 if backend == 'dosbox' else 8)
            assert sum(initial['reference_spacing'].values()) == 6 * 16
            assert sum(initial['frame_spacing'].values()) == (6 * 16 if backend == 'dosbox' else 0)
            whole = invoke('expect-frame', reference=greeting, **screen)
            assert whole['frame_sha256'] == initial['frame_sha256']
            assert whole['compared_pixels'] == 640 * 400
            assert whole['cursor_band']['outside_differences'] == 0
            assert whole['strict_match'] is (whole['different_pixels'] == 0)
            assert whole['cursor_band']['applied'] is (whole['different_pixels'] == 16)

            invoke('session-press', key='a')
            assert invoke('run', guest_ms=165, fast_forward=False)['outcome'] == 'guest_time'
            reply = controller.handle({'verb': 'expect-frame', 'params': dict(reference=greeting, **region)})
            assert not reply['ok'], reply
            diff = reply['frame_expectation']
            assert diff['reason'] == 'pixel_mismatch' and 0 < diff['different_pixels'] <= 8 * 16
            x, y = diff['first_difference']['cell']
            assert 40 <= x < 48 and 0 <= y < 16
            failed = controller.handle({'verb': 'expect-frame', 'params': dict(reference=greeting, **screen)})
            assert not failed['ok'], failed
            report = failed['frame_expectation']
            assert report['frame_sha256'] == diff['frame_sha256']
            assert report['cursor_band']['outside_differences'] == diff['different_pixels']
            assert not report['cursor_band']['applied']
            if backend == 'dosbox':
                changed = invoke('frame', output='changed.png')['path']
            final = invoke('expect-frame', reference=changed, **region)
            assert final['matched'] and final['different_pixels'] == 0
            assert final['frame_sha256'] == diff['frame_sha256']
            whole = invoke('expect-frame', reference=changed, **screen)
            assert whole['frame_sha256'] == final['frame_sha256']
            assert whole['cursor_band']['outside_differences'] == 0
    assert actions.read_text() == 'ACTIONS = {}\n'
