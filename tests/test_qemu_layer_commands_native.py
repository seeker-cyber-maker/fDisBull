"""Exercise the public layer commands against two self-contained FreeDOS programs."""
from contextlib import contextmanager
import json

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.output_limits import OutputPolicy, output_policy_context
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import (
    assert_completion, com_address, create_project, launch_options, process_disk,
    process_record, process_runtime, read_bytes,
)
from test_qemu_dosbox_parity_native import _word


@contextmanager
def _client(tmp_path, code, runtime, disk, record_property):
    source, project = create_project(tmp_path, code)
    base = project.regions(1)[0].start
    with project, project.debugger(runtime['executable'], tmp_path,
                                   **launch_options(runtime, disk)) as debug:
        owner = debug.vm.process
        start = com_address(process_record(debug), 0x100)
        workspace = DebugWorkspace()
        workspace.sessions[debug.run_id] = debug

        def call(method, **params):
            request = dict(method=method, params=dict(
                project=str(project.path), run=debug.run_id, context='machine', **params))
            with output_policy_context(OutputPolicy(max_inline_bytes=1048576)):
                reply = json.loads(json.dumps(respond(request, debugger=workspace), allow_nan=False))
            assert reply['ok'], reply.get('error')
            return reply['result']

        try:
            yield debug, call, base, start
            assert not call('debug-layer-stack')['active']
            assert not call('debug-hooks')['hooks']
            assert_completion(debug, debug.run(timeout_ms=5000), exit_code=0)
        finally:
            workspace.sessions.clear()

    assert owner.poll() == 0 and source.read_bytes() == code
    assert digest(disk['image']) == disk['prepared_sha256']
    record_property('source_sha256', digest(source))
    record_property('qemu_sha256', digest(runtime['executable']))
    record_property('guest_exit', 0)


def _views(call, static, original, fetched):
    for view, expected in [('ram', original), ('execute', fetched)]:
        reply = call('debug-code', address=hex(static), length=len(original), space='source', view=view)
        assert bytes.fromhex(reply['hex']) == expected
    return reply['hex']


@pytest.mark.parametrize('mode,first', [('invert', 1), ('taken', 2), ('fallthrough', 1)])
@pytest.mark.parametrize('near', [False, True], ids=['short', 'near'])
def test_public_branch_then_original_iteration(tmp_path, process_runtime, process_disk,
                                               record_property, mode, first, near):
    # Twice choose AX=1 or AX=2. XOR sets ZF, so the unmodified JE selects 2.
    # Observe the NOP at the join on both iterations, then exit through DOS.
    branch = bytes.fromhex('0f840500' if near else '7405')
    expected = {
        'invert': '0f850500' if near else '7505',
        'taken': 'e9060090' if near else 'eb05',
        'fallthrough': '90' * len(branch),
    }[mode]
    body = bytes.fromhex('31c0') + branch + bytes.fromhex('b80100 eb03 b80200')
    marker = 3 + len(body)
    code = bytes.fromhex('b90200') + body + bytes([0x90, 0xe2, 256 - len(body) - 3])
    code += bytes.fromhex('b8004c cd21')
    with _client(tmp_path, code, process_runtime, process_disk, record_property) as ctx:
        debug, call, base, start = ctx
        point = debug.breakpoint(start + marker)['breakpoint_id']
        addr = base + 5
        _views(call, addr, branch, branch)
        layer = call('debug-branch', name='first iteration', address=hex(addr), mode=mode)['layer']
        assert call('debug-layer-stack')['active'] == [layer]
        readback = _views(call, addr, branch, bytes.fromhex(expected))
        answers = []
        for turn in (1, 2):
            result = debug.run(timeout_ms=5000)
            assert result['outcome'] == 'breakpoint'
            assert result['session']['stop_reason']['breakpoint_ids'] == [point]
            answers.append(_word(debug.registers(), 'ax', 'eax', 'rax'))
            assert read_bytes(debug, start + 5, len(branch)) == branch
            if turn == 1:
                call('debug-layer-enable', layer=layer, enabled=False)
                _views(call, addr, branch, branch)
                # Step over the NOP with the marker disarmed. Reinstall the
                # breakpoint for the original, unmodified second iteration.
                debug.delete_breakpoint(point)
                assert debug.step(timeout_ms=5000)['outcome'] == 'step'
                assert int(debug.registers()['linear_pc'], 16) == start + marker + 1
                point = debug.breakpoint(start + marker)['breakpoint_id']
        debug.delete_breakpoint(point)
        assert answers == [first, 2]
        record_property('answers', json.dumps(answers))
        record_property('observed_fetch', readback)


def test_public_counter_hook_and_return(tmp_path, process_runtime, process_disk, record_property):
    # BX starts at zero. The authored program leaves an eight-byte NOP slot
    # at 0110h for an optional INC BX and stores the result at 0120h.
    # XOR BX,BX / NOP / MOV [0120h],BX / NOP / MOV AX,4C00h / INT 21h.
    code = bytes.fromhex('31db 90 891e2001 90 b8004c cd21').ljust(32, b'\x90') + b'\0\0'
    with _client(tmp_path, code, process_runtime, process_disk, record_property) as ctx:
        debug, call, base, start = ctx
        slot, resume = base + 16, base + 3
        result = call('debug-cave', name='increment', address=hex(slot),
                      code_hex='43', return_to=hex(resume), activate=False)
        return_pc = start + 3
        assert int(result['return_runtime_linear'], 16) == return_pc
        jump = bytes.fromhex(result['far_jump_hex'])
        assert jump[0] == 0xea and len(jump) == 5
        assert int.from_bytes(jump[1:3], 'little') == return_pc % 16
        assert int.from_bytes(jump[3:], 'little') == return_pc // 16
        assert result['guest_ram_bytes_written'] == 0
        original = code[16:22]
        _views(call, slot, original, original)
        control = call('debug-hook', address=hex(base + 2), space='source',
                       once=False, max_hits=2, actions=[
                           dict(op='layers', layers=[result['layer']]),
                           dict(op='redirect', address=hex(slot))])
        hook = control['hook']
        installed, = call('debug-hooks')['hooks']
        assert installed['hook'] == hook and installed['hits'] == 0
        hit = call('debug-run', timeout_ms=5000, stop_on_hook=True)
        assert hit['outcome'] == 'hook'
        observed, = hit['hook_hits']
        assert observed['hook'] == hook and observed['hit'] == 1
        assert [r['op'] for r in observed['actions']] == ['layers', 'redirect']
        assert int(debug.registers()['linear_pc'], 16) == start + 16
        _views(call, slot, original, b'\x43' + jump)
        assert call('debug-delete-hook', hook=hook)['deleted'] is True
        assert not call('debug-hooks')['hooks']
        point = debug.breakpoint(start + 7)['breakpoint_id']
        assert debug.run(timeout_ms=5000)['outcome'] == 'breakpoint'
        assert int(debug.registers()['linear_pc'], 16) == start + 7
        assert read_bytes(debug, start + 32, 2) == b'\x01\x00'
        assert read_bytes(debug, start + 16, len(original)) == original
        debug.delete_breakpoint(point)
        call('debug-layer-stack', active=[])
        _views(call, slot, original, original)
        record_property('counter', 1)
        record_property('normalized_return', True)
