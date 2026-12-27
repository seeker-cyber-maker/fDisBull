"""A QEMU-only Player checkpoint across two launches of an authored MZ prompt."""
import os
import struct

import pytest

from fdisbull import player_checkpoints as slots
from fdisbull.progressive_scenes import resource_inventory
from fdisbull.project import Project
from fdisbull.qemu_dos_checkpoint import FORMAT as PROCESS_STATE, WORKSPACE_FORMAT
from fdisbull.qemu_text_host import FORMAT, SLOT_PREFIX, open_player, validate_config
from fdisbull.scene_bundles import identity
from support.dos_process_fixture import assemble, digest
from test_qemu_dos_process_native import number, process_disk, process_runtime, read_bytes
from test_qemu_dos_workspace_native import _mz


# _mz puts the ORG 100h payload at offset 100h of the loaded module.
# Publish the marker only after printing the prompt. The BIOS, not the
# host's delivery receipt, supplies both ASCII and scan code for each key.
PROMPT = r'''
bits 16
org 100h
    push cs
    pop ds
    mov dx, message
    mov ah, 9
    int 21h
    mov word [report], 'OK'
    xor ah, ah
    int 16h
    mov [report+2], ax
    xor ah, ah
    int 16h
    mov [report+4], ax
done:
    sti
    hlt
    jmp done
message: db 'Press A, then B',13,10,'$'
report: db 0,0,0,0,0,0
    dw report
'''
STATES = (b'OK\0\0\0\0', b'OKa\x1e\0\0', b'OKa\x1eb\x30')


def _projection(project, root):
    def match(value):
        return dict(runtime_memory=dict(binding='prompt', offset=0, length=len(value), hex=value.hex()))

    context = dict(state='Two-key prompt', triggers=['BIOS keyboard input'])
    objects = []
    for index, key in enumerate('ab'):
        ready = match(STATES[index])
        objects.append(dict(name='letter-' + key, context=context, visible=ready, ready=ready,
            enabled={'constant': True}, action=dict(kind='press', key=key, modifiers=[], hold_ms=80, gap_ms=80),
            guest_ms=750, timeout_ms=8000, outcome_phase='state', outcome=match(STATES[index + 1])))
    scene = project.debug_save_scene('prompt', dict(format='fdisbull-scene-3',
        observation_profile=dict(kind='runtime-memory', version=1),
        action_profile=dict(kind='qemu-virtual-keyboard', version=1),
        context=context, match=match(b'OK'), objects=objects))
    actions, targets = [], []
    for key, obj in zip('ab', scene['definition']['objects'], strict=True):
        name = 'press-' + key
        actions.append(dict(name=name, kind='scene', scene_revision=scene['id'], object_id=obj['id'],
            dependencies=[dict(name='prompt-state', status='resolved', evidence=['authored MZ report'])],
            evidence=['INT 16h ASCII and scan code']))
        targets.append(dict(id=name, label=key.upper(), aliases=[], description='Prompt key', inventory=False,
            scene_object=obj['id'], bindings=[dict(verb='press', item=None, action=name, dispatch=dict(kind='scene'))]))
    workflow = project.debug_save_workflow('letters', dict(format='fdisbull-progressive-workflow-2',
        source=identity(project, 1), inventory=resource_inventory(root, engine='DOS', profile='prompt',
        adapter='qemu-dos'), research=[], actions=actions), resource_root=root)
    return project.debug_save_text_projection('letters-text', dict(format='fdisbull-text-projection-2',
        workflow_revision=workflow['id'], contexts=[dict(id='keys', title='Prompt', description='Two letters.',
        scene_revision=scene['id'], partial=True, objects=targets)]))['id']


def _observe(debug, channel, offset, index):
    info = debug.dos_process_info()
    mapping = info['source_mapping']
    base = number(info['entry']['cs']) * 16  # _mz has relative CS zero.
    assert base == number(mapping['runtime_base']) and offset + 6 <= mapping['module_size']
    assert read_bytes(debug, base + offset, 6) == STATES[index]
    view = debug.runtime_memory('prompt', length=6)
    assert view['binding'] == channel.bindings['prompt'] and view['hex'] == STATES[index].hex()
    public = channel.observe()
    assert public['complete'] and public['policy']['fair_play']
    assert not debug.input_state()['pending_edges'] and not debug.input_state()['leases']
    if index == 2:
        assert not public['objects'] and not public['inventory']
        return
    key, = public['objects']
    assert key['label'] == 'AB'[index] and key['verbs'] == ['press']
    return dict(verb='press', target=key['id'], context_token=public['context']['token'])


def test_native_mz_player_restores_stopped_prompt_and_continues(tmp_path, process_runtime, process_disk, record_property):
    _exercise(tmp_path, process_runtime, process_disk, record_property, sync=False)


def test_sync_pio_directory_player_reopens_with_matching_profile_only(tmp_path, process_runtime, process_disk,
                                                                    record_property):
    if os.environ.get('FDISBULL_REQUIRE_QEMU_SYNC_PIO_CHECKPOINT') != '1':
        pytest.skip('Select the native sync-pio checkpoint producer')
    _exercise(tmp_path, process_runtime, process_disk, record_property, sync=True)


