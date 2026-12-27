"""Explicit DOS client continue/stop receipts on both local QEMU transports."""
from contextlib import contextmanager
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import process_runtime, process_disk, launch_options, com_address


@pytest.fixture(params=['pipe', 'unix'])
def launch(tmp_path, process_runtime, process_disk, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_EXECUTION_RPC') != '1':
        pytest.skip('Select the native DOS execution RPC checks')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    options = launch_options(process_runtime, process_disk, qemu_transport=request.param, qemu_clock='virtual')

    @contextmanager
    def run(code):
        binary = tmp_path / 'CONTROL.COM'
        binary.write_bytes(code)
        with Project.create(tmp_path / 'control.fdb', binary, image='com') as project:
            project.analyze(max_instructions=20)
            with project.debugger(process_runtime['executable'], tmp_path, **options) as debug:
                owner = debug.vm.process
                assert debug.vm.transport == request.param
                base = com_address(debug.dos_process_info(), 0x100)
                yield debug, base
            assert owner.poll() == 0
        assert binary.read_bytes() == code
        assert digest(process_disk['image']) == process_disk['prepared_sha256']
        assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
        record_property('source_sha256', digest(binary))
        record_property('emulator_sha256', digest(process_runtime['executable']))
        record_property('transport', request.param)

    return run


def execution(debug, ip):
    cs = debug.dos_process_info()['entry']['cs']
    addr = dict(space='segmented', segment=f'0x{cs:04X}', offset=f'0x{ip:08X}')
    return debug.call('breakpoints.create', dict(kind='execution', address=addr))['breakpoint_id']


def wait(debug, start, ms=5000):
    return debug.call('execution.wait', dict(operation_id=start['operation_id'], timeout_ms=ms))


def arrive(debug, kind):
    start = debug.call('execution.continue', dict(session_id=debug.session_id))
    assert start['state'] == 'running'
    row = wait(debug, start)
    assert row['stop_reason']['kind'] == kind and row == wait(debug, start, 0)
    assert row['session_id'] == debug.session_id
    assert row['native_stop']['native_reply'].startswith(('T05', 'S05'))
    assert row['stop_reason'] == debug.call('session.status')['last_stop']
    return row


def test_async_execution_watch_and_parent_use_distinct_stop_receipts(launch, record_property):
    # MOV AX,1234h / MOV [0120],AL / NOP / exit 37
    code = bytes.fromhex('b83412 a22001 90 b8254c cd21').ljust(33, b'\0')
    with launch(code) as (debug, base):
        assert debug.call('agent.capabilities')['breakpoints']['async_persistent']
        first = execution(debug, 0x103)
        watch = debug.call('breakpoints.create', dict(kind='w', address=dict(
            space='linear', offset=f'0x{base + 32:08X}')))['breakpoint_id']
        unused = execution(debug, 0x11f)
        stopped = arrive(debug, 'breakpoint')
        assert stopped['stop_reason']['breakpoint_id'] == first
        assert int(debug.registers()['linear_pc'], 16) == base + 3
        assert debug.memory(base + 32, length=1)['hex'] == '00'
        assert debug.call('breakpoints.delete', dict(breakpoint_id=first))['deleted']
        data = arrive(debug, 'watchpoint')
        assert data['stop_reason']['breakpoint_ids'] == [watch]
        assert data['stop_reason']['watched_address'] == hex(base + 32)
        assert 'watch:' in data['native_stop']['native_reply']
        assert debug.memory(base + 32, length=1)['hex'] == '34'
        assert debug.call('breakpoints.delete', dict(breakpoint_id=watch))['deleted']
        assert unused in debug.breakpoints
        done = arrive(debug, 'guest_exit')
        assert done['state'] == 'exited' and done['stop_reason']['guest_exit']['code'] == 37
        assert stopped['state_revision'] < data['state_revision'] < done['state_revision']
        with pytest.raises(ValueError, match='stopped active DOS child'):
            debug.call('agent.capabilities')
        assert debug.call('session.status')['last_stop'] == done['stop_reason']
        record_property('observed_byte', '34')
        record_property('guest_exit', 37)


def test_async_pause_with_a_client_point_leaves_one_live_guest(launch, record_property):
    # MOV byte [0120],55h / JMP $
    code = bytes.fromhex('c606200155 ebfe').ljust(33, b'\0')
    with launch(code) as (debug, base):
        point = execution(debug, 0x11f)
        start = debug.call('execution.continue')
        assert wait(debug, start, 0)['running'] is True and wait(debug, start, 20)['running'] is True
        pause = debug.call('execution.pause')
        row = wait(debug, pause)
        assert row['stop_reason'] == dict(kind='pause') and row == wait(debug, start, 0)
        assert row['native_stop']['native_reply'].startswith(('T02', 'S02'))
        assert debug.memory(base + 32, length=1)['hex'] == '55'
        assert debug.call('breakpoints.delete', dict(breakpoint_id=point))['deleted']
        assert debug.dos_process_info()['state'] == 'active'
        record_property('observed_byte', '55')
