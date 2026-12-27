"""Resume Five Dice's interrupted FreeDOS console read in a fresh JSON-lines server."""
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import sys
from types import SimpleNamespace

import pytest

from fdisbull.freedos_runtime import LOCK
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from support.native_cold_process import run_owned_cold, terminate_as_exception
from support.qemu_child_python import child_pythonpath, package_files
from test_qemu_dos_process_native import launch_options
from test_qemu_dos_workloads_native import DICE, DICE_SHA, _tree, _workload_inputs
from test_qemu_five_dice_idle_native import _call_site, _check_wait, _finish, _play_to_save, _vector
from test_qemu_game_cli_native import _server
from test_qemu_independent_games_native import _check_cold_binding


def _identity():
    files = package_files()
    app = Path(files['fdisbull']).parent
    core = Path(files['fdisbull_core']).parent
    return dict(python=str(Path(sys.executable).resolve()), packages=files,
                code={p.name: digest(p) for p in (
                    Path(__file__), app/'cli.py', app/'debugger.py', app/'qemu_dos_process.py',
                    app/'qemu_dos_checkpoint.py', core/'pipe_rpc.py')})


def _json_game(invoke, run):
    """Route the existing idle/score oracles through public JSON requests only."""
    def call(method, **params):
        return invoke('debug-' + method, run=run, **params)

    def has_schedule():
        # A new receiver has no live lease, pending edge or earlier delivery.
        state = call('input-state')
        assert state['valid']
        return state['schedule'] is not None

    return SimpleNamespace(
        registers=partial(call, 'registers'), dos_process_info=partial(call, 'dos-process'),
        memory=lambda address, **kw: call('memory', address=hex(address), **kw),
        keyboard_state=partial(call, 'keyboard-state'), input_state=partial(call, 'input-state'),
        _input_schedule_bound=has_schedule,
        keyboard_press=lambda key, **kw: call('keyboard-press', key=key, **kw),
        keyboard_key_up=lambda lease: call('keyboard-up', lease=lease),
        clock_advance=lambda delta_ns, **kw: call('clock-advance', delta_ns=delta_ns, **kw),
        breakpoint=lambda address: call('breakpoint', address=hex(address)),
        delete_breakpoint=lambda key: call('delete-breakpoint', breakpoint_id=key),
        input_schedule_observe=partial(call, 'input-schedule-observe'),
        input_cancel_pending=partial(call, 'input-cancel-pending'), run=partial(call, 'run'))


def _play(database, launch, *, capture):
    """Compare the same idle stop with and without taking a checkpoint."""
    source = Path(launch['game_dir']) / DICE.name
    assert digest(source) == DICE_SHA
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=6000)
        with project.debugger(**launch) as debug:
            owner = debug.vm.process
            assert os.getpgid(owner.pid) == os.getpgrp()
            assert debug.metadata['runtime_inputs']['qemu_image']['sha256'] == digest(Path(launch['executable']))
            saved = _play_to_save(debug, False, qemu=True)
            caller, vector = _call_site(debug), _vector(debug)
            point = debug.breakpoint(vector[0] * 16 + vector[1])
            assert point['guest_code_modified'] is False
            stopped = debug.clock_advance(750_000_000, timeout_ms=10000)
            assert stopped['outcome'] == 'breakpoint'
            assert point['breakpoint_id'] in stopped['session']['stop_reason']['breakpoint_ids']
            assert debug.delete_breakpoint(point['breakpoint_id'])['deleted'] is True
            idle = _check_wait(debug, caller, vector, saved)
            result = dict(first=debug.run_id, origin=debug.session_id, caller=caller,
                          vector=vector, saved=saved, idle=idle)
            if capture:
                state = debug.save_state(name='int28.qcow2')
                assert state['metadata']['format'] == 'fdisbull-qemu-dos-process-qcow2-v2'
                result['checkpoint'] = dict(artifact=state['artifact'], sha256=state['sha256'],
                                          metadata=dict(origin_run=state['metadata']['origin_run']))
            result['future'] = _finish(debug)
    assert owner.poll() == 0
    return result


