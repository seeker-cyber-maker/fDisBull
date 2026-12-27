"""Ordered stopped DOS diagnostics using the same source and local client requests."""
import hashlib
import os
import re
import shutil

import pytest

from fdisbull.dosbox_rpc import DebuggerError
from fdisbull.project import Project
from fdisbull.runtime_source_matching import _Budget, _descriptors
from support.dos_process_fixture import digest
from test_qemu_dos_modes_checkpoint_native import _fixture
from test_qemu_dosbox_parity_native import (
    _launch_qemu, _owned_process, _exit_code, _qemu_launch_options, _word, parity_inputs,
)


def _exercise(debug, qemu):
    def read(limit, cursor=None):
        result = debug.call('debug.output.read', dict(session_id=debug.session_id, cursor=cursor, limit=limit))
        assert result['session_id'] == debug.session_id
        return result

    def command(name):
        result = debug.call('debugger.execute_command', dict(session_id=debug.session_id, command=name))
        assert result['session_id'] == debug.session_id and result['accepted']
        assert result['raw_output'] == result['unparsed_output'] and result['parse_status'] == 'failed'
        return result['raw_output']

    initial = debug.registers()
    empty = read(1)
    assert empty['output'] == [] and empty['next_cursor'] is None
    if qemu:
        assert debug.call('agent.capabilities')['diagnostics']['commands'] == ['HELP', 'CPU', 'PIC']
    help_text, cpu, pic = [command(name) for name in ('HELP', 'CPU', 'PIC')]
    assert 'HELP' in help_text
    gdt = re.search(r'GDT base=([0-9A-Fa-f]+) limit=([0-9A-Fa-f]+)', cpu)
    assert gdt and 0 <= int(gdt[2], 16) <= 0xffff
    if qemu:
        assert re.search(r'\b(?:RIP|EIP)=0*100\b', cpu)
        assert all(re.search(rf'(?im)^\s*pic{n}:.*\birr=', pic) for n in (0, 1))
    else:
        assert 'Master interrupt controller' in pic
    first = read(2)
    assert first['next_cursor'] == 'out-2'
    second = read(2, first['next_cursor'])
    assert second['next_cursor'] is None
    rows = first['output'] + second['output']
    assert [r['sequence'] for r in rows] == [1, 2, 3]
    assert [r['message'] for r in rows] == [help_text, cpu, pic]
    assert all(r['level'] == 'info' and r['source'] == 'debugger.command' and
               type(r['timestamp']) is int and r['timestamp'] > 0 for r in rows)
    assert read(3, 'out-0')['output'] == rows
    assert read(1, 'out-3')['output'] == []
    assert read(3)['state_revision'] == empty['state_revision']
    with pytest.raises(ValueError):
        command('UNSUPPORTED_DIAGNOSTIC')
    assert read(1, 'out-3')['output'] == []
    # The two engines retain 1024 entries. After appending 1022 more,
    # out-0 has lost its next record but out-1 is still a valid cursor.
    for _ in range(1022):
        command('CPU')
    with pytest.raises(DebuggerError, match='CURSOR_EXPIRED'):
        read(1, 'out-0')
    assert read(1, 'out-1')['output'] == [rows[1]]
    assert read(1)['output'][0]['sequence'] == 2
    final = read(2, 'out-1024')
    assert final['next_cursor'] is None and final['output'][0]['sequence'] == 1025
    assert final['state_revision'] == empty['state_revision']
    assert debug.registers() == initial
    options = {} if qemu else dict(guest_ms=1000, fast_forward=True)
    assert _exit_code(debug.run(timeout_ms=10000, **options), qemu=qemu) == 42
    return hashlib.sha256(cpu.encode()).hexdigest()


def test_stopped_dos_commands_and_bounded_record_cursor(tmp_path, parity_inputs, record_property):
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'STATUS.COM'
    code = bytes.fromhex('90b82a4ccd21')
    source.write_bytes(code)
    record_property('source_sha256', digest(source))
    with Project.create(tmp_path / 'status.fdb', source, image='com') as project:
        for qemu in (False, True):
            with (_launch_qemu(project, parity_inputs, game) if qemu else
                  project.debugger(str(parity_inputs['dosbox']), game, backend='dosbox')) as debug:
                owner = _owned_process(debug, qemu=qemu)
                cpu_text = _exercise(debug, qemu)
            assert owner.poll() == 0
            record_property(('qemu' if qemu else 'dosbox') + '_cpu_text_sha256', cpu_text)
    assert source.read_bytes() == code
    record_property('retained_records', 1024)


