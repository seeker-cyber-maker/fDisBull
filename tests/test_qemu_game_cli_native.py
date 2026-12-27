"""Two real fDisBull JSON-lines servers, one original ATTT game and one full restore."""
from contextlib import contextmanager
import base64
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time

import pytest

import fdisbull
from fdisbull.project import Project
from support.qemu_child_python import child_pythonpath
from test_qemu_dos_game_parity_native import _number, qemu_game_runtime


def _retained_reply(request, original):
    """Fetch one large reply by ID. Never resubmit the original operation."""
    marker = original['result']
    assert marker['status'] == 'artifact_required' and marker['retry_safe'] is False
    assert marker['execution']['returned'] and marker['execution']['ok']
    ref = marker['artifact']
    assert ref['id'] == 'out-' + ref['sha256'] and 0 < ref['bytes'] <= 16 * 1024 * 1024
    raw = bytearray()
    while len(raw) < ref['bytes']:
        page = request('output-read', artifact=ref['id'], offset=len(raw), length=8192)
        assert page['ok'], page.get('error')
        data = page['result']
        assert all(data[k] == ref[k] for k in ('id', 'bytes', 'sha256'))
        assert data['offset'] == len(raw) and data['range_complete']
        part = base64.b64decode(data['data_base64'], validate=True)
        assert 0 < len(part) <= 8192
        raw.extend(part)
        assert data['next_offset'] == len(raw) and data['eof'] is (len(raw) == ref['bytes'])
    assert len(raw) == ref['bytes'] and hashlib.sha256(raw).hexdigest() == ref['sha256']
    recovered = json.loads(raw)
    assert recovered['id'] == original['id'] and recovered['ok'] == original['ok']
    return recovered['result']


@contextmanager
def _server(database, error_log, retained):
    """Run the imported distribution away from the checkout and require clean EOF."""
    package = Path(fdisbull.__file__).resolve().parent
    env = {k: v for k, v in os.environ.items() if not (k.startswith('FDISBULL_') and 'DOSBOX' in k)}
    env.update(FDISBULL_MAX_OUTPUT_BYTES='32768',
               FDISBULL_OUTPUT_ARTIFACT_DIR=str(database.parent / 'replies'))
    command = [sys.executable, '-B']
    if sys.flags.isolated:
        command.append('-I')
        env.pop('PYTHONPATH', None)
    else:
        env['PYTHONPATH'] = child_pythonpath()
    command.extend(['-m', 'fdisbull', 'serve'])
    with error_log.open('wb') as log, subprocess.Popen(command, cwd=database.parent,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, env=env) as process:
        sequence = 0

        def request(method, **params):
            nonlocal sequence
            sequence += 1
            payload = dict(id=sequence, method=method, params=params)
            process.stdin.write(json.dumps(payload).encode() + b'\n')
            process.stdin.flush()
            end = time.monotonic() + 90
            reply = bytearray()
            while not reply.endswith(b'\n'):
                remaining = end - time.monotonic()
                assert remaining > 0 and select.select([process.stdout], [], [], remaining)[0], method
                block = os.read(process.stdout.fileno(), 65536)
                assert block, (method, process.poll())
                reply.extend(block)
                assert len(reply) <= 16 * 1024 * 1024, method
            response = json.loads(reply)
            assert response['id'] == sequence
            return response

        def invoke(method, **params):
            if method != 'capabilities':
                params['project'] = str(database)
            result = request(method, **params)
            assert result['ok'], (method, result.get('error'))
            value = result['result']
            if isinstance(value, dict) and value.get('format') == 'fdisbull-output-ref-1':
                value = _retained_reply(request, result)
                retained.append(method)
            return value

        try:
            assert Path(invoke('capabilities')['package']['imported_from']).resolve() == package
            yield invoke, request
        finally:
            process.stdin.close()
            try:
                assert process.wait(timeout=60) == 0
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
                raise


def _board(invoke, run):
    process = invoke('debug-dos-process', run=run)
    assert process['state'] == 'active'
    base = _number(process['source_mapping']['runtime_base'])
    raw = bytes.fromhex(invoke('debug-memory', run=run, address=hex(base),
                               length=22, space='physical')['hex'])
    return dict(board=raw[3:12].decode('ascii'), player=raw[16], winner=raw[17],
                starts=raw[18], wins=list(raw[19:21]), turns=raw[21])


