"""One mapped real-mode branch or near return, using the stopped CPU peer."""
from copy import deepcopy

import pytest

from fdisbull.debug_errors import DebuggerError
from fdisbull.qemu_step_rpc import step_rpc
from test_qemu_step_over import BASE, CALL, SLOT, machine, reply, video_int


TARGET = BASE + 0x10a


def arrange(m, code, *, flags=2, cx=2):
    raw = bytes.fromhex(code)
    program = b'\x90\x90' + raw.ljust(13, b'\x90')
    m.ram[BASE+0x100:BASE+0x100+len(program)] = program
    m.source['source_mapping']['live_ranges'][0]['length'] = len(program)
    m.binding.update(project_bytes=program, expected_bytes=program)
    m.binding['mapping']['module_size'] = len(program)
    m.observed_flags = flags
    m.bank.update(eflags=hex(flags), ecx=hex(cx))
    if code == 'c3':
        m.sp = 0xfffc
        m.ram[SLOT:SLOT+2] = bytes.fromhex('0a01')
    return m


def stop(m, pc=TARGET, *, sp=0xfffe, change=None):
    reply(m, command='s', pc=pc, sp=sp, ax=m.ax, return_slot=False, change=change)


# Each pair is a condition and its inverse. Exercise both displacement widths.
@pytest.mark.parametrize(('op', 'yes', 'no'), [
    (0, 0x800, 0), (2, 1, 0), (4, 0x40, 0), (6, 1, 0x80), (6, 0x40, 0),
    (8, 0x80, 0), (10, 4, 0), (12, 0x80, 0x880), (12, 0x800, 0),
    (14, 0x40, 0), (14, 0x80, 0x880),
])
def test_condition_and_inverse_match_one_observed_native_step(video_int, op, yes, no):
    m = video_int
    for wide in (False, True):
        for invert in (False, True):
            for flags in (yes, no):
                condition = op + invert
                code = f'0f{0x80+condition:02x}0400' if wide else f'{0x70+condition:02x}06'
                m.pc = CALL
                arrange(m, code, flags=flags | 2)
                taken = (flags == yes) != invert
                dest = TARGET if taken else CALL + len(bytes.fromhex(code))
                stop(m, dest)
                count = len(m.remote.calls)
                r = m.step(mode='over', timeout_ms=100)
                assert m.remote.calls[count:] == ['s'] and not m.remote.requests
                assert r['model'] == 'real16-dos-near-transfer-v1' and r['kind'] == 'transfer'
                assert r['step_over_completed'] and r['instruction_completed'] is None
                assert r['before']['transfer']['expected_taken'] is taken
                assert r['after']['linear'] == dest and r['after']['sp'] == 0xfffe
                assert r['control'] is None and r['outcome'] == 'step'


@pytest.mark.parametrize(('code', 'cx', 'pc'), [
    ('e306', 0, TARGET), ('e306', 0x10000, TARGET), ('e306', 1, CALL+2),
    ('eb06', 3, TARGET), ('e90500', 7, TARGET), ('ebfc', 3, CALL-2), ('c3', 9, TARGET),
])
def test_transfer_reply_uses_coherent_stopped_registers(video_int, code, cx, pc):
    m = arrange(video_int, code, cx=cx)
    stop(m, pc)
    response = step_rpc(m, {'mode': 'over'})
    assert response['step_over_completed'] and response['outcome'] == 'step'
    assert int(response['registers']['instruction_pointer'], 16) == pc - BASE
    result = response['native_result']
    assert result['after']['sp'] == result['before']['transfer']['expected_sp'] == 0xfffe
    if code == 'c3':
        assert result['before']['return_slot'] == dict(address=SLOT, before_hex='0a01')
    assert m.remote.calls == ['s'] and not m.remote.requests


@pytest.mark.parametrize('code', [
    'ebfe', '75fe', '7500', '75ff', 'e9feff', 'e90080', 'e9007f',
    'e206', 'e106', 'e006', 'ffe0', 'ea0a010020', 'ff260a01', 'cb', 'c20200',
    '66c3', 'f3c3', '2e7505', '667505', '67e305', '66e901000000',
])
def test_ambiguous_wrapped_prefixed_and_unmapped_transfers_never_run(video_int, code):
    m = arrange(video_int, code)
    with pytest.raises(ValueError):
        m.step(mode='over', timeout_ms=100)
    assert not m.vm.closed and not m.events and not m.remote.calls and not m.remote.requests


