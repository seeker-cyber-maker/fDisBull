"""Public routing and whole-script admission for native periodic rules."""
import pytest

from fdisbull.cli import respond
from fdisbull.debug_script import execute_script, validate_script
from fdisbull.debugger import DebugWorkspace
from fdisbull.qemu_clock import VIRTUAL_CLOCK_COMMANDS
from test_qemu_io_public import raw_project, stopped_session


def _script(*steps, backend='qemu-machine'):
    return dict(format='fdisbull-script-1', backend=backend, steps=list(steps))


def _native(project, tmp_path):
    session, peer = stopped_session(project, tmp_path, profile='virtual')
    session.vm.qmp_commands.update(VIRTUAL_CLOCK_COMMANDS)
    return session, peer


@pytest.mark.parametrize('backend', ['qemu-machine', 'qemu-dos'])
def test_native_rule_script_grammar_preserves_existing_parameters(backend):
    step = dict(op='memory-rule-run', rule='$saved.artifact', ticks=3,
                interval_ms=10, timeout_ms=200)
    assert validate_script(_script(step, backend=backend)) == [step]


def test_native_rule_json_route_forwards_without_implicit_execution(raw_project, tmp_path):
    session, peer = _native(raw_project, tmp_path)
    calls = []
    def run(rule, *, ticks, interval_ms=100, timeout_ms=10000):
        calls.append(dict(rule=rule, ticks=ticks, interval_ms=interval_ms, timeout_ms=timeout_ms))
        return dict(complete=True, clock_domain='qemu-virtual-ns')
    session.memory_rule_run = run
    workspace = DebugWorkspace()
    workspace.sessions[session.run_id] = session
    try:
        result = respond(dict(method='debug-memory-rule-run', params=dict(
            project=str(raw_project.path), run=session.run_id, context='machine',
            rule='rule-1', ticks=3, interval_ms=10, timeout_ms=200)), debugger=workspace)
        assert result['ok'], result
        assert result['result'] == dict(complete=True, clock_domain='qemu-virtual-ns')
        assert calls == [dict(rule='rule-1', ticks=3, interval_ms=10, timeout_ms=200)]
        assert peer.calls == []
    finally:
        workspace.sessions.clear()
        session.close()


def test_native_rule_script_forwards_one_remaining_budget(raw_project, tmp_path):
    session, peer = _native(raw_project, tmp_path)
    calls = []
    def run(rule, *, ticks, interval_ms=100, timeout_ms=10000):
        calls.append((rule, ticks, interval_ms, timeout_ms, session._rpc_deadline))
        return dict(complete=True, outcome='tick_budget_complete', requested_ticks=ticks, completed_ticks=ticks)
    session.memory_rule_run = run
    report = execute_script(session, _script(dict(op='memory-rule-run', rule='rule-1',
        ticks=3, interval_ms=10, timeout_ms=500)), timeout_ms=200)
    assert report['ok'] and report['completed_steps'] == 1
    assert len(calls) == 1 and calls[0][:3] == ('rule-1', 3, 10)
    assert 1 <= calls[0][3] <= 200 and calls[0][4] is not None
    assert peer.calls == []


@pytest.mark.parametrize('backend', ['qemu-machine', 'qemu-dos'])
@pytest.mark.parametrize('outcome', ['clock_interrupted', 'context_changed', 'uncertain', 'host_timeout',
                                     'rule_exhausted', 'early-exhaustion', 'tick_budget_complete'])
def test_script_requires_completed_rule_before_another_rule(raw_project, tmp_path, backend, outcome):
    session, peer = _native(raw_project, tmp_path)
    session.metadata['backend'] = backend
    # Exhaustion on exactly the requested last tick is a valid completion.
    done = outcome in ('rule_exhausted', 'tick_budget_complete')
    receipt = dict(outcome=outcome, complete=done, requested_ticks=3, completed_ticks=3 if done else 1)
    if outcome == 'early-exhaustion':
        receipt['outcome'] = 'rule_exhausted'
    if outcome == 'clock_interrupted':
        receipt['clock_stop'] = dict(outcome='breakpoint', timed_out=False,
            session=dict(state='stopped', stop_reason=dict(kind='breakpoint', breakpoint_ids=[7])),
            clock_budget=dict(deadline_reached=False))
    calls = []

    def run(rule, *, ticks, interval_ms=100, timeout_ms=10000):
        calls.append(ticks)
        if len(calls) == 1:
            return receipt
        return dict(outcome='tick_budget_complete', complete=True, requested_ticks=ticks, completed_ticks=ticks)

    session.memory_rule_run = run
    try:
        step = dict(op='memory-rule-run', rule='rule-1', ticks=3)
        report = execute_script(session, _script(step, dict(step, rule='rule-2', ticks=1), backend=backend))
        assert report['steps'][0]['result'] == receipt
        if done:
            assert report['ok'] and report['completed_steps'] == 2 and calls == [3, 1]
        else:
            assert not report['ok'] and report['completed_steps'] == 0
            assert report['error']['index'] == 0 and len(report['steps']) == 1 and calls == [3]
        assert not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('backend', ['qemu-machine', 'qemu-dos'])
