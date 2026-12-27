"""Persistent DOS client data controls within a real QEMU session and after restore."""
import base64
import os

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import (
    assert_completion, com_address, launch_options, process_disk, process_record, process_runtime,
)


@pytest.fixture
def target(tmp_path, process_runtime, process_disk, request, record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_CONTROL_RPC') != '1':
        pytest.skip('Select the DOS control RPC checks')
    assert os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1'
    assert request.config.option.maxfail == 1 and not getattr(request.config.option, 'numprocesses', None)
    tool = os.environ['FDISBULL_QEMU_IMG']
    code, access = request.param
    program = bytes.fromhex(code + ' b44c cd21').ljust(32, b'\x90') + b'\x37'
    root = tmp_path / 'game'
    root.mkdir()
    path = root / 'BYTE.COM'
    path.write_bytes(program)
    opts = launch_options(process_runtime, process_disk, qemu_clock='virtual', qemu_checkpoint_tool=tool)
    with Project.create(tmp_path / 'byte.fdb', path, image='com') as project:
        project.analyze(max_instructions=16)
        with project.debugger(process_runtime['executable'], root, **opts) as debug:
            initial = debug.vm.process
            addr = com_address(process_record(debug), 0x120)
            location = dict(space='linear', offset=f'0x{addr:08x}')
            point = debug.call('breakpoints.create', dict(session_id=debug.session_id, kind=access, address=location))
            assert point['session_id'] == debug.session_id and point['kind'] == access and not point['once']
            assert point['address'] == dict(space='linear', offset=f'0x{addr:08X}')
            yield debug, addr, point['breakpoint_id'], access
            final = debug.vm.process
        assert initial.poll() == final.poll() == 0
    assert path.read_bytes() == program
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    assert digest(process_runtime['boot_image']) == process_disk['source_sha256']
    record_property('program_sha256', digest(path))
    record_property('qemu_sha256', digest(process_runtime['executable']))


def stopped_byte(debug, addr, point, access, expected, *, single=False):
    if single:
        row = debug.call('execution.step', dict(mode='into'))
        native = row['native_result']
    else:
        native = debug.run(timeout_ms=10000)
    assert native['outcome'] == 'watchpoint', native['session']['stop_reason']
    stop = debug.call('session.status')['last_stop']
    assert stop['kind'] == 'watchpoint'
    if single:
        assert stop == row['stop_reason']
    assert stop['watched_address'] == hex(addr) and stop['watch_access'] == access
    assert stop['breakpoint_ids'] == [point]
    assert native['stop']['instruction_completed'] is None
    now = debug.clock_observe()['virtual_ns']
    assert debug.call('session.status')['last_stop'] == stop
    read = debug.call('memory.read', dict(address=dict(space='linear', offset=f'0x{addr:08X}'), length=1))
    assert base64.b64decode(read['data_base64'], validate=True) == bytes([expected])
    assert debug.clock_observe()['virtual_ns'] == now


WRITES = 'c606200142 c606200143 a02001'
READS = 'a02001 a02001'
BOTH = 'c606200142 a02001'


@pytest.mark.parametrize('target,first,second', [
    ((WRITES, 'w'), 0x42, 0x43), ((READS, 'r'), 0x37, 0x37), ((BOTH, 'rw'), 0x42, 0x42),
], indirect=['target'])
def test_persistent_byte_stop_observed_twice(target, first, second, record_property):
    debug, addr, point, access = target
    with pytest.raises(ValueError, match='overlaps'):
        debug.breakpoint(addr - 1, length=2, access='rw')
    stopped_byte(debug, addr, point, access, first)
    stopped_byte(debug, addr, point, access, second)
    removed = debug.call('breakpoints.delete', dict(breakpoint_id=point, session_id=debug.session_id))
    assert removed['deleted'] and removed['breakpoint_id'] == point
    assert_completion(debug, debug.run(timeout_ms=10000), exit_code=second)
    record_property('observed_bytes', bytes([first, second]).hex())


@pytest.mark.parametrize('target', [(WRITES, 'w')], indirect=True)
def test_single_step_watch_keeps_a_separate_native_trap(target, record_property):
    debug, addr, point, access = target
    # An execution trap at the post-write PC must not be named as a data hit.
    coincident = debug.breakpoint(addr - 0x20 + 5)['breakpoint_id']
    stopped_byte(debug, addr, point, access, 0x42, single=True)
    assert debug.delete_breakpoint(coincident)['deleted']
    before = debug.registers()
    # Some native builds deliver another SIGTRAP at this PC before the
    # next access. Surface it to the caller with no hidden continuation.
    result = debug.run(timeout_ms=10000)
    separate = result['outcome'] == 'stopped'
    if separate:
        raw = result['session']['stop_reason']
        assert raw['native_reply'][:3] in ('S05', 'T05') and raw['breakpoint_ids'] == []
        assert debug.registers() == before and debug.memory(addr, length=1)['hex'] == '42'
        last = debug.call('session.status')['last_stop']
        assert last == dict(kind='stopped', address=dict(space='linear', offset=before['linear_pc']))
        from fdisbull.z_qemu_samples import sample_contexts
        held = sample_contexts(debug, probes=1)
        assert held['status'] == 'stopped' and held['completed_probes'] == 0 and held['stop'] == last
        assert debug.registers() == before
        result = debug.run(timeout_ms=10000)
    assert result['outcome'] == 'watchpoint'
    assert debug.call('session.status')['last_stop']['breakpoint_ids'] == [point]
    assert debug.memory(addr, length=1)['hex'] == '43'
    assert debug.call('breakpoints.delete', dict(breakpoint_id=point))['deleted']
    assert_completion(debug, debug.run(timeout_ms=10000), exit_code=0x43)
    record_property('separate_native_trap', separate)


@pytest.mark.parametrize('target', [(WRITES, 'w')], indirect=True)
def test_restore_preserves_data_stop_but_retires_the_old_client_id(target, record_property):
    debug, addr, point, access = target
    sid, old = debug.session_id, debug.vm.process
    stopped_byte(debug, addr, point, access, 0x42)
    saved = debug.call('state.save', dict(session_id=sid))
    assert debug.call('breakpoints.delete', dict(breakpoint_id=point))['deleted']
    loaded = debug.call('state.load', dict(session_id=sid, artifact=saved['artifact'], sha256=saved['sha256']))
    assert loaded['source_binding_restored'] and old.poll() == 0 and debug.session_id != sid
    fresh = loaded['native_result']['controls']['breakpoints'][point]
    assert fresh != point
    aliases = debug.call('breakpoints.list')['breakpoints']
    rebound = [row for row in aliases if row['breakpoint_id'] == fresh]
    assert len(rebound) == 1 and rebound[0]['access'] == 'w' and 'rpc_address' not in rebound[0]
    for session, identifier in [(sid, point), (debug.session_id, point), (debug.session_id, fresh)]:
        with pytest.raises(ValueError):
            debug.call('breakpoints.delete', dict(session_id=session, breakpoint_id=identifier))
    assert debug.call('breakpoints.list')['breakpoints'] == aliases
    stopped_byte(debug, addr, fresh, access, 0x43)
    assert debug.delete_breakpoint(fresh)['deleted']
    assert_completion(debug, debug.run(timeout_ms=10000), exit_code=0x43)
    record_property('restored_byte', '43')
    record_property('checkpoint_sha256', saved['sha256'])
