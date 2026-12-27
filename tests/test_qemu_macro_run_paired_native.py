"""Play the same Five Dice game through two public macro routes on each engine."""
from functools import partial
import hashlib
import json

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, prepare_dos_baseline
from test_qemu_dice_idle_process_native import _json_game
from test_qemu_dos_workloads_native import (
    DICE, DICE_SHA, _advance, _base, _dice_state, _exit, _press, _sha, _tree, workload_runtime,
)
from test_qemu_game_cli_native import _end, _server


def _turn(key, budget=750):
    return dict(steps=[dict(op='keyboard.press', key=key, hold_ms=80, gap_ms=80),
                       dict(op='run', guest_ms=budget, timeout_ms=10000)])


def _evidence(result, macro, run, name, *, qemu):
    assert result['ok'] and result['run'] == run and result['name'] == name
    assert result['macro_set'] == macro['id'] and result['macro_sha256'] == macro['sha256']
    assert result['cleanup'] == [] and result['error'] is None
    steps = macro['definition']['macros'][name]['steps']
    assert result['expanded_steps'] == [steps[0], dict(steps[1], stop_on_hook=True)]
    report = result['execution']
    assert report['ok'] and report['completed_steps'] == report['requested_steps'] == 2
    assert [s['op'] for s in report['steps']] == ['keyboard.press', 'run']
    armed, end = (s['result'] for s in report['steps'])
    assert end['outcome'] == 'guest_time' and not end['timed_out']
    assert end['requested_guest_ms'] == 750 and end['guest_elapsed_ms'] >= 750
    for state in (result['input_before'], result['input_after']):
        assert state['available']
        if qemu:
            physical = state['physical']
            assert physical['valid'] and not physical['leases'] and not physical['pending_edges']
        else:
            keyboard = state['keyboard']
            assert not state['host_owned_keys'] and keyboard['pending_events'] == keyboard['owned_keys'] == 0
    if qemu:
        assert armed['state'] == 'armed' and armed['press']['dispatched_count'] == 0
        assert end['deadline_reached'] and end['clock_domain'] == 'QEMU_CLOCK_VIRTUAL'
        delivery = end['input_delivery']
        assert delivery['token'] == armed['token'] and delivery['state'] == 'dispatched'
        assert delivery['guest_consumed'] is None and not delivery['requires_resolution']
        press = delivery['press']
        assert press['key'] == steps[0]['key'] and press['hold_ms'] == press['gap_ms'] == 80
        assert press['dispatched_count'] == 2 and press['undispatched_count'] == 0
        make, release = press['steps']
        assert make['down'] is True and release['down'] is False
        assert release['dispatch_ns'] - make['dispatch_ns'] >= 80_000_000
    else:
        assert armed['accepted'] and armed['delivery'] == 'queued'
        assert result['input_after']['keyboard']['queued_guest_ms'] == 0


def _play(invoke, request, database, run, static, macro, script, *, qemu):
    call = partial(invoke, 'debug-macro', run=run, macro_set=macro['id'], timeout_ms=15000)
    game = _json_game(invoke, run)
    game.static_base = static
    _advance(game, qemu=qemu, milliseconds=300)
    initial = dict(seed=27202, total=0, scores=[0, 0, 0], turn=0, rolls=1, holds=0, dice=[3, 4, 1, 6, 5])
    states = [_dice_state(game, qemu=qemu)]
    assert states[0] == initial
    if qemu:
        # A literal 40 ms interval cannot contain an 80 ms hold. Admission
        # must reject the whole expansion before even arming the first edge.
        before = game.input_state()
        clock = invoke('debug-clock-observe', run=run)['virtual_ns']
        reply = request('debug-macro', project=str(database), run=run, macro_set=macro['id'],
                        name='short', timeout_ms=15000)
        assert not reply['ok']
        assert "Macro timed input must finish before the run's virtual budget expires" in reply['error']['message']
        assert game.input_state() == before
        assert invoke('debug-clock-observe', run=run)['virtual_ns'] == clock
        assert _dice_state(game, qemu=True) == initial

    held = call(name='hold')
    _evidence(held, macro, run, 'hold', qemu=qemu)
    states.append(_dice_state(game, qemu=qemu))
    assert states[-1] == dict(initial, holds=1)
    played = invoke('debug-script', run=run, script_id=script['script_id'], timeout_ms=20000)
    assert played['ok'] and played['script_sha256'] == script['sha256']
    assert played['run'] == run and played['completed_steps'] == played['requested_steps'] == 1
    rolled = played['steps'][0]['result']
    _evidence(rolled, macro, run, 'reroll', qemu=qemu)
    states.append(_dice_state(game, qemu=qemu))
    assert states[-1] == dict(initial, holds=1, rolls=2, seed=37566, dice=[3, 6, 5, 6, 1])

    # Continue with ordinary input. The final scoring key can reach the
    # application exit point before its release. Never send the key twice.
    for key in ('r', 'r', 's', 's'):
        _press(game, key, qemu=qemu)
        states.append(_dice_state(game, qemu=qemu))
    assert [v['total'] for v in states[-4:]] == [0, 0, 25, 37]
    point = game.breakpoint(_base(game, qemu=qemu) + 0x13b)
    stopped = _press(game, 's', qemu=qemu, terminal=True)
    states.append(_dice_state(game, qemu=qemu))
    assert states[-1] == dict(seed=51464, total=37, scores=[25, 12, 0], turn=3,
                              rolls=1, holds=0, dice=[1, 4, 1, 4, 3])
    finished = _exit(game, point, qemu=qemu)
    assert finished['exit_code'] == 0
    recovery = None
    if qemu:
        resolved = finished['terminal_input_recovery']
        observed = resolved['observed']
        assert observed['token'] == stopped['input_delivery']['token']
        assert observed['press']['key'] == 's'
        count = observed['press']['dispatched_count']
        assert count in (1, 2) and len(resolved['releases']) == 2 - count
        assert observed['requires_resolution'] is (resolved['cancelled'] is not None)
        assert not game.input_state()['leases'] and not game.input_state()['pending_edges']
        recovery = dict(state=observed['state'], dispatched=count,
                        cancelled=resolved['cancelled'] is not None, releases=len(resolved['releases']))
    return states, (held, rolled), recovery