def _receive(database, control, invoke, request):
    first = control['first']
    old = request('debug-status', project=str(database), run=first)
    assert not old['ok'] and 'Live run not owned' in old['error']['message']
    checkpoint = control['checkpoint']
    info = invoke('debug-state-info', artifact=checkpoint['artifact'])
    assert info['sha256'] == checkpoint['sha256'] and info['metadata']['origin_run'] == first
    options = control['launch']
    assert options['backend'] == 'qemu-dos' and digest(Path(options['executable'])) == control['emulator']
    assert digest(Path(options['dos_boot_image'])) == control['baseline']
    launch = invoke('debug-launch', **options)
    second = launch['run']
    assert second != first
    loaded = invoke('debug-load-state', run=second, artifact=checkpoint['artifact'])
    _check_cold_binding(loaded, checkpoint, first, snake=False)
    current = invoke('debug-status', run=second)
    owners = [control['origin'], launch['session_id'], current['session_id']]
    assert len(set(owners)) == 3 and current['state'] == 'stopped'
    assert current['run'] == second
    for status in (launch, current):
        assert status['mapping']['backend'] == 'qemu-dos'
        assert status['mapping']['runtime_inputs']['qemu_image']['sha256'] == control['emulator']
    binding = current['mapping']['checkpoint_restore']
    assert binding['origin_run'] == first and binding['sha256'] == checkpoint['sha256']
    assert binding['launch_template_inputs']['qemu_image']['sha256'] == control['emulator']
    game = _json_game(invoke, second)
    idle = _check_wait(game, tuple(control['caller']), tuple(control['vector']), control['saved'])
    assert idle == control['idle']
    # No expected continuation is sent to this interpreter.
    future = _finish(game)
    stop = invoke('debug-stop', run=second)
    assert stop['closed'] and stop['process_reaped']
    return dict(second=second, sessions=owners, idle=idle, future=future, closed=stop['closed'],
                process_reaped=stop['process_reaped'])


def _worker(role, expected):
    signal.signal(signal.SIGTERM, terminate_as_exception)
    assert os.getpid() == os.getsid(0) == os.getpgrp() and __debug__
    assert not any('DOSBOX' in key for key in os.environ)
    raw = Path(role + '-control.json').read_bytes()
    assert sha256(raw).hexdigest() == expected
    control = json.loads(raw)
    assert control['role'] == role and control['parent'] == os.getppid() != os.getpid()
    assert control['identity'] == _identity()
    root = Path.cwd()
    database = root / 'idle.fdb'
    retained = []
    result = {}
    if role == 'producer':
        if not control['identity_only']:
            launch = control['launch']
            assert launch['backend'] == 'qemu-dos'
            assert digest(Path(launch['executable'])) == control['emulator']
            assert digest(Path(launch['dos_boot_image'])) == control['baseline']
            result = _play(database, launch, capture=True)
    else:
        # This helper checks the imported fDisBull path and enforces clean server EOF.
        with _server(database, root/'server.log', retained) as (invoke, request):
            if not control['identity_only']:
                result = _receive(database, control, invoke, request)
    assert _identity() == control['identity']
    reply = Path(role + '-result.json')
    with reply.open('x') as stream:
        json.dump(dict(pid=os.getpid(), identity=_identity(), control=expected, retained=retained,
                       result=result), stream, sort_keys=True)
    print(digest(reply), flush=True)


