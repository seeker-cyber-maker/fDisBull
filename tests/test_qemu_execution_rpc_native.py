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
                       project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox'))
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


def _client_controls(debug, qemu):
    segment = _word(debug.registers(), 'cs')
    watched = segment * 16 + 0x120
    location = dict(space='segmented', segment=f'0x{segment:04X}', offset='0x00000103')
    first = debug.call('breakpoints.create', dict(kind='execution', once=False,
                                                  address=location))['breakpoint_id']
    data = debug.call('breakpoints.create', dict(kind='w', once=False, address=dict(
        space='linear', offset=f'0x{watched:08X}')))['breakpoint_id']

    def arrive():
        start = debug.call('execution.continue')
        event = _wait(debug, start, 5000)
        assert event['state'] == 'stopped' and not event.get('running')
        assert event == _wait(debug, start, 0)
        return event['stop_reason']

    stopped = arrive()
    assert stopped['kind'] == 'breakpoint' and stopped['breakpoint_id'] == first
    assert _ip(debug.registers()) == 0x103
    original = _memory_bytes(debug, watched, 1, qemu=qemu)
    assert original == b'\0'
    assert debug.call('breakpoints.delete', dict(breakpoint_id=first))['deleted']
    stop = arrive()
    if qemu:
        assert stop['kind'] == 'watchpoint' and stop['breakpoint_ids'] == [data]
        assert int(stop['watched_address'], 16) == watched
    else:
        assert stop['data_access']['access'] == 'w' and int(stop['data_access']['address'], 16) == watched
    changed = _memory_bytes(debug, watched, 1, qemu=qemu)
    assert changed == b'\x34'
    assert debug.call('breakpoints.delete', dict(breakpoint_id=data))['deleted']
    start = debug.call('execution.continue')
    result = _wait(debug, start, 5000)
    assert result['state'] == 'exited' and result['stop_reason']['kind'] == 'guest_exit'
    code = result['stop_reason']['guest_exit']['code' if qemu else 'requested_exit_code']
    assert code == 37
    return original.hex(), changed.hex(), code


def test_paired_continue_to_execution_and_data_controls(tmp_path, parity_inputs, record_property):
    code = bytes.fromhex('b83412 a22001 90 b8254c cd21').ljust(33, b'\0')
    source = tmp_path / 'CONTROL.COM'
    source.write_bytes(code)
    observed = []
    with Project.create(tmp_path / 'both.fdb', source, image='com') as project:
        project.analyze(max_instructions=16)
        for qemu in (False, True):
            session = (_launch_qemu(project, parity_inputs, tmp_path) if qemu else
                       project.debugger(str(parity_inputs['dosbox']), tmp_path, backend='dosbox'))
            with session as debug:
                child = _owned_process(debug, qemu=qemu)
                observed.append(_client_controls(debug, qemu))
            assert child.poll() is not None and source.read_bytes() == code
    assert observed[0] == observed[1] == ('00', '34', 37)
    assert digest(parity_inputs['boot_image']) == parity_inputs['boot_sha256']
    assert digest(parity_inputs['boot']['image']) == parity_inputs['boot']['prepared_sha256']
    record_property('observed', observed[0])
    record_property('source_sha256', digest(source))
    record_property('qemu_sha256', digest(parity_inputs['qemu']))
    record_property('dosbox_sha256', digest(parity_inputs['dosbox']))