def _exercise(tmp_path, process_runtime, process_disk, record_property, *, sync):
    tool = os.environ.get('FDISBULL_QEMU_IMG')
    if not tool or not process_runtime['firmware']:
        if os.environ.get('FDISBULL_REQUIRE_QEMU_DOS_OS') == '1':
            pytest.fail('The MZ Player requires qemu-img and pinned firmware')
        pytest.skip('Set FDISBULL_QEMU_IMG and FDISBULL_QEMU_DOS_FIRMWARE')
    # The single-executable fixture switches to A: in FDAUTO.BAT.
    # A directory uses the original IDE-compatible boot template.
    boot = process_runtime['boot_image'] if sync else process_disk['image']
    boot_hash = digest(boot)
    payload = assemble(tmp_path, 'prompt', PROMPT, process_runtime['nasm'])
    offset, = struct.unpack('<H', payload[-2:])
    image = _mz(payload)
    header = int.from_bytes(image[8:10], 'little') * 16
    assert header == 64 and offset > 0x100 and header + offset + 8 == len(image)
    root = tmp_path / 'program'
    root.mkdir()
    source = root / 'PROMPT.EXE'
    source.write_bytes(image)
    database = tmp_path / 'prompt.fdb'
    with Project.create(database, source) as project:
        assert project.meta['format'] == 'MZ'
        project.analyze(max_instructions=4096)
        config = dict(format='fdisbull-text-host-1', project=str(database), game_dir=str(root),
            backend=str(process_runtime['executable']), projection=_projection(project, root),
            qemu_dos=dict(dos_boot_image=str(boot), dos_mcopy=str(process_runtime['mcopy']),
                          qemu_firmware=process_runtime['firmware'], qemu_checkpoint_tool=tool,
                          dos_startup_batch='FDAUTO.BAT'),
            prepare_guest_ms=500, fair_play=True, spatial_mode='physical', timeout_ms=60000,
            bindings=[dict(name='prompt', source_offset=offset, space='physical', length=6,
                           expected_hex=b'OK'.hex(), provenance=dict(sha256=digest(source), layout='MZ report'))])
        if sync:
            config['qemu_dos'].update(dos_file_mode='checkpointed', qemu_disk_read_profile='sync-pio')
        validate_config(config)
        with open_player(project, config, 60000) as (debug, channel, prepared):
            first = debug.vm.process
            assert prepared['guest_elapsed_ns'] >= 500_000_000
            assert channel.load() == dict(status='missing', complete=True)
            assert channel.act(_observe(debug, channel, offset, 0))['status'] == 'success'
            old_command = _observe(debug, channel, offset, 1)
            old_binding = channel.bindings['prompt']
            before = channel.ready()
            saved = channel.save()
            assert saved['complete'] and saved['status'] == 'saved' and saved['slot'] == 'live'
            assert channel.ready() == before
            checkpoint = saved['checkpoint']
        assert first.poll() is not None

    with Project(database) as project:
        assert SLOT_PREFIX == 'qemu-dos:'
        assert slots._resolve(project, 'live') is None
        assert slots._resolve(project, 'live', prefix=SLOT_PREFIX) == checkpoint
        doc = slots._document(project, checkpoint)
        assert doc['format'] == FORMAT and doc['observation'] == before
        state = project.debug_state_info(doc['state']['artifact'])
        assert state['sha256'] == doc['state']['sha256']
        assert state['metadata']['format'] == (WORKSPACE_FORMAT if sync else PROCESS_STATE)
        assert state.get('disk_read_profile') == ('sync-pio' if sync else None)
        if sync:
            wrong = dict(config, qemu_dos={k: v for k, v in config['qemu_dos'].items()
                                           if k != 'qemu_disk_read_profile'})
            with open_player(project, wrong, 60000) as (debug, channel, _):
                alternate = debug.vm.process
                time_before = debug.clock_observe()['virtual_ns']
                assert channel.load() == dict(status='incomplete', complete=False)
                assert channel.observe() == {'complete': False}
                assert channel.save() == dict(status='incomplete', complete=False)
                assert debug.vm.process is alternate and alternate.poll() is None
                assert debug.clock_observe()['virtual_ns'] == time_before
            assert alternate.poll() is not None
        with open_player(project, config, 60000) as (debug, channel, _):
            original = debug.vm.process
            _observe(debug, channel, offset, 0)
            fresh_binding = channel.bindings['prompt']
            assert channel.load() == dict(status='restored', complete=True, checkpoint=checkpoint)
            restored = debug.vm.process
            assert original.poll() is not None and restored is not original and restored.poll() is None
            assert channel.bindings['prompt'] not in (old_binding, fresh_binding)
            assert channel.ready() == before
            assert channel.act(old_command)['status'] == 'rejected'
            assert debug.clock_observe()['virtual_ns'] == before['virtual_ns']
            assert channel.act(_observe(debug, channel, offset, 1))['status'] == 'success'
            _observe(debug, channel, offset, 2)
            assert debug.clock_observe()['virtual_ns'] > before['virtual_ns']
            assert channel.save('qemu-dos:live') == dict(status='incomplete', complete=False)
            assert slots._resolve(project, 'live', prefix=SLOT_PREFIX) == checkpoint
            assert slots._resolve(project, 'live') is None
        assert restored.poll() is not None
        assert slots._document(project, checkpoint) == doc
        receipts = project.debug_workflow_receipts('letters')
        assert [r['status'] for r in receipts] == ['started', 'returned'] * 2
        assert all(r['result']['input']['completed'] for r in receipts[1::2])
    assert source.read_bytes() == image
    assert digest(boot) == boot_hash
    assert digest(process_disk['image']) == process_disk['prepared_sha256']
    record_property('source_sha256', digest(source))
    record_property('source_module_offset', offset)
    record_property('checkpoint_sha256', state['sha256'])
    record_property('restored_virtual_ns', before['virtual_ns'])
    record_property('qemu_owners_reaped', 4 if sync else 3)
    record_property('selected_qemu_sha256', digest(process_runtime['executable']))
