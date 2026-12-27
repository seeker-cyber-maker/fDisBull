"""Observe guest steps and key release on a paused, unmodified Snake game."""
import json
import struct

from fdisbull.cli import public_addresses, respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.output_limits import OutputPolicy, output_policy_context
from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from test_dos_fallback_rehearsal_native import _idle_keyboard
from test_qemu_dos_process_native import launch_options
from test_qemu_dos_workloads_native import (
    SNAKE, SNAKE_SHA, _advance, _base, _exit, _press, _read,
    _snake_queue, _snake_state, _tree, workload_runtime,
)
from test_qemu_dosbox_parity_native import _owned_process
from test_qemu_game_cli_native import _retained_reply
from test_qemu_scene_act_native import artifact, stored_script


def _controls(project):
    return project.debug_define_macros(dict(format='fdisbull-macro-set-1', name='manual-step', macros={
        'begin': dict(steps=[dict(op='keyboard.key-down', key='n', **{'as': 'down'})],
                      outputs={'held': '$down.lease'}),
        'release': dict(parameters={'key': {'type': 'input-lease'}},
                        steps=[dict(op='keyboard.key-up', lease='$args.key')])}))['id']


def _route(controls, target):
    # PAUSED through FRAME_COUNT, including TICK_COUNT and KEY_EVENTS.
    fields = {field: dict(runtime_memory=dict(binding='paused-board', offset=offset, type='u16'))
              for field, offset in (('paused', 0), ('ticks', 8), ('keys', 10), ('draws', 14))}
    return dict(macro_set=controls, start=dict(name='begin'),
                stop=dict(name='release', args={'key': '$start.outputs.held'}),
                observations=fields, until=dict(field='ticks', op='eq', value=target),
                progress=dict(fields=['ticks'], frames=2, frame_field='draws'),
                settle=dict(field='paused', op='eq', value=1),
                guest_ms=500, cleanup_guest_ms=300, slice_ms=25, max_polls=40, timeout_ms=10000)


def _assert_still(debug, qemu, step):
    state = _snake_state(debug, qemu=qemu)
    assert state['paused'] == 1 and state['tick_count'] == step and state['turn_queued'] == 0
    assert state['cells'] == [308 + step, 307 + step, 306 + step]
    keys, _, draws = struct.unpack('<3H', _read(debug, 0x7a0 + 0x4c0, 6, qemu=qemu))
    assert keys == step and draws == step + 1
    assert _snake_queue(debug, qemu=qemu)[2] is None
    _idle_keyboard(debug, 'qemu-dos' if qemu else 'dosbox')
    return dict(keys=keys, draws=draws, cells=state['cells'], tick=state['tick_count'])


