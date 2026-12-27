"""One bounded fallthrough observation of a mapped DOS loop."""
import pytest

from fdisbull.debug_errors import DebuggerError
from fdisbull.qemu_step_rpc import step_rpc
from test_qemu_step_over import BASE, CALL, machine, reply, video_int
from test_qemu_step_transfer import arrange


def loop(m, *, cx=3, flags=2, body='43 90', opcode='e2fc'):
    m = arrange(m, opcode, cx=cx, flags=flags)
    code = bytes.fromhex(body)
    assert len(code) == 2
    m.ram[CALL-2:CALL] = code
    m.binding['expected_bytes'] = m.binding['project_bytes'] = code + m.binding['project_bytes'][2:]
    return m


def finish(m, *, cx=0, flags=2, pc=CALL+2, change=None, **extra):
    def observed(machine):
        machine.bank.update(ecx=hex(cx), eflags=hex(flags))
        machine.observed_flags = flags
        if change:
            change(machine)
    reply(m, pc=pc, return_slot=False, change=observed, **extra)


@pytest.mark.parametrize('initial', [0, 1, 2, 0xffff, 0xa5a50001])
def test_one_continue_to_verified_loop_fallthrough(video_int, initial):
    m = loop(video_int, cx=initial)
    finish(m, cx=initial & 0xffff0000)
    response = step_rpc(m, {'mode': 'over'})
    assert response['step_over_completed'] and response['outcome'] == 'breakpoint'
    assert 'breakpoint_id' not in response['stop_reason']
    result = response['native_result']
    assert result['kind'] == 'loop' and result['model'] == 'real16-dos-loop-over-v1'
    assert result['instruction_completed'] is None
    assert result['before']['loop']['cx'] == (initial & 0xffff)
    assert result['before']['loop']['body_ip'] == 0x100
    assert result['after']['cx'] == 0 and result['after']['linear'] == CALL+2
    assert result['control']['released'] and result['control']['owner'] == 'loop-step-over'
    assert m.remote.calls == ['c'] and not m.breakpoints


@pytest.mark.parametrize('fault', ['source', 'body', 'fallthrough', 'mapping', 'prefix', 'tf', 'branch',
                                   'split', 'forward', 'self', 'truncated', 'hook', 'tracker'])
def test_unsupported_loops_do_not_install_a_control(video_int, fault):
    m = loop(video_int, flags=0x102 if fault == 'tf' else 2,
             opcode={'prefix': '67e2fb', 'forward': 'e206', 'self': 'e2fe', 'split': 'e2fd'}.get(fault, 'e2fc'),
             body={'branch': 'eb02', 'split': 'b401', 'truncated': '90e8'}.get(fault, '4390'))
    if fault in ('source', 'body', 'fallthrough'):
        m.ram[CALL+{'source':1, 'body':-2, 'fallthrough':2}[fault]] ^= 1
    if fault == 'mapping':
        m.source['source_mapping']['live_ranges'][0]['runtime_address'] += 1
    if fault == 'hook':
        m._qemu_hooks = {'unknown': {}}
    if fault == 'tracker':
        m._automatic_runtime_tracker = object()
    with pytest.raises(ValueError):
        m.step(mode='over', timeout_ms=100)
    assert not m.vm.closed and not m.remote.requests and not m.remote.calls and not m.events


@pytest.mark.parametrize('fault', ['operator', 'shared', 'counter', 'flags', 'stack', 'body',
                                   'mapping', 'trap', 'timeout', 'unknown', 'fallthrough'])
