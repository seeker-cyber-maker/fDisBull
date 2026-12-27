"""Ordered DOS project layers are checked by guest instructions and guest reads."""
import os
from pathlib import Path

import pytest

from fdisbull.project import Project
from support.dos_process_fixture import digest
from test_qemu_dos_process_native import com_address
from test_qemu_dosbox_keyboard_parity_native import _park
from test_qemu_dosbox_parity_native import (_exit_code, _owned_process, _qemu_launch_options, _word,
                                           parity_inputs)

# Set CX=6. MOV AX,1111h. MOV BX,[0104h] reads the same immediate via DS.
# Stop at the NOP, then LOOP back to MOV AX. Return to DOS with code 42.
PROGRAM = bytes.fromhex('b90600 b81111 8b1e0401 90 e2f6 b82a4c cd21')
EXPECTED = [(0x1111, 0x1111), (0x3333, 0x3333), (0x2222, 0x3333),
            (0x4444, 0x3333), (0x2222, 0x1111), (0x1111, 0x1111)]


def _definitions(project):
    address = hex(project.regions(1)[0].start + 4)
    return [project.debug_layer(name, kind=kind,
                patches=[dict(address=address, expected_hex='1111', data_hex=value)])['layer']
            for name, kind, value in [('data', 'ram', '3333'), ('first', 'execute', '2222'),
                                      ('second', 'execute', '4444')]]


def _exercise(debug, layers, qemu, record_property):
    data, first, second = layers
    stages = [[], [data], [data, first], [data, first, second], [second, first], []]
    marker = (com_address(debug.dos_process_info(), 0x10a) if qemu else debug.static_base + 10)
    if qemu:
        assert debug.call('agent.capabilities')['layers']['methods'] == ['layers.configure']
    else:
        # On DOSBox-X a fresh host stack starts at zero until a view reads
        # the native generation. Observe it before asserting an increment.
        initial = debug.code(hex(debug.static_base + 3), length=3, view='ram')
        assert initial['hex'] == 'b81111'
        assert debug.layers()['generation'] == initial['layer_generation']
    observed = []

    def select(active):
        before = debug.layers()
        if qemu:
            args = dict(session_id=debug.session_id, active=active, expected_generation=before['generation'])
            result = debug.call('layers.configure', args)
            assert result['completed'] and result['session_id'] == debug.session_id
            assert result['native_result']['active_before'] == before['active']
            with pytest.raises(ValueError, match='generation'):
                debug.call('layers.configure', args)
        else:
            result = debug.layers(active)
        assert result['active'] == active and result['guest_instructions_during_transition'] == 0
        assert result['generation'] == before['generation'] + 1
        assert debug.layers()['active'] == active

    def iteration(index):
        _park(debug, marker, qemu=qemu)
        registers = debug.call('state.get_registers')
        values = (_word(registers, 'ax', 'eax'), _word(registers, 'bx', 'ebx'))
        assert _word(registers, 'cx', 'ecx') == len(stages) - index
        assert values == EXPECTED[index]
        assert debug.call('execution.step', dict(mode='into'))['stop_reason']['kind'] == 'step'
        return values

    for index, active in enumerate(stages):
        select(active)
        observed.append(iteration(index))
        if qemu and index == 2:
            sid = debug.session_id
            saved = debug.call('state.save', dict(session_id=sid))
            record_property('layer_checkpoint_sha256', saved['sha256'])
        if qemu and index == 3:
            old = debug.vm.process
            restored = debug.call('state.load', dict(session_id=sid, artifact=saved['artifact'],
                                                       sha256=saved['sha256']))
            assert old.poll() == 0 and restored['session_id'] == debug.session_id != sid
            current = debug.layers()
            assert current['active'] == stages[2]
            with pytest.raises(ValueError, match='another session'):
                debug.call('layers.configure', dict(session_id=sid, active=[],
                                                    expected_generation=current['generation']))
            assert debug.layers()['active'] == stages[2]
            select(active)
            assert iteration(index) == observed[-1]
            record_property('restored_layer_generation', current['generation'])
    assert not debug.layers()['active']
    result = debug.run(timeout_ms=10000, **({} if qemu else {'fast_forward': True}))
    assert _exit_code(result, qemu=qemu) == 42
    return observed


def test_guest_reads_match_reordered_and_restored_project_layers(tmp_path, parity_inputs, record_property):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_LAYERS') == '1':
            pytest.fail('Select FDISBULL_QEMU_IMG for layer continuation')
        pytest.skip('Select FDISBULL_QEMU_IMG and the DOSBox-X layer build')
    binary = tmp_path / 'LAYERS.COM'
    binary.write_bytes(PROGRAM)
    for key, file in [('source', binary), ('qemu_img', Path(tool)),
                      ('dosbox', parity_inputs['dosbox']), ('qemu', parity_inputs['qemu'])]:
        record_property(key + '_sha256', digest(file))
    db = tmp_path / 'layers.fdb'
    with Project.create(db, binary, image='com') as project:
        project.analyze(max_instructions=32)
        ids = _definitions(project)
        for qemu in (False, True):
            options = (dict(_qemu_launch_options(parity_inputs), qemu_checkpoint_tool=tool)
                       if qemu else dict(backend='dosbox'))
            exe = parity_inputs['qemu' if qemu else 'dosbox']
            with project.debugger(str(exe), tmp_path, **options) as debug:
                first = _owned_process(debug, qemu=qemu)
                rows = _exercise(debug, ids, qemu, record_property)
                assert rows == EXPECTED
                record_property(('qemu' if qemu else 'dosbox') + '_layer_stops',
                                ','.join(f'{ax:04x}/{bx:04x}' for ax, bx in rows))
                last = _owned_process(debug, qemu=qemu)
            assert first.poll() == last.poll() == 0
    with Project(db) as project:
        assert [item['id'] for item in project.debug_layers()['layers']] == ids
        assert len(project.versions()) == 1
        assert project.regions(1)[0].data[:len(PROGRAM)] == PROGRAM
    assert binary.read_bytes() == PROGRAM