def test_protected_table_agrees_with_source_matcher_on_both_engines(tmp_path, parity_inputs, record_property):
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    if not nasm:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Protected diagnostic check requires NASM')
        pytest.skip('Select NASM for the protected diagnostic check')
    data, offsets = _fixture(tmp_path, nasm, 'v86', direct_v86_return=True)
    # First two entries of the authored GDT are null and flat 32-bit code.
    prefix = bytes(8) + bytes.fromhex('ffff0000009acf00')
    assert data.count(prefix) == 1
    gdt_offset = data.index(prefix)
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'DESCR.COM'
    source.write_bytes(data)
    record_property('source_sha256', digest(source))
    with Project.create(tmp_path / 'descriptor.fdb', source, image='com') as project:
        for qemu in (False, True):
            with (_launch_qemu(project, parity_inputs, game) if qemu else
                  project.debugger(str(parity_inputs['dosbox']), game, backend='dosbox')) as debug:
                owner = _owned_process(debug, qemu=qemu)
                if qemu:
                    base = debug.dos_process_info()['source_mapping']['runtime_base']
                    point = debug.breakpoint(base + offsets['pm'])
                else:
                    cs = _word(debug.registers(), 'cs')
                    base = cs * 16 + 0x100
                    debug.call('breakpoints.create', dict(kind='execution', once=True, address=dict(
                        space='segmented', segment=f'0x{cs:04x}', offset=f"0x{0x100 + offsets['pm']:08x}")))
                assert debug.run(timeout_ms=15000)['outcome'] == 'breakpoint'
                if qemu:
                    debug.delete_breakpoint(point['breakpoint_id'])
                regs = debug.registers()
                assert regs['cpu_mode'] == 'protected'
                raw = debug.call('debugger.execute_command', dict(command='CPU'))['raw_output']
                match = re.search(r'GDT base=([0-9A-Fa-f]+) limit=([0-9A-Fa-f]+)', raw)
                assert match and tuple(int(n, 16) for n in match.groups()) == (base + gdt_offset, 47)
                budget = _Budget(debug, 48, 48)
                descriptors = _descriptors(debug, budget)
                assert budget.compared == 48
                assert [(d['value'], d['base'], d['limit'], d['bits']) for d in descriptors] == [
                    (8, 0, 0xffffffff, 32), (32, base - 0x100, 0xffff, 16)]
                assert debug.registers() == regs
                record_property(('qemu' if qemu else 'dosbox') + '_gdt_source_offset', gdt_offset)
                assert _exit_code(debug.run(timeout_ms=15000), qemu=qemu) == 42
            assert owner.poll() == 0
    assert source.read_bytes() == data


def test_diagnostic_records_and_cursors_do_not_cross_vm_restore(tmp_path, parity_inputs):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('Diagnostic checkpoint requires FDISBULL_QEMU_IMG')
        pytest.skip('Select qemu-img for the diagnostic restore check')
    game = tmp_path / 'game'
    game.mkdir()
    source = game / 'STATUS.COM'
    code = bytes.fromhex('90b82a4ccd21')
    source.write_bytes(code)
    options = dict(_qemu_launch_options(parity_inputs), qemu_checkpoint_tool=tool)
    with Project.create(tmp_path / 'restore.fdb', source, image='com') as project, \
            project.debugger(str(parity_inputs['qemu']), game, **options) as debug:
        owner, session = debug.vm.process, debug.session_id
        for name in ('CPU', 'PIC'):
            debug.call('debugger.execute_command', dict(session_id=session, command=name))
        page = debug.call('debug.output.read', dict(limit=1))
        assert page['next_cursor'] == 'out-1'
        saved = debug.save_state()
        assert debug.load_state(saved['artifact'])['source_binding_restored']
        assert owner.poll() == 0 and debug.session_id != session
        with pytest.raises(ValueError, match='session'):
            debug.call('debug.output.read', dict(limit=1, cursor=page['next_cursor'], session_id=session))
        with pytest.raises(DebuggerError, match='CURSOR_EXPIRED'):
            debug.call('debug.output.read', dict(limit=1, cursor=page['next_cursor']))
        assert debug.call('debug.output.read', dict(limit=1))['output'] == []
        reply = debug.call('debugger.execute_command', dict(command='HELP'))
        row, = debug.call('debug.output.read', dict(limit=1))['output']
        assert row['sequence'] == 1 and row['message'] == reply['raw_output']
        assert _exit_code(debug.run(timeout_ms=10000), qemu=True) == 42
        receiver = debug.vm.process
    assert receiver.poll() == 0 and source.read_bytes() == code
