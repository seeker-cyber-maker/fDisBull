"""Observe one paused Snake tick, then compare caller-supplied counter models.

The guest consumes N before either proof route runs. The solver sees only
explicit 16-bit expressions and cannot attest to the guest's implementation.
"""
from hashlib import sha256
import json

from fdisbull import proofs
from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard
from test_qemu_dos_process_native import launch_options
from test_qemu_dos_workloads_native import (
    SNAKE, SNAKE_SHA, _advance, _base, _exit, _press, _read, _snake_state, _tree, workload_runtime,
)
from test_qemu_dosbox_parity_native import _owned_process
from test_qemu_scene_act_native import stored_script


def _counter(candidate):
    tick = {'var': 'tick'}
    zero = {'const': 0, 'width': 16}
    one = {'const': 1, 'width': 16}
    return proofs.guarded_transition_model(
        {'tick': 16}, {'op': 'eq', 'args': [tick, zero]},
        {'op': 'add', 'args': [tick, one]}, {'const': candidate, 'width': 16},
        scope='One manual increment of a paused counter initially at zero',
        source=dict(kind='caller-authored counter model', sha256=SNAKE_SHA, node='TICK_COUNT'))


def _guest(debug, qemu):
    # DGROUP starts at module paragraph 007Ah. TICK_COUNT and KEY_EVENTS
    # are consecutive words at DGROUP:04BEh and 04C0h in SNAKE.MAP.
    state = _snake_state(debug, qemu=qemu)
    raw = _read(debug, 0x7a0 + 0x4be, 4, qemu=qemu)
    assert state['paused'] == 1 and state['game_status'] == 0
    assert int.from_bytes(raw[:2], 'little') == state['tick_count']
    return dict(tick=state['tick_count'], keys=int.from_bytes(raw[2:], 'little'),
                paused=state['paused'], cells=state['cells'])


def _stopped(debug, qemu):
    _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
    if qemu:
        clock = debug.clock_observe()
        assert clock['session']['state'] == 'stopped'
        assert clock['counter']['state'] == 'observed'
        progress = clock['virtual_ns'], clock['counter']['value']
    else:
        assert debug.call('session.status')['state'] == 'stopped'
        progress = debug.call('execution.timing')['guest_ticks']
    return progress, debug.registers(), _guest(debug, qemu)


def _check(record, params, run, version, solver, candidate):
    assert record['version'] == version['id'] and record['version_sha256'] == version['sha256']
    assert record['source_sha256'] == SNAKE_SHA and record['author'] == params['author']
    assert record['evidence'] == [{'run': run}, *params['evidence']]
    assert record['spec'] == params['spec'] == _counter(candidate)
    result = record['result']
    encoded = json.dumps(record['spec'], sort_keys=True, separators=(',', ':')).encode()
    assert result['spec_sha256'] == sha256(encoded).hexdigest()
    assert result['solver'] == solver and 0 < result['timeout_ms'] <= params['timeout_ms']
    assert result['provenance'] == record['spec']['provenance']
    assert result['provenance_status'] == 'caller_asserted_not_independently_verified'
    if candidate == 1:
        assert result['status'] == 'equivalent_under_assumptions' and 'inputs' not in result
    else:
        assert result['status'] == 'counterexample'
        assert result['inputs'] == {'tick': {'width': 16, 'unsigned': 0}}
    return result['spec_sha256'], result['status'], result.get('inputs'), result['semantics']


