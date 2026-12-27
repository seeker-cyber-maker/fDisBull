"""Retained-raster discovery and request handling on the local DOS client."""
from copy import deepcopy

import pytest

from fdisbull.qemu_frame_contract import FRAME_SOURCE
from fdisbull.screenshot_codecs import decode_frame_rgba
from test_qemu_dos_async_resume import owned
from test_qemu_frame_contract import audio, observation, prepared, video


@pytest.mark.parametrize('capture, step, methods', [
    (False, False, []),
    (True, False, ['video.probe', 'video.screenshot']),
    (True, True, ['video.probe', 'video.screenshot', 'frame.step']),
])
def test_video_discovery_tracks_the_explicit_profile_and_is_detached(owned, capture, step, methods):
    session = owned.session
    session.capabilities.update(frame_contract=capture, frame_step=step, video=dict(
        pixel_probe=capture, screenshot_encodings=['png', 'png-indexed'] if capture else [],
        source=FRAME_SOURCE, requires_retained_source_raster=True, completed_guest_frames=False))
    original = deepcopy(session.capabilities)
    reply = session.call('agent.capabilities')
    video = reply['video']
    assert video['methods'] == methods
    assert video['requires_retained_source_raster'] and not video['completed_guest_frames']
    assert video['source'] == FRAME_SOURCE
    assert video['screenshot_encodings'] == session.capabilities['video']['screenshot_encodings']
    video['screenshot_encodings'].append('wrong')
    assert session.capabilities == original == reply['native_capabilities']
    assert not owned.peer.commands and not owned.peer.requests


@pytest.mark.parametrize('encoding', ['png', 'png-indexed'])
def test_shared_frame_client_reads_all_pixels_and_ordered_samples_without_execution(video, encoding):
    prepared(video)
    s = video.session
    params = dict(session_id=s.session_id)
    before = s.status()
    image = decode_frame_rgba(s.call('video.screenshot', dict(params, encoding=encoding)))
    points = [[319, 199], [0, 0], [319, 199]]
    samples = s.call('video.probe', dict(params, points=points))
    after = s.status()
    assert image.pixels == bytes([4, 85, 170, 255]) * 64000
    assert samples['samples'] == [dict(x=x, y=y, rgb=[4, 85, 170]) for x, y in points]
    assert before['state_revision'] == after['state_revision'] == image.metadata['state_revision']
    for key in ('session_id', 'frame_id', 'mode_id', 'frame_identity', 'captured_ns', 'state_revision'):
        assert samples[key] == image.metadata[key]
    assert not image.metadata['atomic'] and image.metadata['application_frame_complete'] is None
    assert s.project.db.execute('SELECT count(*) FROM debug_artifacts').fetchone()[0] == 0


@pytest.mark.parametrize('method, args', [
    ('video.screenshot', {'encoding': 'jpg'}), ('video.screenshot', {'filename': 'frame.png'}),
    ('video.screenshot', {'timeout_ms': False}), ('video.screenshot', {'session_id': 'stale'}),
    ('video.probe', {'points': [[1, 1]], 'session_id': 'stale'}), ('video.probe', {}),
    ('frame.step', {'session_id': 'stale'}), ('frame.step', {'count': 2}),
])
def test_wrong_session_or_malformed_video_requests_fail_before_native_io(video, method, args):
    prepared(video)
    initial = list(video.wire.calls)
    with pytest.raises(ValueError):
        video.session.call(method, args)
    assert initial == video.wire.calls
