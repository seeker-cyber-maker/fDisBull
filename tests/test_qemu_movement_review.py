from copy import deepcopy
import json
import time

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from test_qemu_dos_source_admission import owned
from test_qemu_runtime_memory import ADDRESS, ram
from test_qemu_movement import moving, options


def test_two_distinct_held_leases_release_in_reverse_order(moving):
    o, s = moving, moving.session
    identifier = o.project.debug_define_macros(dict(
        format='fdisbull-macro-set-1', name='independent-chord', macros={
            'start': dict(steps=[dict(op='keyboard.key-down', key='a', **{'as': 'first'}),
                                dict(op='keyboard.key-down', key='b', **{'as': 'second'})],
                          outputs=dict(a='$first.lease', b='$second.lease')),
            'stop': dict(parameters={'a': {'type': 'input-lease'}, 'b': {'type': 'input-lease'}},
                         steps=[dict(op='keyboard.key-up', lease='$args.b'),
                                dict(op='keyboard.key-up', lease='$args.a')]),
        }))['id']
    selected = options(identifier)
    selected['stop']['args'] = dict(a='$start.outputs.a', b='$start.outputs.b')
    result = s.move(**selected)
    assert result['ok'] and result['cleanup']['settled']
    assert len(o.arms) == 2 and all(len(x['sequences']) == 2 for x in o.arms)
    assert [x['event']['data']['down'] for x in o.deliveries] == [True, True, False, False]
    assert not s.input_state()['leases'] and not s._input_pending()


def test_native_arm_failure_keeps_receipt_without_any_advance(moving):
    o, s = moving, moving.session
    primary = TimeoutError('Independent ambiguous native arm reply')
    primary.result = dict(token='owned-arm', state='outcome_unknown')
    def failed(delta_ns):
        assert delta_ns > 0
        raise primary
    s.input_schedule = failed
    with pytest.raises(TimeoutError) as caught:
        s.move(**options(o.identifier))
    assert caught.value is primary and primary.result['token'] == 'owned-arm'
    assert primary.movement_result['failure_result'] is primary.result
    assert not o.runs and not o.deliveries and o.closed


def test_epoch_change_after_first_advance_closes_without_a_release(moving):
    o, s = moving, moving.session
    advance = s._clock_advance_with_hooks
    def changed(*args, **kwargs):
        result = advance(*args, **kwargs)
        s._runtime_epoch += ':independent-change'
        return result
    s._clock_advance_with_hooks = changed
    result = s.move(**options(o.identifier))
    assert not result['ok'] and result['error_type'] == 'ValueError'
    assert len(o.runs) == 1 and len(o.arms) == 1 and len(o.deliveries) == 1
    assert o.closed and 'changed' in result['error']


@pytest.mark.parametrize("publish_ms", [50, 150])
def test_late_publication_retains_result_and_closes(moving, monkeypatch, publish_ms):
    o, s = moving, moving.session
    original = s._artifact
    clock = time.monotonic()
    published = []

    def publish(name, *args, **kwargs):
        nonlocal clock
        receipt = original(name, *args, **kwargs)
        if name == 'movement-result.json':
            published.append(receipt['artifact'])
            clock += publish_ms / 1000
        return receipt

    s._artifact = publish
    # This session simulates the guest. Advance the host clock only after
    # persistence so a slow test machine cannot expire the move during setup.
    with monkeypatch.context() as patch:
        patch.setattr(time, 'monotonic', lambda: clock)
        request = dict(options(o.identifier), timeout_ms=100)
        if publish_ms > 100:
            with pytest.raises(TimeoutError, match="Movement host-time budget expired") as caught:
                s.move(**request)
            result = caught.value.result
            assert o.closed
        else:
            result = s.move(**request)
            assert not o.closed and published == [result['artifact']]
    assert len(published) == 1
    assert result['outcome'] == 'arrived' and result['cleanup']['settled']
    assert not s._input_pending()