def _transfer(root, role, payload=None):
    control = dict(parent=os.getpid(), role=role, identity=_identity(), identity_only=payload is None,
                   **(payload or {}))
    raw = json.dumps(control, sort_keys=True).encode()
    file = root / (role + '-control.json')
    with file.open('xb') as stream:
        stream.write(raw)
    expected = sha256(raw).hexdigest()
    env = {k: v for k, v in os.environ.items() if k in (
        'PATH', 'HOME', 'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'TMPDIR', 'FDISBULL_TARGET_STORE')}
    sites = [p for p in sys.path if p and Path(p).name in ('site-packages', 'dist-packages')]
    env.update(PYTHONPATH=child_pythonpath(Path(__file__).resolve().parent, *sites),
               PYTHONNOUSERSITE='1', PYTHONDONTWRITEBYTECODE='1', PYTHONSAFEPATH='1')
    command = [sys.executable, '-B', '-P', str(Path(__file__).resolve()), role, expected]
    receipt_path = root / (role + '-owner.json')
    completed, receipt = run_owned_cold(command, cwd=root, env=env, log_path=root/(role + '.log'),
                                        receipt_path=receipt_path, timeout=120)
    assert receipt['passed'] and completed.returncode == 0, completed.stdout[-2000:]
    assert receipt == json.loads(receipt_path.read_bytes())
    assert receipt['leader_reaped'] and receipt['group_gone'] and not receipt['cleanup_error']
    result_path = root / (role + '-result.json')
    assert completed.stdout.splitlines()[-1] == digest(result_path) and digest(file) == expected
    reply = json.loads(result_path.read_bytes())
    assert reply['control'] == expected and reply['identity'] == control['identity'] == _identity()
    assert reply['pid'] == receipt['pid'] == receipt['pgid'] != os.getpid()
    return reply


def _history(database, ids, checkpoint=None):
    with Project(database) as project:
        runs = project.debug_runs()['runs']
        assert len(runs) == len(ids) and {row['id'] for row in runs} == set(ids)
        assert all(row['state'] == 'exited' and row['ended'] and row['metadata']['backend'] == 'qemu-dos'
                   and row['metadata']['source_sha256'] == DICE_SHA for row in runs)
        if checkpoint is not None:
            info = project.debug_state_info(checkpoint['artifact'])
            assert info['sha256'] == checkpoint['sha256'] and info['metadata']['origin_run'] == ids[0]


def test_five_dice_idle_reopens_in_fresh_json_server(tmp_path, pytestconfig, record_property):
    if not pytestconfig.getoption('--require-qemu-games', default=False):
        pytest.skip('Select independent original-game acceptance with --require-qemu-games')
    assert pytestconfig.pluginmanager.hasplugin('qemu-games')
    runtime = _workload_inputs(paired=False)
    assert 'dosbox' not in runtime and runtime['boot_sha256'] == LOCK['boot']
    assert digest(DICE) == DICE_SHA
    tool = Path(os.environ['FDISBULL_QEMU_IMG']).expanduser().resolve(strict=True)
    assert tool.is_file() and os.access(tool, os.X_OK)
    directory = tmp_path / 'game'
    directory.mkdir()
    source = directory / DICE.name
    source.write_bytes(DICE.read_bytes())
    before = _tree(directory)
    disk = prepare_dos_baseline(runtime['boot_image'], tmp_path/'boot.img', runtime['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    launch = launch_options(runtime, disk, game_dir=str(directory), executable=str(runtime['qemu']),
                            qemu_firmware=str(runtime['firmware']), qemu_clock='virtual',
                            qemu_checkpoint_tool=str(tool), boot_timeout_ms=30000)
    # NativeGames accounts for this independent no-save control only. Each
    # transfer interpreter has its own checked process-group cleanup receipt.
    baseline = _play(tmp_path/'control.fdb', launch, capture=False)
    _history(tmp_path/'control.fdb', [baseline['first']])
    assert _tree(directory) == before
    inputs = dict(launch=launch, emulator=digest(runtime['qemu']), baseline=disk['prepared_sha256'])
    producer = _transfer(tmp_path, 'producer', inputs)
    produced = producer['result']
    assert produced['saved'] == baseline['saved'] and produced['future'] == baseline['future']
    database = tmp_path/'idle.fdb'
    _history(database, [produced['first']], produced['checkpoint'])
    assert _tree(directory) == before

    # Neither the live owner nor the expected continuation crosses this boundary.
    handoff = {k: v for k, v in produced.items() if k != 'future'}
    receiver = _transfer(tmp_path, 'receiver', dict(inputs, **handoff))
    result = receiver['result']
    assert receiver['pid'] != producer['pid']
    assert result['idle'] == produced['idle'] and result['future'] == baseline['future']
    assert result['closed'] and result['process_reaped']
    assert len({baseline['origin'], *result['sessions']}) == 4
    assert len({baseline['first'], produced['first'], result['second']}) == 3
    _history(database, [produced['first'], result['second']], produced['checkpoint'])
    assert digest(DICE) == digest(source) == DICE_SHA and _tree(directory) == before
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    assert digest(runtime['qemu']) == inputs['emulator']
    record_property('source_sha256', DICE_SHA)
    record_property('int28_frames_sha256', result['idle']['interrupt_frames_sha256'])
    record_property('qemu_state_sha256', produced['checkpoint']['sha256'])
    record_property('restored_score', result['future']['state']['total'])
    record_property('continued_screen_sha256', result['future']['screen_sha256'])
    record_property('retained_json_replies', receiver['retained'])
    record_property('transfer_runs_ended', 2)
    record_property('transfer_sessions', len(result['sessions']))
    record_property('game_exit_code', 0)
    for role in ('producer', 'receiver'):
        record_property(role + '_owner_sha256', digest(tmp_path/(role + '-owner.json')))


if __name__ == '__main__':
    assert len(sys.argv) == 3 and sys.argv[1] in ('producer', 'receiver')
    _worker(sys.argv[1], sys.argv[2])
