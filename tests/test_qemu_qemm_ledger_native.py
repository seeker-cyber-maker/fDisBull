"""Combined QEMM storage, file, keyboard and precise VGA cold continuation."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import struct
import sys

import pytest

from fdisbull.project import Project
from support import ledger_audio
from support.dos_guest_receiver import receive
from support.dos_process_fixture import digest
from support.qemm_ledger import PAYLOAD, ledger
from test_qemu_dos_memory_services_native import stop
from test_qemu_dos_process_native import assert_completion
from test_qemu_qemm_native import qemm_disk, qemm_exec, virtual


RED = sha256(bytes((255, 0, 0)) * 64000).hexdigest()
GREEN = sha256(bytes((0, 255, 0)) * 64000).hexdigest()


def _key(debug, *changes):
    return sorted(debug.frame_inputs([dict(key=key, pressed=down) for key, down in changes])['held'])


def _receipt(debug, addresses, stage):
    registers = debug.registers()
    assert registers['cpu_mode'] == 'v86' and registers['address_state']['paging'] is True
    raw = virtual(debug, addresses['report'], 56)
    flag, xms, ems, segment, handle, cursor, shift, key, count, eof, physical, disk, memory = (
        struct.unpack('<10HI16s16s', raw))
    assert flag == stage and xms and ems and segment and handle >= 5 and cursor == 5
    assert shift & 2 and physical >= 0x100000
    assert virtual(debug, addresses['payload'], 16) == bytes(16)
    if stage == 1:
        assert (key, count, eof) == (0, 0, 0xffff)
        assert disk == PAYLOAD[:5] + bytes(11) and memory == bytes(16)
        # The locked block is physical. The EMS frame is a V86 window.
        assert debug.memory(physical + 256, length=8, space='physical')['hex'] == PAYLOAD[:8].hex()
        assert virtual(debug, segment * 16 + 512, 4) == PAYLOAD[-4:]
    else:
        assert (key, count, eof) == (0x1e41, 11, 0)
        assert disk == memory == PAYLOAD
    return raw.hex()


def _empty_ring(debug):
    head, tail = struct.unpack('<HH', virtual(debug, 0x41a, 4))
    assert head == tail and not head % 2 and 0x1e <= head < 0x3e
    return head


def _queue_a(debug):
    """Queue exactly one make without allowing BIOS or the guest to consume it."""
    before = debug.keyboard_state()['keyboard']['native']
    assert before['accepted-edges'] == 1 and not before['fifo-count'] and not before['controller-status'] & 1
    ring = _empty_ring(debug)
    ns, registers = debug.clock_observe()['virtual_ns'], debug.registers()
    delivery = debug.frame_inputs([dict(key='a', pressed=True)])
    assert delivery['guest_consumed'] is None and sorted(delivery['held']) == ['a', 'shift']
    assert debug.clock_observe()['virtual_ns'] == ns and debug.registers() == registers
    assert _empty_ring(debug) == ring


def _snapshot(debug, addresses, *, restored=False, queued=False):
    frame = debug.video_frame_observe()
    if restored:
        # The machine owns the guest, not the old source or its sampled rows.
        assert frame['state'] == 'invalidated' and frame['frame'] is None and frame['frame_id'] is None
    else:
        assert frame['completed_source_raster'] and frame['frame']['pixel-sha256'] == RED
    keys = debug.keyboard_state()['keyboard']
    assert keys['frame_keys'] == (['a', 'shift'] if queued else ['shift'])
    snapshot = dict(report=_receipt(debug, addresses, 1), registers=debug.registers()['registers'],
                    bios_ticks=virtual(debug, 0x46c, 4).hex(), virtual_ns=debug.clock_observe()['virtual_ns'])
    native = keys['native']
    owners = [frame['stream'], native['token']]
    if queued:
        from test_qemu_frame_keys_native import _proof
        assert native['active'] and native['valid'] and native['accepted-edges'] == 2
        assert native['fifo-count'] > 0 or native['controller-status'] & 1
        snapshot.update(pending_key=_proof(native), ring=_empty_ring(debug))
        owners.append(native['epoch'])
    return snapshot, owners


def _advance(debug, name, expected):
    shot = debug.screenshot(name, advance_source_frames=3)
    meta = shot['metadata']
    assert meta['completed_source_raster'] and meta['pixel_sha256'] == expected
    return dict(frame_id=meta['frame_id'], pixels=meta['pixel_sha256'],
                frame_ns=meta['captured_ns'], png=shot['sha256'])


def _finish(debug, addresses, *, previous_stream, restored=False, first_note=None, queued=False):
    # Restart both samplers without advancing the CPU. Compare independently
    # captured red and green frames with their exact virtual timestamps.
    if not restored:
        debug.video_frame_stop()
    prior = debug.video_frame_observe()
    fresh = debug.video_frame_start()
    assert fresh['stream'] != prior['stream'] and fresh['frame_id'] is None
    assert fresh['stream_generation'] == prior['stream_generation'] + 1
    assert fresh['observed_ns'] == prior['observed_ns']

    def refuse_old_streams(frame_id):
        before = debug.clock_observe()['virtual_ns']
        for stream in {previous_stream, prior['stream']}:
            with pytest.raises(ValueError, match='not the retained raster'):
                debug.video_frame_rgba(stream=stream, frame_id=frame_id)
        assert debug.clock_observe()['virtual_ns'] == before

    if queued:
        # The first continuation consumes the saved device byte. Even advancing
        # one waiting frame here could run past the file read and its EOF.
        red = None
        if first_note is not None:
            # Skip the ordinary extra 200 ms. The first post-save guest input
            # will change the divisor before that sampling window could end.
            window = debug.audio_observe()['window']
        ready_ns = debug.clock_observe()['virtual_ns']
        ring = _empty_ring(debug)
    else:
        red = _advance(debug, 'resumed.png', RED)
        if first_note is not None:
            ledger_audio.play(debug)
            continued, window = ledger_audio.sample(debug, 'continued.wav', 1193, first_note)
        refuse_old_streams(red['frame_id'])
        stop(debug, addresses['ready'])
        _receipt(debug, addresses, 1)
        ready_ns = debug.clock_observe()['virtual_ns']
        assert _key(debug, ('a', True)) == ['a', 'shift']
    stop(debug, addresses['read_end'])
    read_ns = debug.clock_observe()['virtual_ns']
    if queued:
        assert _empty_ring(debug) == (0x1e if ring == 0x3c else ring + 2)
        assert debug.keyboard_state()['keyboard']['native']['accepted-edges'] == 2
    assert virtual(debug, addresses['report'] + 24, 32) == PAYLOAD + bytes(16)
    stop(debug, addresses['painted'])
    painted_ns = debug.clock_observe()['virtual_ns']
    report = _receipt(debug, addresses, 2)
    future = _advance(debug, 'joined.png', GREEN)
    if queued:
        refuse_old_streams(future['frame_id'])
        future.update(ring_after=_empty_ring(debug), makes=debug.keyboard_state()['keyboard']['native']['accepted-edges'])
        assert future['makes'] == 2
    if first_note is not None:
        ledger_audio.play(debug)
        prefix = first_note if queued else continued
        second, current = ledger_audio.sample(debug, 'joined.wav', 2386, prefix)
        assert current == window and second['frequency_hz'] < prefix['frequency_hz']
        assert debug.audio_stop()['frames'] == second['frames']
        future['second'] = second
        if not queued:
            future['continued'] = continued
    stop(debug, addresses['painted'])
    assert _receipt(debug, addresses, 2) == report
    future.update(waiting=red, report=report, bios_ticks=virtual(debug, 0x46c, 4).hex(),
                  ready_ns=ready_ns, read_ns=read_ns, painted_ns=painted_ns,
                  virtual_ns=debug.clock_observe()['virtual_ns'])
    assert _key(debug, ('a', False), ('shift', False)) == []
    stop(debug, addresses['closing'])
    future['closing_ns'] = debug.clock_observe()['virtual_ns']
    assert ready_ns < read_ns < painted_ns < future['frame_ns'] <= future['virtual_ns'] < future['closing_ns']
    stop(debug, addresses['closed'])
    close_ns = debug.clock_observe()['virtual_ns'] - future['closing_ns']
    assert close_ns > 0 and _receipt(debug, addresses, 2) == report
    stop(debug, addresses['confirmed'])
    readback = virtual(debug, addresses['payload'], 16)
    assert readback == PAYLOAD
    future['readback'] = sha256(readback).hexdigest()
    done = debug.run(timeout_ms=15000)
    future['exit_code'] = assert_completion(debug, done, exit_code=42)['termination']['code']
    return future, close_ns


def _receiver(control):
    root, options = Path(control['root']), control['options']
    assert digest(options['dos_boot_image']) == control['boot']
    with Project(root / 'ledger.fdb') as project, project.debugger(control['exe'], root, **options) as debug:
        prior = debug.vm.process
        fresh = debug.dos_process_info()['capture_epoch']
        assert debug.run_id != control['run']
        result = debug.load_machine_state(control['artifact'])
        assert result['machine_state_restored'] and not result['source_binding_restored']
        assert prior.poll() == 0 and prior is not debug.vm.process
        process = debug.dos_process_info()
        assert not process['source_mapping']['live']
        assert process['capture_epoch'] not in (control['epoch'], fresh)
        queued = 'pending_key' in control['saved']
        if queued:
            assert debug.session_id != control['session']
            with pytest.raises(ValueError, match='session'):
                debug.call('input.keyboard.frame_edges', dict(session_id=control['session'],
                    edges=[dict(key='a', pressed=False)]))
        snapshot, owners = _snapshot(debug, control['addresses'], restored=True, queued=queued)
        assert snapshot == control['saved']
        assert all(old and new and old != new for old, new in zip(control['owners'], owners, strict=True))
        if control['note'] is not None:
            retained, window = ledger_audio.sample(debug, 'retained.wav', 1193)
            assert retained == control['note'] and window != control['window']
            assert result['instrumentation']['windows']['audio'] == dict(old=control['window'], new=window)
        machine = debug.vm.process
        future, close_ns = _finish(debug, control['addresses'], previous_stream=control['owners'][0],
                                   restored=True, first_note=control['note'], queued=queued)
    assert machine.poll() == 0
    return dict(pid=os.getpid(), future=future, close_ns=close_ns, epoch=process['capture_epoch'])


def cold_ledger(tmp_path, runtime, record_property, *, tones=False, queued=False):
    exe, options = runtime
    options = dict(options, qemu_clock='virtual', qemu_retrace='precise')
    if tones:
        options['qemu_audio'] = 'pc-speaker'
    nasm = os.environ.get('NASM') or shutil.which('nasm')
    assert nasm
    code, offsets = ledger(tmp_path, nasm, tones=tones)
    source = tmp_path / 'LEDGER.COM'
    source.write_bytes(code)
    record_property('child_sha256', digest(source))
    with Project.create(tmp_path / 'ledger.fdb', source, image='com') as project, \
            project.debugger(exe, tmp_path, **options) as debug:
        info = debug.dos_process_info()
        addresses = {k: info['psp_segment'] * 16 + n for k, n in offsets.items()}
        stop(debug, addresses['wait_shift'])
        debug.call('session.status', dict(session_id=debug.session_id))
        debug.video_frame_start()
        note = window = None
        if tones:
            started = debug.audio_start(max_frames=32000)
        assert _key(debug, ('shift', True)) == ['shift']
        _advance(debug, 'waiting.png', RED)
        if tones:
            ledger_audio.play(debug)
        stop(debug, addresses['ready'])
        if tones:
            note, window = ledger_audio.sample(debug, 'saved.wav', 1193)
            assert window == started['window']
        if queued:
            # A pending make must not advance the guest to a later polling frame.
            # Compare the actual saved waiting image with the DOSBox-X reference.
            ready_pixels = debug.video_frame_observe()['frame']['pixel-sha256']
            assert ready_pixels == RED
            record_property('ledger_saved_vga_sha256', ready_pixels)
            _queue_a(debug)
        saved, owners = _snapshot(debug, addresses, queued=queued)
        checkpoint = debug.save_machine_state('ledger.qcow2')
        assert _snapshot(debug, addresses, queued=queued) == (saved, owners)
        control = dict(root=str(tmp_path), exe=exe, options=options, run=debug.run_id,
                       epoch=info['capture_epoch'], boot=digest(options['dos_boot_image']),
                       artifact=checkpoint['artifact'], addresses=addresses, saved=saved, owners=owners,
                       note=note, window=window, session=debug.session_id)
        original = debug.vm.process
        expected, close_ns = _finish(debug, addresses, previous_stream=owners[0], first_note=note, queued=queued)
    assert original.poll() == 0
    recovered = receive(__file__, control)
    assert recovered['future'] == expected and recovered['epoch'] != control['epoch']
    if queued:
        assert expected['waiting'] is None and saved['virtual_ns'] == expected['ready_ns']
        record_property('ledger_queued_edges', expected['makes'])
        record_property('ledger_saved_fifo_count', saved['pending_key']['fifo-count'])
        record_property('ledger_saved_output_full', saved['pending_key']['controller-status'] & 1)
        record_property('ledger_bios_ring', [saved['ring'], expected['ring_after']])
        record_property('ledger_stale_release_refused', 'yes')
        record_property('ledger_saved_ns', saved['virtual_ns'])
    else:
        assert saved['virtual_ns'] < expected['waiting']['frame_ns'] < expected['frame_ns'] <= expected['virtual_ns']
        assert expected['frame_id'] > expected['waiting']['frame_id']
    assert source.read_bytes() == code and not (tmp_path / 'FBOOK.BIN').exists()
    if tones:
        stages = [('saved', note), ('changed', expected['second'])]
        if not queued:
            stages.insert(1, ('continued', expected['continued']))
        for stage, result in stages:
            for key, value in result.items():
                record_property('speaker_' + stage + '_' + key, value)
        record_property('speaker_fresh_window', 'yes')
    record_property('checkpoint_sha256', checkpoint['sha256'])
    record_property('cold_exit', recovered['future']['exit_code'])
    record_property('ledger_payload_sha256', sha256(PAYLOAD).hexdigest())
    record_property('ledger_file_cursor', 5)
    record_property('ledger_bios_key_hex', '411e')
    record_property('ledger_clock_ns', expected['virtual_ns'])
    record_property('ledger_vga_sha256', expected['pixels'])
    record_property('ledger_frame_ns', expected['frame_ns'])
    record_property('ledger_read_ns', expected['read_ns'])
    record_property('ledger_closing_ns', expected['closing_ns'])
    record_property('ledger_original_close_ns', close_ns)
    record_property('ledger_restored_close_ns', recovered['close_ns'])
    record_property('ledger_readback_sha256', recovered['future']['readback'])
    record_property('ledger_prior_stream_refused', 'yes')
    record_property('ledger_reaped', 3)
    raw = bytes.fromhex(expected['report'])
    return dict(source=digest(source), readback=expected['readback'],
                cursor=int.from_bytes(raw[10:12], 'little'), key=raw[14:16].hex(),
                payload=sha256(raw[-16:]).hexdigest(), waiting=ready_pixels if queued else expected['waiting']['pixels'],
                joined=expected['pixels'], exit_code=expected['exit_code'])


def test_cold_qemm_rejoins_the_open_ledger_on_shift_a(tmp_path, qemm_exec, record_property):
    cold_ledger(tmp_path, qemm_exec, record_property)


def test_qemm_ledger_speaker_through_restore(tmp_path, qemm_exec, record_property):
    cold_ledger(tmp_path, qemm_exec, record_property, tones=True)


@pytest.mark.parametrize('tones', [False, True], ids=['keyboard', 'keyboard-with-speaker'])
def test_qemm_ledger_consumes_the_saved_make_once(tmp_path, qemm_exec, record_property, tones):
    cold_ledger(tmp_path, qemm_exec, record_property, queued=True, tones=tones)


if __name__ == '__main__':
    print(json.dumps(_receiver(json.load(sys.stdin))))