def test_paired_five_dice_timed_macro_and_saved_script(tmp_path, workload_runtime, record_property):
    runtime = workload_runtime
    original = DICE.read_bytes()
    assert _sha(DICE) == DICE_SHA and original[0x13b:0x140] == bytes.fromhex('b8004ccd21')
    boot = prepare_dos_baseline(runtime['boot_image'], tmp_path / 'baseline.img', runtime['mcopy'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    definition = dict(format='fdisbull-macro-set-1', name='dice', macros={
        'hold': _turn('1'), 'reroll': _turn('r'), 'short': _turn('r', 40)})
    outcomes = []
    for backend in ('dosbox', 'qemu-dos'):
        qemu = backend == 'qemu-dos'
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        source = game / 'DICE.COM'
        source.write_bytes(original)
        before = _tree(game)
        database = root / 'dice.fdb'
        with Project.create(database, source, image='com') as project:
            project.analyze(max_instructions=4096)
            static = project.regions(1)[0].start
        emulator = runtime['qemu' if qemu else 'dosbox']
        pin = _sha(emulator)
        options = dict(backend=backend, executable=str(emulator), game_dir=str(game))
        if qemu:
            options.update(dos_boot_image=str(boot['image']), dos_startup_batch='FDAUTO.BAT',
                           dos_mcopy=str(runtime['mcopy']), qemu_firmware=str(runtime['firmware']),
                           qemu_clock='virtual', qemu_transport='pipe', boot_timeout_ms=60000)
        retained = []
        with _server(database, root / 'server.log', retained) as (invoke, request):
            macro = invoke('debug-define-macros', definition=definition)
            assert macro['definition'] == definition and macro['binding']['source_sha256'] == DICE_SHA
            doc = dict(format='fdisbull-script-1', steps=[
                dict(op='macro', macro_set=macro['id'], name='reroll', timeout_ms=15000)])
            if qemu:
                doc['backend'] = backend
            script = invoke('debug-save-script', name='reroll.json', script=doc)
            encoded = json.dumps(doc, sort_keys=True, separators=(',', ':')).encode()
            assert script['sha256'] == hashlib.sha256(encoded).hexdigest()
            launch = invoke('debug-launch', **options)
            run = launch['run']
            try:
                mapping = launch['mapping']
                assert mapping['source_sha256'] == DICE_SHA
                actual = mapping['runtime_inputs']['qemu_image']['sha256'] if qemu else mapping['emulator_sha256']
                assert actual == pin
                states, results, recovery = _play(invoke, request, database, run, static, macro, script, qemu=qemu)
            finally:
                _end(invoke, run)

        with Project(database) as reopened:
            assert reopened.debug_macro_info(macro['id'])['definition'] == definition
            rows = reopened.debug_runs()['runs']
            assert len(rows) == 1 and rows[0]['id'] == run and rows[0]['ended'] is not None
            events = reopened.debug_events(run, limit=10000)['events']
            published = [row['evidence'] for row in events if row['operation'] == 'macro']
            assert [row['name'] for row in published] == ['hold', 'reroll']
            for reply, event in zip(results, published, strict=True):
                output = root / (reply['name'] + '.json')
                reopened.debug_export(reply['artifact'], output)
                stored = json.loads(output.read_bytes())
                assert stored == event
                _evidence(stored, macro, run, reply['name'], qemu=qemu)
        assert source.read_bytes() == original and _tree(game) == before
        assert _sha(emulator) == pin
        outcomes.append(states)
        record_property(backend + '_executable_sha256', pin)
        record_property(backend + '_macro_sha256', macro['sha256'])
        record_property(backend + '_script_sha256', script['sha256'])
        record_property(backend + '_states', json.dumps(states, sort_keys=True))
        record_property(backend + '_retained_replies', json.dumps(retained))
        if qemu:
            record_property('short_interval_rejected_before_input', True)
            record_property('terminal_input_recovery', json.dumps(recovery, sort_keys=True))
    assert outcomes[0] == outcomes[1] and _sha(DICE) == DICE_SHA
    assert _sha(boot['image']) == boot['prepared_sha256']
    assert _sha(runtime['boot_image']) == boot['source_sha256'] == runtime['boot_sha256']
    record_property('application_sha256', DICE_SHA)
    record_property('boot_sha256', boot['source_sha256'])
    record_property('prepared_sha256', boot['prepared_sha256'])