def _exercise(root, runtime, boot, *, qemu):
    backend = 'qemu-dos' if qemu else 'dosbox'
    directory = root / backend
    directory.mkdir()
    source = directory / 'SNAKE.EXE'
    source.write_bytes(SNAKE.read_bytes())
    original = _tree(directory)
    database = root / (backend + '.fdb')
    with Project.create(database, source, image='mz') as project:
        project.analyze(max_instructions=6000)
        controls = _controls(project)

    workspace = DebugWorkspace()
    policy = OutputPolicy(artifact_dir=root / (backend + '-outputs'))

    def request(method, **params):
        payload = dict(method=method, id=method, params=params)
        with output_policy_context(policy):
            return json.loads(json.dumps(respond(payload, debugger=workspace), allow_nan=False))

    def call(method, **params):
        reply = request(method, project=str(database), **params)
        assert reply['ok'], reply.get('error', {}).get('message')
        value = reply['result']
        if value.get('format') == 'fdisbull-output-ref-1':
            return _retained_reply(request, reply)
        return value

    try:
        options = (launch_options(runtime, boot, qemu_clock='virtual', boot_timeout_ms=60000)
                   if qemu else dict(backend=backend))
        executable = runtime['qemu' if qemu else 'dosbox']
        run = call('debug-launch', executable=str(executable), game_dir=str(directory), **options)['run']
        debug = workspace.sessions[run]
        owner = _owned_process(debug, qemu=qemu)
        _advance(debug, qemu=qemu, milliseconds=300)
        observations = [_assert_still(debug, qemu, 0)]
        # A two-byte invariant paused word guards a changing, ordinary region.
        base = _base(debug, qemu=True) if qemu else debug.runtime_base
        binding = call('debug-bind-runtime-memory', run=run, name='paused-board',
                       address=base + 0x7a0 + 0x4b6, space='linear', length=16, expected_hex='0100',
                       provenance=dict(source_sha256=SNAKE_SHA, layout='SNAKE.MAP DGROUP:04B6'))
        assert binding['identity']['run'] == run
        declaration = dict(format='fdisbull-script-1', steps=[dict(op='move', **_route(controls, 2))])
        if qemu:
            declaration['backend'] = backend
        saved = call('debug-save-script', name='second-step.json', script=declaration)
        returned = []
        for step in (1, 2):
            if step == 1:
                result = call('debug-move', run=run, **_route(controls, step))
            else:
                script = call('debug-script', run=run, script_id=saved['script_id'], timeout_ms=15000)
                assert script['ok'] and script['completed_steps'] == 1
                result = script['steps'][0]['result']
            assert result['outcome'] == 'arrived' and result['ok'] and result['complete']
            assert result['cleanup']['attempted'] and result['cleanup']['settled']
            returned.append(result)
            for macro, op in ((result['start_result'], 'keyboard.key-down'),
                              (result['cleanup']['macro'], 'keyboard.key-up')):
                assert macro['ok'] and [s['op'] for s in macro['expanded_steps']] == [op]
            # A reported arrival may precede the end of the draw. Confirm
            # the final state after another input-free interval.
            _advance(debug, qemu=qemu, milliseconds=250)
            observations.append(_assert_still(debug, qemu, step))
        point = debug.breakpoint(_base(debug, qemu=qemu) + 0xcd)
        _press(debug, 'escape', qemu=qemu, terminal=True)
        assert _exit(debug, point, qemu=qemu)['exit_code'] == 0
        assert call('debug-stop', run=run)['process_reaped']
    finally:
        workspace.close()

    assert owner.poll() == 0 and _tree(directory) == original and digest(source) == SNAKE_SHA
    with Project(database) as reopened:
        # Stored events retain integer addresses. Compare the complete wire
        # projection, then verify the declarations and unprojected payloads.
        raw = json.loads(artifact(reopened, script['artifact'])['data'])
        assert public_addresses(raw) == {k: v for k, v in script.items() if k != 'artifact'}
        stored_script(reopened, saved, declaration, dict(raw, artifact=script['artifact']))
        events = reopened.debug_events(run, limit=10000)['events']
        moves = [r['evidence'] for r in events if r['operation'] == 'movement']
        assert len(moves) == 2
        for event, observed in zip(moves, returned, strict=True):
            record = artifact(reopened, observed['artifact'])
            assert record['kind'] == 'movement-result' and json.loads(record['data']) == event
            assert public_addresses(event) == {k: v for k, v in observed.items() if k != 'artifact'}
        assert reopened.debug_runs()['runs'][0]['ended'] is not None
    return observations


def test_paired_snake_steps_release_before_the_next_movement(tmp_path, workload_runtime, record_property):
    runtime = workload_runtime
    assert digest(SNAKE) == SNAKE_SHA
    boot = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'step.img', runtime['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    reference = _exercise(tmp_path, runtime, boot, qemu=False)
    native = _exercise(tmp_path, runtime, boot, qemu=True)
    assert native == reference
    assert digest(SNAKE) == SNAKE_SHA
    assert digest(boot['image']) == boot['prepared_sha256']
    assert digest(runtime['boot_image']) == runtime['boot_sha256'] == boot['source_sha256']
    record_property('source_sha256', SNAKE_SHA)
    record_property('qemu_sha256', digest(runtime['qemu']))
    record_property('dosbox_sha256', digest(runtime['dosbox']))
    record_property('prepared_boot_sha256', boot['prepared_sha256'])
    record_property('paused_steps', json.dumps(native, sort_keys=True))
