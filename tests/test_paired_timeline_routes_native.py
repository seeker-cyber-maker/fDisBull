"""One BIOS key through two public timeline clients on the same authored COM.

Compare completed guest work. A DOSBox-X safe fetch and a QEMU renderer
publication need not coincide. No CPU, clock, or image equality across engines.
"""
from functools import partial
from hashlib import sha256
import os
from pathlib import Path
import struct

from PIL import Image
import pytest

from fdisbull.project import Project
from support.dos_process_fixture import BASELINE_CONFIG, digest, prepare_dos_baseline
from support.qemu_io_fixture import bios_keyboard_display
from test_qemu_dos_modes_checkpoint_native import _inputs
from test_qemu_game_cli_native import _end, _number, _server


def _exercise(call, static, offsets, qemu):
    if qemu:
        process = call('debug-dos-process')
        base = _number(process['source_mapping']['runtime_base'])
        point = call('debug-breakpoint', address=hex(base + offsets['ready_ip'] - 0x100))
        stop = call('debug-run', timeout_ms=30000)
        assert stop['outcome'] == 'breakpoint'
        assert point['breakpoint_id'] in stop['session']['stop_reason']['breakpoint_ids']
        call('debug-delete-breakpoint', breakpoint_id=point['breakpoint_id'])
    else:
        base = static

    def observe(expected):
        reply = call('debug-memory', address=hex(base + offsets['report_ip'] - 0x100),
                     length=offsets['report_size'], **({'space': 'physical'} if qemu else {}))
        data = bytes.fromhex(reply['hex'])
        assert len(data) == offsets['report_size'] and data[:4] == b'BIOS'
        assert struct.unpack_from('<3H', data, 4) == expected
        assert not call('debug-keyboard-state')['keyboard']['frame_keys']
        return data

    empty, keyed = (0, 0, 0), (1, 1, 0x1e61)
    # Prime actual mode 13h presentation before asking for an initial image.
    warm = call('debug-frame-advance', frames=4, timeout_ms=30000)
    assert warm['completed_frames'] == 4
    options = dict(frame_source='renderer', timeout_ms=60000) if qemu else {}
    root = call('debug-timeline-start', max_frames=8, storage_mode='full', **options)
    assert root['valid'] and root['point'] and root['full_state_points'] == 1
    initial = observe(empty)
    first = call('debug-timeline-image')
    advanced = call('debug-timeline-advance', frames=4, timeout_ms=60000, inputs=[
        dict(frame=0, edges=[dict(key='a', pressed=True)]),
        dict(frame=2, edges=[dict(key='a', pressed=False)])])
    assert advanced['completed_frames'] == len(advanced['frames']) == 4
    endpoint = observe(keyed)
    head = call('debug-timeline-status')
    assert head['valid'] and not head['current_dirty'] and head['point'] != root['point']
    assert head['point'] == advanced['frames'][-1]['point']
    assert head['full_state_points'] == 5 and head['delta_state_points'] == 0
    assert 0 < head['retained_encoded_state_payload_bytes'] == head['reconstructed_state_payload_bytes']
    if qemu:
        assert head['completed_guest_frame'] is None and head['unit'] == 'completed synchronous renderer update'
        assert head['storage_bytes_used'] <= head['max_bytes']
        assert head['nodes'][1]['frame']['keys'] == ['a'] and head['nodes'][-1]['frame']['keys'] == []
        checkpoint = head['nodes'][-1]['checkpoint']['sha256']
    else:
        assert head['cursor'] == 4 and head['retained_points'] == 5 and head['input_events_used'] == 2
        assert head['bytes_used'] <= head['max_bytes']
        checkpoint = head['checkpoint_sha256']
    image = call('debug-timeline-image')
    pin = call('debug-timeline-pin', name='key.qcow2' if qemu else 'key.sav')
    assert pin['kind'] == 'state' and pin['sha256'] == checkpoint
    assert image['sha256'] != first['sha256'] and observe(keyed) == endpoint

    restored = call('debug-timeline-rewind', frames=4, timeout_ms=60000)
    assert restored['rewound_frames'] == 4
    if qemu:
        assert restored['restore']['restore']['source_binding_restored']
        assert call('debug-dos-process')['capture_epoch'] != process['capture_epoch']
    else:
        assert restored['full_native_state_loaded'] and restored['full_machine_restored']
    current = call('debug-timeline-status')
    assert current['valid'] and current['point'] == root['point']
    # This comparison includes the BIOS ticks and the guest loop counter,
    # not just the input words. Only compare them within the same machine.
    assert observe(empty) == initial
    assert call('debug-timeline-image')['sha256'] == first['sha256']
    stopped = call('debug-timeline-stop')
    assert stopped['stopped'] and not stopped['target_executed'] and not stopped['input_state_changed']
    assert not call('debug-timeline-status')['valid']
    assert observe(empty) == initial
    assert call('debug-frame-advance', frames=2, timeout_ms=30000)['completed_frames'] == 2
    fresh = observe(empty)
    assert fresh[-4:] != initial[-4:]  # Guest resumed without replaying the key.
    return endpoint[:10], head['unit'], (first, image, pin)