@pytest.mark.parametrize('budget', [600001, True, None])
@pytest.mark.parametrize('action', ['macro', 'move'])
def test_script_rejects_resolved_control_timeout_before_clamping(moving, budget, action):
    route = (options(moving.identifier) if action == 'move'
             else dict(macro_set=moving.identifier, name='start'))
    route['timeout_ms'] = '$bound.provenance.budget'
    declaration = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
        dict(op='bind-runtime-memory', name='budget-source', address=ADDRESS, length=4,
             expected_hex='4142', space='physical', provenance=dict(budget=budget), **{'as': 'bound'}),
        dict(op=action, **route),
        dict(op='write-runtime-memory', binding='move-state', offset=2, data_hex='01', expected_hex='00')])
    saved = moving.project.debug_save_script('movement-budget.json', declaration)
    report = moving.session.script(script_id=saved['script_id'], timeout_ms=10000)
    assert not report['ok'] and report['completed_steps'] == 1 and report['requested_steps'] == 3
    first, failed = report['steps']
    assert first['ok'] and first['result']['provenance'] == dict(budget=budget)
    assert not failed['ok'] and failed['index'] == 1 and failed['op'] == action
    assert 'timeout_ms' in failed['error']['message']
    assert not moving.arms and not moving.runs and not moving.deliveries and not moving.writes
    assert not moving.closed and not moving.session._input_pending()


@pytest.mark.parametrize('scripted', [False, True], ids=['public', 'saved'])
def test_move_timeout_preserves_native_and_movement_receipts(moving, scripted, tmp_path):
    session = moving.session
    native = dict(native_stop='T05thread:1;', prefix='uncertain advance')
    failure = TimeoutError('late native stop')
    failure.result = native
    attempts = []

    def uncertain(delta_ns, *, timeout_ms):
        attempts.append(delta_ns)
        raise failure

    def failed_close():
        raise OSError('journal cleanup failure')

    session._clock_advance_with_hooks = uncertain
    session.close = failed_close
    route = options(moving.identifier)
    if scripted:
        declaration = dict(format='fdisbull-script-1', backend='qemu-dos', steps=[
            dict(op='assert', value=1, equals=1),
            dict(op='move', **route),
            dict(op='write-runtime-memory', binding='move-state', offset=2, data_hex='01', expected_hex='00')])
        saved = moving.project.debug_save_script('movement-timeout.json', declaration)
        report = session.script(script_id=saved['script_id'], timeout_ms=10000)
        assert not report['ok'] and report['completed_steps'] == 1 and report['requested_steps'] == 3
        prefix, record = report['steps']
        assert prefix['ok'] and not record['ok'] and record['op'] == 'move'
        assert record['error']['type'] == 'TimeoutError'
        with Project(moving.project.path) as reopened:
            output = tmp_path / 'movement-report.json'
            reopened.debug_export(report['artifact'], output)
            assert json.loads(output.read_bytes()) == {k: v for k, v in report.items() if k != 'artifact'}
    else:
        workspace = DebugWorkspace()
        workspace.sessions[session.run_id] = session
        try:
            request = dict(method='debug-move', params=dict(project=str(moving.project.path),
                                                           run=session.run_id, **route))
            reply = json.loads(json.dumps(respond(request, debugger=workspace), allow_nan=False))
        finally:
            workspace.sessions.clear()
        assert not reply['ok']
        record = reply['error']

    assert record['result'] == native and record['movement_cleanup_error'] == 'OSError'
    summary = record['movement_result']
    assert summary['format'] == 'fdisbull-movement-result-1' and summary['failure_result'] == native
    assert summary['outcome'] == 'timeout' and not summary['ok'] and not summary['complete']
    assert summary['clock_progress_complete'] is False and summary['cleanup']['close_error'] == 'OSError'
    assert summary['start_input_schedule'] == moving.arms[0] and len(moving.arms) == 1
    assert attempts == [10_000_000] and moving.closed and not moving.writes and not moving.deliveries
