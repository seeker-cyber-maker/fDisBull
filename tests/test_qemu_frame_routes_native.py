"""Native public SDK frame calls against the DOS guest's authored pattern."""
import hashlib

from support.qemu_video_frame_fixture import HEIGHT, WIDTH, expected_rgb
from test_qemu_clock_budget_native import clock_disk, clock_runtime
from test_qemu_video_frame_native import video_witness


def test_public_frame_step_probe_rgba_share_one_native_raster(video_witness):
    with video_witness() as (_, debug, symbols, _):
        debug.video_frame_start(timeout_ms=1000)
        before = debug.status()
        step = debug.call('frame.step', {'session_id': debug.session_id, 'timeout_ms': 5000})
        assert step['completed'] and step['stop_reason']['kind'] == 'frame'
        assert step['state_revision'] > before['state_revision']
        assert step['source'] == 'qemu_completed_source_raster'
        assert step['application_frame_complete'] is step['legacy_phase_equivalence'] is None
        points = [[0, 0], [1, 100], [319, 199], [1, 100]]
        prior = debug.clock_observe()
        probe = debug.call('video.probe', {'points': points, 'session_id': debug.session_id})
        frame = debug.frame_rgba(encoding='png')
        after = debug.clock_observe()
        assert (after['epoch'], after['virtual_ns']) == (prior['epoch'], prior['virtual_ns'])
        for observed in (frame.metadata, probe):
            for field in ('frame_identity', 'source', 'mode_id', 'frame_id', 'session_id', 'state_revision'):
                assert observed[field] == step[field]
        rgb = expected_rgb()
        rgba = bytearray(b'\xff' * (WIDTH * HEIGHT * 4))
        for channel in range(3):
            rgba[channel::4] = rgb[channel::3]
        assert frame.stride == WIDTH * 4 and frame.sha256 == hashlib.sha256(rgba).hexdigest()
        assert probe['samples'] == [dict(x=x, y=y, rgb=list(frame.pixel(x, y)[:3])) for x, y in points]
        point = debug.breakpoint(symbols['dispatch'])
        try:
            stopped = debug.call('frame.step', {'timeout_ms': 5000})
            assert stopped['completed'] is False
            assert stopped['stop_reason']['kind'] == 'breakpoint'
            assert point['breakpoint_id'] in stopped['stop_reason']['breakpoint_ids']
        finally:
            debug.delete_breakpoint(point['breakpoint_id'])
