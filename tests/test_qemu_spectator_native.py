"""Opt-in stopped guest to loopback PNG. No browser or desktop surface."""
from http.client import HTTPConnection
import io
import os
from urllib.parse import urlsplit

from PIL import Image
import pytest

from support.qemu_video_frame_fixture import expected_rgb, frame_schedule
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_video_frame_native import _assert_frame, _complete, _timing, video_witness


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_SPECTATOR') != '1',
                    reason='Opt in with FDISBULL_REQUIRE_QEMU_SPECTATOR=1 and native clock inputs')
def test_native_spectator_png_matches_guest_oracle_and_revokes(video_witness):
    with video_witness() as (_, debug, symbols, _):
        before = debug.clock_observe()
        debug.video_frame_start(timeout_ms=1000)
        schedule = frame_schedule(_timing(debug, symbols), before['virtual_ns'])
        frame = _assert_frame(_complete(debug, schedule), schedule, expected_rgb())
        state = debug.dot_mode(True, preview='retained-source', timeout_ms=3000)
        url = urlsplit(state.pop('viewer_url'))
        assert url.hostname == '127.0.0.1'
        assert state['frame']['frame_id'] == frame['frame-id']
        assert debug.spectator_frame(timeout_ms=3000) == state
        stopped = debug.clock_observe()['virtual_ns']
        connection = HTTPConnection(url.hostname, url.port, timeout=2)
        try:
            connection.request('GET', url.path+'frame.png')
            response = connection.getresponse()
            assert response.status == 200
            with Image.open(io.BytesIO(response.read())) as image:
                assert image.convert('RGB').tobytes() == expected_rgb()
        finally:
            connection.close()
        assert debug.clock_observe()['virtual_ns'] == stopped
        assert not debug.dot_mode(False)['enabled']
        with pytest.raises(ConnectionRefusedError):
            connection.connect()


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_SPECTATOR') != '1',
                    reason='Opt in to the local retained preview and machine checkpoint test')
@pytest.mark.parametrize('stream_saved', [False, True], ids=['idle-save', 'active-save'])
def test_native_owner_replacement_revokes_the_retained_view(video_witness, record_property, stream_saved):
    from fdisbull.qemu_instrumented_checkpoint import INVALIDATE_VIDEO

    with video_witness(checkpoints=True) as (_, debug, symbols, owners):
        assert debug.capabilities['retained_source_preview'] is True
        supported = INVALIDATE_VIDEO in debug.vm.qmp_commands
        assert debug.capabilities['owned_machine_active_video_restore'] is supported
        expected = os.environ.get('FDISBULL_REQUIRE_QEMU_ACTIVE_VIDEO_RESTORE')
        if expected is not None:
            assert expected == str(int(supported))
        if not stream_saved:
            checkpoint = debug.save_machine_state()
        before = debug.clock_observe()
        debug.video_frame_start(timeout_ms=1000)
        schedule = frame_schedule(_timing(debug, symbols), before['virtual_ns'])
        _assert_frame(_complete(debug, schedule), schedule, expected_rgb())
        if stream_saved:
            checkpoint = debug.save_machine_state()
        url = urlsplit(debug.dot_mode(True, preview='retained-source')['viewer_url'])
        prior = debug.vm.process
        assert debug.dot_mode()['enabled']
        if stream_saved and not supported:
            stopped = debug.clock_observe()['virtual_ns']
            with pytest.raises(ValueError, match='native source-video invalidation'):
                debug.load_machine_state(checkpoint['artifact'])
            assert debug.vm.process is prior and prior.poll() is None
            assert debug.dot_mode()['enabled'] and debug.spectator_frame()['enabled']
            assert debug.clock_observe()['virtual_ns'] == stopped
            record_property('owned_video_restore', 'unsupported-active-refused-owner-preserved')
            assert not debug.dot_mode(False)['enabled']
        else:
            restored = debug.load_machine_state(checkpoint['artifact'])
            owners.append(debug.vm.process)
            assert restored['machine_state_restored'] and prior.poll() is not None
            assert not debug.dot_mode()['enabled']
            with pytest.raises(ValueError, match='Enable retained-source preview'):
                debug.spectator_frame()
            record_property('owned_video_restore', 'active-restored' if stream_saved else 'idle-restored')
        with pytest.raises(ConnectionRefusedError):
            HTTPConnection(url.hostname, url.port, timeout=2).connect()
        if stream_saved and supported:
            retired = debug.video_frame_observe()
            assert retired['state'] == 'invalidated' and retired['frame'] is None
            fresh = debug.video_frame_start()
            assert fresh['stream'] != retired['stream'] and fresh['frame_id'] is None
            assert fresh['stream_generation'] == retired['stream_generation'] + 1
            next_schedule = frame_schedule(_timing(debug, symbols), fresh['observed_ns'])
            frame = _assert_frame(_complete(debug, next_schedule), next_schedule, expected_rgb())
            state = debug.dot_mode(True, preview='retained-source', timeout_ms=3000)
            assert state.pop('viewer_url') != url.geturl()
            assert state['frame']['frame_id'] == frame['frame-id']
            assert not debug.dot_mode(False)['enabled']
            record_property('owned_video_restart', 'fresh-public-stream-and-preview')


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_SPECTATOR') != '1',
                    reason='Opt in to the stopped text-mode preview with native DOS inputs')
