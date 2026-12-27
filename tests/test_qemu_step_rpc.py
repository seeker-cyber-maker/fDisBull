"""Exercise the synchronous projection with the host CALL protocol peer."""
from types import SimpleNamespace

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.qemu_step_rpc import step_rpc
from test_qemu_step_over import BASE, CALL, CALLEE, RETURN, SLOT, hook, machine, reply, video_int, keyboard_int, queued_read, ready_read


@pytest.mark.parametrize('params', [None, [], {}, {'mode': True}, {'mode': 'out'}, {'mode': 'INTO'},
                                    {'mode': 'over', 'count': 1}, {'mode': 'into', 'timeout_ms': 100}])
def test_refuse_unrecognized_request_before_io(machine, params):
    with pytest.raises(ValueError, match='mode'):
        step_rpc(machine, params)
    assert machine.remote.calls == machine.remote.requests == machine.remote.reads == []


@pytest.mark.parametrize('mode', ['into', 'over'])
def test_simple_step_uses_native_stop_and_its_registers(machine, mode):
    machine.pc = BASE + 0x100
    reply(machine, command='s', pc=CALL, return_slot=False)
    row = step_rpc(machine, {'mode': mode})
    assert 'operation_id' not in row
    assert row['session_id'] == machine.session_id == row['registers']['session_id']
    assert row['state_revision'] == row['registers']['state_revision']
    assert row['stop_reason'] == dict(kind='step', address=dict(space='linear', offset=hex(CALL)))
    assert row['registers']['linear_pc'] == hex(CALL)
    assert row['register_projection'] == 'native-only'  # This peer lacks the entire segment bank.
    native = row['native_result']
    if mode == 'over':
        assert row['step_over_completed'] is True
        native = native['native_result']
    assert native['session']['stop_reason']['native_reply'] == 'T05thread:01;'
    row['registers']['registers'].clear()
    assert native['registers']['registers']
    assert machine.remote.calls == ['s']


@pytest.mark.parametrize('target', ['private', 'shared', 'user', 'hook', 'unverified'])
def test_over_retains_interruptions_and_only_names_unambiguous_users(machine, target):
    pc = CALLEE if target in ('user', 'hook') else RETURN
    if target == 'hook':
        hook(machine, pc)
    elif target in ('user', 'shared'):
        point = machine.breakpoint(pc)
    reply(machine, pc=pc, ax=0 if pc == CALLEE else 1, sp=0xfffc if pc == CALLEE else 0xfffe, return_slot=target != 'unverified')
    row = step_rpc(machine, {'mode': 'over'})
    assert row['step_over_completed'] is (target == 'private')
    assert row['stop_reason']['kind'] == ('hook' if target == 'hook' else 'breakpoint')
    if target == 'user':
        assert row['stop_reason']['breakpoint_id'] == point['breakpoint_id']
    else:
        assert 'breakpoint_id' not in row['stop_reason']
    control = row['native_result']['control']
    assert control['released'] and control['breakpoint_id'] not in machine.breakpoints
    if pc == RETURN:
        assert control['breakpoint_id'] in row['native_result']['native_result']['breakpoints']
    assert machine.remote.calls == ['c']


@pytest.mark.parametrize('kind', ['hook', 'return', 'user'])
def test_into_does_not_name_hook_or_dos_helper_as_user(machine, kind):
    if kind == 'hook':
        hook(machine, CALLEE)
    else:
        point = machine.breakpoint(CALLEE)
        if kind == 'return':
            machine._return_breakpoint = point['breakpoint_id']
    reply(machine, command='s', pc=CALLEE)
    row = step_rpc(machine, {'mode': 'into'})
    assert row['outcome'] == row['stop_reason']['kind'] == 'breakpoint'
    assert row['stop_reason'].get('breakpoint_id') == (point['breakpoint_id'] if kind == 'user' else None)
    assert machine.remote.calls == ['s']


@pytest.mark.parametrize('outcome,signal', [('timeout', b'S02'), ('exception', b'S0b'), ('exited', b'W00')])
def test_no_retry_or_reclassification_of_non_step(machine, outcome, signal):
    reply(machine, command='s', reply=signal, timed_out=outcome == 'timeout')
    row = step_rpc(machine, {'mode': 'into'})
    assert row['outcome'] == row['stop_reason']['kind'] == outcome
    assert row['timed_out'] is (outcome == 'timeout')
    assert row['native_result']['session']['stop_reason']['native_reply'] == signal.decode()
    assert machine.remote.calls == ['s']


@pytest.mark.parametrize('change', ['vm', 'signal', 'unknown', 'missing'])
def test_failed_projection_preserves_observation_without_retry(machine, change):
    original = machine.step
    reply(machine, command='s', pc=CALLEE)

    def dispatch(**kwargs):
        result = original(**kwargs)
        stop = result['session']['stop_reason']
        if change == 'vm':
            machine.vm = SimpleNamespace()
        elif change == 'signal':
            stop['native_reply'] = 'T02'
        elif change == 'unknown':
            stop['classification_complete'] = False
        else:
            del result['registers']
        return result

    machine.step = dispatch
    with pytest.raises(DebuggerError) as caught:
        step_rpc(machine, {'mode': 'into'})
    assert caught.value.result['outcome'] == 'step'
    assert machine.remote.calls == ['s']


