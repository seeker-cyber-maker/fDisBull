"""One physical key reaches ATTT's DOS read return before its scheduled release."""
from functools import wraps
import json

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_game_parity_native import _ATTT, _ATTT_SHA256, _launch_qemu, _round_state, game_runtime
from test_qemu_dos_workloads_native import _advance, _tree
from test_qemu_dosbox_parity_native import _ip, _owned_process, _word
from test_qemu_scene_act_native import artifact, stored_script
from test_qemu_timing_native import native_executions


# ATTT calls DOS AH=0Ch, AL=08h to flush and read a character. Stop at
# the return instruction, before the game applies the selected square.
_READ = bytes.fromhex('b80c08cd21')
_RETURN = 0x623 + len(_READ)
_HOLD = 1000
_BUDGET = 1500


def _watch(debug, qemu, patch):
    """Observe the actual requests and take passive readings before script cleanup."""
    commands, stops = [], []
    executions = native_executions(debug, patch) if qemu else None
    channel = debug.vm.qmp if qemu else debug.rpc
    call = channel.call

    @wraps(call)
    def observe_call(method, *args, **kwargs):
        commands.append(method)
        return call(method, *args, **kwargs)

    patch.setattr(channel, 'call', observe_call)
    run = debug.run

    @wraps(run)
    def observe_run(*args, **kwargs):
        result = run(*args, **kwargs)
        if result['outcome'] == 'breakpoint':
            regs = debug.registers()
            stops.append(dict(cs=_word(regs, 'cs'), ip=_ip(regs),
                              char=_word(regs, 'ax', 'eax', 'rax') & 0xff,
                              game=_round_state(debug, qemu=qemu),
                              queue=debug.input_state() if qemu else debug.keyboard_state()['keyboard']))
        return result

    patch.setattr(debug, 'run', observe_run)
    return commands, executions, stops


def _interrupted(report, macro, run, point, *, qemu):
    assert report['run'] == run and not report['ok']
    assert report['requested_steps'] == 2 and report['completed_steps'] == 0
    assert report['error']['index'] == 0 and report['error']['op'] == 'macro'
    assert report['error']['message'] == 'Semantic input did not complete'
    outer, = report['steps']
    assert outer['op'] == 'macro' and not outer['ok']
    result = outer['result']
    assert result['run'] == run and not result['ok'] and result['name'] == 'square'
    assert result['macro_set'] == macro['id'] and result['macro_sha256'] == macro['sha256']
    inner = result['execution']
    assert not inner['ok'] and inner['completed_steps'] == 1 and inner['requested_steps'] == 4
    assert inner['error']['index'] == 1 and inner['error']['op'] == 'run'
    assert inner['error']['message'] == 'Run expected guest_time, observed breakpoint'
    armed, interrupted = inner['steps']
    assert armed['ok'] and armed['op'] == 'keyboard.press'
    assert not interrupted['ok'] and interrupted['op'] == 'run'
    stop = interrupted['result']
    assert stop['outcome'] == stop['stop']['trigger'] == 'breakpoint'
    assert not stop['timed_out'] and stop['requested_guest_ms'] == _BUDGET
    reason = stop['session']['stop_reason']
    assert reason['kind'] == 'breakpoint' and 'guest_exit' not in reason
    if qemu:
        assert reason['breakpoint_ids'] == [point['breakpoint_id']]
        assert not stop['deadline_reached'] and stop['native_outcome'] == 'breakpoint'
    else:
        assert reason['breakpoint_id'] == point['breakpoint_id']
        assert reason['project_address'] == point['project_address']
    assert inner['input_cleanup']['closed'] and result['cleanup'] == [inner['input_cleanup']]
    assert result['input_after'] == dict(available=False, reason='session_closed')
    return result, armed['result'], stop


def _check_prefix(debug, commands, executions, queue, armed, stop, *, qemu):
    if qemu:
        assert commands.count('x-fdisbull-arm-keyboard-press') == 1
        assert 'input-send-event' not in commands
        execution, = executions
        assert execution['command'] == 'c'
        assert execution['reply'][0].decode('ascii') == stop['session']['stop_reason']['native_reply']
        delivery = stop['input_delivery']
        assert armed['state'] == 'armed' and armed['token'] == delivery['token']
        assert delivery['state'] == 'cancelled' and delivery['requires_resolution']
        assert delivery['guest_consumed'] is None
        press = delivery['press']
        assert press['key'] == 'q' and press['hold_ms'] == _HOLD
        assert press['dispatched_count'] == press['undispatched_count'] == 1
        make, release = press['steps']
        assert make['down'] is True and release['down'] is False
        assert make['dispatch_ns'] <= delivery['terminal_ns'] < release['deadline_ns']
        assert release['dispatch_ns'] is None
        assert queue['pending_edges'] == len(queue['leases']) == 1
        assert queue['pending'][0]['event']['data']['down'] is False
        final = debug.input_state()
        assert not final['valid'] and not final['leases'] and not final['pending_edges']
        assert final['invalidated_leases'] == final['invalidated_edges'] == 1
        return 'cancelled', 'owner-closed-without-release'
    assert [op for op in commands if op.startswith('input.keyboard.') and
            op != 'input.keyboard.state'] == ['input.keyboard.press']
    assert commands.count('execution.continue') == 1 and commands.count('session.stop') == 1
    assert armed['accepted'] and armed['delivery'] == 'queued'
    assert armed['keyboard']['pending_events'] == 2 and armed['keyboard']['owned_keys'] == 0
    assert queue['pending_events'] == queue['owned_keys'] == 1 and queue['queued_guest_ms'] == _HOLD
    assert debug.close_receipt['process_reaped'] and debug.close_receipt['guest_stop_complete']
    return 'release-pending', 'session-stopped'


