"""Guest-published FDBTASK1 transitions under aliased V86 private views.

Use the existing DOS task-private fixture and native layer/checkpoint inputs.
No edits to the monitor anchor or native selection are made by the host.
"""
import json
import struct

import pytest

from test_qemu_dos_task_private_guards_native import _case, _native_args, LOG


def _run(debug, outcome):
    result = debug.run(timeout_ms=15000, stop_on_hook=True)
    assert result['outcome'] == outcome and not result.get('timed_out'), result
    if outcome == 'task-switch':
        assert result['hook_hits'] == []
    return result


def _transition(debug, site, old, new, sequence, selected_cookie, scratch):
    result = _run(debug, 'task-switch')
    registers = debug.registers()
    assert registers['cpu_mode'] == 'protected' and int(registers['linear_pc'], 16) == site
    assert int(registers['registers']['rcx'], 16) == 0
    assert int(registers['registers']['rax'], 16) & 0xffff == 0x4446
    raw = debug.vm.qmp.call('x-fdisbull-task-layer-observe', _native_args())
    assert raw['selected-cookie'] == selected_cookie and raw['sequence'] == sequence - 2
    for lifetime in (old, new):
        with pytest.raises(ValueError, match='not committed'):
            debug.dos_task_memory(scratch, length=2, task=lifetime)
    for task in (result['task'], debug.dos_task_observe()):
        assert task['selection_committed'] is False and task['matches_binding'] is False
        assert task['task_identity'] is None and task['task_id'] is None
        assert task['announced_task_id'] == new and task['native_selected_task_id'] == old
        assert task['scheduler_generation'] == sequence and task['native_sequence'] == sequence - 2


def test_restored_linear_trap_cannot_act_before_private_view_commit(tmp_path):
    with _case(tmp_path) as (debug, a, scratch, pages):
        b = debug.dos_task_register(cookie=0xb2, incarnation=2, pages=pages)['task_id']
        data = debug._checkpoint_source.read_bytes()
        marker = data.index(b'FMOD')
        base = debug.dos_process_info()['source_mapping']['runtime_base']
        commit = base + struct.unpack_from('<H', data, marker + 26)[0]
        body = base + struct.unpack_from('<H', data, marker + 6)[0]
        assert data[commit-base:commit-base+2] == b'\x66\xef'  # OUT DX,AX in 32-bit monitor
        before = debug.dos_task_observe()
        assert before['selection_committed'] and before['task_id'] == a
        # The REP MOVSD before OUT leaves ECX zero. A premature action would
        # produce a visible hit and consume this one-shot trap.
        guard = debug.hook(commit, space='linear', task=a, actions=[
            dict(op='registers', registers={'rcx': dict(expected=0, value=1)})])['hook']
        upper = int(debug.registers()['registers']['rax'], 16) & ~0xffff
        active = debug.hook(body, space='linear', task=a, once=False, max_hits=3, actions=[
            dict(op='registers', registers={'rax': dict(expected=upper, value=upper | 0x200)})])['hook']
        first = _run(debug, 'hook')['hook_hits'][0]
        assert first['hook'] == active and first['hit'] == 1 and first['task']['task_id'] == a
        assert int(debug.registers()['registers']['rax'], 16) == upper | 0x200
        saved = debug.save_state()
        old = debug.vm.process
        restored = debug.load_state(saved['artifact'])
        assert old.poll() is not None and debug.vm.process is not old
        assert restored['controls']['pending_hook'] == active
        renewed = debug.dos_task_observe()
        assert renewed['selection_committed'] and renewed['task_id'] == a
        assert renewed['native_epoch'] > before['native_epoch']
        assert renewed['capture_epoch'] != before['capture_epoch']
        assert debug.registers()['cpu_mode'] == 'v86'

        # The restored pending action must not run twice. At OUT neither
        # incoming nor outgoing identity can claim the monitor instruction.
        _transition(debug, commit, a, b, 2, 0xa1, scratch)
        foreign = _run(debug, 'task-switch')['task']
        assert foreign['selection_committed'] and foreign['task_id'] == b
        assert foreign['native_sequence'] == foreign['scheduler_generation'] == 2
        assert debug.registers()['cpu_mode'] == 'v86'
        assert int(debug.registers()['registers']['rax'], 16) & 0xffff == 1
        _transition(debug, commit, b, a, 4, 0xb2, scratch)
        assert {row['hook']:row['hits'] for row in debug.hooks()['hooks']} == {guard:0, active:1}
        hit = _run(debug, 'hook')['hook_hits'][0]
        assert hit['hook'] == active and hit['hit'] == 2
        assert hit['task']['selection_committed'] and hit['task']['task_id'] == a
        assert hit['task']['scheduler_generation'] == hit['task']['native_sequence'] == 4
        evidence = [json.loads(row[0]) for row in debug.project.db.execute(
            "SELECT evidence FROM debug_events WHERE run=? AND operation='hook-hit' ORDER BY sequence",
            (debug.run_id,))]
        assert len(evidence) == 2
        for stored, returned in zip(evidence, (first, hit)):
            assert stored['breakpoint_id'] == returned['breakpoint_id']
            assert stored['task'] == returned['task'] and stored['task']['matches_binding']
        assert debug.registers()['cpu_mode'] == 'v86'
        assert int(debug.registers()['registers']['rax'], 16) == upper | 0x200
        log = bytes.fromhex(debug.memory(LOG, length=8, space='physical')['hex'])
        assert struct.unpack('<4H', log) == (0x1234, 0, 0, 1)
        assert debug.dos_task_memory(scratch, length=2, task=a)['hex'] == '3512'
        assert debug.dos_task_memory(scratch, length=2, task=b)['hex'] == '0100'
        debug.delete_hook(guard)
        debug.delete_hook(active)
        done = _run(debug, 'guest_exit')
        assert done['process']['termination']['code'] == 42
        # The helper is still stopped and the monitor RAM may remain intact.
        with pytest.raises(ValueError, match='active DOS child'):
            debug.dos_task_observe()
        with pytest.raises(ValueError, match='active DOS child'):
            debug.dos_task_memory(scratch, length=2, task=a)
        assert debug.dos_process_info()['state'] == 'exited'