def _exercise(directory, runtime, options, solver, *, qemu):
    game = directory / 'game'
    game.mkdir(parents=True)
    source = game / 'SNAKE.EXE'
    source.write_bytes(SNAKE.read_bytes())
    original = _tree(game)
    assert digest(source) == SNAKE_SHA
    database = directory / 'snake.fdb'
    with Project.create(database, source, image='mz') as project:
        project.analyze(max_instructions=6000)
        version = project.version()

    workspace = DebugWorkspace()

    def request(method, **params):
        query = dict(method=method, params=dict(project=str(database), **params))
        reply = json.loads(json.dumps(respond(query, debugger=workspace), allow_nan=False))
        assert reply['ok'], reply.get('error')
        return reply['result']

    try:
        executable = runtime['qemu' if qemu else 'dosbox']
        run = request('debug-launch', executable=str(executable), game_dir=str(game), **options)['run']
        debug = workspace.sessions[run]
        owner = _owned_process(debug, qemu=qemu)
        if qemu:
            assert debug.capabilities['bounded_model_proofs'] is True
        _advance(debug, qemu=qemu, milliseconds=300)
        before = _guest(debug, qemu)
        assert before == dict(tick=0, keys=0, paused=1, cells=[308, 307, 306])
        _press(debug, 'n', qemu=qemu)
        frozen = _stopped(debug, qemu)
        after = frozen[2]
        assert after == dict(tick=1, keys=1, paused=1, cells=[309, 308, 307])

        # Keep the observation unchanged even for the deliberately wrong
        # prediction. Only the right-hand side of the model differs.
        facts = [dict(kind='observed-paused-Snake', key='n', before=before, after=after)]
        candidates = (after['tick'], before['tick'])
        cases = [dict(spec=_counter(n), author='Snake counter comparison',
                      evidence=facts, timeout_ms=5000) for n in candidates]
        direct = []
        for case in cases:
            direct.append(request('debug-proof-check', run=run, **case))
            assert _stopped(debug, qemu) == frozen

        declaration = dict(format='fdisbull-script-1',
                           steps=[dict(op='proof-check', **case) for case in cases])
        if qemu:
            declaration['backend'] = 'qemu-dos'
        saved = request('debug-save-script', name='paused-counter.json', script=declaration)
        report = request('debug-script', run=run, script_id=saved['script_id'], timeout_ms=15000)
        assert report['ok'] and report['run'] == run and report['completed_steps'] == 2
        assert report['script_sha256'] == saved['sha256'] and saved['version'] == version['id']
        assert _stopped(debug, qemu) == frozen
        scripted = [step['result'] for step in report['steps']]
        records = direct + scripted
        assert len({item['id'] for item in records}) == 4
        results = [_check(row, case, run, version, solver, candidate)
                   for row, case, candidate in zip(records, cases * 2, candidates * 2, strict=True)]
        assert results[:2] == results[2:]
        point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
        _press(debug, 'escape', qemu=qemu, terminal=True)
        end = _exit(debug, point, qemu=qemu)
        assert end['exit_code'] == 0
        closed = request('debug-stop', run=run)
        assert closed['closed'] and closed['process_reaped']
    finally:
        workspace.close()
    assert owner.poll() == 0
    assert _tree(game) == original and digest(SNAKE) == SNAKE_SHA
    with Project(database) as reopened:
        history = reopened.debug_runs()['runs']
        assert len(history) == 1 and history[0]['id'] == run and history[0]['ended']
        assert history[0]['version'] == version['id']
        assert history[0]['metadata']['source_sha256'] == SNAKE_SHA
        assert reopened.proofs(version=version['id'])['proofs'] == records
        artifacts = reopened.debug_artifacts(run=run, version=version['id'])['artifacts']
        assert {report['script_artifact'], report['artifact']} <= {item['id'] for item in artifacts}
        events = reopened.debug_events(run, limit=1000)['events']
        assert len(events) < 1000
        observed = [event['evidence'] for event in events if event['operation'] == 'proof-check']
        assert observed == [dict(id=item['id'], status=item['result']['status']) for item in records]
        stored_script(reopened, saved, declaration, report)
    return facts, results


def test_paired_paused_snake_tick_public_and_saved_model_checks(tmp_path, workload_runtime, record_property):
    z3 = proofs._load_z3()
    assert z3 is not None, 'The paired host model check requires the optional z3-solver'
    solver = 'Z3 ' + z3.get_version_string()
    runtime = workload_runtime
    disk = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'baseline.img', runtime['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    options = launch_options(runtime, disk, qemu_clock='virtual', boot_timeout_ms=60000)
    legacy = _exercise(tmp_path / 'dosbox', runtime, dict(backend='dosbox'), solver, qemu=False)
    native = _exercise(tmp_path / 'qemu', runtime, options, solver, qemu=True)
    assert native == legacy
    assert digest(runtime['boot_image']) == runtime['boot_sha256']
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('solver', solver)
    record_property('source_sha256', SNAKE_SHA)
    record_property('dosbox_sha256', digest(runtime['dosbox']))
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('prepared_boot_sha256', disk['prepared_sha256'])
    record_property('guest_observation', json.dumps(native[0], sort_keys=True))
    record_property('host_models', json.dumps(native[1][:2], sort_keys=True))
