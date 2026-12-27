"""One-shot execution aliases, observed trap priority and checkpoint boundaries."""
from copy import deepcopy

import pytest

from fdisbull.debug_errors import DebuggerError
from fdisbull.qemu_breakpoint_rpc import breakpoint_rpc
from fdisbull.qemu_checkpoint_controls import capture_controls, restore_controls
from fdisbull.qemu_execution_rpc import remember_stop
from fdisbull.qemu_step_rpc import stop_reason
from test_qemu_breakpoint_rpc import ADDRESS, CREATE, create, delete, dos
from test_qemu_step_over import CALLEE, machine


def one(dos):
    row = breakpoint_rpc(dos, CREATE, dict(kind='execution', address=deepcopy(ADDRESS), once=True))
    assert row['once'] is True and row['kind'] == 'execution' and row['alias']['once'] is True
    return row['breakpoint_id']


def event(*ids, outcome='breakpoint', native='T05thread:1;'):
    reason = dict(kind=outcome, address=hex(CALLEE), breakpoint_ids=list(ids), native_reply=native)
    return dict(outcome=outcome, timed_out=outcome == 'timeout', breakpoints=list(ids),
                registers=dict(linear_pc=hex(CALLEE)), session=dict(state='stopped', stop_reason=reason))


def dispatch(dos, result):
    from fdisbull.qemu_breakpoint_rpc import armed_once, retire_once
    pin = armed_once(dos)
    reason = stop_reason(dos, result)
    retire_once(dos, pin, result, reason)
    remember_stop(dos, reason)
    return reason


def test_one_shot_preserves_stop_and_releases_only_once(dos):
    point = one(dos)
    result = event(point)
    reason = dispatch(dos, result)
    assert reason['breakpoint_id'] == result['session']['stop_reason']['breakpoint_id'] == point
    assert reason['consumed_breakpoint'] == result['consumed_breakpoint']
    assert result['consumed_breakpoint']['disposition'] == 'native-removed'
    assert result['breakpoints'] == result['session']['stop_reason']['breakpoint_ids'] == [point]
    assert dos.breakpoints == {}
    assert stop_reason(dos, deepcopy(result)) == reason
    with pytest.raises(ValueError):
        delete(dos, point)
    assert dos.remote.requests == ['Z1,20108,1', 'z1,20108,1']
    assert create(dos)['breakpoint_id'] != point


@pytest.mark.parametrize('outcome,signal', [('watchpoint', 'T05thread:1;watch:20109;'),
                                            ('timeout', 'T05thread:1;'), ('stopped', 'S02'),
                                            ('step', 'T05thread:1;'), ('exception', 'S0B')])
def test_coincident_pc_does_not_consume_on_another_stop(dos, outcome, signal):
    point = one(dos)
    result = event(point, outcome=outcome, native=signal)
    reason = dispatch(dos, result)
    assert 'consumed_breakpoint' not in reason and 'consumed_breakpoint' not in result
    assert point in dos.breakpoints and dos.remote.requests == ['Z1,20108,1']
    assert delete(dos, point)['deleted']


@pytest.mark.parametrize('tracked', [True, False])
def test_shared_owner_keeps_the_underlying_trap(dos, tracked):
    point = one(dos)
    control = dos._create_machine_breakpoint(CALLEE, access='x', length=1,
        owner='automatic-runtime-tracking' if tracked else 'step-over:test')
    private = control['breakpoint_id']
    result = event(point) if tracked else event(point, private)
    if tracked:
        result['automatic_breakpoints'] = [private]
        dos._automatic_internal_pending = dict(ids=[point, private])
    pending = deepcopy(getattr(dos, '_automatic_internal_pending', None))
    reason = dispatch(dos, result)
    assert reason['consumed_breakpoint']['disposition'] == 'alias-preserved'
    assert 'breakpoint_id' not in reason and list(dos.breakpoints) == [private]
    assert getattr(dos, '_automatic_internal_pending', None) == pending
    assert dos.remote.requests == ['Z1,20108,1']


