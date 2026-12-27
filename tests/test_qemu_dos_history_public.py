"""Public admission and guard composition for native checkpoint histories."""
import pytest

from fdisbull.cli import respond
from fdisbull.debug_script import execute_script, validate_script
from fdisbull.debugger import DebugWorkspace
from fdisbull.qemu_machine import MachineDebugSession
from test_qemu_dos_history import STEP_CONFLICTS, add_step_conflict
from test_qemu_io_public import raw_project, stopped_session


def script(*steps, backend='qemu-dos'):
    return dict(format='fdisbull-script-1', backend=backend, steps=list(steps))


def test_native_history_grammar_has_distinct_stopped_capture_and_step_routes():
    steps = [dict(op='rewind-start', max_steps=8, max_bytes=512 * 1024**2)]
    steps.extend([dict(op='rewind-record', advance='capture'),
                  dict(op='rewind', history='$root.history', node='$root.cursor', timeout_ms=1000)])
    assert validate_script(script(*steps)) == steps


@pytest.mark.parametrize('step', [dict(op='rewind-record', advance='replay'),
    dict(op='rewind-record', advance=True), dict(op='rewind-record', advance='capture', count=2),
    dict(op='rewind-start', max_bytes=1024**3 + 1),
    dict(op='rewind-start', max_steps=True), dict(op='rewind', count=0)])
def test_malformed_history_literals_reject_the_whole_script(step):
    with pytest.raises(ValueError):
        validate_script(script(dict(op='write-memory', address=0x7c00, data_hex='90', expected_hex='00'), step))


def test_raw_machine_does_not_advertise_process_history():
    with pytest.raises(ValueError, match='Unsupported operation'):
        validate_script(script(dict(op='rewind-start'), backend='qemu-machine'))


class RoutedHistorySession(MachineDebugSession):
    @property
    def script_operations(self):
        return super().script_operations | {'rewind-start', 'rewind-status', 'rewind-record', 'rewind'}

    def rewind_start(self, max_steps=16, max_bytes=512 * 1024**2, *, history=None, timeout_ms=60000):
        self.history_calls.append(('start', max_steps, max_bytes, history, timeout_ms))
        return dict(history='retained-history', cursor='root-node')

    def rewind_record(self, count=1, timeout_ms=60000, *, advance='step'):
        self.history_calls.append(('record', count, advance, timeout_ms))
        edge = dict(kind=advance)
        if advance == 'step':
            edge.update(outcome='step', stop=dict(outcome='step', timed_out=False,
                session=dict(state='stopped', stop_reason=dict(kind='step', breakpoint_ids=[]))))
        return dict(history='new-revision', cursor='child-node', valid=True,
                    requested_count=count, recorded_count=count, records=[dict(edge=edge) for _ in range(count)])

    def rewind(self, count=1, *, history=None, node=None, timeout_ms=60000):
        self.history_calls.append(('restore', count, history, node, timeout_ms))
        return dict(history=history, cursor=node)


def routed(project, tmp_path):
    session, peer = stopped_session(project, tmp_path)
    session.__class__ = RoutedHistorySession
    session.metadata['backend'] = 'qemu-dos'
    session.capabilities['rewind'] = True
    session.history_calls = []
    return session, peer


def test_json_restore_forwards_the_persistent_history_and_node(raw_project, tmp_path):
    session, peer = routed(raw_project, tmp_path)
    workspace = DebugWorkspace()
    workspace.sessions[session.run_id] = session
    try:
        result = respond(dict(method='debug-rewind', params=dict(project=str(raw_project.path),
            run=session.run_id, context='machine', history='retained-history', node='root-node',
            timeout_ms=400)), debugger=workspace)
        assert result['ok'], result
        assert result['result']['cursor'] == 'root-node'
        assert session.history_calls == [('restore', 1, 'retained-history', 'root-node', 400)]
        assert peer.calls == []
    finally:
        workspace.sessions.clear()
        session.close()