@pytest.mark.parametrize('fault', [
    'tf', 'source', 'target', 'alternate', 'target-span', 'mapping', 'binding',
    'return-wrap', 'return-unmapped', 'return-outside', 'return-code', 'tracker',
])
def test_unverified_sources_and_pop_addresses_refuse_before_dispatch(video_int, fault):
    m = arrange(video_int, 'c3' if fault.startswith('return-') else '7506')
    if fault == 'tf':
        m.observed_flags = 0x102
        m.bank['eflags'] = '0x102'
    elif fault in ('source', 'target', 'alternate'):
        address = {'source': CALL, 'target': TARGET, 'alternate': CALL+2}[fault]
        m.ram[address] ^= 1
    elif fault == 'target-span':
        # An overlapping target begins inside the full fallthrough instruction.
        m.ram[CALL:CALL+5] = bytes.fromhex('7501 b89090')
        m.binding['project_bytes'] = m.binding['expected_bytes'] = bytes(m.ram[CALL-2:CALL+13])
    elif fault == 'mapping':
        m.source['source_mapping']['live_ranges'][0]['length'] = 5
    elif fault == 'binding':
        m.binding['capture_epoch'] = 'previous'
    elif fault == 'return-wrap':
        m.sp = 0xfffe
        m.ram[BASE+0xfffe:BASE+0x10000] = bytes.fromhex('0a01')
    elif fault == 'return-unmapped':
        m.ram[SLOT:SLOT+2] = bytes.fromhex('3301')
    elif fault == 'return-outside':
        m.source['allocation']['end'] = SLOT + 1
        m.binding['identity']['process']['allocation'] = deepcopy(m.source['allocation'])
    elif fault == 'return-code':
        m.sp = 0x10a
        m.ram[TARGET:TARGET+2] = bytes.fromhex('0a01')
        m.binding['project_bytes'] = m.binding['expected_bytes'] = bytes(m.ram[CALL-2:CALL+13])
    else:
        m._automatic_internal_pending = {'status': 'pending'}
    with pytest.raises(ValueError):
        m.step(mode='over', timeout_ms=100)
    assert not m.remote.calls and not m.remote.requests and not m.events and not m.vm.closed


@pytest.mark.parametrize('drift', ['other-branch', 'flags', 'counter', 'sp', 'word',
                                   'source', 'alternate', 'target', 'capture', 'breakpoint'])
def test_different_first_stop_never_completes_or_replays(video_int, drift):
    code = 'c3' if drift in ('sp', 'word') else '7506'
    m = arrange(video_int, code)
    if drift == 'breakpoint':
        identifier = m.breakpoint(TARGET)['breakpoint_id']

    def changed(current):
        if drift == 'flags':
            current.observed_flags = 0x42
            current.bank['eflags'] = '0x42'
        if drift == 'counter':
            current.bank['ecx'] = '0x4'
        if drift == 'capture':
            current.source['capture_epoch'] = 'new'
        if drift in ('source', 'alternate', 'target', 'word'):
            current.ram[{'source': CALL, 'alternate': CALL+2, 'target': TARGET, 'word': SLOT}[drift]] ^= 1

    stop(m, CALL+2 if drift == 'other-branch' else TARGET,
         sp=0xfffc if drift == 'sp' else 0xfffe, change=changed)
    r = m.step(mode='over', timeout_ms=100)
    assert not r['step_over_completed'] and r['reason'] and r['control'] is None
    assert r['outcome'] == r['native_result']['outcome'] == ('breakpoint' if drift == 'breakpoint' else 'step')
    if drift == 'breakpoint':
        assert list(m.breakpoints) == r['native_result']['breakpoints'] == [identifier]
    assert m.remote.calls == ['s'] and not m.vm.closed


@pytest.mark.parametrize('field', [
    'model', 'after', 'plan', 'stack', 'control', 'register', 'kind', 'both', 'missing',
    'target', 'offset', 'stop', 'fallthrough', 'invented', 'native-pc', 'size',
])
def test_projection_refuses_changed_transfer_receipt_without_replay(video_int, field):
    m = arrange(video_int, '7506' if field == 'fallthrough' else 'c3')
    stop(m)
    dispatch = m.step

    def changed(**kwargs):
        r = dispatch(**kwargs)
        assert r['step_over_completed']
        if field == 'model':
            r['model'] = 'real16-direct-near-call-v1'
        elif field == 'after':
            r['after']['ip'] ^= 1
        elif field == 'plan':
            r['before']['transfer']['expected_sp'] ^= 2
        elif field == 'control':
            r['control'] = {}
        elif field == 'stack':
            r['before']['return_slot']['before_hex'] = '0b01'
        elif field in ('kind', 'both'):
            r['kind'] = 'native-step'
            if field == 'both':
                r['before']['kind'] = 'native-step'
        elif field == 'missing':
            del r['before']['target']
        elif field == 'target':
            r['before']['target']['address'] ^= 2
        elif field == 'offset':
            r['before']['target']['ip'] ^= 1
        elif field == 'size':
            r['before']['target']['bytes'] = '9090'
        elif field == 'stop':
            r['native_result']['session']['stop_reason']['address'] = hex(CALL)
        elif field == 'native-pc':
            r['native_result']['registers']['linear_pc'] = hex(CALL)
        elif field == 'fallthrough':
            r['before']['fallthrough']['ip'] ^= 1
        elif field == 'invented':
            r['before']['fallthrough'] = r['before']['target']
        else:
            r['native_result']['registers']['registers']['eip'] = '0x10c'
        return r

    m.step = changed
    with pytest.raises(DebuggerError, match='completion evidence'):
        step_rpc(m, {'mode': 'over'})
    assert m.remote.calls == ['s'] and not m.remote.requests