def test_native_stopped_surface_text_preview(tmp_path, clock_runtime, clock_disk, record_property):
    """An ordinary clock and two authored text pages, without a video stream."""
    import hashlib
    from test_qemu_clock_budget_native import park
    from test_qemu_dos_process_native import create_project, launch_options, process_record, com_address

    # Mode 03h, ES=B800h, CLD. Fill the 80x25 screen with A then B.
    setup = bytes.fromhex('b8 03 00 cd 10 b8 00 b8 8e c0 fc')
    def fill(letter, attribute):
        return bytes.fromhex('31 ff b9 d0 07 b8') + bytes([letter, attribute]) + bytes.fromhex('f3 ab')
    first = setup + fill(ord('A'), 0x1f)
    second = first + fill(ord('B'), 0x4f)
    _, project = create_project(tmp_path, second + bytes.fromhex('b8 00 4c cd 21'))
    options = launch_options(clock_runtime, clock_disk, boot_timeout_ms=30000)
    with project, project.debugger(clock_runtime['executable'], tmp_path, **options) as debug:
        info = process_record(debug)
        assert debug.capabilities['stopped_surface_preview']
        assert not debug.capabilities['frame_contract']
        assert debug.vm.machine_configuration['clock_profile']['profile'] == 'standard'
        park(debug, com_address(info, 0x100 + len(first)))
        cpu = debug.registers()
        state = debug.dot_mode(True, preview='stopped-surface', timeout_ms=3000)
        url = urlsplit(state.pop('viewer_url'))
        assert url.hostname == '127.0.0.1' and debug.registers() == cpu

        def read_png():
            connection = HTTPConnection(url.hostname, url.port, timeout=2)
            try:
                connection.request('GET', url.path + 'frame.png')
                response = connection.getresponse()
                assert response.status == 200
                return response.read()
            finally:
                connection.close()

        def verify_pixels(receipt):
            png = read_png()
            assert receipt['source'] == 'qemu_display_surface'
            assert receipt['frame']['completed_guest_frame'] is None
            assert receipt['frame']['sha256'] == hashlib.sha256(png).hexdigest()
            reference = debug.capture_surface()
            data, = project.db.execute('SELECT data FROM debug_artifacts WHERE id=?',
                                       (reference['artifact'],)).fetchone()
            with Image.open(io.BytesIO(png)) as image, Image.open(io.BytesIO(data)) as expected:
                assert image.size == expected.size
                assert image.convert('RGB').tobytes() == expected.convert('RGB').tobytes()
            return png

        old = verify_pixels(state)
        park(debug, com_address(info, 0x100 + len(second)))
        assert debug.dot_mode() == state and read_png() == old
        cpu = debug.registers()
        fresh = debug.spectator_frame(timeout_ms=3000)
        assert debug.registers() == cpu and 'viewer_url' not in fresh
        assert verify_pixels(fresh) != old
        record_property('text_surface_png_sha256', [state['frame']['sha256'], fresh['frame']['sha256']])
    with pytest.raises(ConnectionRefusedError):
        read_png()


@pytest.mark.skipif(os.environ.get('FDISBULL_REQUIRE_QEMU_SPECTATOR') != '1',
                    reason='Opt in to the local preview and process history test')
def test_stopped_surface_refusal_preserves_native_rewind_and_revokes_view(tmp_path):
    from test_qemu_memory_rules_native import _case

    with _case(tmp_path) as (_, debug, _, _, _, _):
        viewer = debug.dot_mode(True, preview='stopped-surface', timeout_ms=3000)
        url = urlsplit(viewer.pop('viewer_url'))
        entry = debug.registers()['linear_pc']
        root = debug.rewind_start(max_steps=4, timeout_ms=60000)
        status = debug.rewind_status()
        clock = debug.clock_observe()['virtual_ns']
        with pytest.raises(ValueError, match='active rewind'):
            debug.spectator_frame(timeout_ms=3000)
        assert not debug.dot_mode()['enabled']
        with pytest.raises(ConnectionRefusedError):
            HTTPConnection(url.hostname, url.port, timeout=2).connect()
        with pytest.raises(ValueError, match='active rewind'):
            debug.dot_mode(True, preview='stopped-surface', timeout_ms=3000)
        assert debug.clock_observe()['virtual_ns'] == clock
        assert debug.registers()['linear_pc'] == entry
        assert debug.rewind_status() == status and status['cursor'] == root['cursor']
        debug.rewind_record(count=1, timeout_ms=60000)
        assert debug.registers()['linear_pc'] != entry
        original = debug.vm.process
        debug.rewind(count=1, timeout_ms=60000)
        assert original.poll() is not None
        assert debug.registers()['linear_pc'] == entry