def test_saved_script_can_bind_and_restore_a_recorded_checkpoint(raw_project, tmp_path):
    session, peer = routed(raw_project, tmp_path)
    result = execute_script(session, script(
        dict(op='rewind-start', max_steps=4, max_bytes=512 * 1024**2, **{'as': 'root'}),
        dict(op='rewind-record', advance='capture'),
        dict(op='rewind', history='$root.history', node='$root.cursor')), timeout_ms=1000)
    assert result['ok'] and result['completed_steps'] == 3
    assert [call[0] for call in session.history_calls] == ['start', 'record', 'restore']
    assert session.history_calls[-1][2:4] == ('retained-history', 'root-node')
    assert peer.calls == []


def test_disabled_checkpoint_capability_refuses_before_an_earlier_script_write(raw_project, tmp_path):
    session, peer = routed(raw_project, tmp_path)
    session.capabilities['rewind'] = False
    with pytest.raises(ValueError, match='enabled full process checkpoints'):
        execute_script(session, script(dict(op='write-memory', address=0x7c00,
            data_hex='90', expected_hex='00'), dict(op='rewind-start')))
    assert session.history_calls == [] and peer.calls == []


def test_detailed_history_guard_preserves_existing_native_guard(raw_project, tmp_path):
    session, peer = stopped_session(raw_project, tmp_path)
    calls = []
    session.vm.operation_guard = lambda name: calls.append(('legacy', name))
    session.vm.history_operation_guard = lambda name, args, kwargs: calls.append(('history', name, args, kwargs))
    session.status()
    assert calls == [('legacy', 'status'), ('history', 'status', (), {})]
    assert peer.calls == [('query-status', None)]
    session.close()


@pytest.mark.parametrize('op', ['rewind-start', 'rewind-record', 'rewind'])
@pytest.mark.parametrize('invalid', [600001, False, None, 0, 1.5, '1000'])
def test_history_checks_resolved_timeout_before_shrinking_or_dispatch(raw_project, tmp_path, op, invalid):
    session, peer = routed(raw_project, tmp_path)
    try:
        route = script(dict(op=op, timeout_ms='$prior.value'), dict(op='rewind-start'))
        report = execute_script(session, route, bindings={'prior': {'value': invalid}}, timeout_ms=1000)
        assert not report['ok'] and report['completed_steps'] == 0
        assert len(report['steps']) == 1 and 'result' not in report['steps'][0]
        assert report['error']['type'] == 'ValueError' and 'timeout_ms' in report['error']['message']
        assert not session.history_calls and not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('count,stop', [(1, 'breakpoint'), (2, 'watchpoint'), (1, 'guest_exit')])