@pytest.mark.parametrize('fault', ['lost', 'swapped', 'replaced', 'late-replacement'])
def test_failed_retirement_keeps_observed_event_and_closes_only_original(dos, fault):
    point = one(dos)
    result = event(point)
    vm, foreign = dos.vm, object()

    def mutate(command):
        if fault == 'lost':
            raise TimeoutError('missing remove acknowledgment')
        if fault == 'swapped':
            dos.vm = foreign
        else:
            dos.breakpoints[point] = deepcopy(dos.breakpoints[point])

    if fault == 'replaced':
        dos.vm.qmp.on_call = mutate
    else:
        dos.remote.on_request = mutate
    with pytest.raises((DebuggerError, TimeoutError)) as failure:
        dispatch(dos, result)
    assert failure.value.result is result
    assert result['session']['stop_reason']['breakpoint_ids'] == [point]
    assert 'consumed_breakpoint' not in result
    assert vm.closed and vm._fdisbull_control_quarantine
    assert dos.remote.requests == ['Z1,20108,1'] + ([] if fault == 'replaced' else ['z1,20108,1'])
    if fault == 'swapped':
        assert dos.vm is foreign
    if fault == 'late-replacement':
        assert point in dos.breakpoints


@pytest.mark.parametrize('deferred', [True, False])
def test_deferred_save_does_not_hide_a_genuine_hit_or_promote_a_timer(dos, deferred):
    point = one(dos)
    result = event(outcome='stopped', native='T02thread:1;') if deferred else event(point)
    result.update(save_boundary_conflict=True, save_stop_deferred_controls=[point])
    reason = dispatch(dos, result)
    assert not dos.vm.closed and result['save_boundary_conflict'] and 'save_keep' not in result
    assert (point in dos.breakpoints) is deferred
    if deferred:
        assert 'consumed_breakpoint' not in reason and delete(dos, point)['deleted']
    else:
        assert reason['consumed_breakpoint']['breakpoint_id'] == point


@pytest.mark.parametrize('drift', ['signal', 'owner', 'missing-id', 'state', 'outcome', 'epoch', 'changed-pc', 'disposition'])
def test_consumed_stop_projection_refuses_inconsistent_evidence(dos, drift):
    point = one(dos)
    row = event(point)
    dispatch(dos, row)
    changed = deepcopy(row)
    if drift == 'signal':
        changed['session']['stop_reason']['native_reply'] = 'S02'
    elif drift == 'owner':
        changed['session']['stop_reason']['breakpoint_id'] = 'other'
    elif drift == 'missing-id':
        changed['breakpoints'].clear()
    elif drift == 'state':
        changed['session']['state'] = 'running'
    elif drift == 'outcome':
        changed['outcome'] = 'step'
    elif drift == 'epoch':
        dos._runtime_epoch = 'future'
    elif drift == 'changed-pc':
        changed['registers']['linear_pc'] = hex(CALLEE + 1)
    else:
        changed['consumed_breakpoint']['disposition'] = 'other'
    with pytest.raises(DebuggerError):
        stop_reason(dos, changed)
    assert dos.remote.requests == ['Z1,20108,1', 'z1,20108,1']


def test_checkpoint_never_promotes_an_execution_once_to_persistent(dos):
    dos.capabilities = {}
    dos.metadata['source_sha256'] = dos.version['sha256'] = 'a' * 64
    point = one(dos)
    with pytest.raises(ValueError, match='one-shot'):
        capture_controls(dos)
    assert point in dos.breakpoints
    assert dos.delete_breakpoint(point)['deleted']
    assert capture_controls(dos)['breakpoints'] == []
    identifier = create(dos)['breakpoint_id']
    saved = capture_controls(dos)
    assert delete(dos, identifier)['deleted']
    dos._process['capture_epoch'] = dos._runtime_epoch = 'new-epoch'
    saved['breakpoints'][0]['once'] = True
    commands = list(dos.remote.requests)
    with pytest.raises(ValueError, match='one-shot'):
        restore_controls(dos, saved, saved['epoch'])
    assert not dos.breakpoints and dos.remote.requests == commands and not dos.vm.closed