def _retained(database, directory, artifacts):
    with Project(database) as reopened:
        for index, receipt in enumerate(artifacts):
            output = directory / ('stored-' + str(index))
            reopened.debug_export(receipt['artifact'], output)
            assert digest(output) == receipt['sha256'] and output.stat().st_size == receipt['size']
            if receipt.get('kind') == 'state':
                assert reopened.debug_state_info(receipt['artifact'])['sha256'] == receipt['sha256']
                continue
            with Image.open(output) as png:
                assert png.format == 'PNG' and png.width % 320 == png.height % 200 == 0
                pixel = png.convert('RGB').getpixel((10 * (png.width // 320), 10 * (png.height // 200)))
                if index == 0:
                    assert pixel == (0, 0, 0)
                else:
                    assert pixel[0] >= 240 and pixel[1:] == (0, 0)


def test_paired_bios_timeline_rewind_and_retained_pin(tmp_path, monkeypatch, record_property):
    frame = os.environ.get('FDISBULL_FRAME_DOSBOX')
    if not frame:
        if os.environ.get('FDISBULL_REQUIRE_FRAME_NATIVE') == '1':
            pytest.fail('FDISBULL_FRAME_DOSBOX is required')
        pytest.skip('Select the native DOSBox-X frame reference')
    runtime = _inputs()
    monkeypatch.setenv('FDISBULL_TARGET_STORE', str(tmp_path / 'objects'))
    boot = Path(runtime['FDISBULL_QEMU_DOS_BOOT_IMAGE'])
    disk = prepare_dos_baseline(boot, tmp_path / 'baseline.img', runtime['FDISBULL_QEMU_DOS_MCOPY'],
                                config=b'SWITCHES=/F\r\n' + BASELINE_CONFIG)
    code, offsets = bios_keyboard_display(tmp_path, runtime['NASM'])
    results = []
    for backend, executable in (('dosbox', frame), ('qemu-dos', runtime['FDISBULL_QEMU_LAYERS'])):
        qemu = backend == 'qemu-dos'
        pin = digest(executable)
        root = tmp_path / backend
        game = root / 'game'
        game.mkdir(parents=True)
        program = game / 'KEYS.COM'
        program.write_bytes(code)
        database = root / 'history.fdb'
        with Project.create(database, program, image='com') as project:
            static = project.regions(1)[0].start
        options = dict(backend=backend, executable=executable, game_dir=str(game))
        if qemu:
            options.update(dos_boot_image=str(disk['image']), dos_mcopy=runtime['FDISBULL_QEMU_DOS_MCOPY'],
                           dos_startup_batch='FDAUTO.BAT', qemu_transport='pipe', qemu_clock='virtual',
                           qemu_firmware=runtime['FDISBULL_QEMU_DOS_FIRMWARE'],
                           qemu_checkpoint_tool=runtime['FDISBULL_QEMU_IMG'], boot_timeout_ms=30000)
        with _server(database, root / 'server.log', []) as (invoke, _):
            launched = invoke('debug-launch', **options)
            run = launched['run']
            try:
                mapping = launched['mapping']
                actual = mapping['runtime_inputs']['qemu_image']['sha256'] if qemu else mapping['emulator_sha256']
                assert actual == pin and mapping['source_sha256'] == sha256(code).hexdigest()
                oracle, unit, artifacts = _exercise(partial(invoke, run=run), static, offsets, qemu)
            finally:
                _end(invoke, run)
        _retained(database, root, artifacts)
        assert digest(executable) == pin and program.read_bytes() == code
        results.append(oracle)
        record_property(backend + '_executable_sha256', pin)
        record_property(backend + '_frame_unit', unit)
        record_property(backend + '_pin_sha256', artifacts[2]['sha256'])
        record_property(backend + '_image_sha256', artifacts[1]['sha256'])
    assert results[0] == results[1]
    assert digest(boot) == disk['source_sha256'] and digest(disk['image']) == disk['prepared_sha256']
    record_property('source_sha256', sha256(code).hexdigest())
    record_property('boot_sha256', disk['source_sha256'])
    record_property('prepared_sha256', disk['prepared_sha256'])
    record_property('bios_report_prefix_sha256', sha256(results[0]).hexdigest())
