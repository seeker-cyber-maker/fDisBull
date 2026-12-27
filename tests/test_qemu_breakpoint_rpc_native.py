"""Paired persistent segmented traps reached by the same synchronous step requests."""
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_paired_dos_steps_native import PROGRAM
from test_qemu_dosbox_parity_native import (
    _ip, _memory_bytes, _owned_process, _qemu_launch_options, _word, parity_inputs,
)


@pytest.fixture(scope='module', autouse=True)
def require_serial_gate(request):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Requires paired control RPC admission')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1
    assert not getattr(request.config.option, 'numprocesses', None)


def _exercise(debug, qemu):
    registers = debug.registers()
    cs = _word(registers, 'cs')
    assert _ip(registers) == 0x100
    address = dict(space='segmented', segment=f'0x{cs:04x}', offset='0x00000125')
    canonical = dict(address, segment=f'0x{cs:04X}')
    initial = debug.call('breakpoints.list')['breakpoints']
    created = debug.call('breakpoints.create', dict(kind='execution', address=address))
    identifier = created['breakpoint_id']
    assert identifier and created['session_id'] == debug.session_id
    assert created['address'] == canonical and created['kind'] == 'execution'
    assert created['once'] is False
    listed = debug.call('breakpoints.list')
    assert listed['state_revision'] == created['state_revision']
    rows = [row for row in listed['breakpoints'] if row['breakpoint_id'] == identifier]
    assert len(rows) == 1 and rows[0]['kind'] == 'execution'
    assert rows[0]['enabled'] and rows[0]['once'] is False
    if qemu:
        assert rows[0]['address'] == dict(space='linear', offset=hex(cs * 16 + 0x125))
        assert rows[0]['rpc_address'] == created['alias']['rpc_address'] == canonical
        assert created['native_result']['breakpoint_id'] == identifier
    else:
        assert rows[0]['address'] == canonical
    for ip in [0x103, 0x106, 0x109, 0x10B]:
        step = debug.call('execution.step', dict(mode='into'))
        assert step['stop_reason']['kind'] == 'step' and _ip(step['registers']) == ip
    stop = debug.call('execution.step', dict(mode='over'))
    assert stop['stop_reason']['kind'] == 'breakpoint'
    assert stop['stop_reason']['breakpoint_id'] == identifier
    if qemu:
        assert stop['step_over_completed'] is False
    regs = debug.registers()
    data = _memory_bytes(debug, cs * 16 + 0x130, 4, qemu=qemu)
    observed = (_ip(regs), _word(regs, 'ax', 'eax', 'rax'), _word(regs, 'bx', 'ebx', 'rbx'), data)
    assert observed == (0x125, 0x1238, 3, bytes.fromhex('6c240000'))
    removed = debug.call('breakpoints.delete', dict(breakpoint_id=identifier))
    assert removed['deleted'] is True and removed['breakpoint_id'] == identifier
    assert removed['session_id'] == created['session_id']
    assert removed['state_revision'] > stop['state_revision'] > created['state_revision']
    assert debug.call('breakpoints.list')['breakpoints'] == initial
    for ip in [0x126, 0x10E]:
        step = debug.call('execution.step', dict(mode='into'))
        assert step['stop_reason']['kind'] == 'step' and _ip(step['registers']) == ip
    return observed


def test_paired_segmented_breakpoint_rpc(tmp_path, parity_inputs, record_property):
    source = tmp_path / 'TARGET.COM'
    source.write_bytes(PROGRAM)
    results = []
    with Project.create(tmp_path / 'target.fdb', source, image='com') as project:
        project.analyze(max_instructions=32)
        for qemu in (False, True):
            owner = None
            binary = parity_inputs['qemu' if qemu else 'dosbox']
            options = dict(_qemu_launch_options(parity_inputs), qemu_clock='virtual',
                           qemu_retrace='precise') if qemu else {}
            try:
                with project.debugger(str(binary), tmp_path, **options) as debug:
                    owner = _owned_process(debug, qemu=qemu)
                    results.append(_exercise(debug, qemu))
            finally:
                if owner is not None:
                    assert owner.poll() is not None
                assert source.read_bytes() == PROGRAM
    assert results[0] == results[1]
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
    record_property('authored_com_sha256', digest(source))
