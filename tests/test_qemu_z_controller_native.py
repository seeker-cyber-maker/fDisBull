"""Retained QEMU DOS CLI play, checkpoints and interrupted keyboard input."""
import io
import json
import os
from pathlib import Path
import sys

import pytest

from fdisbull.cli import main
from fdisbull.project import Project
from fdisbull.z_controller import ZController
from support.dos_process_fixture import digest
from test_qemu_dos_game_parity_native import _prepare_game, _read_qemu_image
from test_z_session_exchange import BANDS, op


@pytest.fixture
def runtime(tmp_path, request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_Z') != '1':
        pytest.skip('Select the QEMU DOS Z-controller checks')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    assert request.config.getoption('--require-qemu-games')
    selected = _prepare_game(tmp_path, paired=False)
    selected['firmware'] = os.environ['FDISBULL_QEMU_DOS_FIRMWARE']
    selected['tool'] = os.environ['FDISBULL_QEMU_IMG']
    assert Path(selected['firmware']).is_dir() and os.access(selected['tool'], os.X_OK)
    yield selected
    assert digest(selected['boot_image']) == selected['boot_sha256']
    assert digest(selected['boot']['image']) == selected['boot']['prepared_sha256']
    assert digest(selected['source']) == selected['source_sha256']


_ACTION = """import base64

def board(ctx):
    info = ctx.d.dos_process_info()
    base = info['source_mapping']['runtime_base']
    if isinstance(base, str):
        base = int(base, 0)
    reply = ctx.call('memory.read', {'address': {'space': 'physical', 'offset': f'0x{base:08X}'},
                                     'length': 22})
    buf = base64.b64decode(reply['data_base64'], validate=True)
    ctx.state['reads'] = ctx.state.get('reads', 0) + 1
    return dict(board=buf[3:12].decode('ascii'), turns=buf[21], version=VERSION,
                reads=ctx.state['reads'], run=ctx.d.run_id)

ACTIONS = {'board': {'handler': board}}
"""


def test_controller_cli_reloads_one_game_and_restores_blank_board(tmp_path, runtime, monkeypatch, record_property):
    assert 'dosbox' not in runtime
    actions = tmp_path / 'actions.py'
    actions.write_text(_ACTION.replace('VERSION', '1'))
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    source.write_bytes(runtime['source_bytes'])
    db = tmp_path / 'original.fdb'
    with Project.create(db, source, image='com') as project:
        project.analyze(max_instructions=128)
    startup = ['z-controller', str(db), '--backend', 'qemu-dos', '--game-dir', str(game),
               '--executable', str(runtime['qemu']), '--actions', str(actions),
               '--dos-boot-image', str(runtime['boot']['image']), '--dos-mcopy', str(runtime['mcopy']),
               '--qemu-firmware', runtime['firmware'], '--qemu-checkpoint-tool', runtime['tool'],
               '--boot-timeout-ms', '30000']
    steps = [op('list'), op('run', guest_ms=750), op('board'), op('session-status'),
             op('session-save', slot='blank'), op('session-press', key='q'), op('session-keyboard'),
             op('board'), op('run', guest_ms=750), op('session-keyboard'), op('board'),
             op('call', method='execution.timing'), op('sample-contexts', probes=2, guest_ms=3),
             op('call', method='execution.timing'), op('board'), op('session-status'),
             op('session-restore', slot='blank'), op('session-status'), op('board'),
             op('sample-contexts', probes=1), op('close')]
    output = io.StringIO()

    class Commands:
        index = 0

        def readline(self, _limit):
            assert len(output.getvalue().splitlines()) == self.index + 1
            if self.index == 7:
                actions.write_text(_ACTION.replace('VERSION', '2'))
            step = steps[self.index]
            self.index += 1
            return json.dumps(dict(step, id=self.index)) + '\n'

    monkeypatch.setattr(sys, 'stdin', Commands())
    monkeypatch.setattr(sys, 'stdout', output)
    assert main(startup) == 0
    ready, *replies = map(json.loads, output.getvalue().splitlines())
    assert ready['event'] == 'ready' and ready['debugger']['backend'] == 'qemu-dos'
    assert ready['debugger']['clock'] == 'virtual'
    for index, (step, reply) in enumerate(zip(steps, replies, strict=True)):
        assert reply['id'] == index + 1 and reply['verb'] == step['verb']
        assert reply['ok'], (step['verb'], reply.get('error'))
    rows = [reply['result'] for reply in replies]
    assert 'session-click' in rows[0]['unavailable_builtins']
    assert 'session-press' in rows[0]['builtins']
    for index in (1, 8):
        assert rows[index]['outcome'] == 'guest_time' and rows[index]['native_outcome'] == 'stopped'
        assert rows[index]['guest_elapsed_ns'] >= 750_000_000 and rows[index]['deadline_reached']
    assert rows[5]['accepted'] and rows[5]['delivery'] == 'queued'
    assert rows[5]['schedule']['state'] == rows[6]['schedule']['state'] == 'armed'
    assert rows[6]['keyboard']['pending_events'] == 2 and rows[6]['guest_consumed'] is None
    assert rows[8]['input_delivery']['state'] == 'dispatched'
    assert rows[8]['input_delivery']['dispatched_count'] == 2
    assert rows[9]['keyboard']['pending_events'] == rows[9]['keyboard']['owned_keys'] == 0
    assert rows[9]['schedule']['state'] == 'dispatched' and rows[9]['guest_consumed'] is None
    begin, sampled, end, after, status, restore, restored_status, blank, held = rows[11:20]
    assert sampled['status'] == 'sampled' and sampled['completed_probes'] == 2, sampled['errors']
    assert sampled['observations'][0]['guest_ns'] == begin['virtual_ns']
    assert sampled['observations'][-1]['guest_ns'] == end['virtual_ns']
    assert sampled['observations'][-1]['guest_ns'] - sampled['observations'][0]['guest_ns'] >= 6_000_000
    assert after['board'] == rows[10]['board'] and after['turns'] == 1
    assert held['status'] == 'stopped' and held['completed_probes'] == 0
    assert held['stop']['kind'] == 'unknown' and not held['errors']
    observations = [rows[2], rows[7], rows[10], blank]
    assert [x['board'] for x in observations] == [' ' * 9, ' ' * 9, 'x' + ' ' * 8, ' ' * 9]
    assert [x['turns'] for x in observations] == [0, 0, 1, 0]
    assert [x['version'] for x in observations] == [1, 2, 2, 2]
    assert after['reads'] == 4 and [x['reads'] for x in observations] == [1, 2, 3, 5]
    assert all(x['run'] == ready['debugger']['run'] for x in observations)
    assert rows[3]['session_id'] == status['session_id'] == restore['previous_session_id']
    assert restore['session_id'] == restored_status['session_id'] != rows[3]['session_id']
    assert restore['disk_restore'] and restore['source_binding_restored']
    assert not restore['host_files_restored'] and not restore['authored_state_restored']
    assert rows[4]['sha256'] == restore['sha256'] and rows[4]['artifact'] == restore['artifact']
    record_property('sample_times_ns', [row['guest_ns'] for row in sampled['observations']])
    assert rows[-1] == {'closed': True} and digest(source) == runtime['source_sha256']
    record_property('source_sha256', digest(source))
    record_property('turns', [x['turns'] for x in observations])
    record_property('emulator_sha256', digest(runtime['qemu']))


def test_controller_restores_an_mz_game_and_private_disk(tmp_path, runtime, record_property):
    from test_qemu_dos_workloads_native import SNAKE, SNAKE_SHA, _snake_state, _tree
    from fdisbull.z_qemu import launch_options

    assert 'dosbox' not in runtime and digest(SNAKE) == SNAKE_SHA
    root = tmp_path / 'private'
    game = root / 'GAMES' / 'SNAKE'
    game.mkdir(parents=True)
    source = game / 'SNAKE.EXE'
    source.write_bytes(SNAKE.read_bytes())
    before = _tree(root)
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    db = tmp_path / 'snake.fdb'
    with Project.create(db, source) as project:
        project.analyze(max_instructions=6000)
    options = launch_options(dict(backend='qemu-dos', dos_directory=str(root),
        freedos_runtime=os.environ['FDISBULL_FREEDOS_RUNTIME'], dos_mcopy=str(runtime['mcopy']),
        qemu_firmware=runtime['firmware'], qemu_checkpoint_tool=runtime['tool'],
        boot_timeout_ms=60000))
    with ZController.open(db, str(runtime['qemu']), game, actions,
                          debugger_options=dict(backend='qemu-dos', **options)) as ctl:
        def invoke(verb, **params):
            reply = ctl.handle(op(verb, **params))
            assert reply['ok'], reply.get('error')
            return reply['result']

        debug = ctl.ctx.d
        initial_owner = debug.vm.process
        workspace = debug.workspace_status()
        assert workspace['mode'] == 'checkpointed' and workspace['source_dospath'] == r'GAMES\SNAKE\SNAKE.EXE'
        assert invoke('run', guest_ms=300)['outcome'] == 'guest_time'
        first = _snake_state(debug, qemu=True)
        assert first['cells'] == [308, 307, 306] and first['paused'] == 1 and first['tick_count'] == 0
        original = invoke('session-save', slot='start')
        assert original['disk_restore'] and not original['host_files_restored']
        steps = [op('session-press', key='n'), op('run', guest_ms=750)]
        invoke('capture-action', name='advance', steps=steps)
        moved = invoke('advance')['steps']
        assert moved[0]['schedule']['state'] == 'armed'
        assert moved[1]['input_delivery']['state'] == 'dispatched'
        step = _snake_state(debug, qemu=True)
        assert step == dict(first, tick_count=1, cells=[309, 308, 307])
        loaded = invoke('session-restore', slot='start')
        assert initial_owner.poll() == 0 and loaded['source_binding_restored']
        final_owner = debug.vm.process
        assert final_owner is not initial_owner and loaded['artifact'] == original['artifact']
        assert _snake_state(debug, qemu=True) == first
        assert invoke('session-keyboard')['keyboard']['pending_events'] == 0
        assert invoke('run', guest_ms=300)['outcome'] == 'guest_time'
        assert _snake_state(debug, qemu=True) == first
    assert final_owner.poll() == 0
    assert _tree(root) == before and digest(source) == digest(SNAKE) == SNAKE_SHA
    record_property('source_sha256', SNAKE_SHA)
    record_property('head_cells', [first['cells'][0], step['cells'][0], first['cells'][0]])


def test_controller_preserves_breakpoint_then_guest_exit(tmp_path, runtime):
    assert 'dosbox' not in runtime
    directory = tmp_path / 'game'
    directory.mkdir()
    source = directory / 'EXIT.COM'
    source.write_bytes(bytes.fromhex('b8254ccd21'))
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    db = tmp_path / 'exit.fdb'
    with Project.create(db, source, image='com') as project:
        project.analyze()
    options = dict(backend='qemu-dos', dos_boot_image=str(runtime['boot']['image']),
                   dos_mcopy=str(runtime['mcopy']), qemu_firmware=runtime['firmware'],
                   qemu_transport='pipe', qemu_clock='virtual', boot_timeout_ms=30000)
    with ZController.open(db, str(runtime['qemu']), directory, actions, debugger_options=options) as ctl:
        debug = ctl.ctx.d
        owner = debug.vm.process
        assert ctl.handle(op('session-status'))['result']['stop_reason'] == 'startup'
        point = debug.breakpoint(int(debug.registers()['linear_pc'], 16) + 3)['breakpoint_id']
        steps = [op('run', guest_ms=750), op('session-press', key='q')]
        assert ctl.handle(op('capture-action', name='early', steps=steps))['ok']
        interrupted = ctl.handle(op('early'))
        assert not interrupted['ok'] and interrupted['recipe_progress'][0]['active_step'] == 0
        stop, = interrupted['recipe_progress'][0]['completed_steps']
        assert stop['outcome'] == 'breakpoint' and stop['breakpoints'] == [point]
        assert not stop['deadline_reached']
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
        debug.delete_breakpoint(point)
        ended = ctl.handle(op('run', guest_ms=750))
        assert ended['ok'], ended
        assert ended['result']['outcome'] == 'guest_exit'
        assert ended['result']['guest_exit']['code'] == 37
        status = ctl.handle(op('session-status'))['result']
        assert status['state'] == 'exited' and status['machine_state'] == 'stopped'
        assert status['guest_exit']['code'] == 37 and status['stop_reason'] == 'guest_exit'
    assert owner.poll() == 0


@pytest.mark.parametrize('phase', ['before', 'during', 'shift'])
def test_controller_queued_run_stops_between_make_and_release(tmp_path, runtime, phase, record_property):
    assert 'dosbox' not in runtime
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'BANDS.COM'
    source.write_bytes(BANDS)
    actions = tmp_path / 'actions.py'
    actions.write_text('ACTIONS = {}\n')
    db = tmp_path / 'bands.fdb'
    with Project.create(db, source, image='com') as project:
        project.analyze()
    options = dict(backend='qemu-dos', dos_boot_image=str(runtime['boot']['image']),
                   dos_mcopy=str(runtime['mcopy']), qemu_firmware=runtime['firmware'],
                   qemu_transport='pipe', qemu_clock='virtual', boot_timeout_ms=30000)
    with ZController.open(db, str(runtime['qemu']), game, actions, debugger_options=options) as ctl:
        def invoke(verb, **params):
            reply = ctl.handle(op(verb, **params))
            assert reply['ok'], (verb, reply['error'])
            return reply['result']

        debug = ctl.ctx.d
        owner = debug.vm.process
        base = int(debug.registers()['linear_pc'], 16)
        assert invoke('run', guest_ms=250)['outcome'] == 'guest_time'
        assert _read_qemu_image(debug, 5)[2:] == bytes.fromhex('000001')
        # Stop either before a key reaches the BIOS or after its read and before the guest store.
        site = 'b401cd16' if phase == 'before' else 'a20201'
        point = debug.breakpoint(base + BANDS.index(bytes.fromhex(site)))['breakpoint_id']
        modifiers = ['shift'] if phase == 'shift' else []
        holds = {'before': 0, 'during': 1, 'shift': 2}[phase]
        unsent = 2 * (1 + len(modifiers)) - holds
        invoke('work-queue', op='add', id='turn', operation=op('run', guest_ms=750))
        invoke('capture-action', name='play', steps=[
            op('session-press', key='a', modifiers=modifiers),
            op('run-work', id='turn'), op('session-press', key='b')])
        stopped = ctl.handle(op('play'))
        assert not stopped['ok'], stopped
        run = stopped['interrupted_run']
        assert run['outcome'] == 'breakpoint' and run['breakpoints'] == [point]
        assert ctl.ctx._work_queue().snapshot()['tasks']['turn']['status'] == 'failed'
        assert invoke('run-work')['status'] == 'no_ready_work'
        assert _read_qemu_image(debug, 5)[2:] == bytes.fromhex('000001')
        delivery = run['input_delivery']
        assert delivery['requires_resolution'] and delivery['state'] == 'cancelled'
        assert delivery['dispatched_count'] == holds and delivery['undispatched_count'] == unsent
        assert delivery['key'] == 'a' and delivery['guest_consumed'] is None
        status = invoke('session-keyboard')
        assert status['schedule'] == delivery and status['keyboard']['owned_keys'] == holds
        if modifiers:
            assert not ctl.handle(op('session-release', key='a'))['ok']
        assert not ctl.handle(op('session-release', key='b'))['ok']
        assert invoke('session-keyboard')['schedule'] == delivery
        release = invoke('session-release', key='a', modifiers=modifiers)
        assert release['cancelled_edges'] == unsent and release['releases_queued'] == holds
        assert not ctl.handle(op('session-release', key='a', modifiers=modifiers))['ok']
        pending = debug.input_state()['pending']
        assert len(pending) == holds and all(not edge['event']['data']['down'] for edge in pending)
        if modifiers:
            assert [edge['event']['data']['key']['data'] for edge in pending] == ['a', 'shift']
        debug.delete_breakpoint(point)
        finished = invoke('run', guest_ms=250)
        assert finished['outcome'] == 'guest_time'
        if holds:
            assert finished['input_delivery']['delivery'] == 'qmp_accepted'
        expected = {'before': '000001', 'during': '610101', 'shift': '410101'}[phase]
        assert _read_qemu_image(debug, 5)[2:] == bytes.fromhex(expected)
        assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
    assert owner.poll() == 0 and source.read_bytes() == BANDS
    record_property('dispatch_prefix', delivery['dispatched_count'])
    record_property('queued_releases', release['releases_queued'])