def test_script_preserves_interrupted_record_without_running_the_suffix(raw_project, tmp_path, count, stop):
    session, peer = routed(raw_project, tmp_path)
    receipt = dict(outcome=stop, timed_out=False)
    records = [] if stop == 'guest_exit' else [
        dict(node='stopped', edge=dict(kind='stopped', outcome=stop, stop=receipt))]
    recorded = dict(history='hold', requested_count=count, recorded_count=len(records),
                    records=records, valid=bool(records))
    if not records:
        recorded['stop'] = receipt

    def record(count=1, timeout_ms=60000, *, advance='step'):
        session.history_calls.append(('record', count, advance, timeout_ms))
        return recorded

    session.rewind_record = record
    try:
        report = execute_script(session, script(dict(op='rewind-record', count=count, timeout_ms='$prior'),
                                               dict(op='rewind-start')), timeout_ms=500, bindings={'prior': 600000})
        assert not report['ok'] and report['completed_steps'] == 0
        step, = report['steps']
        assert step['result'] == recorded and step['error']['type'] == 'ValueError'
        assert stop in step['error']['message']
        call, = session.history_calls
        assert call[:3] == ('record', count, 'step') and 1 <= call[3] <= 500
        assert not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('defect', [
    'count', 'missing-edge', 'wrong-kind', 'invalid', 'absent', 'partial',
    'malformed-stop', 'nested-stop', 'capture-stop', 'capture-outcome', 'coincident-breakpoint',
])
def test_history_commands_require_the_requested_boundary_before_continuation(raw_project, tmp_path, defect):
    session, peer = routed(raw_project, tmp_path)
    receipt = dict(requested_count=1, recorded_count=1, valid=True,
                   records=[dict(edge=dict(kind='step', outcome='step'))])
    advance = 'capture' if defect.startswith('capture-') else 'step'
    edge = receipt['records'][0]['edge']
    if defect == 'malformed-stop':
        receipt['stop'] = 'breakpoint'
    elif defect == 'nested-stop':
        edge['stop'] = dict(outcome='watchpoint')
    elif defect == 'capture-stop':
        receipt['records'][0]['edge'] = dict(kind='capture', stop=dict(outcome='breakpoint'))
    elif defect == 'capture-outcome':
        receipt['records'][0]['edge'] = dict(kind='capture', outcome='watchpoint')
    elif defect == 'coincident-breakpoint':
        edge['stop'] = dict(outcome='step', timed_out=False,
                            session=dict(state='stopped', stop_reason=dict(kind='step', breakpoint_ids=[2])))
    elif defect == 'count':
        receipt['recorded_count'] = True
    elif defect == 'missing-edge':
        receipt['records'][0].pop('edge')
    elif defect == 'wrong-kind':
        receipt['records'][0]['edge'] = dict(kind='capture')
    elif defect == 'invalid':
        receipt['valid'] = False
    elif defect == 'absent':
        receipt = None
    else:
        receipt.update(recorded_count=0, records=[])
    session.rewind_record = lambda count=1, timeout_ms=60000, advance='step': receipt
    try:
        result = execute_script(session, script(dict(op='rewind-record', advance=advance), dict(op='rewind-start')))
        assert not result['ok'] and result['error']['index'] == 0
        assert result['steps'][0]['result'] == receipt
        assert not session.history_calls and not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('cause', ['breakpoint', 'early', 'hook_hits', 'ordinary'])
def test_record_after_clock_requires_only_the_declared_timer(raw_project, tmp_path, cause):
    session, peer = routed(raw_project, tmp_path)
    session.capabilities['virtual_clock_budget'] = True
    reason = dict(kind='stopped', breakpoint_ids=[7] if cause == 'breakpoint' else [], native_reply='S02')
    receipt = dict(outcome='stopped', timed_out=False, clock_budget=dict(deadline_reached=cause != 'early'),
                   session=dict(state='stopped', stop_reason=reason))
    if cause == 'hook_hits':
        receipt['hook_hits'] = ['hook']
    calls = []

    def advance(delta_ns, *, timeout_ms=10000):
        calls.append(delta_ns)
        return receipt

    session.clock_advance = advance
    try:
        report = execute_script(session, script(dict(op='clock-advance', delta_ns=1000000),
                                                dict(op='rewind-record', advance='capture')))
        assert calls == [1000000] and report['steps'][0]['result'] == receipt
        if cause == 'ordinary':
            assert report['ok'] and len(session.history_calls) == 1
        else:
            assert not report['ok'] and report['completed_steps'] == 0 and len(report['steps']) == 1
            assert not session.history_calls
        assert not peer.calls
    finally:
        session.close()


@pytest.mark.parametrize('cause', STEP_CONFLICTS)
def test_step_before_history_capture_preserves_competing_stop(raw_project, tmp_path, cause):
    session, peer = routed(raw_project, tmp_path)
    calls = []

    def single(*, timeout_ms=10000):
        reason = dict(kind='step', breakpoint_ids=[], native_reply='S05')
        result = dict(outcome='step', timed_out=False, session=dict(state='stopped', stop_reason=reason))
        add_step_conflict(result, cause)
        calls.append(result)
        return result

    session.step = single
    try:
        report = execute_script(session, script(dict(op='step'), dict(op='rewind-record', advance='capture')))
        assert not report['ok'] and report['completed_steps'] == 0
        assert len(report['steps']) == 1 and calls == [report['steps'][0]['result']]
        assert not session.history_calls and not peer.calls
    finally:
        session.close()