@pytest.mark.parametrize('cause', ['breakpoint', 'coincident', 'early', 'hook', 'ordinary', 'inspect', 'inspect-key'])
def test_clock_stop_guards_keyboard_suffix_and_permits_inspection(raw_project, tmp_path, backend, cause):
    session, peer = _native(raw_project, tmp_path)
    session.metadata['backend'] = backend
    session.capabilities.update(virtual_clock_budget=True, physical_input=True)
    hit = cause in ('breakpoint', 'inspect', 'inspect-key')
    reason = dict(kind='breakpoint' if hit else 'stopped', native_reply='S05' if hit else 'S02',
                  breakpoint_ids=[7] if hit or cause == 'coincident' else [])
    receipt = dict(outcome=reason['kind'], timed_out=False, session=dict(state='stopped', stop_reason=reason),
                   clock_budget=dict(deadline_reached=not hit and cause != 'early'))
    if cause == 'hook':
        receipt['hook_hits'] = [dict(hit=1)]
    advances, keys = [], []

    def advance(delta_ns, *, timeout_ms=10000):
        advances.append(delta_ns)
        return receipt

    def key_down(key):
        keys.append(key)
        return dict(delivery='python_pending')

    session.clock_advance = advance
    session.keyboard_key_down = key_down
    steps = [dict(op='clock-advance', delta_ns=1_000_000, **{'as': 'clock'})]
    if cause in ('inspect', 'inspect-key'):
        steps.extend([dict(op='registers'), dict(op='assert', value='$clock.outcome', equals='breakpoint')])
    if cause != 'inspect':
        steps.append(dict(op='keyboard.key-down', key='a'))
    try:
        report = execute_script(session, _script(*steps, backend=backend))
        assert advances == [1_000_000] and report['steps'][0]['result'] == receipt
        if cause in ('ordinary', 'inspect'):
            assert report['ok'] and report['completed_steps'] == len(steps)
        else:
            assert not report['ok']
            assert all('result' not in s for s in report['steps'] if s['op'] == 'keyboard.key-down')
        assert keys == (['a'] if cause == 'ordinary' else [])
        assert report['input_cleanup'] is None and not session.closed and not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('guard', ['standard', 'transaction'])
def test_native_rule_script_rejects_before_an_earlier_write(raw_project, tmp_path, guard):
    session, peer = (stopped_session(raw_project, tmp_path) if guard == 'standard'
                     else _native(raw_project, tmp_path))
    if guard == 'transaction':
        raw_project.db.execute('BEGIN')
    writes = []
    session.write_memory = lambda address, data_hex: writes.append((address, data_hex))
    try:
        with pytest.raises(ValueError, match='virtual|hooks|task|transaction'):
            execute_script(session, _script(dict(op='write-memory', address=0x7c00, data_hex='90'),
                dict(op='memory-rule-run', rule='rule-1', ticks=2)))
        assert writes == [] and peer.calls == [] and not session.closed
    finally:
        if raw_project.db.in_transaction:
            raw_project.db.rollback()


@pytest.mark.parametrize('options', [dict(ticks=0), dict(ticks=True), dict(interval_ms=0),
    dict(interval_ms=60001), dict(timeout_ms=False), dict(timeout_ms=60001),
    dict(rule='$saved.artifact', ticks='$saved.count', interval_ms=-1)])
def test_native_rule_malformed_literals_refuse_whole_script(raw_project, tmp_path, options):
    session, peer = _native(raw_project, tmp_path)
    writes = []
    session.write_memory = lambda address, data_hex: writes.append((address, data_hex))
    step = dict(op='memory-rule-run', rule='rule-1', ticks=2)
    step.update(options)
    with pytest.raises(ValueError):
        execute_script(session, _script(dict(op='write-memory', address=0x7c00, data_hex='90'), step))
    assert writes == [] and peer.calls == []


@pytest.mark.parametrize('owner', ['native hooks', 'task-private', 'layers'])
def test_native_script_admission_defers_context_specific_checks(raw_project, tmp_path, owner):
    session, peer = _native(raw_project, tmp_path)
    if owner == 'native hooks': session._qemu_hooks = {'h': {'active': True}}
    elif owner == 'task-private': session._dos_task_views = {'task': {}}
    else: session._layer_active = ['layer']
    step = dict(op='memory-rule-run', rule='rule-1', ticks=2)
    assert validate_script(_script(step), session=session) == [step]
    assert peer.calls == []


