"""Transfer a saved DOSBox-X action to QEMU without sharing a machine state."""
import hashlib
import os

import pytest

from fdisbull.project import Project
from fdisbull.z_controller import ZController
from fdisbull.z_vga import compare_mode13h
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_qemu_dos_game_parity_native import _read_qemu_image
from test_qemu_dos_workloads_native import _workload_inputs
from test_z_session_exchange import BANDS, ROUTE, op


@pytest.fixture
def runtime(tmp_path, request):
    if os.environ.get('FDISBULL_REQUIRE_PAIRED_Z') != '1':
        pytest.skip('Select the paired Z-controller recipe')
    assert request.config.getoption('--require-native')
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    selected = _workload_inputs(paired=True)
    selected['firmware'] = str(selected['firmware'])
    selected['tool'] = os.environ['FDISBULL_QEMU_IMG']
    assert os.access(selected['tool'], os.X_OK)
    selected['boot'] = prepare_dos_baseline(
        selected['boot_image'], tmp_path / 'recipe.img', selected['mcopy'],
        config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    yield selected
    assert digest(selected['boot_image']) == selected['boot_sha256']
    assert digest(selected['boot']['image']) == selected['boot']['prepared_sha256']


def test_controller_runs_the_unchanged_dosbox_keyboard_save_recipe(tmp_path, runtime, record_property):
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    recipe = None
    for backend in ('dosbox', 'qemu-dos'):
        qemu = backend == 'qemu-dos'
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'BANDS.COM'
        program.write_bytes(BANDS)
        db = root / 'case.fdb'
        with Project.create(db, program, image='com') as project:
            project.analyze()
        options = dict(backend=backend)
        if qemu:
            options.update(dos_boot_image=str(runtime['boot']['image']), dos_mcopy=str(runtime['mcopy']),
                           qemu_transport='pipe', qemu_clock='virtual', qemu_firmware=runtime['firmware'],
                           qemu_checkpoint_tool=runtime['tool'], boot_timeout_ms=30000)
        exe = runtime['qemu' if qemu else 'dosbox']
        with ZController.open(db, str(exe), game, actions, root=root, debugger_options=options) as ctl:
            def invoke(verb, **params):
                reply = ctl.handle(op(verb, **params))
                assert reply['ok'], (backend, verb, reply.get('error'), reply.get('frame_expectation'))
                return reply['result']

            assert invoke('run', guest_ms=250, fast_forward=False)['outcome'] == 'guest_time'
            if not qemu:
                invoke('capture-action', name='bands', steps=ROUTE)
                recipe = ctl.recipes_path.read_bytes()
            else:
                assert ctl.recipes_path.read_bytes() == recipe
            debug = ctl.ctx.d
            first_owner = debug.vm.process if qemu else debug.rpc.process
            result = invoke('bands')
            assert result['transition_verified'] is False and ctl.recipes_path.read_bytes() == recipe
            rows = result['steps']
            for step, row in zip(ROUTE, rows, strict=True):
                if step['verb'].startswith('session-'):
                    assert row['run'] == debug.run_id and row['backend'] == backend
                if step['verb'] == 'run':
                    assert row['outcome'] == 'guest_time'
            assert rows[2]['keyboard']['pending_events'] > 0 and rows[4]['keyboard']['pending_events'] == 0
            assert rows[0]['slots'] == [] and rows[-1]['slots'] == ['A']
            saved, loaded = rows[6], rows[10]
            for key in ('slot', 'artifact', 'sha256'):
                assert saved[key] == loaded[key]
            assert loaded['disk_restore'] is qemu and not loaded['authored_state_restored']
            if qemu:
                assert first_owner.poll() == 0 and debug.vm.process is not first_owner
                assert not loaded['host_files_restored']
                assert loaded['session_id'] != loaded['previous_session_id']
            final_owner = debug.vm.process if qemu else debug.rpc.process
            assert rows[12]['matched'] and rows[12]['different_pixels'] == 0

            def stored():
                return (_read_qemu_image(debug, 5)[2:].hex() if qemu else
                        debug.memory('1000:0102', length=3)['hex'])

            assert stored() == '610101'
            # An existing slot must reject a replay before another key can be armed.
            duplicate = ctl.handle(op('bands'))
            assert not duplicate['ok'] and 'slot' in duplicate['error']['message'].lower()
            assert invoke('session-keyboard')['keyboard']['pending_events'] == 0 and stored() == '610101'
            other = ctl.handle(op('expect-frame', reference='second.png',
                                  box=[0, 0, 320, 200], comparison='mode13h-rgb6'))
            assert not other['ok']
            diff = other['frame_expectation']
            assert diff['different_pixels'] == 6400 and diff['first_difference']['cell'] == [0, 90]
            if qemu:
                # Compare the retained reference frames as well as each machine's restore.
                for name in ('first.png', 'second.png'):
                    expected = tmp_path / 'dosbox' / name
                    actual = root / name
                    def capture():
                        return dict(path=str(actual), sha256=digest(actual))
                    compared = compare_mode13h(expected, [0, 0, 320, 200], 'mode13h-rgb6', capture)
                    assert compared['matched'] and compared['different_pixels'] == 0, compared
                    record_property(name + '_paired_pixels', compared['compared_pixels'])
                    record_property('qemu_' + name + '_sha256', digest(actual))
        assert final_owner.poll() == 0 and program.read_bytes() == BANDS
    assert actions.read_text() == 'ACTIONS = {}\n'
    record_property('recipe_sha256', hashlib.sha256(recipe).hexdigest())
    record_property('emulator_sha256', digest(runtime['qemu']))
    record_property('dosbox_sha256', digest(runtime['dosbox']))
