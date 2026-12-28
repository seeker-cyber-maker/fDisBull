"""One original COM corroborates three public memory controls at two DOS stops."""
import hashlib

import pytest

from fdisbull.cli import respond
from fdisbull.debugger import DebugWorkspace
from fdisbull.project import Project
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_process_native import (
    assert_completion, com_address, create_project, launch_options,
    process_disk, process_record, process_runtime, read_bytes,
)


# The COM records the increment before the breakpoint. After the tick it
# reads the counter again, so the DOS return code witnesses the second edit.
SOURCE = """
bits 16
org 100h
    inc byte [cs:counter]
    mov al, [cs:counter]
    mov [cs:observed], al
    times 10h-($-$$) nop
resume:
    mov al, [cs:counter]
    mov ah, 4ch
    int 21h
    times 20h-($-$$) db 0
counter:  db 7
observed: db 0
"""


def test_stopped_counter_guarded_apply_and_single_rule_tick(
        tmp_path, process_runtime, process_disk, record_property):
    code = assemble(tmp_path, 'counter', SOURCE, process_runtime['nasm'])
    assert code[0x20:] == bytes([7, 0])
    source, project = create_project(tmp_path, code, filename='COUNT.COM')
    database = project.path
    options = launch_options(process_runtime, process_disk)
    with project, project.debugger(process_runtime['executable'], tmp_path, **options) as debug:
        owner = debug.vm.process
        info = process_record(debug)
        address = com_address(info, 0x120)
        workspace = DebugWorkspace()
        workspace.sessions[debug.run_id] = debug

        def call(method, **params):
            reply = respond(dict(method=method, params=dict(
                project=str(database), run=debug.run_id, context='machine', **params)),
                debugger=workspace)
            assert reply['ok'], reply
            return reply['result']

        try:
            assert read_bytes(debug, address, 2) == bytes([7, 0])
            binding = debug.bind_runtime_memory('counter', address, length=1, space='physical',
                                                expected_hex='07', provenance='COUNT.COM counter')
            shot = call('debug-memory-snapshot', address=address, length=1, space='physical')
            snapshot = project.memory_snapshot_info(shot['artifact'])
            context = snapshot['snapshot']['context']
            assert snapshot['run'] == context['run_id'] == debug.run_id
            assert context['capture_epoch'] == info['capture_epoch']
            assert context['region'] == dict(start=address, length=1)
            assert context['address_space'] == 'physical'
            assert shot['sha256'] == snapshot['sha256'] == hashlib.sha256(b'\x07').hexdigest()
            search = project.memory_search_start(shot['artifact'], width=1, mode='unknown')['artifact']

            def plan(value):
                return project.memory_edit_plan(search, offset=0, value=value,
                                                condition='equal', compare_value=7)['artifact']

            first, stale = plan(40), plan(99)
            rule = project.memory_rule_create(search, offset=0, value=42,
                condition='equal', compare_value=41, max_ticks=1, max_applications=1)['artifact']
            receipt = call('debug-memory-apply', plan=first)
            assert receipt['plan_artifact'] == first and receipt['applied'] and receipt['verified']
            assert (receipt['expected_hex'], receipt['after_hex']) == ('07', '28')
            with pytest.raises(ValueError, match='already dispatched'):
                debug.memory_apply(first)
            with pytest.raises(ValueError, match='expected bytes changed'):
                debug.memory_apply(stale)
            with pytest.raises(ValueError, match='witness mismatch'):
                debug.write_runtime_memory(binding['id'], '63', expected_hex='28')
            assert read_bytes(debug, address, 2) == bytes([40, 0])

            point = debug.breakpoint(com_address(info, 0x110))['breakpoint_id']
            stop = debug.run(timeout_ms=5000)
            assert stop['outcome'] == 'breakpoint' and not stop['timed_out']
            assert stop['session']['stop_reason']['breakpoint_ids'] == [point]
            debug.delete_breakpoint(point)
            observed = read_bytes(debug, address, 2)
            assert observed == bytes([41, 41])

            tick = call('debug-memory-rule-tick', rule=rule)
            assert tick['tick_executed'] and tick['applied'] and tick['observed_value'] == 41
            assert tick['status'] == 'exhausted' and tick['dispatch_outcome'] == 'readback-verified'
            assert (tick['ticks'], tick['attempts'], tick['applications']) == (1, 1, 1)
            again = debug.memory_rule_tick(rule)
            assert not again['tick_executed'] and not again['applied']
            assert again['progress_artifact'] == tick['progress_artifact']
            assert read_bytes(debug, address, 2) == bytes([42, 41])
            end = assert_completion(debug, debug.run(timeout_ms=5000), exit_code=42)
        finally:
            workspace.sessions.clear()
    assert owner.poll() == 0 and source.read_bytes() == code
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    with Project(database) as reopened:
        assert reopened.memory_snapshot_info(shot['artifact']) == snapshot
        progress = reopened.memory_rule_info(rule)['progress']
        assert progress['applications'] == progress['ticks'] == 1
        assert progress['last']['write_receipt']['verified']
    record_property('source_sha256', digest(source))
    record_property('snapshot_sha256', shot['sha256'])
    record_property('guest_copy', observed[1])
    record_property('rule_applications', progress['applications'])
    record_property('guest_exit', end['termination']['code'])