@pytest.mark.parametrize('drift', ['owner', 'model', 'vector', 'vector-type'])
def test_step_rpc_keeps_interrupted_projection_evidence_without_replay(video_int, drift):
    from fdisbull.qemu_step_over import MOUSE_MODEL

    def pushed(m):
        m.ram[SLOT-4:SLOT+2] = bytes.fromhex('0401 0020 0200')

    dispatch = video_int.step
    reply(video_int, pc=CALL+2, return_slot=False, change=pushed)

    def inconsistent(**kwargs):
        result = dispatch(**kwargs)
        assert result['step_over_completed']
        if drift == 'owner':
            result['control']['owner'] = 'mouse-step-over'
        elif drift == 'model':
            result['model'] = MOUSE_MODEL
        else:
            result['before']['interrupt']['vector'] = 0x33 if drift == 'vector' else 16.0
        return result

    video_int.step = inconsistent
    with pytest.raises(DebuggerError, match='completion evidence') as failure:
        step_rpc(video_int, {'mode': 'over'})
    assert failure.value.result['native_result']['outcome'] == 'breakpoint'
    assert not video_int.breakpoints and video_int.remote.calls == ['c']


@pytest.mark.parametrize('drift', [
    None, 'status', 'boolean', 'unknown', 'owner', 'model', 'missing-after', 'no-queue',
    'queued', 'stale-head', 'changed-front', 'dropped-word', 'bool-key', 'float-key', 'wrong-length', 'missing-suffix',
    'word', 'head', 'tail', 'wrong-ax', 'still-queued', 'float', 'empty', 'native-ax',
])
def test_step_rpc_verifies_keyboard_read_service_before_projecting(keyboard_int, drift):
    m = keyboard_int
    multiple = drift in ('queued', 'stale-head', 'changed-front', 'dropped-word', 'bool-key',
                         'float-key', 'wrong-length', 'missing-suffix')
    if multiple:
        queued_read(m, [0x256b, 0x48e0, 0x266c, 0x1e61])
    else:
        ready_read(m)
    dispatch = m.step

    def observed(**kwargs):
        result = dispatch(**kwargs)
        assert result['step_over_completed']
        if drift in ('status', 'boolean', 'unknown'):
            result['before']['interrupt']['ax'] = {'status': 0x100, 'boolean': False, 'unknown': 0x1000}[drift]
        elif drift == 'owner':
            result['control']['owner'] = 'keyboard-step-over'
        elif drift == 'model':
            result['model'] = 'real16-dos-int16-status-v1'
        elif drift == 'missing-after':
            result.pop('after')
        elif drift == 'no-queue':
            result['after']['keyboard'] = None
        elif drift == 'empty':
            result['before']['interrupt']['keyboard']['head'] = 0x20
        elif multiple:
            before = result['before']['interrupt']['keyboard']
            after = result['after']['keyboard']
            if drift == 'stale-head':
                after['head'] = before['head']
            elif drift == 'changed-front':
                after['front_word'] = 0x4be0
            elif drift == 'dropped-word':
                after['remaining_words'].pop()
            elif drift == 'bool-key':
                before['remaining_words'][1] = True
            elif drift == 'float-key':
                after['remaining_words'][0] = float(after['remaining_words'][0])
            elif drift == 'wrong-length':
                before['tail'] = after['tail'] = 0x26
            elif drift == 'missing-suffix':
                del before['remaining_words']
        elif drift == 'native-ax':
            result['native_result']['registers']['registers']['eax'] = '0x266c'
        elif drift:
            field, value = {'word': ('consumed_word', 0x266c), 'head': ('head', 0x1e),
                            'tail': ('tail', 0x22), 'wrong-ax': ('returned_ax', 0x266c),
                            'still-queued': ('front_word', 0x256b), 'float': ('head', 32.0)}[drift]
            result['after']['keyboard'][field] = value
        return result

    m.step = observed
    if drift in (None, 'queued'):
        result = step_rpc(m, {'mode': 'over'})
        assert result['step_over_completed'] and result['stop_reason']['kind'] == 'breakpoint'
        assert result['native_result']['after']['keyboard']['returned_ax'] == 0x256b
    else:
        with pytest.raises(DebuggerError, match='completion evidence') as failure:
            step_rpc(m, {'mode': 'over'})
        assert failure.value.result['native_result']['outcome'] == 'breakpoint'
    assert not m.breakpoints and m.remote.calls == ['c']


@pytest.mark.parametrize('stale', [False, True])
def test_dos_parent_registers_only_visible_inside_native_evidence(machine, stale):
    termination = dict(code=42, resident=False)
    native = dict(outcome='guest_exit', timed_out=False, registers={'linear_pc': hex(RETURN)},
                  process=dict(state='exited', termination=termination,
                               capture_epoch='old' if stale else machine._runtime_epoch),
                  session=dict(state='stopped', stop_reason=dict(
                      kind='guest_exit', guest_exit=termination, address=hex(RETURN))))
    machine.step = lambda **kwargs: native
    if stale:
        with pytest.raises(DebuggerError, match='DOS return'):
            step_rpc(machine, {'mode': 'into'})
        return
    row = step_rpc(machine, {'mode': 'into'})
    assert row['state'] == 'exited' and row['registers'] is None
    assert row['stop_reason'] == dict(kind='guest_exit', guest_exit=termination)
    assert row['native_result'] is native
