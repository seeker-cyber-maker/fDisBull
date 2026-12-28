"""One DOS debugger consumer from startup to return with no backend branches."""
import base64
import os

import pytest

from fdisbull.project import Project
from fdisbull.runtime_observations import _memory_context, _paused, _read, _same_stop
from support.dos_process_fixture import digest
from test_qemu_dosbox_parity_native import _owned_process, _qemu_launch_options, parity_inputs


# 0100 MOV AX,3039h / MOV BX,6 / CALL 0120h / MOV AX,4C25h / INT 21h
# 0120 ADD AX,BX / MOV [0140h],AX / RET
PROGRAM = (bytes.fromhex('b83930 bb0600 e81700 b8254c cd21').ljust(32, b'\x90')
           + bytes.fromhex('01d8 a34001 c3')).ljust(0x42, b'\0')


def _exercise(debug):
    def call(name, **params):
        result = debug.call(name, params)
        assert result['session_id'] == debug.session_id
        assert type(result['state_revision']) is int
        return result

    def step(mode, kind):
        observed = call('execution.step', mode=mode)
        assert observed['stop_reason']['kind'] == kind
        status = call('session.status')
        assert status['last_stop'] == observed['stop_reason']
        assert status['state'] == 'stopped'
        fresh = call('state.get_registers')
        for name in ('general','segments','instruction_pointer','code_bits','stack_bits','address_context'):
            assert observed['registers'][name] == fresh[name]
        return observed

    first = call('session.status')
    assert first['state'] == 'stopped' and first['last_stop']['kind'] == 'startup'
    entry = call('state.get_registers')
    assert entry['instruction_pointer'] == '0x00000100'
    cs = entry['segments']['cs']
    assert cs == first['last_stop']['address']['segment'] == entry['segments']['ds']
    base = int(cs, 16) * 16
    def address(ip):
        return dict(space='segmented', segment=cs, offset=f'0x{ip:08X}')

    marker = call('breakpoints.create', kind='execution', address=address(0x125))
    identifier = marker['breakpoint_id']
    rows = call('breakpoints.list',session_id=debug.session_id)['breakpoints']
    matching = [r for r in rows if r['breakpoint_id'] == identifier]
    assert len(matching) == 1 and matching[0]['enabled'] and not matching[0]['once']
    assert matching[0].get('rpc_address', matching[0]['address']) == address(0x125)
    for ip in (0x103, 0x106):
        step('into', 'step')
        assert int(call('state.get_registers')['instruction_pointer'],16) == ip

    stop = step('over', 'breakpoint')
    assert stop['stop_reason']['breakpoint_id'] == identifier
    before = _paused(debug)
    assert _memory_context(before,'linear')['paging_enabled'] is False
    regs = call('state.get_registers')
    assert regs['instruction_pointer'] == '0x00000125'
    # The COM writes only AX. A DOS loader may leave arbitrary upper bits.
    eax = int(regs['general']['eax'], 16)
    assert eax & 0xffff == 0x303f and eax >> 16 == int(entry['general']['eax'], 16) >> 16
    sp = int(regs['general']['esp'],16) & 0xffff
    assert sp + 2 == int(entry['general']['esp'],16) & 0xffff
    assert _read(debug, base + sp, 2) == bytes.fromhex('0901')
    memory = call('memory.read', address=address(0x140), length=2)
    stored = base64.b64decode(memory['data_base64'], validate=True)
    assert stored == _read(debug, base + 0x140, 2) == bytes.fromhex('3f30')
    _same_stop(before, _paused(debug))

    assert call('breakpoints.delete', breakpoint_id=identifier)['deleted'] is True
    assert all(r['breakpoint_id'] != identifier for r in call('breakpoints.list')['breakpoints'])
    assert call('session.status')['last_stop'] == stop['stop_reason']
    step('into', 'step')
    assert call('state.get_registers')['instruction_pointer'] == '0x00000109'
    op = call('execution.continue')
    end = call('execution.wait', operation_id=op['operation_id'], timeout_ms=5000)
    assert end['state'] == 'exited' and end['stop_reason']['kind'] == 'guest_exit'
    terminal = call('session.status')
    assert terminal['state'] == 'exited' and terminal['last_stop'] == end['stop_reason']
    info = terminal['last_stop']['guest_exit']
    code = info.get('requested_exit_code', info.get('code'))
    assert code == 37 and not info['resident'] and int(info['psp'], 16) == int(cs, 16)
    return regs['instruction_pointer'], stored.hex(), code


def _run(tmp_path, binary, *, runtime=None):
    source = tmp_path / 'CONTROL.COM'
    source.write_bytes(PROGRAM)
    opts = {'backend': 'dosbox'} if runtime is None else dict(_qemu_launch_options(runtime),
                                           qemu_clock='virtual', qemu_retrace='precise')
    with Project.create(tmp_path/'control.fdb', source, image='com') as project:
        project.analyze(max_instructions=32)
        with project.debugger(str(binary), tmp_path, **opts) as debug:
            child = _owned_process(debug, qemu=runtime is not None)
            observed = _exercise(debug)
        assert child.poll() == 0 and source.read_bytes() == PROGRAM
    return observed


@pytest.mark.skipif(not os.environ.get('FDISBULL_DOSBOX'), reason='Needs DOSBox-X')
def test_dosbox_control_reference(tmp_path):
    assert _run(tmp_path, os.environ['FDISBULL_DOSBOX']) == ('0x00000125', '3f30', 37)


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1',
                    reason='Requires paired stopped controls')
def test_paired_public_control_sequence(tmp_path, parity_inputs, request, record_property):
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option,'numprocesses',None)
    for name in ('dosbox','qemu'):
        (tmp_path/name).mkdir()
    reference = _run(tmp_path/'dosbox', parity_inputs['dosbox'])
    machine = _run(tmp_path/'qemu', parity_inputs['qemu'], runtime=parity_inputs)
    assert machine == reference == ('0x00000125', '3f30', 37)
    for role in ('dosbox','qemu'):
        record_property(role+'_sha256', digest(parity_inputs[role]))
    record_property('com_sha256', digest(tmp_path/'qemu'/'CONTROL.COM'))
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