def test_competing_or_uncorroborated_loop_stop_never_replays(video_int, fault):
    m = loop(video_int, cx=1 if fault == 'flags' else 3)
    pc = CALL-2 if fault == 'operator' else CALL+2
    if fault in ('operator', 'shared'):
        operator = m.breakpoint(pc)['breakpoint_id']
    def drift(machine):
        if fault == 'body':
            machine.ram[CALL-1] ^= 1
        if fault == 'mapping':
            machine.source['source_mapping']['live_ranges'][0]['length'] -= 1
        if fault == 'fallthrough':
            machine.ram[CALL+2] ^= 1
    finish(m, pc=pc, cx=1 if fault == 'counter' else 0,
           flags={'flags':0x42, 'trap':0x102}.get(fault, 2),
           sp=0xfffc if fault == 'stack' else 0xfffe,
           reply=b'T02thread:01;' if fault == 'unknown' else b'T05thread:01;',
           timed_out=fault == 'timeout', change=drift)
    result = m.step(mode='over', timeout_ms=100)
    assert not result['step_over_completed'] and result['reason']
    assert result['control']['released'] and m.remote.calls == ['c']
    if fault in ('operator', 'shared'):
        assert operator in result['native_result']['breakpoints'] and list(m.breakpoints) == [operator]
    else:
        assert not m.breakpoints
    assert not m.vm.closed


def with_call(m, prologue='90', epilogue='90'):
    # Body at 0100h, near CALL to 0110h, then LOOP and a 3-byte fallthrough.
    start = bytes.fromhex(prologue)
    body = start + b'\xe8' + (0x10-len(start)-3).to_bytes(2, 'little') + bytes.fromhex(epilogue)
    program = body + bytes([0xe2, 254-len(body)]) + bytes.fromhex('b8004c cd21')
    program = program.ljust(16, b'\x90') + b'\xc3'
    arrange(m, 'e2fc')
    m.pc = BASE+0x100+len(body)
    m.ram[BASE+0x100:BASE+0x100+len(program)] = program
    m.binding.update(project_bytes=program, expected_bytes=program)
    m.binding['mapping']['module_size'] = len(program)
    m.source['source_mapping']['live_ranges'][0]['length'] = len(program)
    return m


@pytest.mark.parametrize('prologue,epilogue', [('50','58'), ('44','4c'), ('6644','664c'), ('8be5','90')])
def test_loop_rejects_a_changed_call_slot_before_arming(video_int, prologue, epilogue):
    m = with_call(video_int, prologue, epilogue)
    # The original stack word is in range but a PUSH before the CALL
    # would move the return address below the allocation.
    m.sp = 2
    with pytest.raises(ValueError, match='stack'):
        m.step(mode='over', timeout_ms=100)
    assert not m.vm.closed and not m.remote.requests and not m.remote.calls


@pytest.mark.parametrize('altered', [False, True])
def test_subroutine_entry_cannot_overlap_a_multibyte_exit(video_int, altered):
    m = with_call(video_int)
    finish(m, pc=m.pc+2)
    run = m.step

    def changed(**kwargs):
        r = run(**kwargs)
        if altered:
            before = r['before']
            before['body']['bytes'] = '90e8040090'
            before['callee'] = dict(ip=0x108, address=BASE+0x108, bytes='004ccd')
        return r

    m.step = changed
    if altered:
        with pytest.raises(DebuggerError, match='completion evidence'):
            step_rpc(m, {'mode': 'over'})
    else:
        assert step_rpc(m, {'mode': 'over'})['step_over_completed']
    assert not m.vm.closed and m.remote.calls == ['c'] and not m.breakpoints


@pytest.mark.parametrize('field', ['cx', 'body', 'opcode', 'entry', 'sp', 'owner', 'pc', 'flags', 'identity'])
def test_projection_refuses_forged_loop_completion(video_int, field):
    m = loop(video_int)
    finish(m)
    run = m.step
    def changed(**kwargs):
        r = run(**kwargs)
        if field == 'cx':
            r['after']['cx'] = False
        elif field == 'body':
            r['before']['body']['bytes'] = 'eb01'
        elif field == 'opcode':
            r['before']['instruction']['bytes'] = 'e2f0'
        elif field == 'entry':
            r['before']['loop']['body_ip'] += 1
        elif field == 'sp':
            r['after']['sp'] -= 2
        elif field == 'owner':
            r['control']['owner'] = 'call-step-over'
        elif field == 'pc':
            r['before']['fallthrough']['address'] += 1
        elif field == 'identity':
            r['control']['address'] = '0x0'
        else:
            r['after']['flags'] ^= 0x40
        return r
    m.step = changed
    with pytest.raises(DebuggerError, match='completion evidence'):
        step_rpc(m, {'mode': 'over'})
    assert not m.vm.closed and m.remote.calls == ['c'] and not m.breakpoints
