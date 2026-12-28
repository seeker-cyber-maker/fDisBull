"""Same register request at an authored COM breakpoint on both native owners."""
import os
import struct

import pytest

from fdisbull.project import Project
from fdisbull.runtime_observations import _memory_context
from support.dos_process_fixture import digest
from test_qemu_dosbox_parity_native import _launch_qemu, _owned_process, parity_inputs


@pytest.fixture(scope='module', autouse=True)
def require_register_pair(request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Opt in to paired QEMU DOS control RPCs')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert not getattr(request.config.option, 'numprocesses', None)


# B8+rd opcode order. Keep the COM stack inside its allocation.
_VALUES = dict(eax=0x89abcdef, ecx=0x12345678, edx=0xfedcba98, ebx=0x10203040,
               esp=0xff00, ebp=0x81234567, esi=0xdefab001, edi=0x76543210)
_SETUP = (b''.join(struct.pack('<BBI', 0x66, 0xb8 + i, word)
                   for i, word in enumerate(_VALUES.values()))
          + bytes.fromhex('0e 0fa1 0e 0fa9'))  # push cs/pop fs, push cs/pop gs
# cmp ax,ax, stc, cld. Finish with MOV AX,4C2Ah / INT 21h.
_CODE = _SETUP + bytes.fromhex('39c0 f9 fc b82a4c cd21')
_OFFSET = len(_SETUP) + 4


def _exercise(debug, qemu):
    entry = debug.call('state.get_registers', {})
    assert entry['instruction_pointer'] == '0x00000100'
    base = int(entry['segments']['cs'], 16) * 16 + 0x100 if qemu else debug.static_base
    point = debug.breakpoint(base + _OFFSET)
    options = {} if qemu else {'fast_forward': True}
    stop = debug.run(timeout_ms=5000, **options)
    assert stop['outcome'] == 'breakpoint', stop
    regs = debug.call('state.get_registers', {'session_id': debug.session_id})
    assert regs['session_id'] == debug.session_id and type(regs['state_revision']) is int
    assert regs['cpu_mode'] == 'real'
    context = regs['address_context']
    assert regs['code_bits'] == context['code_bits'] == 16
    assert regs['stack_bits'] == context['stack_bits'] == 16
    for key in ('cr0', 'cr3', 'cr4'):
        assert context[key] == f'0x{int(context[key], 16):08X}'
    status = dict(observation_cpu_mode=regs['cpu_mode'], observation_address_context=context)
    assert _memory_context(status, 'linear') == dict(space='linear', cpu_mode='real',
        paging_enabled=False, a20_enabled=context['a20_enabled'])
    assert regs['general'] == {name: f'0x{v:08X}' for name, v in _VALUES.items()}
    assert regs['instruction_pointer'] == f'0x{0x100 + _OFFSET:08X}'
    cs = entry['segments']['cs']
    assert cs == f'0x{int(cs, 16):04X}' and int(cs, 16) > 0
    assert regs['segments'] == dict.fromkeys(('cs', 'ds', 'es', 'ss', 'fs', 'gs'), cs)
    flags = int(regs['flags'], 16)
    assert regs['flags'] == f'0x{flags:08X}'
    public = debug.registers(view='dos')
    assert public['general'] == regs['general'] and public['segments'] == regs['segments']
    assert public['ip'] == regs['instruction_pointer'] and public['cs'] == cs
    assert int(public['project_address'], 16) == debug.project.regions(1)[0].start + _OFFSET
    if qemu:
        assert public['project_mapping']['qualified'] and public['project_mapping']['instruction_size'] == 3
    # Compare only the arithmetic flags and DF established by the guest.
    assert flags & 0xcd5 == 0x45
    if qemu:
        assert context['a20_enabled'] is regs['native_result']['address_state']['a20']
        assert regs['native_result']['linear_pc'] == hex(base + _OFFSET)
        assert regs['native_result']['registers'] == debug.registers()['registers']
    debug.delete_breakpoint(point['breakpoint_id'])
    result = debug.run(timeout_ms=5000, **options)
    assert result['outcome'] == 'guest_exit', result
    if qemu:
        assert result['process']['termination']['code'] == 42
        with pytest.raises(ValueError):
            debug.call('state.get_registers')
    else:
        assert result['session']['stop_reason']['guest_exit']['requested_exit_code'] == 42
    return regs


def test_paired_registers(tmp_path, parity_inputs, record_property):
    binary = tmp_path / 'REGS.COM'
    binary.write_bytes(_CODE)
    with Project.create(tmp_path / 'registers.fdb', binary, image='com') as project:
        project.analyze(max_instructions=64)
        for qemu in (False, True):
            session = (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                       project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox'))
            with session as debug:
                owner = _owned_process(debug, qemu=qemu)
                regs = _exercise(debug, qemu)
            assert owner.poll() == 0 and binary.read_bytes() == _CODE
            backend = 'qemu' if qemu else 'dosbox'
            record_property(backend + '_sha256', digest(parity_inputs[backend]))
            record_property(backend + '_flags', regs['flags'])
            record_property(backend + '_cs', regs['segments']['cs'])
            record_property(backend + '_a20', regs['address_context']['a20_enabled'])
    record_property('register_com_sha256', digest(binary))
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']


@pytest.mark.parametrize('high_load', [False, True])
def test_paired_mz_register_view(tmp_path, parity_inputs, high_load, record_property):
    from test_qemu_dos_register_view_native import observe_mz
    from test_qemu_dosbox_parity_native import _qemu_launch_options
    results = []
    for qemu, name in [(False, 'dosbox'), (True, 'qemu')]:
        directory = tmp_path / name
        options = dict(_qemu_launch_options(parity_inputs), qemu_clock='virtual') if qemu else {'backend':'dosbox'}
        results.append(observe_mz(directory, parity_inputs[name], options, qemu=qemu, high_load=high_load))
        record_property(name + '_sha256', digest(parity_inputs[name]))
    left, right = [digest(tmp_path / name / 'game/VIEW.EXE') for name in ('dosbox', 'qemu')]
    assert left == right and results[0] == results[1] == ((0x20, 0x21, 0x2c), 42)
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
    record_property('source_sha256', left)
    record_property('project_offsets', '20,21,2c')
    record_property('guest_exit', 42)