def _reopened(database, run, saved, script, report, result, armed, stop, *, qemu):
    with Project(database) as project:
        rows = project.debug_runs()['runs']
        assert len(rows) == 1 and rows[0]['id'] == run and rows[0]['ended'] is not None
        assert rows[0]['metadata']['source_sha256'] == _ATTT_SHA256
        stored_script(project, saved, script, report)
        events = project.debug_events(run, limit=10000)['events']
        assert len(events) < 10000

        def recorded(name):
            return [e['evidence'] for e in events if e['operation'] == name]

        macro, = recorded('macro')
        retained = artifact(project, result['artifact'])
        assert retained['kind'] == 'macro-result' and json.loads(retained['data']) == macro
        assert macro == {k: v for k, v in result.items() if k != 'artifact'}
        assert macro['execution']['steps'][1]['result'] == stop
        if qemu:
            assert recorded('input.schedule-arm') == [armed]
            assert recorded('input.schedule-result') == [stop['input_delivery']]
        else:
            assert recorded('keyboard.press') == [armed]
            assert recorded('run')[-1] == stop
            keyboard = recorded('keyboard.state')[-1]['keyboard']
            assert keyboard['owned_keys'] == keyboard['pending_events'] == 1
            closed, = recorded('close')
            assert closed['closed'] and closed['process_reaped']


def test_paired_macro_first_key_stop_and_cleanup(tmp_path, game_runtime, monkeypatch, record_property):
    rt = game_runtime
    source = rt['source_bytes']
    assert source[_RETURN - len(_READ):_RETURN] == _READ
    definition = dict(format='fdisbull-macro-set-1', name='board', macros={
        'square': dict(steps=[
            dict(op='keyboard.press', key='q', hold_ms=_HOLD, gap_ms=80),
            dict(op='run', guest_ms=_BUDGET, timeout_ms=10000),
            dict(op='keyboard.press', key='4', hold_ms=80, gap_ms=80),
            dict(op='run', guest_ms=750, timeout_ms=10000)])})
    for qemu in (False, True):
        backend = 'qemu-dos' if qemu else 'dosbox'
        folder = tmp_path / backend
        folder.mkdir()
        binary = folder / 'ATTT.COM'
        binary.write_bytes(source)
        original = _tree(folder)
        assert digest(binary) == _ATTT_SHA256
        emulator = rt['qemu' if qemu else 'dosbox']
        pin = digest(emulator)
        database = tmp_path / (backend + '.fdb')
        with Project.create(database, binary, image='com') as project:
            project.analyze(max_instructions=4096)
            static = project.regions(1)[0].start
            macro = project.debug_define_macros(definition)
            script = dict(format='fdisbull-script-1', steps=[
                dict(op='macro', macro_set=macro['id'], name='square', timeout_ms=15000),
                dict(op='registers')])
            if qemu:
                script['backend'] = backend
            saved = project.debug_save_script('first-square.json', script)
            session = (_launch_qemu(project, folder, rt) if qemu else
                       project.debugger(str(emulator), folder, backend='dosbox'))
            with session as debug:
                owner = _owned_process(debug, qemu=qemu)
                run = debug.run_id
                actual = debug.metadata['runtime_inputs']['qemu_image']['sha256'] if qemu else debug.metadata['emulator_sha256']
                assert actual == pin
                psp = _word(debug.registers(), 'cs')
                point = debug.breakpoint(static + _RETURN, view='static')
                matched = bytes.fromhex(point['runtime_bytes'])
                assert matched and source[_RETURN:_RETURN+len(matched)] == matched
                _advance(debug, qemu=qemu)
                initial = _round_state(debug, qemu=qemu)
                assert initial['board'] == ' ' * 9 and initial['turns'] == 0
                with monkeypatch.context() as patch:
                    commands, executions, stops = _watch(debug, qemu, patch)
                    report = debug.script(script_id=saved['script_id'], timeout_ms=20000)
                assert debug.closed and owner.poll() == 0
                result, armed, stop = _interrupted(report, macro, run, point, qemu=qemu)
                observed, = stops
                assert observed['cs'] == psp and observed['ip'] == 0x100 + _RETURN
                assert observed['char'] == ord('q') and observed['game'] == initial
                prefix, cleanup = _check_prefix(debug, commands, executions, observed['queue'],
                                                armed, stop, qemu=qemu)
        _reopened(database, run, saved, script, report, result, armed, stop, qemu=qemu)
        assert _tree(folder) == original and digest(emulator) == pin
        record_property(backend + '_executable_sha256', pin)
        record_property(backend + '_script_sha256', saved['sha256'])
        record_property(backend + '_outcome', json.dumps(dict(
            trigger=stop['outcome'], read_character=observed['char'], board_unchanged=True,
            input_requests=1, delivered_edges=1, pending_releases=1, prefix=prefix,
            macro_completed=result['execution']['completed_steps'], script_completed=report['completed_steps'],
            cleanup=cleanup, reaped=owner.poll() == 0), sort_keys=True))
    assert digest(_ATTT) == digest(rt['source']) == _ATTT_SHA256
    assert digest(rt['boot_image']) == rt['boot_sha256']
    assert digest(rt['boot']['image']) == rt['boot']['prepared_sha256']
    record_property('application_sha256', _ATTT_SHA256)
    record_property('boot_sha256', rt['boot_sha256'])
    record_property('prepared_sha256', rt['boot']['prepared_sha256'])
