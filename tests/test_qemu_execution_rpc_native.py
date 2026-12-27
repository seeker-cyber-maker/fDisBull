"""Identical operation-ID requests on the two real DOS process backends."""
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import com_exit, digest, resident_com
from test_qemu_dosbox_parity_native import (
    _com_fixture, _ip, _launch_qemu, _memory_bytes, _owned_process, _word, parity_inputs,
)

pytestmark = pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_EXECUTION_RPC') != '1',
                                reason='Opt in to paired asynchronous DOS process control')


def _wait(debug, operation, timeout):
    return debug.call('execution.wait', dict(operation_id=operation['operation_id'], timeout_ms=timeout))


def _exercise(debug, scenario, qemu):
    registers = debug.registers()
    psp = _word(registers, 'cs')
    start = debug.call('execution.continue')
    assert start['state'] == 'running' and start['session_id'] == debug.session_id
    assert type(start['operation_id']) is str and start['operation_id']
    if scenario == 'loop':
        for delay in (0, 15):
            pending = _wait(debug, start, delay)
            assert pending['running'] is True and 'stop_reason' not in pending
            assert pending['session_id'] == start['session_id']
        pause = debug.call('execution.pause')
        assert pause['operation_id'] != start['operation_id'] and 'state' not in pause
        result = _wait(debug, pause, 3000)
    else:
        result = _wait(debug, start, 5000)
    assert result.get('running', False) is False and result['session_id'] == start['session_id']
    assert type(result['state_revision']) is int
    assert result == _wait(debug, start, 0)
    reason = result['stop_reason']
    if scenario == 'loop':
        assert result['state'] == 'stopped' and reason['kind'] == 'pause'
        registers = debug.registers()
        assert registers['cpu_mode'] == 'real'
        # QMP stop can arrive while an interrupt handler is running. The
        # selected DOS process and its authored RAM word are the comparison.
        if qemu:
            assert debug.dos_process_info()['state'] == 'active'
        else:
            assert _ip(registers) == 0x10a
        assert _memory_bytes(debug, 16*psp+0x120, 2, qemu=qemu) == b'\x35\x12'
        return 'pause', 0x1235
    assert result['state'] == 'exited'
    assert reason['kind'] == ('guest_tsr' if scenario == 'resident' else 'guest_exit')
    report = reason['guest_exit']
    assert int(report['psp'], 16) == psp and int(report['parent_psp'], 16) != psp
    assert report['resident'] is (scenario == 'resident')
    if qemu:
        assert 'requested_exit_code' not in report
        assert 'AH=4Dh' in report['source']
        assert debug.dos_process_info()['termination']['code'] == report['code']
    code = report['code' if qemu else 'requested_exit_code']
    assert code == 37
    return reason['kind'], code


@pytest.mark.parametrize('scenario', ['loop', 'normal', 'resident'])
def test_operation_pair(tmp_path, parity_inputs, scenario, record_property):
    source = {'loop':_com_fixture(), 'normal':com_exit(37), 'resident':resident_com()[0]}[scenario]
    binary = tmp_path / 'OP.COM'
    binary.write_bytes(source)
    observed = []
    with Project.create(tmp_path / 'op.fdb', binary, image='com') as project:
        for qemu in (False, True):
            session = (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                       project.debugger(str(parity_inputs['dosbox']), tmp_path))
            with session as debug:
                child = _owned_process(debug, qemu=qemu)
                observed.append(_exercise(debug, scenario, qemu))
            assert child.poll() is not None and binary.read_bytes() == source
    assert observed[0] == observed[1]
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
    record_property('paired_stop', observed[0][0])
    record_property('authored_com_sha256', digest(binary))
    record_property('qemu_sha256', digest(parity_inputs['qemu']))
    record_property('dosbox_sha256', digest(parity_inputs['dosbox']))