def _advance(invoke, run, key=None):
    if key is not None:
        invoke('debug-keyboard-press', run=run, key=key, hold_ms=80, gap_ms=80)
    result = invoke('debug-clock-advance', run=run, delta_ns=750_000_000, timeout_ms=10000)
    assert result['clock_budget']['deadline_reached']
    if key is not None:
        assert result['input_delivery']['state'] == 'dispatched'
    return _board(invoke, run)


def _end(invoke, run):
    result = invoke('debug-stop', run=run)
    assert result['closed'] and result['process_reaped']


def test_json_server_cold_game_restore_and_normal_exit(tmp_path, qemu_game_runtime, record_property):
    runtime = qemu_game_runtime
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Cold JSON server game requires FDISBULL_QEMU_IMG')
        pytest.skip('Select FDISBULL_QEMU_IMG for the installed server check')
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'ATTT.COM'
    source.write_bytes(runtime['source_bytes'])
    database = tmp_path / 'game.fdb'
    with Project.create(database, source, image='com') as project:
        project.analyze(max_instructions=4096)
    options = dict(backend='qemu-dos', executable=str(runtime['qemu']), game_dir=str(game),
                   dos_boot_image=str(runtime['boot']['image']), dos_startup_batch='FDAUTO.BAT',
                   dos_mcopy=str(runtime['mcopy']), qemu_clock='virtual', qemu_checkpoint_tool=tool,
                   qemu_transport='pipe', qemu_firmware=os.environ.get('FDISBULL_QEMU_DOS_FIRMWARE'),
                   boot_timeout_ms=30000)
    retained = []
    with _server(database, tmp_path / 'first.log', retained) as (invoke, _):
        run = invoke('debug-launch', **options)['run']
        assert _advance(invoke, run)['board'] == ' ' * 9
        for key, board in [('q', 'x        '), ('4', 'x  o     '), ('w', 'xx o     '), ('5', 'xx oo    ')]:
            state = _advance(invoke, run, key)
            assert state['board'] == board
        assert state == dict(board='xx oo    ', player=1, winner=0, starts=1, wins=[0, 0], turns=4)
        saved = invoke('debug-save-anchor-stone', run=run, name='game-at-four.qcow2')
        _end(invoke, run)
    with _server(database, tmp_path / 'second.log', retained) as (invoke, request):
        old = request('debug-status', project=str(database), run=run)
        assert not old['ok'] and 'Live run not owned' in old['error']['message']
        state_info = invoke('debug-state-info', artifact=saved['artifact'])
        assert state_info['sha256'] == saved['sha256']
        current = invoke('debug-launch', **options)['run']
        assert current != run
        loaded = invoke('debug-load-anchor-stone', run=current, artifact=saved['artifact'])
        assert loaded['source_binding_restored'] and loaded['artifact'] == saved['artifact']
        assert _board(invoke, current) == state
        won = _advance(invoke, current, 'e')
        assert won == dict(board='xxxoo    ', player=1, winner=1, starts=1, wins=[1, 0], turns=5)
        reset = _advance(invoke, current, 'space')
        assert reset == dict(board=' ' * 9, player=2, winner=0, starts=2, wins=[1, 0], turns=0)
        invoke('debug-keyboard-press', run=current, key='escape', hold_ms=80, gap_ms=80)
        exit_result = invoke('debug-run', run=current, timeout_ms=10000)
        assert exit_result['outcome'] == 'guest_exit' and exit_result['process']['termination']['code'] == 0
        _end(invoke, current)
        history = invoke('debug-runs')
        assert history['live_state_verified'] is False
        runs = history['runs']
        assert {r['id'] for r in runs} == {run, current}
        assert all(r['ended'] and r['metadata']['source_sha256'] == runtime['source_sha256'] for r in runs)
    assert source.read_bytes() == runtime['source_bytes']
    assert hashlib.sha256(runtime['boot_image'].read_bytes()).hexdigest() == runtime['boot_sha256']
    assert retained.count('debug-runs') == 1
    record_property('json_retained_replies', retained)
    record_property('source_sha256', runtime['source_sha256'])
    record_property('json_checkpoint_sha256', saved['sha256'])
    record_property('json_checkpoint_turn', state['turns'])
    record_property('json_winning_turn', won['turns'])
    record_property('json_runs_ended', len(runs))
    record_property('game_exit_code', exit_result['process']['termination']['code'])