@pytest.mark.parametrize('step,upper', [
    (dict(op='memory-rule-run', rule='r', ticks=1), 60000),
    (dict(op='clock-advance', delta_ns=10000), 600000),
    (dict(op='retrace-observe'), 600000),
    (dict(op='retrace-wait'), 600000),
    (dict(op='input-schedule-retrace'), 600000),
    (dict(op='clock-sync-start'), 600000),
    (dict(op='clock-sync-observe'), 600000),
    (dict(op='clock-sync-step'), 600000),
    (dict(op='clock-sync-stop'), 600000),
])
@pytest.mark.parametrize('bad', ['oversized', 'null', 'boolean'])
def test_resolved_observation_timeout_cannot_be_hidden_by_the_script_budget(
        raw_project, tmp_path, step, upper, bad):
    session, peer = _native(raw_project, tmp_path)
    session.capabilities.update(virtual_clock_budget=True, retrace_observation=True,
                                retrace_wait=True, retrace_input_schedule=True, host_clock_sync=True)
    calls = []

    def attempt(**params):
        calls.append(params)
        return dict(outcome='completed')

    setattr(session, step['op'].replace('-', '_'), attempt)
    limit = {'oversized': upper + 1, 'null': None, 'boolean': True}[bad]
    try:
        result = execute_script(session, _script(dict(step, timeout_ms='$options.delay')),
                                bindings={'options': {'delay': limit}}, timeout_ms=1000)
        assert result['completed_steps'] == 0 and not result['ok']
        assert result['error']['type'] == 'ValueError' and str(upper) in result['error']['message']
        assert not calls and not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('op', ['retrace-wait', 'clock-sync-step'])
@pytest.mark.parametrize('cause', ['no-execution', 'ordinary', 'breakpoint', 'coincident'])
def test_nested_timer_cannot_advance_past_the_first_stop(raw_project, tmp_path, op, cause):
    session, peer = _native(raw_project, tmp_path)
    session.capabilities.update(virtual_clock_budget=True, retrace_wait=True, host_clock_sync=True)
    reason = dict(kind='stopped', breakpoint_ids=[2] if cause == 'coincident' else [], native_reply='S02')
    ordinary = dict(outcome='stopped', timed_out=False, session=dict(state='stopped', stop_reason=reason),
                    clock_budget=dict(deadline_reached=True))
    result = dict(execution=ordinary, outcome='synchronized')
    if cause == 'no-execution':
        result.update(execution=None, outcome='within-tolerance')
    if cause == 'breakpoint':
        result.update(execution=dict(ordinary, outcome='breakpoint'), outcome='timing-changed')
    advances = []

    def advance(delta_ns, *, timeout_ms=1000):
        advances.append(delta_ns)
        return ordinary

    setattr(session, op.replace('-', '_'), lambda *, timeout_ms=1000: result)
    session.clock_advance = advance
    try:
        report = execute_script(session, _script(dict(op=op), dict(op='registers'),
                                                 dict(op='clock-advance', delta_ns=50000)))
        assert report['steps'][0]['result'] == result
        assert report['steps'][1]['ok'] and not peer.calls
        if cause in ('ordinary', 'no-execution'):
            assert report['ok'] and advances == [50000]
        else:
            assert not report['ok'] and report['error']['index'] == 2 and not advances
    finally:
        session.close()


@pytest.mark.parametrize('cause', ['requires_resolution', 'cancelled', 'failed', 'not_dispatched'])
def test_timer_stop_cannot_conceal_undelivered_input(raw_project, tmp_path, cause):
    session, peer = _native(raw_project, tmp_path)
    session.capabilities.update(virtual_clock_budget=True, physical_input=True)
    reason = dict(kind='stopped', breakpoint_ids=[], native_reply='S02')
    delivery = dict(state=cause)
    if cause == 'requires_resolution':
        delivery = dict(requires_resolution=True)
    if cause == 'not_dispatched':
        delivery = dict(delivery=cause)
    result = dict(outcome='stopped', timed_out=False, session=dict(state='stopped', stop_reason=reason),
                  clock_budget=dict(deadline_reached=True), input_delivery=delivery)
    calls = []

    def advance(delta_ns, *, timeout_ms=1000):
        calls.append(delta_ns)
        return result

    session.clock_advance = advance
    try:
        report = execute_script(session, _script(dict(op='clock-advance', delta_ns=2000),
            dict(op='registers'), dict(op='clock-advance', delta_ns=4000)))
        assert report['steps'][0]['result'] == result and report['steps'][1]['ok']
        assert not report['ok'] and report['error']['index'] == 2 and calls == [2000]
        assert not peer.calls
    finally:
        session.close()
